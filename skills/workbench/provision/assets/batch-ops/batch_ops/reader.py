"""Bounded, concurrent evidence gathering.

A read batch is a list of independent items.  Each item is isolated: a bad
regex, a missing file or a stale handle produces an error result while every
other item still completes.  All output is capped by the shared batch budget,
and truncation is always reported.
"""

from __future__ import annotations

import asyncio
import dataclasses
import difflib
import fnmatch
import glob as globlib
import itertools
import json
import os
import re
import subprocess
import threading
import unicodedata
import time
from array import array
from bisect import bisect_left
from json.decoder import scanstring
from pathlib import Path
from stat import S_ISLNK
from urllib.parse import unquote

from .artifacts import ArtifactStore, make_read_handle, parse_read_handle, since_sha as _since_sha
from .budget import BudgetTracker, tier
from .render import is_problem, read_item_bytes
from .safety import (
    SafetyError,
    decode_bytes,
    estimate_tokens,
    format_bytes,
    literal_pattern,
    parse_range,
    relative_display,
    resolve_path,
    select_lines,
    sha256_bytes,
    truncate_text,
)
from .slices import apply_slices
from .types import Coverage, ReadRequest, ReadResult, Report, Workspace
from .workspace import git_root_fast, path_is_within, workspace_info

MAX_FILE_BYTES = 32 * 1024 * 1024
DEFAULT_PARALLEL = 8
REPORT_LINES_BYTES = 512  # a report's title, budget, held-back, coverage and note lines (about 350 measured)
CUT_NOTE_BYTES = 192  # what cutting an item adds to its block: its truncation message and next: spec
FIRST_ITEM_MIN_BYTES = 512  # the room the first item in order gets at least, so a crowded report still shows it
VCS_DIRS = {".git", ".hg", ".svn"}
NATIVE_ONLY = frozenset(  # file types the agent's native reader handles: images, PDFs, notebooks
    json.loads((Path(__file__).resolve().parent.parent / "native-only.json").read_text(encoding="utf-8"))["extensions"]
)
NATIVE_READER_NOTE = "images, PDFs, and notebooks are rendered by your native file reader"
NATIVE_TEXT_NOTE = f"{NATIVE_READER_NOTE}; this shows the file's raw text"
EACH_SOURCES = ("glob", "grep", "git_changed", "git_cochange")  # reads whose `found` an each read expands
EACH_CALL_CAP = 32
LONG_READ_LINES = 60  # ranges selecting more lines than this, like a whole file, number only some of them
_ROW_NUMBER = re.compile(r"\d+(?:: |- )")  # a stored line that already starts with a row number


def _number_rows(selected: list[tuple[int, str]], long: bool) -> list[tuple[int, str]]:
    """`selected` as shown rows. A long read numbers only its first line, every tenth line, and a line that
    does not follow the row above; any other read numbers every line."""
    rows: list[tuple[int, str]] = []
    above: int | None = None
    for n, line in selected:
        numbered = not long or above is None or n % 10 == 0 or n != above + 1
        rows.append((n, f"{n}: {line}" if numbered else line))
        above = n
    return rows


def _spans(numbers: list[int]) -> str:
    """Line numbers as ``a-b,c-d``: one span per run of consecutive numbers, in the order given."""
    runs: list[list[int]] = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ",".join(f"{first}-{last}" for first, last in runs)


def _held_back(request: ReadRequest) -> ReadResult:
    """The result an item shows when the report budget defers it: its spec, listed whole in next:."""
    source = request.source
    if source is None:
        source = request.path or request.glob or request.pattern or request.label
    meta: dict[str, object] = {"continuation": source}
    if request.allow_outside:
        meta["outside"] = True
    label = request.label or (json.dumps(source) if isinstance(source, dict) else str(source))  # as next: lists it
    return ReadResult(
        id="read", kind=request.kind, label=label, path=request.path,
        status="deferred",
        message="held back to fit the report; listed whole in next:",
        meta=meta,
    )


def _skipped_dir(name: str) -> bool:
    """Folders never walked without git: version-control metadata and dot-folders."""
    return name in VCS_DIRS or name.startswith(".")


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------
async def read_batch(
    requests: list[ReadRequest],
    *,
    root: str | Path,
    tracker: BudgetTracker,
    artifacts: ArtifactStore,
    parallel: int = DEFAULT_PARALLEL,
    max_output: int = 64 * 1024,
) -> list[ReadResult]:
    """Read every request concurrently, then fit the batch budget item by item.

    Pass 1 reads each item under its own per-item cap.  Items are then admitted greedily in
    (priority tier, request order), sized as they will render: every item first reserves what it
    shows when deferred, and one that fits the room left after every held-back notice and the report
    lines is kept whole.  A failed item is never held back, so its error shows at once.  One larger than that whole room is cut while at least half of it remains, and a cut that
    still does not fit is held back, as is any other, its original spec carried in ``next:``.  The first
    item in order, unless it is an ``each`` or ``cites`` item, is never held back and gets at least 512 bytes.  A
    failed, ``each`` or ``cites`` item is never held back and has its whole size set aside first, so a report
    exceeds its budget only through the first item's 512-byte minimum or when its never-held items,
    held-back notices and report lines alone exceed the budget.

    An ``each`` request reads the files an earlier labelled glob, grep, git changed or cochange request
    found: its expansions are ordinary items read after pass 1, listed right after it, and never counted
    against ``max_items``.  A ``cites`` request reads the same way what a document names; a cited file's
    line read is dropped when the whole-file read before it shows the file's whole text.
    """
    root_p = Path(root).resolve()
    deadline = time.monotonic() + max(1.0, tracker.budget.time_s)
    semaphore = asyncio.Semaphore(max(1, int(parallel)))
    item_cap = min(max_output, tracker.budget.item_bytes)

    def early(req: ReadRequest, status: str, message: str) -> ReadResult:
        return ReadResult(id=req.label or "read", kind=req.kind, label=req.label,
                          status=status, message=message)

    def stopped(req: ReadRequest, message: str) -> ReadResult:
        """A read the deadline stopped: it shows what a deferred one does, its path and its spec in next:."""
        return dataclasses.replace(_held_back(req), status="error", message=message)

    async def run(req: ReadRequest, cap: int) -> ReadResult:
        if time.monotonic() >= deadline:
            return stopped(req, "read skipped: batch deadline reached")
        async with semaphore:
            try:
                remaining = max(0.05, deadline - time.monotonic())
                return await asyncio.wait_for(
                    asyncio.to_thread(_read_one, req, root_p, cap, artifacts),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                return stopped(req, "read timed out at the batch deadline")
            except Exception as exc:  # one item never kills the batch
                return early(req, "error", f"{type(exc).__name__}: {exc}")

    def cap_of(req: ReadRequest) -> int:
        return min(item_cap, req.max_bytes) if req.max_bytes else item_cap

    scanned: dict[int, list[ReadRequest]] = {}  # what each cites request reads

    async def scan(index: int, req: ReadRequest) -> ReadResult:
        try:
            async with semaphore:
                item, scanned[index] = await asyncio.wait_for(
                    asyncio.to_thread(_cites_item, req, root_p, deadline),
                    timeout=max(0.05, deadline - time.monotonic()),
                )
        except asyncio.TimeoutError:
            return early(req, "error", _UNSCANNED)
        return item

    async def first(index: int, req: ReadRequest) -> ReadResult:
        if req.error:
            return early(req, "error", req.error)
        if index >= tracker.budget.max_items:
            tracker.skip("item limit")
            return early(req, "skipped", f"skipped by item limit ({tracker.budget.max_items})")
        if req.kind == "each":
            return early(req, "ok", "")  # replaced below, once the reads it expands over are done
        if req.kind == "cites":
            return await scan(index, req)
        return await run(req, cap_of(req))

    results = list(await asyncio.gather(*(first(i, req) for i, req in enumerate(requests))))

    # Each `each` request expands over its source's first-pass data, in order, under one call-wide cap.
    planned: list[list[ReadRequest]] = []
    cap_left = EACH_CALL_CAP
    for i, req in enumerate(requests):
        reads: list[ReadRequest] = scanned.get(i, [])
        if req.kind == "each" and not req.error and i < tracker.budget.max_items:
            try:
                results[i], reads, cap_left = await asyncio.to_thread(
                    _each_item, req, requests[:i], results[:i], root_p, cap_left, deadline)
            except Exception as exc:  # one failing each never fails the batch
                reads = []
                results[i] = ReadResult(id="read", kind="each", label=req.label or f"each:{req.each}",
                                        status="error", message=f"each {req.each!r}: {type(exc).__name__}: {exc}")
        planned.append(reads)
    expanded = iter(await asyncio.gather(*(run(read, cap_of(read)) for reads in planned for read in reads)))

    # Every request in order, each `each` item followed by what it expanded.
    ordered_requests: list[ReadRequest] = []
    ordered_results: list[ReadResult] = []
    for req, result, reads in zip(requests, results, planned):
        ordered_requests.append(req)
        ordered_results.append(result)
        for read in reads:
            ordered_requests.append(read)
            ordered_results.append(next(expanded))
    requests, results = ordered_requests, ordered_results
    kept = [result.keep for result in results]  # what the last read of each request would save

    # Each item reserves what it shows when deferred, so a shown item pays only its extra bytes and a
    # deferred one is never charged a full header: batching more items no longer shrinks the room.
    held = [_held_back(request) for request in requests]
    held_bytes = [read_item_bytes(result) for result in held]
    # A failed or `each` item is never held back, so its whole size is set aside before any other item
    # can spend the room: admission order is (tier, request order), and a charge taken in the loop could
    # come after the room is gone.
    never_held = [req.kind in ("each", "cites") or is_problem(result) for req, result in zip(requests, results)]
    reserved = sum(read_item_bytes(result) if keep_whole else size
                   for result, keep_whole, size in zip(results, never_held, held_bytes))
    total = max(0, tracker.budget.bytes - REPORT_LINES_BYTES - reserved)
    remaining = total
    order = sorted(range(len(requests)), key=lambda k: (tier(requests[k].priority), k))
    progress = order[0] if order and requests[order[0]].kind not in ("each", "cites") else None  # never held back

    async def cut(i: int, room: int) -> None:
        header = read_item_bytes(results[i]) - len((results[i].body or "").encode("utf-8", errors="replace"))
        again = await run(requests[i], max(1, room + held_bytes[i] - header - CUT_NOTE_BYTES))
        if again.status not in ("error", "skipped"):
            results[i] = again  # a failed re-read keeps the pass-1 result
            kept[i] = again.keep

    dropped: set[int] = set()  # cited lines that the whole read before them already shows
    for i in order:
        if requests[i].only_if_partial and _shows_all(results[i - 1]):  # same priority, so already settled
            remaining += read_item_bytes(results[i]) if never_held[i] else held_bytes[i]
            dropped.add(i)
            continue
        cost = max(0, read_item_bytes(results[i]) - held_bytes[i])
        if never_held[i]:
            continue  # shown as it is: its whole size was set aside in `total`
        elif i == progress:
            room = max(remaining, FIRST_ITEM_MIN_BYTES)
            if cost > room:
                await cut(i, room)  # kept even when the cut still exceeds the room
            remaining -= min(remaining, max(0, read_item_bytes(results[i]) - held_bytes[i]))
        elif cost <= remaining:
            remaining -= cost
        elif remaining > 0 and cost > total and remaining * 2 >= total:
            before, before_kept = results[i], kept[i]
            await cut(i, remaining)
            fresh = max(0, read_item_bytes(results[i]) - held_bytes[i])
            if results[i] is before or fresh > remaining:
                results[i], kept[i] = held[i], before_kept  # a cut that still does not fit is held back
            else:
                remaining -= fresh
        else:
            results[i] = held[i]
    if dropped:
        requests, results, kept = (
            [value for i, value in enumerate(column) if i not in dropped] for column in (requests, results, kept))
    for req, result, keep in zip(requests, results, kept):
        if req.kind not in ("grep", "glob") or not artifacts.is_label(req.label):
            continue
        if result.status in ("error", "skipped") or keep is None:
            artifacts.unbind(root_p, req.label)  # a label that kept nothing must not keep an old result
        else:
            _bind_read_label(req, root_p, artifacts, *keep)  # only here, so an abandoned read never saves
    tracker.used_bytes = sum(r.bytes_shown for r in results)
    for index, result in enumerate(results, start=1):
        result.id = f"R{index}"
    return results


def _read_one(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    dispatch = {
        "file": _read_file_request,
        "glob": _glob_request,
        "grep": _grep_request,
        "git_diff": _git_diff_request,
        "git_changed": _git_changed_request,
        "git_log": _git_log_request,
        "git_cochange": _git_cochange_request,
        "compare": _compare_request,
        "handle": _handle_request,
        "artifact": _artifact_request,
    }
    if req.kind == "invalid":
        return ReadResult(id="read", kind="invalid", label=req.label, status="error",
                          message=req.error or "invalid spec")
    handler = dispatch.get(req.kind)
    if handler is None:
        return ReadResult(id="read", kind=req.kind, label=req.label, status="error",
                          message=f"unknown read kind: {req.kind}")
    try:
        return handler(req, root, cap, artifacts)
    except SafetyError as exc:
        return ReadResult(id="read", kind=req.kind, label=req.label, path=req.path,
                          status="error", message=str(exc))
    except FileNotFoundError:
        return _missing_result(req, root)
    except Exception as exc:
        return ReadResult(id="read", kind=req.kind, label=req.label, path=req.path,
                          status="error", message=f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
SUGGEST_SCAN_LIMIT = 5000


def _listing(root: Path) -> tuple[list[str], bool]:
    """Forward-slash paths relative to *root*, git's listing else a bounded walk, and whether the walk
    stopped at its limit."""
    code, out, _ = _git(root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"])
    if code == 0:
        return [name.replace("\\", "/") for name in out.split("\0") if name and not name.endswith("/")], False
    names: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not _skipped_dir(d))
        for name in sorted(filenames):
            names.append((Path(dirpath) / name).relative_to(root).as_posix())
            if len(names) >= SUGGEST_SCAN_LIMIT:
                return names, True
    return names, False


def _listed_names(root: Path) -> list[str]:
    return _listing(root)[0]


def _respec(req: ReadRequest, path: str) -> str:
    """The string spec that repeats *req* on another path."""
    if req.kind == "cites":
        return f"{path}@cites" + (f":{req.start}" if req.start > 1 else "")
    if req.mode == "lines" and req.range:
        return f"{path}@lines:{req.range}" if "," in req.range else f"{path}:{req.range}"
    if req.mode in ("target", "raw") and req.range:
        return f"{path}@{req.mode}:{req.range}"
    if req.mode in ("outline", "list"):
        return f"{path}@{req.mode}" + (f":{req.pattern}" if req.mode == "outline" and req.pattern else "")
    if req.mode in ("block", "grep") and req.pattern:
        return f"{path}@{req.mode}:{req.pattern}"
    if req.mode == "context" and req.pattern:
        return f"{path}@context:{req.pattern}:{req.context}"
    return path


def _each_item(
    req: ReadRequest, earlier: list[ReadRequest], earlier_results: list[ReadResult], root: Path, cap_left: int,
    deadline: float,
) -> tuple[ReadResult, list[ReadRequest], int]:
    """The item for an ``each`` request, the file reads it expands to, and the call cap left after them."""
    name = req.each or ""
    label = req.label or f"each:{name}"

    def refused(reason: str) -> tuple[ReadResult, list[ReadRequest], int]:
        item = ReadResult(id="read", kind="each", label=label, status="error", message=f"each {name!r}: {reason}")
        return item, [], cap_left

    matches = [j for j, other in enumerate(earlier) if other.label == name]
    if not matches:
        return refused("no earlier spec has that label")
    if len(matches) > 1:
        return refused(f"{len(matches)} earlier specs have that label")
    source, source_result = earlier[matches[0]], earlier_results[matches[0]]
    if source.kind not in EACH_SOURCES:
        return refused(f"its source is a {source.kind} read, not a glob, grep, git changed or git cochange read")
    if source_result.status in ("error", "skipped", "missing"):
        return refused(f"its source ended {source_result.status}")

    paths = list(source_result.found or [])
    readable: list[str] = []
    skipped = over_limit = unchecked = 0
    for index, path in enumerate(paths):
        if len(readable) == req.limit:
            over_limit = len(paths) - index
            break
        if time.monotonic() >= deadline:
            unchecked = len(paths) - index
            break
        target = Path(path)
        target = (target if target.is_absolute() else root / target).resolve()
        if target.is_file() and (req.allow_outside or path_is_within(root, target)):
            readable.append(path)
        else:
            skipped += 1
    take = len(readable)
    count = min(take, cap_left)
    over_cap = take - count
    template = req.template or ReadRequest(kind="file")
    reads = [
        dataclasses.replace(
            template, path=path, label="", priority=req.priority, allow_outside=req.allow_outside,
            source=_respec(template, path),
        )
        for path in readable[:count]
    ]
    parts = [
        f"{number} {reason}" for number, reason in (
            (len(paths), f"file(s) listed by {name}"),
            (count, "read"),
            (skipped, "not a file now or outside cwd"),
            (over_limit, f"past limit {req.limit}"),
            (over_cap, f"past the {EACH_CALL_CAP}-file call cap"),
            (unchecked, "not checked by the batch deadline"),
        ) if number
    ]
    message = "; ".join(parts) or f"{name} listed no files"
    item = ReadResult(
        id="read", kind="each", label=label, status="ok" if count else "no_match", message=message,
        bytes_shown=len(message.encode("utf-8")),
        meta={"source": name, "listed": len(paths), "expanded": count, "skipped": skipped,
              "over_limit": over_limit, "over_cap": over_cap, "unchecked": unchecked},
    )
    return item, reads, cap_left - count


# ---------------------------------------------------------------------------
# Cites: every file and line range a document names
# ---------------------------------------------------------------------------
CITES_PER_ITEM = 32  # distinct citations one item takes; next: names the rest
_UNSCANNED = "document not scanned by the batch deadline; ask again with a larger budget time_s"
_LONGEST = 32767  # no system opens a longer path: longer text is cut, never a mark or a name
_DEEP_NAME = 1024  # a longer name is not kept, and is walked first, as is one with more slashes than _DEEP_PARTS:
_DEEP_PARTS = 32  # resolving a missing name costs the square of its depth
_PART = re.compile(r"[^\\/]+" if os.sep == "\\" else r"[^/]+")  # one part of a path, as this system parts it
_JUNCTION = 0xA0000003  # the reparse tag of a Windows folder link that is no symbolic link
_LINKS = 40  # the folder or file links followed in one name; more is taken for a loop
# Marked text is taken whole before its words: a link target, a reference definition, a code span. A target keeps
# one level of brackets; the bound on them keeps the pattern's memory small, and a target past it is too long.
_LINKED = re.compile(
    r"\]\(\s*<(?P<angled>[^<>\n]*)>[^()\n]*\)"
    r"|\]\((?!\))(?P<target>[^()\n]*(?:\([^()\n]*\)[^()\n]*){0,16383})\)"
    r"|^ {0,3}\[[^\]\n]+\]:[ \t]+(?P<defined><[^<>\n]*>|\S+)",
    re.MULTILINE)
_TICKS = re.compile(r"`+")
# Where JSON beside other text may stand: at a bracket, or at a quote that begins its line. A token of it is a
# bracket or separator, the quote of a string, or another value; a string is as JSON has one.
_VALUE_START = re.compile(r'[\[{]|^[^\S\n]*(?=")', re.MULTILINE)
_JSON_TOKEN = re.compile(
    r'[ \t\n\r]*(?:(?P<mark>[\[\]{},:])|(?P<quote>")'
    r"|(?P<other>-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null|NaN|-?Infinity))")
_JSON_STRING = re.compile(r'"[^"\\\x00-\x1f]*(?:\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})[^"\\\x00-\x1f]*)*"')
_QUOTED = re.compile(r'"(?P<string>[^"\n]+)"')
_BRACKET_CHARS = re.compile(r"[()\[\]{}<>]")
_COMMIT = re.compile(r"[0-9a-f]{7,40}:(?=.)")
# A line list follows : or #L. Each number in it may carry its own L; -, an en dash, or two or three dots join a range,
# and line and column to line and column is one too.
_JOIN = r"(?:-|\u2013|\.{2,3})"
_SPACED = r"[^\S\n]+[-\u2013][^\S\n]+"  # a hyphen or en dash with a space on both sides, on one line, joins too
_RANGE = rf"L?\d+(?::\d+{_JOIN}L?\d+:\d+|(?:{_JOIN}|{_SPACED})L?\d+)?"
_RANGES = rf"{_RANGE}(?:,\s*{_RANGE})*"
_RANGE_PARTS = re.compile(rf"L?(\d+)(?::\d+{_JOIN}L?(\d+):\d+|(?:{_JOIN}|{_SPACED})L?(\d+))?")
_UNREAD = re.compile(rf"(?::\d+)?{_JOIN}L?\d")  # after a line list: a range that none of those forms covers
# A name and its tail: what follows a line list, which ends before any letter or digit, or a # or :: tail, which
# cites no line.
_LINE_PART = re.compile(
    rf"(?P<path>.+?)(?:(?::|#L)(?P<lines>{_RANGES})(?![^\W_])(?P<rest>.*)|(?P<anchor>(?:#|::).*))")
_URL = re.compile(r"(?i)[a-z][a-z0-9+.-]*://|www\.|mailto:")
# A URL inside a word: a scheme with ://, or data: with a media type, up to the next quote, <, > or |.
_URL_WITHIN = re.compile(
    r"(?i)(?:(?<![a-z0-9+.-])[0-9+.-]*[a-z][a-z0-9+.-]*://|(?<![\w.+-])data:[a-z]+/[a-z0-9.+-]+[;,])"
    r"[^\"'`<>|\u201c\u201d\u2018\u2019]*")
_WORD = re.compile(r"\S+")
_LIST_OPEN = re.compile(rf"(?::|#L){_RANGES},?")  # a line list that ends a word
_LIST_ONLY = re.compile(rf"{_RANGES},?")  # a word that is nothing but more of a line list
_LIST_NEXT = re.compile(rf"{_RANGE}(?![^\W_])")  # the start of a word that goes on with one
_DASHES = ("-", "\u2013")
_SPACE = re.compile(r"\s")
_NAME_GOES_ON = re.compile(r"[_\-/]|\.[^\W_]")  # right after a line range, this belongs to a name, not to a list
_BREAKS = re.compile(r'[\s`"\]]')  # text without any of these is one word
# A word that names nothing is cut in stages: at |, at most marks, then at every mark. No cut breaks a line list.
_LIST = r"(?::|#L)L?\d(?:[\d,\s.L:\u2013-]*\d)?"
_CUT_PIPE = re.compile(r"(?P<cut>\|)")
_CUT_MARK = re.compile(_LIST + r"|(?P<cut>[^\w\-./\\:#+@$%~()\[\]{}])")
_CUT_ANY = re.compile(_LIST + r"|(?P<cut>[^\w\-./\\])")
_LINE_STARS = re.compile(r"(?<!\*)\*+(?=:L?\d|#L\d)")  # asterisks between a name and its line part
_SEPARATORS = re.compile(r"[-/\\]")
_NAMEABLE = re.compile(r"[./\\]")  # without one of these a word is no name: it has no folder and no suffix
_CUTTABLE = re.compile(r"[^\w.]")  # without one of these no stage finds more in a word than the word
_AMBIGUOUS = frozenset("$@%~+()[]{}")  # a name cut off at one of these may be part of a longer one
_FOLDER_MARKS = frozenset("*?>}])%")  # a slash after one of these follows the folder that mark stands for
# ~, a drive, or a slash whose first word holds a folder and a name; a slash command has no second slash.
_ABSOLUTE_START = re.compile(r"~|[A-Za-z]:|[\\/]+[^\\/\s]+[\\/]+[^\\/\s]")
# Where an absolute path may start within a word, and text that is one.
# a run of slashes is tried at its first only, so that a long run is walked once
_ROOT = re.compile(r"[A-Za-z]:(?=[\\/])|~(?=[\\/])|(?<![\\/])[\\/]+(?=[^\\/\s])")
_ROOTED = re.compile(r"[A-Za-z]:[\\/]|~[\\/]|[\\/]")
_SLASHES = re.compile(r"[\\/]+")
_BLANKS = re.compile(r"\s+")
_NAME_MAX = 255  # no system allows a longer name
_PATTERN_CHARS = frozenset("*?<>{}$|")
_QUOTE_CHARS = "\"'`\u201c\u201d\u2018\u2019"
# The characters no name holds, after which a path starts; a slash after a folder's mark goes on from that folder.
_BEFORE_SLASH = frozenset("=([{<|,;" + _QUOTE_CHARS)
_BEFORE_ROOT = _BEFORE_SLASH | _FOLDER_MARKS | {":"}
_CLOSING_PUNCT = ".,;:!?\u2026"
_BRACKETS = {"(": ")", "[": "]", "{": "}", "<": ">"}
_OPENERS = {closer: opener for opener, closer in _BRACKETS.items()}
_EDGES = frozenset(_CLOSING_PUNCT + _QUOTE_CHARS + "*-_()[]{}<>")  # what _unwrap may take off an end
_BESIDE_RUN = _CLOSING_PUNCT + _QUOTE_CHARS + "()[]{}<>*_~|"  # marks that may stand at either side of a run
_RUN = re.compile(r"_+|~+")
_PART_START = re.compile(r":|#L")
_CLOSED_PART = re.compile(rf"(?::|#L){_RANGES}(?::\d+)*")  # a line part that may follow a closing run
# What shows that a quoted string with an escape is not one path, and how one that may be a file ends.
_NEVER_IN_PATH = frozenset('"*?<>|')
_DRIVE = re.compile(r"[A-Za-z]:")
_COLON_BREAK = re.compile(r":(?=[\s\\])")  # a colon right before white space or an escape
_ENDS_IN_SUFFIX = re.compile(r"\.\w*[^\W\d_]\w*$")
_ESCAPE = re.compile(r'\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})')  # one JSON escape
# one JSON escape as the character it makes: the two halves of a surrogate pair are one
_ESCAPED_CHAR = re.compile(r'\\u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2}|' + _ESCAPE.pattern)
_ALL_WORD = re.compile(r"\w+")


class _ScanTimeout(Exception):
    pass


def _code_spans(text: str):
    """(start, end, inner start, inner end) for each backtick run that the next run of its length on its line
    closes, in the order of the opening runs."""
    at = text.find("`")
    while at >= 0:
        end = text.find("\n", at)
        end = len(text) if end < 0 else end
        starts, sizes = array("l"), array("l")  # a line's runs, held as numbers to stay small
        for run in _TICKS.finditer(text, at, end):
            starts.append(run.start())
            sizes.append(run.end() - run.start())
        closers = array("l", bytes(starts.itemsize * len(starts)))
        later: dict[int, int] = {}
        for index in range(len(starts) - 1, -1, -1):
            closers[index] = later.get(sizes[index], 0)
            later[sizes[index]] = index
        for index, closer in enumerate(closers):
            if closer and starts[closer] - starts[index] - sizes[index] <= _LONGEST:
                yield starts[index], starts[closer] + sizes[index], starts[index] + sizes[index], starts[closer]
        at = text.find("`", end)


def _untitled(target: str) -> str:
    """*target* without a link's title after it."""
    body = target.rstrip()
    if body[-1:] in ('"', "'"):
        quote = body.rfind(body[-1], 0, -1)
        if quote > 0 and body[quote - 1].isspace():
            return body[:quote].rstrip()
    return target


class _Values:
    """The JSON values of one text that are decoded: an object or array with an escape in one of its strings, and a
    string with an escape that is alone on its line and names no file or folder as written."""

    def __init__(self, text: str, names: _Names, link: bool) -> None:
        self.text, self.names, self.link = text, names, link
        self.escapes = "\\" in text  # without one, no value is decoded
        self.strings: list[str] = []  # the strings every attempt passed, in order
        # by where a bracket opens: its end, whether a string in it has an escape, and which strings are its own
        self.parsed: dict[int, tuple[int, bool, int, int] | None] = {}

    def after(self, at: int) -> tuple[int, int, list] | None:
        """(start, end, its strings, as ``_decoded`` takes them) of the first such value at or after *at*."""
        if not self.escapes:
            return None
        while found := _VALUE_START.search(self.text, at):
            self.names.check()
            if self.text.startswith(("[", "{"), found.start()):
                value = self._bracket(found.start())
                if value and value[1]:
                    return found.start(), value[0], self.strings[value[2]:value[3]]
                at = found.start() + 1
            else:
                alone = self._alone(found.end())
                if alone:
                    return found.end(), alone[0], [alone[1]]
                at = found.end() + 1
        return None

    def _alone(self, at: int) -> tuple[int, tuple[str, str]] | None:
        """(end, (text between its quotes, decoded string)) of the string at *at*, when it is one of these."""
        found = _JSON_STRING.match(self.text, at)
        if not found or "\\" not in found[0]:
            return None
        line = self.text.find("\n", found.end())
        if self.text[found.end():len(self.text) if line < 0 else line].strip():
            return None
        written = found[0][1:-1].strip()
        if _named(self.names, "string", written, self.link)[0]:
            return None  # a name as written wins
        return found.end(), (written, scanstring(self.text, at + 1)[0])

    def _bracket(self, start: int) -> tuple[int, bool, int, int] | None:
        """What ``parsed`` holds for the object or array that opens at *start*; None when none does. Each one met on
        the way is kept too, so none is parsed twice."""
        if start in self.parsed:
            return self.parsed[start]
        text = self.text
        frames: list[list] = []  # each open one: where it opens, its closer, the strings before it, escaped
        at, expect = start, "value"
        while found := _JSON_TOKEN.match(text, at):
            at, mark = found.end(), found["mark"]
            closer = frames[-1][1] if frames else ""
            if mark and mark == closer and expect in ("first", "after"):
                opened, _, before, escaped = frames.pop()
                self.parsed[opened] = at, escaped, before, len(self.strings)
                if not frames:
                    return self.parsed[opened]
                frames[-1][3] |= escaped
                expect = "after"
            elif expect in ("after", "colon"):
                if mark != ("," if expect == "after" else ":"):
                    break
                expect = "key" if expect == "after" and closer == "}" else "value"
            elif found["quote"]:
                string = _JSON_STRING.match(text, found.start("quote"))
                if not string:
                    break
                self.strings.append(scanstring(text, at)[0])
                frames[-1][3] |= "\\" in string[0]
                at = string.end()
                expect = "colon" if expect == "key" or (expect == "first" and closer == "}") else "after"
            elif expect == "key" or (expect == "first" and closer == "}"):
                break
            elif mark in ("[", "{"):
                frames.append([found.start("mark"), "]" if mark == "[" else "}", len(self.strings), False])
                expect = "first"
            elif found["other"]:
                expect = "after"
            else:
                break
        for frame in frames:
            self.parsed[frame[0]] = None
        return None


def _marks(text: str, values: _Values | None = None):
    """(start, end, kind, inner text) of each mark in order, none overlapping: a link target, a reference
    definition's target, a code span. One over ``_LONGEST`` is no mark. With *values*, each JSON value to decode is
    one too, "json" with its strings, taken before any mark that starts inside it."""
    spans = _code_spans(text)
    link, span, at = _LINKED.search(text), next(spans, None), 0
    value = values.after(0) if values else None
    while True:
        if link and link.start() < at:
            link = _LINKED.search(text, at)
        while span and span[0] < at:
            span = next(spans, None)
        if value and value[0] < at:
            value = values.after(at)
        if value and (link is None or value[0] <= link.start()) and (span is None or value[0] <= span[0]):
            yield value[0], value[1], "json", value[2]
            at = value[1]
        elif link and (span is None or link.start() < span[0]):
            group = link.lastgroup
            size = link.end(group) - link.start(group) if group == "defined" else link.end() - link.start() - 3
            if size > _LONGEST:
                at = link.start() + 1
                continue
            inner = link[group]
            if group != "angled":
                inner = _untitled(inner.strip("<>") if group == "defined" else inner)
            yield link.start(), link.end(), "target", inner
            at = link.end()
        elif span:
            yield span[0], span[1], "span", text[span[2]:span[3]]
            at = span[1]
        else:
            return


def _candidates(text: str, names: _Names, link: bool):
    """(kind, text) of every possible citation in order: link targets, code spans, quoted strings, words, and what
    the JSON beside them holds."""
    values = _Values(text, names, link)
    paired = _paired(text, names, link, values)
    at = 0
    for start, end, kind, inner in _marks(text, values):
        yield from _prose(text, at, start, names, link, paired)
        if kind == "json":
            yield from _decoded(inner, names, link)
        else:
            yield kind, inner
        at = end
    yield from _prose(text, at, len(text), names, link, paired)


def _prose(text: str, begin: int, end: int, names: _Names, link: bool, paired: tuple):
    """The quoted strings and words between two marks."""
    at = begin
    for quoted in _QUOTED.finditer(text, begin, end):
        if quoted.end("string") - quoted.start("string") > _LONGEST:
            continue  # no mark: its text is taken word by word
        yield from _words(text, names, link, at, quoted.start(), paired)
        yield "string", quoted["string"]
        at = quoted.end()
    yield from _words(text, names, link, at, end, paired)


def _runs(word: str):
    """(offset, run, whether it opens) for each run of _ or ~ at the start or the end of *word*."""
    lead = len(word) - len(word.lstrip(_BESIDE_RUN))
    if lead == len(word):
        return  # nothing for a run to stand at the edge of
    for run in _RUN.finditer(word, 0, lead):
        if not (run[0] == "~" and word.startswith(("/", "\\"), run.end())):  # ~/ is a home folder
            yield run.start(), run[0], True
    tail = len(word.rstrip(_BESIDE_RUN))
    digits = len(word[:tail].rstrip("0123456789L:#.,-\u2013"))
    part = _PART_START.search(word, digits, tail)
    if part and _CLOSED_PART.fullmatch(word, part.start(), tail):  # a line part may follow a closing run
        before = len(word[:part.start()].rstrip(_BESIDE_RUN))
        for run in _RUN.finditer(word, max(before, lead), part.start()):
            yield run.start(), run[0], False
    for run in _RUN.finditer(word, max(tail, lead)):
        yield run.start(), run[0], False


def _paired(text: str, names: _Names, link: bool, values: _Values | None = None) -> tuple[list[int], dict[int, int]]:
    """Where each run of _ or ~ that is one of a pair starts, in order, and its length: a run that opens a word and
    the next of the same character and length that closes that word or a later one of its paragraph, nearest open
    one first. Marked text and decoded JSON, the *values*, hold none. A closing _ run that may be a name's own
    leaves open an opening one that belongs to a name."""
    sizes: dict[int, int] = {}
    if "_" not in text and "~" not in text:
        return [], sizes
    pieces = _marks(text, values)
    piece = next(pieces, None)
    # the open runs of each kind, the nearest last: where each starts, its word, and where in the word it ends
    opened: dict[str, list[tuple[int, str, int]]] = {}
    given: dict[str, bool] = {}  # by text searched as a word, whether it gives a file or a row

    def gives(word: str) -> bool:
        if word not in given:
            given[word] = any(event[0] in ("file", "row") for event in _search(names, word, link))
        return given[word]

    end = 0
    for found in _WORD.finditer(text):
        names.check()
        if text.count("\n", end, found.start()) > 1:
            opened = {}
        end, word = found.end(), found[0]
        if "_" not in word and "~" not in word:
            continue
        for offset, run, opens in _runs(word):
            at = found.start() + offset
            while piece and piece[1] <= at:
                piece = next(pieces, None)
            if piece and piece[0] <= at:
                continue
            if opens:
                opened.setdefault(run, []).append((at, word, offset + len(run)))
            elif opened.get(run):
                start, opener, after = opened[run][-1]
                # doubtful: it ends what reads as a word and no more (test_), and the opener is a name (_small.txt)
                if (run[0] == "_" and word[offset - 1].isalnum() and any(map(str.isalpha, word[:offset]))
                        and not gives(word[:offset]) and not _ROOT.match(opener, after) and gives(opener)):
                    continue
                opened[run].pop()
                sizes[start] = sizes[at] = len(run)
    return sorted(sizes), sizes


def _unpaired(text: str, start: int, end: int, paired: tuple) -> str:
    """*text[start:end]* without the paired runs in it."""
    starts, sizes = paired
    kept: list[str] = []
    at = start
    for index in range(bisect_left(starts, start), len(starts)):
        run = starts[index]
        if run >= end:
            break
        kept.append(text[at:run])
        at = run + sizes[run]
    kept.append(text[at:end])
    return "".join(kept)


def _bare(names: _Names, text: str, start: int, end: int, paired: tuple, link: bool) -> str:
    """The word *text[start:end]* without the paired runs in it; as written when that names a file."""
    word, bare = text[start:end], _unpaired(text, start, end, paired)
    return word if bare == word or _tried(names, word, link, False) else bare


def _path_start(word: str, lead: int) -> int:
    """Where in *word*, whose first *lead* characters are opening runs, an absolute path starts; -1 where none
    does. A URL holds none."""
    if ("/" not in word and "\\" not in word) or _URL.match(word):
        return -1
    if "://" in word or "data:" in word.lower():
        word = _URL_WITHIN.sub(lambda url: "\0" * len(url[0]), word)
    for found in _ROOT.finditer(word):
        at = found.start()
        if at in (0, lead) or word[at - 1] in (_BEFORE_SLASH if word[at] in "/\\" else _BEFORE_ROOT):
            return at
    return -1


def _path_end(names: _Names, text: str, start: int, stop: int, paired: tuple) -> int:
    """Where the absolute path at *start* ends: past the last folder it names that is known, at the first white space
    where it names a file, else at the first white space. The end of its line counts as one; *start* when there is
    none within the reach of a name."""
    limit = min(stop, start + _LONGEST)
    known = start
    for slash in _SLASHES.finditer(text, start, limit):
        # a line is searched only up to here, so that many paths on a long one do not each search all of it
        if (slash.start() - known > _NAME_MAX or text.find("\n", known, slash.start()) >= 0
                or not names.is_folder(text[start:slash.end()])):
            break
        known = slash.end()
    reach = min(limit, known + 2 * _NAME_MAX)  # room for a name and its line part
    line = text.find("\n", known, reach)
    reach = reach if line < 0 else line
    slash = _SLASHES.search(text, known, reach)
    within = slash.start() if slash else reach  # past this a file would lie in a folder that is not known
    ends = (blank.start() for blank in _BLANKS.finditer(text, known, reach))  # one at a time: most need but one
    if line >= 0 or reach == limit:
        ends = itertools.chain(ends, (reach,))
    first = start
    for end in ends:
        first = end if first == start else first
        if end > within:
            break
        if names.is_file_at(text[start:end]) or names.is_file_at(_unpaired(text, start, end, paired)):
            return end
    return first



def _list_state(word: str) -> str:
    """How a line list at the end of *word* ends, "comma" or "number"; "" when *word* ends in none."""
    at = max(word.rfind(":"), word.rfind("#L"))
    if at <= 0 or not _LIST_OPEN.fullmatch(word, at):
        return ""
    return "comma" if word.endswith(",") else "number"


def _words(text: str, names: _Names, link: bool, begin: int = 0, stop: int | None = None, paired: tuple | None = None):
    """("word", text) of every word of *text* between *begin* and *stop*; a line list parted after a comma or at a
    spaced dash stays one word. What follows either is no line of it when, under *names* and *link*, it may be a
    name."""
    stop = len(text) if stop is None else stop
    paired = _paired(text, names, link) if paired is None else paired
    parts: list[str] = []
    at, end, state = begin, begin, ""  # state: how the list so far ends, "comma" or "number"; "dash" once taken
    while found := _WORD.search(text, at, stop):
        start, at = found.span()
        word = _bare(names, text, start, at, paired, link)
        join = state == "dash"
        if state == "comma":
            more = _LIST_NEXT.match(word)
            join = bool(more) and text.count("\n", end, start) <= 1 and not _own_word(names, word, link, more.end())
        elif state == "number" and word in _DASHES and text.find("\n", end, start) < 0:
            ahead = _WORD.search(text, at, stop)
            if ahead and text.find("\n", at, ahead.start()) < 0:
                after = _bare(names, text, *ahead.span(), paired, link)
                more = _LIST_NEXT.match(after)
                join = bool(more) and not _own_word(names, after, link, more.end())
        if not join:
            if parts:
                yield "word", " ".join(parts)
            parts = []
            lead = 0
            while start + lead in paired[1]:
                lead += paired[1][start + lead]
            begins = _path_start(text[start:at], lead)
            if begins >= 0:
                until = _path_end(names, text, start + begins, stop, paired)
                if until > at and (until == stop or text[until].isspace()):
                    at = until  # the path goes on through spaces
                before = _bare(names, text, start, start + begins, paired, link)
                if before:
                    yield "word", before  # what stands before the path is a word of its own
                word = _bare(names, text, start + begins, at, paired, link)
            state = _list_state(word)
        elif state == "number":
            state = "dash"
        else:
            state = ("comma" if word.endswith(",") else "number") if _LIST_ONLY.fullmatch(word) else ""
        parts.append(word)
        end = at
    if parts:
        yield "word", " ".join(parts)


def _document(text: str, names: _Names):
    """The candidates of a document. One that is all JSON is read as its decoded strings, keys included: one
    with line breaks as a document of its own, any other as a quoted string."""
    try:
        parsed = json.loads(text, object_pairs_hook=list)  # pairs, so a repeated key's strings stay
    except (ValueError, RecursionError):
        yield from _candidates(text, names, False)
        return
    if isinstance(parsed, str) and "\\" in text:  # one string with an escape, decoded by itself
        written = text.strip()[1:-1].strip()
        if _named(names, "string", written, False)[0]:
            yield "string", written  # a name as written wins
        else:
            yield from _decoded(((written, parsed),), names)
        return
    values = [parsed]
    while values:
        value = values.pop()
        if isinstance(value, (list, tuple)):
            values += reversed(value)
        elif isinstance(value, str):
            yield from _decoded((value,), names)


def _may_be_path(written: str, names: _Names, link: bool) -> bool:
    """Whether *written*, the text between the quotes of a string with an escape, may be one path as it is."""
    if len(written) > _LONGEST or _NEVER_IN_PATH & set(written):
        return False
    if any(len(part) > _NAME_MAX for part in _SLASHES.split(written)):
        return False
    if any(colon.start() != 1 or not _DRIVE.match(written) for colon in _COLON_BREAK.finditer(written)):
        return False
    before = written[:written.index("\\")]
    if before[-1:].isspace() or (before.endswith(".") and _last_part(before) not in (".", "..")):
        return False
    return _named(names, "string", before, link)[0] != "file"


def _glued(name: str, written: str, ends: set[int]) -> bool:
    """Whether *name* occurs in *written* only where an escape ends, if at all: an escape cut or made it."""
    at = written.find(name)
    while at in ends:
        at = written.find(name, at + 1)
    return at < 0


def _decoded(strings, names: _Names, link: bool = False):
    """The candidates of decoded JSON *strings*: one with line breaks as a document of its own, any other as a quoted
    string. A pair is a string decoded by itself that names nothing as written, as (text between its quotes, decoded
    string): where it may be one path as much as JSON, the candidate is ("either", pair). After what a pair decodes
    to, ("cut", its text between the quotes) has the paths its escapes dropped looked for."""
    for value in strings:
        written = None
        if isinstance(value, tuple):
            written, value = value
            if _named(names, "string", value.strip(), link)[0] == "file":
                yield "string", value.strip()  # it names a file as a whole, whatever line breaks stand around it
                continue
        if written is not None and _may_be_path(written, names, link):
            yield "either", (written, value)
        elif "\n" in value or "\r" in value:
            yield from _document(value, names)
        else:
            yield "string", value
        if written is not None:
            yield "cut", written


def _cutting(escape: str) -> bool:
    """Whether *escape*, as ``_ESCAPED_CHAR`` takes it, makes a character that ends a word and so can cut a path."""
    if escape[1] != "u":
        return escape[1] in "bfnrt"
    return unicodedata.category(scanstring(escape + '"', 0)[0]) in ("Cs", "Co", "Cn")


def _dropped(written: str, names: _Names, link: bool):
    """Each word of *written*, the text between a quoted string's quotes, that holds a path an escape dropped: what
    follows a cutting escape ends in a suffix, and nothing would show it."""
    for word in _WORD.finditer(written):
        names.check()
        if _drops_a_path(word[0], names, link):
            yield word[0]


def _drops_a_path(word: str, names: _Names, link: bool) -> bool:
    """Whether some piece of *word*, from one cutting escape to the next, is a dropped path."""
    if "\\" not in word:
        return False
    escapes = list(_ESCAPED_CHAR.finditer(word))
    cuts = [at for at, escape in enumerate(escapes) if _cutting(escape[0])]
    # where the run of cutting escapes here starts, where the one before it ends, and where the last one ends
    run = after = end = 0
    before: bool | None = None  # whether the text before this run lets a piece after it be a dropped path
    for first, last in zip(cuts, [*cuts[1:], len(escapes)]):
        names.check()
        if escapes[first].start() != end:
            after, run, before = end, escapes[first].start(), None
        end = escapes[first].end()
        chunks: list[str] = []
        made: list[int] = []  # which of the letters and digits, counted from the piece's start, a \uXXXX made
        count, at = 0, escapes[first].start()
        for escape in escapes[first:last]:
            literal, char = word[at:escape.start()], scanstring(escape[0] + '"', 0)[0]
            count += sum(map(str.isalnum, literal))
            if char.isalnum():
                if escape[0][1] == "u":
                    made.append(count)
                count += 1
            chunks += literal, char
            at = escape.end()
        chunks.append(word[at:escapes[last].start() if last < len(escapes) else len(word)])
        decoded = _LINE_STARS.sub("", "".join(chunks))
        start, part = next(_parts(decoded, _CUT_MARK, _held), (0, ""))
        if len(part) > _LONGEST:
            continue
        text = _unwrap(part)
        name = _last_part(_line_part(text)[0])
        dot = name.rfind(".")
        # the pattern is tried only on a suffix made of word characters, which keeps it from backtracking at length
        if dot < 0 or not _ALL_WORD.fullmatch(name, dot + 1) or not _ENDS_IN_SUFFIX.match(name, dot):
            continue
        if _URL.match(text) or _PATTERN_CHARS & set(text):
            continue
        if _tried(names, text, link, True) or _row(names, text, link):
            continue
        if made:
            low = sum(map(str.isalnum, decoded[:start]))
            if any(low <= ordinal < low + sum(map(str.isalnum, part)) for ordinal in made):
                return True  # a \uXXXX is in no plain Windows path, so what stands before the escape says nothing
        if before is None:
            tail = word[after:run]
            found = _tried(names, tail, link, True) if run else None
            before = bool(run) and not (found and found[0][0] == "file") and (
                tail[-1] not in ".,;:!?" or bool(_DRIVE.fullmatch(tail)) or _last_part(tail) in (".", ".."))
        if before:
            return True
    return False


def _pairs(word: str) -> dict[int, int]:
    """Where each opening bracket of *word* is closed, counting brackets of its own shape."""
    opened: dict[str, list[int]] = {closer: [] for closer in _BRACKETS.values()}
    pairs: dict[int, int] = {}
    for found in _BRACKET_CHARS.finditer(word):
        if found[0] in _BRACKETS:
            opened[_BRACKETS[found[0]]].append(found.start())
        elif opened[found[0]]:
            pairs[opened[found[0]].pop()] = found.start()
    return pairs


def _unwrap(word: str, marks: bool = False) -> str:
    """*word* without the brackets, quotes, emphasis asterisks and closing punctuation around it.
    Brackets that belong to a name, such as ``[slug].tsx``, and a glob's leading asterisk stay.
    *marks* also drops ``_`` at both ends and ``-`` at the end."""
    if word and word[0] not in _EDGES and word[-1] not in _EDGES:
        return word
    count: dict[str, int] | None = None  # of the brackets left in the word, counted when one is at an end
    pairs: dict[int, int] | None = None
    emphasised = False
    start, stop, stars = 0, len(word), 0  # the ends move in, so no character is copied or counted twice
    while start < stop:
        first, last = word[start], word[stop - 1]
        if first == "*":  # where the leading asterisks end, found once however often it is asked
            stars = max(stars, start)
            while stars < stop and word[stars] == "*":
                stars += 1
        if count is None and (first in _BRACKETS or last in _OPENERS):
            count = {char: word.count(char) for char in (*_BRACKETS, *_OPENERS)}
        if last in _CLOSING_PUNCT or last in _QUOTE_CHARS:
            stop -= 1
        elif first in _QUOTE_CHARS:
            start += 1
        elif last == "*":
            while stop > start and word[stop - 1] == "*":
                stop -= 1
            emphasised = True
        elif first == "*" and (emphasised or stars >= stop or word[stars] not in "._-/"):
            start = min(stars, stop)
        elif first in _BRACKETS and (pairs := _pairs(word) if pairs is None else pairs).get(start) == stop - 1:
            count[first] -= 1
            count[_BRACKETS[first]] -= 1
            start, stop = start + 1, stop - 1
        elif first in _BRACKETS and count[first] > count[_BRACKETS[first]]:
            count[first] -= 1
            start += 1
        elif last in _OPENERS and count[last] > count[_OPENERS[last]]:
            count[last] -= 1
            stop -= 1
        elif marks and last == "-":
            stop -= 1
        elif marks and stop - start > 1 and first == "_" == last:
            start, stop = start + 1, stop - 1
        else:
            break
    return word[start:stop]


def _line_part(name: str) -> tuple[str, list[tuple[int, int, bool] | None], str]:
    """*name* without a leading commit, line part and tail, the line ranges that line part cites, and the tail. A
    range that is not understood is one None: the name is then cited whole. A range's third value is whether white
    space parts it from the name."""
    commit = _COMMIT.match(name)
    if commit:
        name = name[commit.end():]
    found = _LINE_PART.fullmatch(name) if ":" in name or "#" in name else None  # every part has one
    if not found:
        return name, [], ""
    if found["lines"] is None:
        return found["path"], [], found["anchor"]
    if _UNREAD.match(found["rest"]):
        return found["path"], [None], found["rest"]
    lines = found["lines"]
    space = _SPACE.search(lines)
    parted = space.start() if space else len(lines)  # numbers up to here are attached to the name
    spans: list[tuple[int, int, bool] | None] = []
    for part in _RANGE_PARTS.finditer(lines):
        first, last = int(part[1]), int(part[2] or part[3] or part[1])
        if part.end() <= parted:
            spans.append((first, last, False))
            continue
        if part.start() < parted:
            spans.append((first, first, False))
        spans.append((first, last, True))
    return found["path"], spans, found["rest"]


def _last_part(name: str) -> str:
    return name[max(name.rfind("/"), name.rfind("\\")) + 1:]


def _suffix(name: str) -> str:
    last = _last_part(name)  # as PurePosixPath takes a suffix, without the cost of building a path per word
    dot = last.rfind(".")
    return last[dot:] if 0 < dot < len(last) - 1 else ""


def _has_slash(name: str) -> bool:
    return "/" in name or "\\" in name


def _is_deep(name: str) -> bool:
    """Whether *name* is walked before it is resolved."""
    return len(name) > _DEEP_NAME or name.count("/") + name.count("\\") > _DEEP_PARTS


def _network_outside(root: Path, name: str) -> bool:
    """Whether *name* names a network host outside *root*, judged from its text so no host is contacted."""
    if not re.match(r"[\\/]{2}", name):
        return False
    text, base = (os.path.normcase(os.path.normpath(part.replace("\\", "/"))) for part in (name, str(root)))
    return not (text == base or text.startswith(base.rstrip(os.sep) + os.sep))


class _Names:
    """Which file each name in one document means, under the containment of its read."""

    def __init__(self, root: Path, folder: Path, allow_outside: bool, deadline: float) -> None:
        self.root, self.folder = root, folder
        self.allow_outside, self.deadline = allow_outside, deadline
        self.cut = False  # the listing stopped at its limit
        self._listed: dict[str, list[str]] | None = None  # listed paths by their last part
        self._found: dict[tuple[str, bool], tuple[str, object]] = {}
        self._suffixes: dict[str, bool] = {}
        self._folders: dict[str, bool] = {}

    def check(self) -> None:
        if time.monotonic() >= self.deadline:
            raise _ScanTimeout()

    def _listing(self) -> dict[str, list[str]]:
        if self._listed is None:
            names, self.cut = _listing(self.root)
            self._listed = {}
            for name in names:
                self._listed.setdefault(name.rsplit("/", 1)[-1], []).append(name)
        return self._listed

    def lists_suffix(self, suffix: str) -> bool:
        """Whether some listed file has *suffix*; every suffix when the listing was cut."""
        listed = self._listing()
        suffix = suffix.lower()
        if suffix not in self._suffixes:
            self._suffixes[suffix] = any(
                self._is_file(name) for base, names in listed.items()
                if os.path.splitext(base)[1].lower() == suffix for name in names)
        return self.cut or self._suffixes[suffix]

    def _within(self, path: Path) -> bool:
        return self.allow_outside or path_is_within(self.root, path)

    def _is_file(self, listed: str) -> bool:
        try:
            target = (self.root / listed).resolve()
            return self._within(target) and target.is_file()
        except (OSError, ValueError, RuntimeError):
            return False

    def find(self, name: str, link: bool) -> tuple[str, object]:
        """("file", path), ("folder", None), ("outside", None), ("unlisted", None) when the listing was cut,
        ("many", count) or ("none", None)."""
        if len(name) > _DEEP_NAME:  # not kept: long names that share their text would add up
            self.check()
            return self._find(name, link)
        if (name, link) not in self._found:
            self.check()
            self._found[name, link] = self._find(name, link)
        return self._found[name, link]

    def _find(self, name: str, link: bool) -> tuple[str, object]:
        if not name.strip():
            return "none", None
        if _network_outside(self.root, name):
            return "outside", None
        name = name.replace("\\", "/")
        # resolving drops . parts, doubled slashes and, on Windows, .. anyway, so none of them makes a name long
        short = os.path.normpath(name) if _is_deep(name) else name
        form = short if os.name == "nt" or ".." not in name else name  # elsewhere a .. follows the links before it
        bases = (self.folder, self.root) if link else (self.root, self.folder)
        folder, outside = False, 0
        for base in bases:
            try:
                stopped = self._stopped(base, form) if _is_deep(short) else ""
                if stopped:
                    outside += stopped == "outside"
                    continue
                path = Path(form).expanduser()
                target = (path if path.is_absolute() else base / path).resolve()
                if not self._within(target):
                    outside += 1  # nothing there is opened or looked for
                elif target.is_file():
                    return "file", target
                else:
                    folder = folder or target.is_dir()
            except (OSError, ValueError, RuntimeError):
                continue  # a name the system refuses is not a file
        if folder:
            return "folder", None
        if outside == len(bases):
            return "outside", None
        return self._find_listed(name)

    def _stopped(self, base: Path, name: str) -> str:
        """Why *name* is not to be resolved from *base*: "outside" when its path leaves cwd, by its text or through
        a link, "missing" when it stops existing, and "" when all of it is there. Nothing past that point is asked
        about, while resolving a name asks about all of it."""
        path = os.path.join(base, os.path.expanduser(name))
        top = os.path.normcase(str(self.root)).rstrip(os.sep) + os.sep

        def leaves(where: str) -> bool:
            return not (self.allow_outside or (os.path.normcase(where) + os.sep).startswith(top))

        for _ in range(_LINKS):
            if os.name == "nt":
                path = os.path.normpath(path)  # as resolving does there: .. goes before any link is followed
            if leaves(path):
                return "outside"
            walked = os.path.splitdrive(path)[0] + os.sep if self.allow_outside else str(self.root)
            for found in _PART.finditer(path, len(walked)):
                self.check()
                if found[0] == ".":
                    continue
                if found[0] == "..":
                    walked = os.path.dirname(walked)
                    if leaves(walked):
                        return "outside"
                    continue
                step = walked.rstrip(os.sep) + os.sep + found[0]  # not joined: a part such as a: is no drive
                try:
                    status = os.lstat(step)
                    linked = S_ISLNK(status.st_mode) or getattr(status, "st_reparse_tag", 0) == _JUNCTION
                    target = os.readlink(step) if linked else None
                except (OSError, ValueError):
                    return "missing"
                if target is None:
                    # Windows drops a folder's trailing dots and spaces when resolving it
                    walked = step.rstrip(" .") if os.name == "nt" else step
                    continue
                if target.startswith("\\\\?\\UNC\\"):
                    target = "\\\\" + target[8:]
                elif target.startswith("\\\\?\\") and target[5:6] == ":":
                    target = target[4:]
                path = os.path.join(walked, target) + path[found.end():]  # the rest is walked from where it leads
                break
            else:
                return ""
        return "missing"

    def _reachable(self, path: str) -> bool:
        """Whether *path* may be asked about: it is no network host outside cwd and, without allow_outside, all of it
        is there inside cwd, through links too."""
        if _network_outside(self.root, path):
            return False
        if os.name != "nt":
            path = re.sub("//+", "/", path)  # doubled slashes are one there; ``_stopped`` normalizes only on nt
        return self.allow_outside or not self._stopped(self.root, path)

    def is_folder(self, path: str) -> bool:
        """Whether an absolute path goes on through *path*: cwd or a folder above it, by its text alone, or a folder
        that exists inside cwd, anywhere with allow_outside."""
        self.check()
        if len(path) > _DEEP_NAME:  # not kept, as in ``find``
            return self._is_folder(path)
        if path not in self._folders:
            self._folders[path] = self._is_folder(path)
        return self._folders[path]

    def _is_folder(self, path: str) -> bool:
        path = os.path.expanduser(path).replace("\\", "/")
        text = os.path.normcase(os.path.normpath(path))
        top = os.path.normcase(str(self.root))
        if top == text or top.startswith(text.rstrip(os.sep) + os.sep):
            return True
        last = path.rstrip("/").rsplit("/", 1)[-1]
        if os.name == "nt" and last not in (".", "..") and last != last.rstrip(" ."):
            return False  # Windows drops these when resolving, so this would name some other folder
        return self._reachable(path) and os.path.isdir(path)

    def is_file_at(self, written: str) -> bool:
        """Whether *written*, an absolute path judged as a word is, names an existing file."""
        self.check()
        for form in dict.fromkeys((written, _unwrap(written), _unwrap(written, True))):
            for name in dict.fromkeys((form, _line_part(form)[0])):
                if self._reachable(name) and os.path.isfile(os.path.expanduser(name)):
                    return True
        return False

    def _find_listed(self, name: str) -> tuple[str, object]:
        """The only listed file, and a file now, whose path ends with *name*."""
        while name.startswith("./"):
            name = name[2:]
        if name.startswith("/") or os.path.isabs(name):
            return "none", None
        listed = self._listing()
        if self.cut:
            return "unlisted", None
        files: list[Path] = []
        outside = False
        for candidate in listed.get(name.rsplit("/", 1)[-1], []):
            if candidate != name and not candidate.endswith("/" + name):
                continue
            try:
                target = (self.root / candidate).resolve()
                if not self._within(target):
                    outside = True
                elif target.is_file():
                    files.append(target)
            except (OSError, ValueError, RuntimeError):
                continue
        if len(files) == 1:
            return "file", files[0]
        if files:
            return "many", len(files)
        return ("outside" if outside else "none"), None


def _spaced_path(written: str) -> bool:
    """Whether *written* reads as one absolute path to a file that holds a space."""
    if " " not in written or not _ABSOLUTE_START.match(written) or _suffix(written.split()[0]):
        return False
    name = _line_part(written)[0]
    return (not _URL.match(name) and not _PATTERN_CHARS & set(name)
            and any(char.isalpha() for char in _suffix(name)))


def _takes_a_name(names: _Names, written: str, link: bool) -> bool:
    """Whether the line list of *written* runs into a word that is a name of its own, and so no line of it."""
    found = _LINE_PART.fullmatch(written) if _SPACE.search(written) else None
    if not found or found["lines"] is None:
        return False
    for word in _WORD.finditer(written, found.start("lines")):
        if word.start() >= found.end("lines"):
            break
        more = _LIST_NEXT.match(word[0]) if word.start() > found.start("lines") else None
        if more and _own_word(names, word[0], link, more.end()):
            return True
    return False


def _named(names: _Names, kind: str, written: str, link: bool) -> tuple[str, object, list[tuple], str]:
    """("file", path, lines cited, tail) or ("folder", None, [], tail) for what *written* names, as it is or
    without its line part and tail; ("", None, [], "") when it names neither."""
    if len(written) > _LONGEST:
        return "", None, [], ""
    tries = [(written, [], "")]
    bare = _line_part(written)
    if bare[0] != written and not _takes_a_name(names, written, link):
        tries.append(bare)
    for name, spans, tail in tries:
        plain = not _has_slash(name) and not _suffix(name)
        if plain and kind not in ("target", "span"):
            continue
        state, path = names.find(name, link)
        if state == "folder":
            return "folder", None, [], tail
        if state != "file" or (plain and path.name != name):
            continue
        return "file", path, spans, tail
    return "", None, [], ""


def _look(names: _Names, kind: str, written: str, link: bool, shown: str = "") -> tuple | None:
    """("file" or "folder", path, lines cited, tail) for what *written* names, else None. *shown* is the text as
    the document has it, when percent escapes were decoded from it."""
    state, path, spans, tail = _named(names, kind, written, link)
    if not state:
        return None
    label = shown or written
    if spans:
        label = label[:len(label) - len(_line_part(label)[2])]  # a row shows the citation without its tail
    return state, path, [(label, *span) for span in spans if span], tail


def _tried(names: _Names, word: str, link: bool, marks: bool) -> tuple[tuple, bool] | None:
    """What *word* names as it is or without the marks around it, and whether only dropping a ``-`` at its end
    found it; None when it names nothing."""
    if len(word) > _LONGEST:
        return None
    find = _look(names, "word", word, link)
    if find:
        return find, False
    plain = _unwrap(word)
    for shown in (plain, _unwrap(word, True)) if marks else (plain,):
        bare = unquote(shown) if link else shown
        if bare != word:
            find = _look(names, "word", bare, link, shown)
            if find:
                return find, shown != plain and plain.endswith("-")
    return None


def _row(names: _Names, word: str, link: bool) -> tuple | None:
    """("row", (the text as the document has it, the name to look up)) when *word*, which names no file, reads as
    a citation; else None."""
    if len(word) > _LONGEST:
        return None
    shown = _unwrap(word)
    written = unquote(shown) if link else shown
    if not written or _URL.match(written) or _PATTERN_CHARS & set(written):
        return None
    name, spans, tail = _line_part(written)
    if spans and tail[:1] in ("/", "\\"):  # a host and its port look the same, so for listing it is no line part
        commit = _COMMIT.match(written)
        name, spans = written[commit.end():] if commit else written, []
    suffix = _suffix(name)
    if not any(char.isalpha() for char in suffix):
        return None
    state = names.find(name, link)[0]
    if state in ("file", "folder") or not (_has_slash(name) or spans or names.lists_suffix(suffix)):
        return None
    return "row", (shown, name)


def _own_word(names: _Names, word: str, link: bool, after: int) -> bool:
    """Whether *word*, whose first line range ends at *after*, is a name of its own rather than more of the line
    list before it: it goes on as a name does, names a file or folder, or reads as a citation."""
    return bool(_NAME_GOES_ON.match(word, after) or _tried(names, word, link, False) or _row(names, word, link))


def _held(text: str, at: int) -> bool:
    """Whether the mark at *at* is white space inside an absolute path, which is one word."""
    return text[at].isspace() and bool(_ROOTED.match(text))


def _joins(text: str, at: int) -> bool:
    """Whether the mark at *at* stays in its name when every other mark cuts: one right after a slash, a ``#`` or
    ``::`` that begins a tail, or a drive's colon."""
    char, before = text[at], text[at - 1] if at else ""
    if before in ("/", "\\") or _held(text, at):
        return True
    if char == "#":
        return bool(before)
    if char != ":":
        return False
    if before == ":" or text[at + 1:at + 2] == ":":
        return True
    return before.isalpha() and (at == 1 or not text[at - 2].isalnum()) and text[at + 1:at + 2] in ("\\", "/")


def _parts(text: str, cut: re.Pattern[str], joins=None):
    """(start, part) of each part of *text* left to try once it is cut at what *cut* marks."""
    def bounds():
        at = 0
        for found in cut.finditer(text):
            if found["cut"] is None or (joins and joins(text, found.start())):
                continue
            yield at, found.start()
            at = found.end()
        yield at, len(text)

    for start, end in bounds():
        part = text[start:end]
        folder = part[:1] in ("/", "\\") and start and text[start - 1] in _FOLDER_MARKS
        if part and not folder:
            yield start, part


def _whole(row: tuple | None, events):
    """*events*, except that a text with a row of its own that holds no file shows that row instead of theirs."""
    if row is None:
        yield from events
        return
    held: list[tuple] = []
    found = False
    for event in events:
        if not found and event[0] == "row":
            held.append(event)
            continue
        if not found and event[0] == "file":
            found = True
            yield from held
        yield event
    if not found:
        yield row


def _search(names: _Names, word: str, link: bool):
    """What *word* names, in its order: a find, as ``_look`` gives it, for each file or folder, and a row, as
    ``_row`` gives it, for each citation in it that leads nowhere."""
    if "://" in word or "data:" in word.lower():  # every URL it would leave out has one of these
        word = _URL_WITHIN.sub("", word)
    if not word:
        return
    tried = _tried(names, word, link, False)
    if tried:
        yield tried[0]
        return
    if _URL.match(word):  # a www. or mailto: word that names nothing is neither cut nor listed
        return
    if len(word) <= _LONGEST:  # most words are plain: no stage is run on one
        shown = _unwrap(word)
        if not _CUTTABLE.search(shown) and not shown[:1] == "_" == shown[-1:]:
            yield from filter(None, [_row(names, word, link)])
            return
    events = (event for _, piece in _parts(word, _CUT_PIPE) for event in _search_piece(names, piece, link))
    yield from _whole(None if "|" in word else _row(names, word, link), events)


def _search_piece(names: _Names, piece: str, link: bool):
    """The events of one part of a word between ``|``. In one with a pattern character nothing is listed."""
    events = _search_marks(names, piece, link)
    if _PATTERN_CHARS & set(_unwrap(piece) if len(piece) <= _LONGEST else piece):
        events = (event for event in events if event[0] != "row")
    yield from events


def _search_marks(names: _Names, piece: str, link: bool):
    names.check()
    tried = _tried(names, piece, link, True)
    if tried:
        yield tried[0]
        if tried[1]:  # a - after a name is ambiguous, so the longer name is judged too
            yield from filter(None, [_row(names, piece, link)])
        return
    if _URL.match(piece):
        return
    events = (event for _, part in _parts(_LINE_STARS.sub("", piece), _CUT_MARK, _held)
              for event in _search_part(names, part, link))
    yield from _whole(_row(names, piece, link), events)


def _search_part(names: _Names, part: str, link: bool):
    """The events of one part cut at most marks: a file in it is read, and what is left beside that file is
    judged, as the whole part is when the file may be only the start or end of its name."""
    names.check()
    tried = _tried(names, part, link, True)
    if tried:
        yield tried[0]
        if tried[1]:
            yield from filter(None, [_row(names, part, link)])
        return
    if _URL.match(part):
        return
    events: list[tuple] = []
    longer = False
    for event in _search_cut(names, part, link):
        if event[0] == "longer":
            longer = True
        else:
            events.append(event)
    row = _row(names, part, link)
    if not any(event[0] == "file" for event in events):
        yield from (event for event in events if event[0] != "row")
        yield from filter(None, [row])
        return
    if longer and row:
        yield row
    yield from events


def _search_cut(names: _Names, part: str, link: bool):
    """The events of *part* cut at every mark, then after each file's name in it; ("longer",) when a file found
    may be part of a longer name."""
    for start, piece in _parts(part, _CUT_ANY, _joins):
        names.check()
        after_mark = bool(start) and part[start - 1] in _AMBIGUOUS
        tried = _tried(names, piece, link, True)
        if tried:
            yield tried[0]
            if tried[0][0] == "file" and (after_mark or tried[1]):
                yield ("longer",)
            continue
        if _URL.match(piece):
            continue
        while True:
            names.check()
            prefix = _file_prefix(names, piece, link)
            if prefix is None:
                yield from filter(None, [_row(names, piece, link)])
                break
            find, at = prefix
            yield find
            if after_mark or piece[at] == "-":
                yield ("longer",)
            after_mark = False
            escaped = piece[at] == "\\"
            piece = piece[at + 1:] if piece[at] in "/\\" else piece[at:]  # a file holds no other file
            tried = _tried(names, piece, link, True)
            if not tried and escaped and piece[:1] in ("n", "r", "t"):
                piece = piece[1:]
                tried = _tried(names, piece, link, True)
            if tried:
                yield tried[0]
                if tried[1]:
                    yield ("longer",)
                break


def _file_prefix(names: _Names, piece: str, link: bool) -> tuple[tuple, int] | None:
    """(find, where it ends) of the longest file's name, line part included, that *piece* starts with and a ``-``
    or a slash follows."""
    best = None
    named = _NAMEABLE.search(piece)
    for found in _SEPARATORS.finditer(piece, named.start() + 1 if named else len(piece)):
        at = found.start()
        if at > _LONGEST:
            break
        if piece[at - 1] in "/\\":
            continue
        names.check()
        tried = _tried(names, piece[:at], link, False)
        if tried and tried[0][0] == "file":
            best = tried[0], at
            if piece[at] != "-":
                break  # no file lies inside another
    return best


def _citations(text: str, names: _Names) -> list[dict]:
    """Every distinct citation of *text* in order of first mention: a file, with whether it is named whole and
    the lines cited, or a name that does not resolve, with the reason."""
    entries: dict[tuple[str, str], dict] = {}

    def record(find: tuple, marked: bool) -> None:
        """Keep what *find* cites, each line range with whether it is surely one: a number parted from the name by
        white space may be a count, unless the list ends text that is *marked* as a whole."""
        state, path, lines, tail = find
        if state == "file":
            if reading:
                reading[-1] = True
            entry = entries.setdefault(
                ("file", os.path.normcase(str(path))), {"path": path, "whole": False, "lines": []})
            entry["lines"] += [(label, first, last, not parted or (marked and not tail))
                               for label, first, last, parted in lines]
            entry["whole"] = entry["whole"] or not lines

    def unresolved(shown: str, name: str, link: bool) -> None:
        """Record *shown* with the reason *name* leads to no file."""
        state, count = names.find(name, link)
        reason = {"outside": "outside cwd", "unlisted": "not looked up",
                  "many": f"{count} listed files end with it"}.get(state, "not found")
        entries.setdefault(("name", shown), {"written": shown, "reason": reason})

    def holds_file(kind: str, part: str, link: bool) -> bool:
        """Whether some file is named in *part*, searched as ``visit`` searches it."""
        if kind == "cut":
            return False  # it only adds a row
        if kind == "either":
            return any(holds_file(inner, piece, link) for inner, piece in _decoded((part[1],), names))
        if kind == "word":
            return any(event[0] == "file" for event in _search(names, part, link))
        link = link or kind == "target"
        shown = _unwrap(part)
        return any(_named(names, kind, form, link)[0] == "file"
                   for form in (part, shown, unquote(shown) if link else shown))

    def visit(kind: str, written: str, link: bool):
        """Record what *written* names, and yield the (kind, text, link) of what in it is still to visit."""
        if kind == "either":
            # it may be one path or JSON: the files its decoded text names are read. A name in that text that an
            # escape cut or made is the path's, and one row, as written, stands for it; a name no escape touched
            # is the text's own, so it is listed as such when it leads nowhere
            quoted, decoded = written
            outer = missed[-1]
            clipped = _clip(quoted) != quoted  # then the rows an escape touched are listed too
            ends = {escape.end() for escape in _ESCAPE.finditer(quoted)}
            rows: dict[str, bool] = {}  # the names of the decoded rows, and whether an escape touched each

            def instead(shown: str, name: str, link: bool) -> None:
                bare = _line_part(shown)[0]
                if bare not in rows:
                    rows[bare] = _glued(bare, quoted, ends)
                if clipped or not rows[bare]:
                    outer(shown, name, link)

            missed.append(instead)
            reading.append(False)
            yield from ((inner, part, link) for inner, part in _decoded((decoded,), names))
            read = reading.pop()
            missed.pop()
            if any(rows.values()) or (not rows and not read and _ENDS_IN_SUFFIX.search(_last_part(quoted))):
                outer(quoted, _line_part(quoted)[0], link)
            return
        if kind == "cut":
            # a path its escapes dropped, which leaves no other trace, is shown by the string as written, or by
            # its own word when that row would be clipped
            words = _dropped(written, names, link)
            if _clip(written) != written:
                for word in words:
                    missed[-1](word, _line_part(word)[0], link)
            elif next(words, None):
                missed[-1](written, _line_part(written)[0], link)
            return
        while True:
            names.check()
            written = written.strip()
            link = link or kind == "target"
            tails: list[str] = []
            if kind == "word":
                for event in _search(names, written, link):
                    if event[0] == "row":
                        missed[-1](*event[1], link)
                    else:
                        record(event, False)
                        tails.append(event[3])
            else:
                find = _look(names, kind, written, link)
                if find is None:
                    if not _BREAKS.search(written):
                        kind = "word"  # it is one word, with no mark in it
                        continue
                    # it names no file as a whole: take it word by word, unless it is one absolute path
                    def parts():
                        split = _words if kind == "target" else _candidates
                        return split(written, names, link)

                    # a word that names a file makes it a command line, so that file is not lost
                    if len(written) <= _LONGEST and _spaced_path(written) and not any(
                            holds_file(inner, part, link)
                            for inner, part in itertools.chain(parts(), _words(written, names, link))):
                        missed[-1](written, _line_part(written)[0], link)
                        return
                    yield from ((inner, part, link) for inner, part in parts())
                    return
                record(find, True)
                tails.append(find[3])
            tails = [tail for tail in (tail.lstrip(":#").strip() for tail in tails) if tail]
            if len(tails) != 1 or _BREAKS.search(tails[0]):
                break
            kind, written = "word", tails[0]  # one word is left: it is read here, so tails never nest
        for tail in tails:
            yield from ((inner, part, link) for inner, part in _candidates(tail, names, link))

    missed = [unresolved]  # who takes a name that leads nowhere, the innermost last
    reading: list[bool] = []  # whether each string that may be a path had a file read, the innermost last
    # a stack of what is left to visit, so text nested in text costs no recursion
    pending = [((kind, written, False) for kind, written in _document(text, names))]
    while pending:
        item = next(pending[-1], None)
        if item is None:
            pending.pop()
        else:
            pending.append(visit(*item))
    return list(entries.values())


def _clip(text: str) -> str:
    return text if len(text) <= OUTLINE_ROW_CHARS else text[:OUTLINE_ROW_CHARS] + " \u2026"


def _cited_lines(path: Path, cited: list[tuple[str, int, int, bool]]) -> tuple[str, list[str]]:
    """The cited ranges that exist, merged and ascending as a read range, and a row for each surely cited one that
    does not. A doubtful one is read as far as the file has it and never makes a row."""
    count = None
    if cited and path.stat().st_size <= MAX_FILE_BYTES:
        info = decode_bytes(path.read_bytes())
        count = None if info.binary else len(info.text.splitlines())
    rows: dict[str, None] = {}
    good: list[tuple[int, int]] = []
    for written, first, last, sure in cited:
        if first < 1 or last < first:
            if sure:
                rows[f"{_clip(written)} - not a line range"] = None
            continue
        if count is not None and last > count:
            if sure:
                rows[f"{_clip(written)} - lines past the end (the file has {count} line(s))"] = None
            if first > count:
                continue
            last = count
        good.append((first, last))
    merged: list[list[int]] = []
    for first, last in sorted(good):
        if merged and first <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], last)
        else:
            merged.append([first, last])
    return ",".join(f"{first}-{last}" for first, last in merged), list(rows)


def _cited_read(req: ReadRequest, path: str, lines: str) -> ReadRequest:
    """The file read of *path* for a cites item: its *lines*, or the whole file when empty."""
    read = ReadRequest(kind="file", path=path, mode="lines" if lines else "auto", range=lines or None,
                       priority=req.priority, allow_outside=req.allow_outside)
    read.source = _respec(read, path)
    return read


def _shows_all(result: ReadResult) -> bool:
    """Whether a whole-file read leaves nothing of the file for a line read to add."""
    return result.status in ("ok", "lossy", "binary") and not result.truncated


def _cites_item(req: ReadRequest, root: Path, deadline: float) -> tuple[ReadResult, list[ReadRequest]]:
    """The item for ``PATH@cites``, listing what no longer resolves, and the reads of what does."""
    def failed(message: str) -> tuple[ReadResult, list[ReadRequest]]:
        return ReadResult(id="read", kind="cites", label=req.label, path=req.path, status="error",
                          message=message), []

    try:
        path = resolve_path(root, req.path or "", allow_outside=req.allow_outside, must_exist=True)
        if path.is_dir():
            return failed("a folder, not a document")
        if not path.is_file():
            return failed("not a regular file")
        if path.stat().st_size > MAX_FILE_BYTES:
            return failed(f"file is {format_bytes(path.stat().st_size)}; limit is {format_bytes(MAX_FILE_BYTES)}")
        info = decode_bytes(path.read_bytes(), req.encoding)
        if info.binary:
            return failed("binary data (NUL bytes), not a document"
                          + (f"; {NATIVE_READER_NOTE}" if _is_native(path) else ""))
        names = _Names(root, path.parent, req.allow_outside, deadline)
        entries = _citations(info.text, names)
        taken = entries[req.start - 1:req.start - 1 + CITES_PER_ITEM]
        rows: list[str] = []
        reads: list[ReadRequest] = []
        cited = follow = 0
        for entry in taken:
            names.check()
            if "reason" in entry:
                rows.append(f"{_clip(entry['written'])} - {entry['reason']}")
                continue
            cited += 1
            lines, problems = _cited_lines(entry["path"], entry["lines"])
            rows += problems
            display = relative_display(root, entry["path"])
            planned = [_cited_read(req, display, "")] if entry["whole"] else []
            if lines:
                planned.append(_cited_read(req, display, lines))
                planned[-1].only_if_partial = entry["whole"]
            follow += bool(planned)
            reads += planned
    except FileNotFoundError:
        return _missing_result(req, root), []
    except SafetyError as exc:
        return failed(str(exc))
    except _ScanTimeout:
        return failed(_UNSCANNED)
    except Exception as exc:
        return failed(f"{type(exc).__name__}: {exc}")

    message = f"{cited} file(s) cited; {follow} follow; {len(rows)} unresolved"
    if taken and (len(entries) > CITES_PER_ITEM or req.start > 1):
        message += f"; citations {req.start}-{req.start + len(taken) - 1} of {len(entries)}"
    meta: dict[str, object] = {}
    if req.start - 1 + CITES_PER_ITEM < len(entries):
        meta["continuation"] = f"{req.path}@cites:{req.start + CITES_PER_ITEM}"
        if req.allow_outside:
            meta["outside"] = True
    body = "\n".join(rows)
    item = ReadResult(
        id="read", kind="cites", label=req.label or "cites", path=relative_display(root, path),
        status="ok" if entries else "no_match", message=message, body=body,
        bytes_shown=len((message + body).encode("utf-8", errors="replace")), meta=meta,
    )
    return item, reads


def _missing_result(req: ReadRequest, root: Path) -> ReadResult:
    """A missing file names the real files it probably meant; a unique match becomes the continuation."""
    result = ReadResult(id="read", kind=req.kind, label=req.label, path=req.path,
                        status="missing", message="file or directory not found")
    wanted = (req.path or "").replace("\\", "/").strip()
    while wanted.startswith("./"):
        wanted = wanted[2:]
    if req.kind not in ("file", "cites") or not wanted or Path(wanted).is_absolute():
        return result
    try:
        names = _listed_names(root)
    except Exception:
        return result
    by_suffix = sorted((n for n in names if n.endswith("/" + wanted)), key=lambda n: (len(n), n))
    if by_suffix:
        hits = by_suffix
    else:
        base = wanted.rsplit("/", 1)[-1]
        hits = sorted((n for n in names if n.rsplit("/", 1)[-1] == base), key=lambda n: (len(n), n))
    if not hits:
        return result
    result.message = (result.message or "") + "; did you mean " + ", ".join(f'"{n}"' for n in hits[:3]) + (
        f" ({len(hits) - 3} more)" if len(hits) > 3 else "") + "?"
    if len(by_suffix) == 1:
        result.meta["continuation"] = _respec(req, by_suffix[0])
    return result


def _is_native(path: str | Path) -> bool:
    """True when *path*'s suffix names a file type the agent's native reader handles."""
    return Path(path).suffix.lower() in NATIVE_ONLY


def _read_file_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    if not req.path:
        raise SafetyError("file read requires path")
    try:
        path = resolve_path(root, req.path, allow_outside=req.allow_outside, must_exist=True)
    except SafetyError as exc:  # no resolved path: the requested path's suffix decides
        if _is_native(req.path):
            raise SafetyError(f"{exc}; {NATIVE_READER_NOTE}") from exc
        raise
    native = _is_native(path)
    try:
        return _read_file(req, root, cap, artifacts, path, native)
    except FileNotFoundError:
        raise
    except OSError as exc:
        if not native:
            raise
        return ReadResult(id="read", kind="file", label=req.label, path=req.path, status="error",
                          message=f"{type(exc).__name__}: {exc}; {NATIVE_READER_NOTE}")


def _read_file(
    req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore, path: Path, native: bool,
) -> ReadResult:
    display = relative_display(root, path)

    if path.is_dir():
        return _list_directory(path, display, cap, req)
    if req.mode == "list":
        stat = path.stat()
        body = f"f {format_bytes(stat.st_size):>9} {path.name}\nmodified: {_mtime(path)}"
        return ReadResult(
            id="read", kind="file", label=req.label, path=display, status="ok",
            body=body, bytes_total=stat.st_size,
            bytes_shown=len(body.encode("utf-8", errors="replace")),
            lines_total=1, lines_shown=1, meta={"kind": "file", "size_bytes": stat.st_size},
            message=NATIVE_READER_NOTE if native else None,
        )

    if not path.is_file():
        raise SafetyError(f"not a regular file: {display}")

    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        return ReadResult(
            id="read", kind="file", label=req.label, status="error", path=display,
            bytes_total=size, message=f"file is {format_bytes(size)}; limit is {format_bytes(MAX_FILE_BYTES)}"
            + (f"; {NATIVE_READER_NOTE}" if native else ""),
        )

    data = path.read_bytes()
    info = decode_bytes(data, req.encoding)
    if info.binary:
        return ReadResult(
            id="read", kind="file", label=req.label, status="binary", path=display,
            bytes_total=info.bytes_total,
            message=(f"binary data (NUL bytes); {NATIVE_READER_NOTE}, so read it with that tool" if native
                     else "binary data (NUL bytes); inspect it with a command through the run tool"),
        )

    sha = sha256_bytes(data)
    if req.since:
        expected = _since_sha(req.since)
        if expected and sha.startswith(expected):
            return ReadResult(
                id="read", kind="file", label=req.label, path=display, status="unchanged",
                hash=sha, bytes_total=info.bytes_total, bytes_shown=0,
                handle=make_read_handle(display, sha, None, None),
                message="unchanged since the given hash; body omitted" + (f"; {NATIVE_READER_NOTE}" if native else ""),
            )
    text = info.text
    lines = text.splitlines()
    lines_total = len(lines)
    mode = req.mode if req.mode != "auto" else ("lines" if req.range else "auto")

    handle_start: int | None = None
    handle_end: int | None = None
    line_rows: list[tuple[int, str]] | None = None
    several = False  # a line read of several ranges, whose cut names only the lines not yet shown
    meta: dict[str, object] = {
        "encoding": info.encoding,
        "eol": _eol_name(info.eol),
        "mixed_eol": info.mixed_eol,
        "lossy": info.lossy,
        "sha256": sha,
        "size_bytes": info.bytes_total,
    }

    pattern_note: str | None = None
    no_match = False  # a pattern that matched nothing is reported, not counted as ok
    if mode in ("context", "grep"):
        if not req.pattern:
            raise SafetyError(f"{mode} mode requires a pattern")
        body, match_count, pattern_note = _grep_text(
            text,
            req.pattern,
            context=req.context if mode == "context" else 0,
            ignore_case=False,
            number=True,
        )
        if match_count == 0:
            body = f"(no matches for {req.pattern})"
            no_match = True
        meta["matches"] = match_count
        selected_count = body.count("\n") + 1 if body else 0

    elif mode == "block":
        if not req.pattern:
            raise SafetyError("block mode requires a pattern")
        spans, pattern_note = _block_spans(lines, req.pattern)
        if not spans:
            body = f"(no matches for {req.pattern})"
            selected_count = 0
            no_match = True
        else:
            rows: list[str] = []
            selected_count = 0
            for index, (start, end, _) in enumerate(spans):
                if index:
                    rows.append("--")
                rows.extend(f"{n + 1}: {lines[n]}" for n in range(start, end + 1))
                selected_count += end - start + 1
            body = "\n".join(rows)
            capped = [(s, e) for s, e, cut in spans if cut]
            if capped:
                s, e = capped[0]
                meta["block_capped"] = f"block cut at {BLOCK_MAX_LINES} lines; read \"{display}:{e + 2}-{lines_total}\" to continue"
            if len(spans) == 1:
                handle_start, handle_end = spans[0][0] + 1, spans[0][1] + 1
                line_rows = [(n + 1, f"{n + 1}: {lines[n]}") for n in range(spans[0][0], spans[0][1] + 1)]
        meta["matches"] = len(spans)

    elif mode == "outline":
        if req.pattern:  # the agent names the heading lines
            rx, pattern_note = _match_rx(req.pattern, lines=lines)
            picked = [i for i, line in enumerate(lines) if rx.search(line)]
        else:
            picked = _outline_lines(lines, depth=req.depth)
            meta["outline_depth"] = req.depth
        empty = f"(no lines match {req.pattern})" if req.pattern else (
            "(no outline: no indented blocks or headings; name heading lines with @outline:PATTERN)")
        body = "\n".join(_outline_row(n, lines[n]) for n in picked) if picked else empty
        selected_count = len(picked)
        no_match = bool(req.pattern) and not picked

    elif mode == "target":
        if not req.range:
            raise SafetyError("target mode requires a range")
        ranges = parse_range(req.range)
        selected = select_lines(lines, ranges)
        if not selected:
            body = "(range is outside the file)"
        else:
            start_line = selected[0][0]
            end_line = selected[-1][0]
            verbatim = [line for _, line in selected]
            body = "\n".join(
                [f"=== [target lines {start_line}-{end_line}: copy verbatim as search, "
                 f"or edit by range with since] ===",
                 *verbatim,
                 "=== [end target] ==="]
            )
            handle_start, handle_end = start_line, end_line
        selected_count = len(selected)

    else:
        ranges = parse_range(req.range) if req.range else []
        selected = select_lines(lines, ranges)
        if req.max_lines is not None and len(selected) > req.max_lines:
            selected = selected[: req.max_lines]
            meta["line_cap"] = req.max_lines
        if not selected:
            body = "(no lines selected)"
        elif mode == "raw":
            line_rows = [(n, line) for n, line in selected]
            body = "\n".join(row for _, row in line_rows)
        else:
            line_rows = _number_rows(selected, not ranges or len(selected) > LONG_READ_LINES)
            body = "\n".join(row for _, row in line_rows)
        several = len(ranges) > 1
        selected_count = len(selected)
        if ranges:
            handle_start = ranges[0][0]
            handle_end = ranges[-1][1] if ranges[-1][1] < 2**31 - 1 else lines_total

    effective_cap = min(cap, req.max_bytes) if req.max_bytes else cap
    full_body = body
    full_size = len(full_body.encode("utf-8", errors="replace"))
    summary = None
    kept_count: int | None
    continuation: str | None
    if mode == "auto" and not req.range and line_rows and full_size > min(effective_cap, WHOLE_FILE_OUTLINE_BYTES):
        summary = _outline_summary(lines, effective_cap)
    if summary is not None:
        # A large file read whole is mostly skimmed: show its map and let blocks be read from it.
        body, kept_count, all_rows = summary
        truncated, continuation = True, None
        meta["outline_first"] = True
        if all_rows is not None:
            ref = artifacts.put("\n".join(all_rows), ".outline.txt")
            continuation = f"{ref}:{kept_count + 1}-{len(all_rows)}"
            body += f"\n[... {len(all_rows) - kept_count} more outline line(s): \"{continuation}\"]"
            meta["continuation"] = continuation
    else:
        outlines = None
        if mode in ("auto", "lines") and line_rows and full_size > effective_cap:
            outlines = [
                [(i + 1, _outline_row(i, lines[i])) for i in _outline_lines(lines, depth=d)] for d in (2, 1)
            ]
        body, truncated, continuation, kept_count = _fit_body(
            full_body, line_rows, effective_cap, lines_total, lambda a, b: f"{display}:{a}-{b}",
            outlines=outlines,
            rest_ref=(lambda numbers: f"{display}@lines:{_spans(numbers)}") if several else None,
        )
    if kept_count is not None:
        selected_count = kept_count
    artifact = (artifacts.put(full_body, ".read.txt")
                if truncated and continuation is None and summary is None else None)

    if req.range is None and handle_start is None:
        handle_start, handle_end = None, None
    handle = make_read_handle(display, sha, handle_start, handle_end)

    status = "truncated" if truncated else ("lossy" if info.lossy else "ok")
    if no_match:
        status = "no_match"
    message = pattern_note
    if info.lossy:
        message = f"decoded as {info.encoding} with replacement characters"
    if summary is not None:
        # The whole range reads in one item only when the numbered body fits this read's cap.
        whole = "for all of it" if full_size <= effective_cap else "in parts"
        message = (f"outline only: {lines_total} lines, {format_bytes(info.bytes_total)}; read blocks or "
                   f"ranges from it, or \"{display}:1-{lines_total}\" {whole}")
    elif truncated:
        # The continuation is named by the body's cut marker and the report's next: line.
        message = f"body truncated to {format_bytes(effective_cap)}; full file is {format_bytes(info.bytes_total)}"
        if continuation:
            meta["continuation"] = continuation
    if pattern_note and message != pattern_note:
        message = f"{pattern_note}; {message}"
    if meta.get("block_capped"):
        message = f"{message}; {meta['block_capped']}" if message else str(meta["block_capped"])
    if info.mixed_eol:
        meta["mixed_eol_note"] = "mixed line endings preserved"
    if native:
        message = f"{message}; {NATIVE_TEXT_NOTE}" if message else NATIVE_TEXT_NOTE

    shown = len(body.encode("utf-8", errors="replace"))
    meta["handle"] = handle
    if not path_is_within(root, path):
        meta["outside"] = True
    meta["match_count"] = meta.get("matches", 0)
    return ReadResult(
        id="read", kind="file", label=req.label, path=display,
        range=(handle_start, handle_end) if handle_start is not None and handle_end is not None else None,
        body=body, hash=sha, bytes_total=info.bytes_total, bytes_shown=shown,
        lines_total=lines_total, lines_shown=selected_count,
        truncated=truncated, status=status, message=message, handle=handle,
        artifact=artifact, meta=meta,
    )


OUTLINE_SUMMARY_BYTES = 6 * 1024  # an outline-first read shows depth 2 only when it fits this
WHOLE_FILE_OUTLINE_BYTES = 8 * 1024  # a whole-file read over this, of a file with an outline, shows the outline first
OUTLINE_ROW_CHARS = 160


def _outline_row(index: int, line: str) -> str:
    """A numbered outline row, clipped: an outline names places, it does not quote them."""
    row = f"{index + 1}: {line}"
    return row if len(row) <= OUTLINE_ROW_CHARS else row[:OUTLINE_ROW_CHARS] + " …"


def _outline_summary(lines: list[str], cap: int) -> tuple[str, int, list[str] | None] | None:
    """The richest outline of *lines* that fits, cut with a count when even depth 1 does not;
    None when the file has no outline."""
    rows: list[str] = []
    for depth in (2, 1):
        rows = [_outline_row(i, lines[i]) for i in _outline_lines(lines, depth=depth)]
        if not rows:
            return None
        if len("\n".join(rows).encode("utf-8", errors="replace")) <= min(cap - 64, OUTLINE_SUMMARY_BYTES):
            return "\n".join(rows), len(rows), None
    if len("\n".join(rows).encode("utf-8", errors="replace")) <= cap - 64:
        return "\n".join(rows), len(rows), None
    kept: list[str] = []
    used = 0
    for row in rows:
        size = len(row.encode("utf-8", errors="replace")) + 1
        if used + size > cap - 128:
            break
        kept.append(row)
        used += size
    return "\n".join(kept), len(kept), rows


def _fit_body(
    full_body: str,
    line_rows: list[tuple[int, str]] | None,
    cap: int,
    lines_total: int,
    next_ref,  # (first_line, last_line) -> the spec that reads the rest
    *,
    outlines: list[list[tuple[int, str]]] | None = None,  # candidate outlines, richest first
    rest_ref=None,  # (line numbers not shown) -> the spec that reads exactly them, when not one span
) -> tuple[str, bool, str | None, int | None]:
    """Cut *full_body* to *cap* bytes: on a line boundary with a continuation when rows are known.

    With *outlines*, the cut spends its leftover room on an outline of the lines it did not show.
    Returns (body, truncated, continuation, rows_kept).
    """
    if line_rows and len(full_body.encode("utf-8", errors="replace")) > cap:
        def _size(text: str) -> int:
            return len(text.encode("utf-8", errors="replace"))

        def _outline_marker(first: int, last: int, continuation: str, end: int) -> str:
            return (
                f"[... truncated: showed lines {first}-{last} of {lines_total}; "
                f"read \"{continuation}\" for the rest; outline of lines {last + 1}-{end}:]"
            )

        first_n, end = line_rows[0][0], line_rows[-1][0]
        # A list of spans is longer than one span: the room for the marker grows with it.
        extra = max(0, len(rest_ref([n for n, _ in line_rows])) - len(next_ref(end, end))) if rest_ref else 0
        limit = max(64, cap - 160 - extra)
        if outlines:
            reserve = min(sum(_size(row) + 1 for n, row in outlines[-1] if n > first_n), cap // 3)
            longest = _size(_outline_marker(first_n, end, next_ref(end, end), end)) + 48 + extra
            limit = max(64, cap - longest - reserve)
        kept: list[tuple[int, str]] = []
        used = 0
        for n, row in line_rows:
            size = _size(row) + 1
            if kept and used + size > limit:
                break
            kept.append((n, row))
            used += size
        first, last = kept[0][0], kept[-1][0]
        rest = [n for n, _ in line_rows[len(kept):]]
        continuation = rest_ref(rest) if rest_ref and rest else next_ref(last + 1, end)
        body = "\n".join(row for _, row in kept) + (
            f"\n[... truncated: showed lines {first}-{last} of {lines_total}; "
            f"read \"{continuation}\" for the rest]"
        )
        if outlines:
            marker = _outline_marker(first, last, continuation, end)
            room = cap - used - _size(marker)
            candidates = [[row for n, row in rows if last < n <= end] for rows in outlines]
            picked: list[str] = []
            omitted = 0
            for candidate in candidates:
                if sum(_size(row) + 1 for row in candidate) <= room:
                    picked = candidate
                    break
            else:
                budget_left = room - 40
                taken = 0
                for row in candidates[-1]:
                    if _size(row) + 1 > budget_left:
                        break
                    budget_left -= _size(row) + 1
                    taken += 1
                picked = candidates[-1][:taken]
                omitted = len(candidates[-1]) - taken
            if picked:
                body = "\n".join([*(row for _, row in kept), marker, *picked])
                if omitted:
                    body += f"\n[... {omitted} more outline line(s)]"
        return body, True, continuation, len(kept)
    body, truncated, _ = truncate_text(full_body, cap, style="head")
    return body, truncated, None, None


# ---------------------------------------------------------------------------
# Artifacts (full output that did not fit an earlier report)
# ---------------------------------------------------------------------------
def _artifact_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    try:
        name = artifacts.name(req.artifact or "")
    except ValueError as exc:
        raise SafetyError(str(exc)) from exc
    display = f"artifact:{name}"
    target = name
    alias_note: str | None = None
    if artifacts.is_alias(name):
        record = artifacts.resolve(root, name)
        if record is None:
            return ReadResult(
                id="read", kind="artifact", label=req.label, path=display, status="missing",
                message=f'no artifact or alias "{name}" for this cwd; a label (letters, digits, - or _) on a '
                        "batch_run command or a grep or glob read keeps one for about an hour")
        target = str(record["target"])
        age = max(0, int(time.time() - float(record.get("created") or 0)))  # type: ignore[arg-type]
        shown_age = f"{age}s" if age < 60 else (f"{age // 60}m" if age < 3600 else f"{age // 3600}h")
        alias_note = f"alias of artifact:{target}, kept {shown_age} ago from: {record.get('source')}"
    try:
        data = artifacts.get(target)
    except OSError:
        return ReadResult(id="read", kind="artifact", label=req.label, path=display, status="missing",
                          message="artifact expired or unknown (artifacts are kept about an hour)")
    text = decode_bytes(data).text
    lines = text.splitlines()
    line_rows: list[tuple[int, str]] | None = None
    note: str | None = None
    if req.slices:
        selected = select_lines(lines, parse_range(req.range) if req.range else [])
        body, slice_errors = apply_slices("\n".join(line for _, line in selected), req.slices)
        note = "; ".join(slice_errors) or None
        shown_lines = body.count("\n") + 1 if body else 0
        body = body or "(no lines left after slices)"
        meta = {}
        body, truncated, _ = truncate_text(body, cap, style="head")
        return ReadResult(
            id="read", kind="artifact", label=req.label, path=display,
            status="truncated" if truncated else ("ok" if shown_lines else "no_match"),
            body=body, bytes_total=len(data), bytes_shown=len(body.encode("utf-8", errors="replace")),
            lines_total=len(lines), lines_shown=shown_lines, truncated=truncated, meta=meta,
            message="; ".join(m for m in (alias_note, note) if m) or None,
        )
    if req.pattern:
        body, count, note = _grep_text(text, req.pattern, context=req.context,
                                       ignore_case=req.ignore_case, number=True)
        body = body or f"(no matches for {req.pattern})"
        shown_lines = body.count("\n") + 1 if count else 0
        meta: dict[str, object] = {"matches": count}
    else:
        selected = select_lines(lines, parse_range(req.range) if req.range else [])
        # Stored rows that carry a file's line numbers keep their own too: a lone second number would be
        # read as the file's.
        line_rows = _number_rows(selected, (not req.range or len(selected) > LONG_READ_LINES)
                                 and not any(_ROW_NUMBER.match(line) for _, line in selected))
        body = "\n".join(row for _, row in line_rows) or "(no lines selected)"
        shown_lines = len(selected)
        meta = {}
    body, truncated, continuation, kept = _fit_body(
        body, line_rows, cap, len(lines), lambda a, b: f"artifact:{target}:{a}-{b}"
    )
    if continuation:
        meta["continuation"] = continuation
    return ReadResult(
        id="read", kind="artifact", label=req.label, path=display,
        status="truncated" if truncated else ("no_match" if req.pattern and not shown_lines else "ok"),
        body=body, bytes_total=len(data), bytes_shown=len(body.encode("utf-8", errors="replace")),
        lines_total=len(lines), lines_shown=kept if kept is not None else shown_lines,
        truncated=truncated, meta=meta,
        # a continuation is named by the body's cut marker and the next: line
        message="; ".join(m for m in (alias_note, note) if m) or None,
    )


def _bind_read_label(req: ReadRequest, root: Path, artifacts: ArtifactStore, text: str, suffix: str) -> None:
    """Keep a labelled grep or glob result under its label; a failed bind never fails the read."""
    if not artifacts.is_label(req.label):
        return
    source = req.source
    if not isinstance(source, str):
        source = json.dumps(source, separators=(",", ":")) if source is not None else (req.pattern or req.glob or "")
    try:
        artifacts.bind(root, req.label, text, suffix, source)
    except Exception:
        artifacts.unbind(root, req.label)  # a failed bind must not leave an older result under the label


# ---------------------------------------------------------------------------
# Structure without language knowledge: indentation, blank lines and character
# classes only. No keywords, bracket characters, file extensions or names.
# ---------------------------------------------------------------------------
BLOCK_MAX_LINES = 400
BLOCK_MAX_MATCHES = 5
_QUOTES = "\"'`"


def _width(line: str) -> int:
    stripped = line.lstrip(" \t")
    return len(line[: len(line) - len(stripped)].replace("\t", "    "))


def _lone(line: str) -> bool:
    """One token on the line (no inner whitespace)."""
    text = line.strip()
    return bool(text) and len(text.split()) == 1


def _punct_only(line: str) -> bool:
    text = line.strip()
    return bool(text) and not any(ch.isalnum() for ch in text)


def _starts_with_punct(line: str) -> bool:
    """Line opens with punctuation or a symbol (not a quote): it continues something above."""
    text = line.lstrip()
    if not text or text[0] in _QUOTES:
        return False
    category = unicodedata.category(text[0])
    return category[0] in "PS" and category != "Pc"  # connector punctuation ("_") is a word char, as in \w


def _block_end(lines: list[str], start: int, limit: int | None = None) -> int:
    """End of the block opened at ``start`` (0-based, inclusive).

    Lines deeper than the match belong to it. Before any deeper line, a lone token at the
    match's indentation continues the header (an opener on its own line). After the body, a
    line at the match's indentation that starts with punctuation and is followed by deeper
    lines continues it (a multi-line header's closing part); a lone punctuation-only line
    closes it and is included; anything else ends the block before that line. A flat heading
    with no deeper lines opens a section that runs to the next heading of its level or above.
    """
    base = _width(lines[start])
    if limit is None:
        limit = min(len(lines), start + BLOCK_MAX_LINES)
    stop = limit

    def next_nonblank(k: int) -> int | None:
        for m in range(k + 1, stop):
            if lines[m].strip():
                return m
        return None

    end = start
    seen_body = False
    j = start + 1
    while j < stop:
        line = lines[j]
        if not line.strip():
            j += 1
            continue
        width = _width(line)
        if width > base:
            end, seen_body = j, True
            j += 1
            continue
        if width != base:
            break
        if not seen_body:
            if _lone(line):
                end = j
                j += 1
                continue
            break
        nxt = next_nonblank(j)
        if _starts_with_punct(line) and nxt is not None and _width(lines[nxt]) > base:
            end = j
            j += 1
            continue
        if _lone(line) and _punct_only(line):
            end = j
        break
    if not seen_body and _flat_header(lines, start):
        return _section_end(lines, start, stop)
    return end


def _lead_run(line: str) -> tuple[str, int] | None:
    """(character, count) for a line that starts, unindented, with a run of one repeated
    punctuation or symbol character and then a space ("## Title"), else None."""
    if not line or not _starts_with_punct(line) or line[0] in " \t":
        return None
    char = line[0]
    count = len(line) - len(line.lstrip(char))
    if count >= len(line) or line[count] != " ":
        return None
    return char, count


def _underline(line: str) -> str | None:
    """The character of a line made only of one punctuation or symbol character, 3 or more."""
    text = line.rstrip()
    if len(text) >= 3 and len(set(text)) == 1 and _starts_with_punct(text):
        return text[0]
    return None


def _nearest_text(lines: list[str], i: int, step: int) -> str | None:
    j = i + step
    while 0 <= j < len(lines) and not lines[j].strip():
        j += step
    return lines[j] if 0 <= j < len(lines) else None


def _flat_headings(lines: list[str]) -> dict[int, tuple[str, int]]:
    """Every flat heading: line -> (family, level).

    A lead-run heading ("## Title") stands alone between blank lines; its family is the
    character, its level the run length.  A line preceded by a blank line and underlined by a
    line of one repeated punctuation or symbol character is a heading too; underline
    characters rank in the order they first appear (family "u").  Lines whose nearest
    non-blank neighbour starts with the same lead run are list items, not headings.
    """
    heads: dict[int, tuple[str, int]] = {}
    ranks: dict[str, int] = {}
    for i, line in enumerate(lines):
        if i > 0 and lines[i - 1].strip():
            continue
        if line.strip() and line[0] not in " \t" and i + 1 < len(lines):
            char = _underline(lines[i + 1])
            if char and lines[i + 1][0] == char and not line.startswith(char):
                heads[i] = ("u", ranks.setdefault(char, len(ranks) + 1))
                continue
        run = _lead_run(line)
        if run is None or (i + 1 < len(lines) and lines[i + 1].strip()):
            continue
        neighbours = (_nearest_text(lines, i, -1), _nearest_text(lines, i, 1))
        if any(other is not None and _lead_run(other) == run for other in neighbours):
            continue  # bullets come in runs
        heads[i] = run
    return heads


_FLAT = threading.local()


def _flat_map(lines: list[str]) -> dict[int, tuple[str, int]]:
    """``_flat_headings`` of *lines*, computed once per list (reads run in threads)."""
    if getattr(_FLAT, "lines", None) is not lines:
        _FLAT.lines, _FLAT.heads = lines, _flat_headings(lines)
    return _FLAT.heads


def _flat_header(lines: list[str], i: int) -> tuple[str, int] | None:
    """(family, level) when line *i* is a flat heading: the structure of a file whose
    structure is not indented."""
    return _flat_map(lines).get(i)


def _section_end(lines: list[str], start: int, limit: int) -> int:
    """End of a flat section: the line before the next heading of its family at the same
    or a higher level, trailing blank lines dropped."""
    family, level = _flat_header(lines, start) or ("", 0)
    end = start
    for j in range(start + 1, limit):
        other = _flat_header(lines, j)
        if other and other[0] == family and other[1] <= level:
            break
        end = j
    while end > start and not lines[end].strip():
        end -= 1
    return end


def _flat_outline(lines: list[str]) -> list[int]:
    return sorted(_flat_map(lines))


def _block_cap(lines: list[str], start: int, end: int) -> bool:
    """True when the same scan without the line limit ends after *end*."""
    if start + BLOCK_MAX_LINES >= len(lines):
        return False
    return _block_end(lines, start, len(lines)) > end


BLOCK_WINDOW_LINES = 100


def _hit_window(lines: list[str], hit: int) -> set[int]:
    """Line indexes shown for one grep hit in blocks mode: the largest enclosing block or
    section of at most BLOCK_WINDOW_LINES lines, else the hit's neighbourhood plus the
    opening line of the smallest enclosing block."""
    openers: list[int] = []
    if _block_end(lines, hit) > hit:
        openers.append(hit)
    narrowest = _width(lines[hit])
    for k in range(hit - 1, max(-1, hit - BLOCK_MAX_LINES - 1), -1):
        if not lines[k].strip():
            continue
        width = _width(lines[k])
        if width < narrowest:
            narrowest = width
            openers.append(k)
        elif _flat_header(lines, k):
            openers.append(k)
    kept = [(k, _block_end(lines, k)) for k in openers]
    kept = [(k, end) for k, end in kept if end >= hit]
    fits = [(k, end) for k, end in kept if end - k + 1 <= BLOCK_WINDOW_LINES]
    if fits:
        start, end = max(fits, key=lambda span: span[1] - span[0])
        return set(range(start, end + 1))
    window = set(range(max(0, hit - 5), min(len(lines), hit + 6)))
    if kept:
        window.add(min(kept, key=lambda span: span[1] - span[0])[0])
    return window


def _block_spans(lines: list[str], pattern: str) -> tuple[list[tuple[int, int, bool]], str | None]:
    """Blocks opened by lines matching *pattern*, or by line N when the pattern is a number."""
    if re.fullmatch(r"\d+", pattern.strip()):
        n = int(pattern)
        if not 1 <= n <= len(lines):
            raise SafetyError(f"block line {n} is outside the file ({len(lines)} lines)")
        end = _block_end(lines, n - 1)
        return [(n - 1, end, _block_cap(lines, n - 1, end))], None
    rx, note = _match_rx(pattern, lines=lines)
    spans: list[tuple[int, int, bool]] = []
    for i, line in enumerate(lines):
        if not rx.search(line):
            continue
        if spans and i <= spans[-1][1]:
            continue  # already inside the previous block
        end = _block_end(lines, i)
        spans.append((i, end, _block_cap(lines, i, end)))
        if len(spans) >= BLOCK_MAX_MATCHES:
            break
    return spans, note


def _outline_lines(lines: list[str], *, depth: int) -> list[int]:
    """Lines that open an indented block, nested at most ``depth`` levels deep, plus flat
    headings (see ``_flat_header``), so unindented prose has an outline too.

    A lone token that opens a block (an opener on its own line) is shown by the line above it;
    a line starting with punctuation continues an earlier header and is not shown.
    """
    return sorted(set(_indent_outline(lines, depth=depth)) | set(_flat_outline(lines)))


def _indent_outline(lines: list[str], *, depth: int) -> list[int]:
    picked: list[int] = []
    stack: list[int] = []  # widths of enclosing block headers
    nonblank = [i for i, line in enumerate(lines) if line.strip()]
    for pos, i in enumerate(nonblank):
        width = _width(lines[i])
        while stack and width <= stack[-1]:
            stack.pop()
        nxt = nonblank[pos + 1] if pos + 1 < len(nonblank) else None
        if nxt is None or _width(lines[nxt]) <= width:
            continue
        if len(stack) < depth:
            shown = i
            # An opener on its own line ("{", "begin") belongs to the header line just above it
            # at the same indentation; a one-word header ("client:") stands for itself.
            if _lone(lines[i]) and pos > 0 and _width(lines[nonblank[pos - 1]]) == width:
                shown = nonblank[pos - 1]
            if not _starts_with_punct(lines[shown]) and (not picked or picked[-1] != shown):
                picked.append(shown)
        stack.append(width)
    return picked


def _mtime(path: Path) -> str:
    import datetime

    try:
        return datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
    except OSError:
        return "?"


def _list_directory(path: Path, display: str, cap: int, req: ReadRequest) -> ReadResult:
    entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    limit = max(1, min(req.max_files or 200, 500))
    shown = entries[:limit]
    rows: list[str] = []
    for entry in shown:
        try:
            if entry.is_dir():
                rows.append(f"d {entry.name}/")
            else:
                rows.append(f"f {format_bytes(entry.stat().st_size):>9} {entry.name}")
        except OSError:
            rows.append(f"? {entry.name}")
    if len(entries) > limit:
        rows.append(f"... {len(entries) - limit} more entries not listed")
    body, truncated, total_bytes = truncate_text("\n".join(rows) or "(empty directory)", cap, style="head")
    return ReadResult(
        id="read", kind="file", label=req.label, path=display, status="truncated" if truncated else "ok",
        body=body, bytes_total=total_bytes, bytes_shown=len(body.encode("utf-8", errors="replace")),
        lines_total=len(entries), lines_shown=len(shown), truncated=truncated,
        message=f"directory listing truncated to {format_bytes(cap)}" if truncated else None,
        meta={"entries": len(entries), "listed": len(shown), "kind": "directory"},
    )


def _eol_name(eol: str | None) -> str:
    return {"\r\n": "CRLF", "\n": "LF", "\r": "CR", None: "none"}.get(eol, eol or "none")


# ---------------------------------------------------------------------------
# Grep
# ---------------------------------------------------------------------------
def _compile_pattern(pattern: str, *, fixed: bool, ignore_case: bool) -> re.Pattern[str]:
    if not pattern:
        raise SafetyError("search pattern must not be empty")
    flags = re.IGNORECASE if ignore_case else 0
    if fixed:
        return re.compile(re.escape(pattern), flags)
    try:
        return re.compile(pattern, flags)
    except re.error as exc:
        raise SafetyError(f"invalid regular expression: {exc}") from exc


LITERAL_NOTE = "pattern matched as literal text"


def _match_rx(
    pattern: str, *, ignore_case: bool = False, lines: list[str] | None = None,
) -> tuple[re.Pattern[str], str | None]:
    """A regex for *pattern*, or its literal text when it is not a valid regex.

    With *lines* (a file-local search), a valid regex that matches no line while the
    literal text does is also matched literally: pasted code such as ``name(arg)`` is a
    valid regex that never matches itself.  Returns (regex, note when literal).
    """
    if not pattern:
        raise SafetyError("search pattern must not be empty")
    flags = re.IGNORECASE if ignore_case else 0
    literal = re.compile(re.escape(pattern), flags)
    try:
        rx = re.compile(pattern, flags)
    except re.error as exc:
        return literal, f"{LITERAL_NOTE} (not a valid regex: {exc})"
    if (lines is not None and literal.pattern != rx.pattern
            and not any(rx.search(line) for line in lines)
            and any(literal.search(line) for line in lines)):
        return literal, f"{LITERAL_NOTE} (the regex matched nothing)"
    return rx, None


def _grep_text(
    text: str,
    pattern: str,
    *,
    context: int,
    ignore_case: bool,
    number: bool,
) -> tuple[str, int, str | None]:
    lines = text.splitlines()
    rx, note = _match_rx(pattern, ignore_case=ignore_case, lines=lines)
    hits = [i for i, line in enumerate(lines) if rx.search(line)]
    if not hits:
        return "", 0, note
    if context <= 0:
        chosen = hits
    else:
        selected: set[int] = set()
        for i in hits:
            selected.update(range(max(0, i - context), min(len(lines), i + context + 1)))
        chosen = sorted(selected)

    out: list[str] = []
    previous = None
    hit_set = set(hits)
    for idx in chosen:
        if previous is not None and idx > previous + 1 and context > 0:
            out.append("--")
        marker = ":" if idx in hit_set else "-"
        out.append(f"{idx + 1}{marker} {lines[idx]}" if number else lines[idx])
        previous = idx
    return "\n".join(out), len(hits), note


def _split_scope(pattern: str, root: Path, allow_outside: bool) -> tuple[str, list[str]]:
    """Read "RE in PATH [PATH..]" as a scoped grep when every word after the last " in " exists."""
    head, sep, tail = pattern.rpartition(" in ")
    words = tail.split()
    if not sep or not head or not words:
        return pattern, []
    for word in words:
        try:
            if not _expand_paths(root, word) or not all(
                resolve_path(root, p, allow_outside=allow_outside).exists() for p in _expand_paths(root, word)
            ):
                return pattern, []
        except (OSError, SafetyError):
            return pattern, []
    return head, words


def _grep_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    if not req.pattern:
        raise SafetyError("grep requires a pattern")
    pattern, scope = req.pattern, req.paths
    if not scope:
        pattern, scope = _split_scope(pattern, root, req.allow_outside)
    if req.fixed:
        rx, literal_note = _compile_pattern(pattern, fixed=True, ignore_case=req.ignore_case), None
    else:
        rx, literal_note = _match_rx(pattern, ignore_case=req.ignore_case)  # no second repo scan
    path_specs = scope or ["."]
    files: list[Path] = []
    seen: set[str] = set()
    truncated_listing = False
    ignored_paths = 0

    for spec in path_specs:
        for candidate in _expand_paths(root, spec):
            resolved = resolve_path(root, candidate, allow_outside=req.allow_outside, must_exist=False)
            key = os.path.normcase(str(resolved))
            if key in seen:
                continue
            seen.add(key)
            if resolved.is_file():
                files.append(resolved)
            elif resolved.is_dir():
                listed = _git_listed(resolved, ignored=req.include_ignored)
                if listed is not None:
                    files.extend(listed)
                    if not req.include_ignored:
                        code, skipped_out, _ = _git(resolved, ["ls-files", "--others", "--ignored",
                                                              "--exclude-standard", "--directory", "-z"])
                        if code == 0:
                            ignored_paths += sum(1 for name in skipped_out.split("\0") if name)
                    continue
                for dirpath, dirnames, filenames in os.walk(resolved):
                    dirnames[:] = sorted(d for d in dirnames if not _skipped_dir(d))
                    for name in sorted(filenames):
                        files.append(Path(dirpath) / name)
                        if len(files) >= req.max_files * 10:
                            truncated_listing = True
                            break
                    if truncated_listing:
                        break
            if truncated_listing:
                break
        if truncated_listing:
            break

    excluded = 0
    if req.exclude:
        def _excluded(path: Path) -> bool:
            rel = relative_display(root, path)
            name = rel.rsplit("/", 1)[-1]
            return any(fnmatch.fnmatch(rel, pat) or ("/" not in pat and fnmatch.fnmatch(name, pat))
                       for pat in req.exclude)
        kept_files = [p for p in files if not _excluded(p)]
        excluded = len(files) - len(kept_files)
        files = kept_files

    if len(files) > req.max_files:
        truncated_listing = True
    files = files[: req.max_files]
    out: list[str] = []
    file_hits: list[tuple[str, int]] = []
    hit_paths: list[Path] = []
    match_count = 0
    shown_matches = 0
    scanned = 0
    skipped = 0
    skipped_binary = 0
    want_rows = req.mode != "files"
    for path in files:
        try:
            if not req.allow_outside and path.is_symlink() and not path_is_within(root, path.resolve()):
                skipped += 1
                continue  # a link inside the tree that points outside cwd
            if path.stat().st_size > 4 * 1024 * 1024:
                skipped += 1
                continue
            data = path.read_bytes()
        except OSError:
            skipped += 1
            continue
        info = decode_bytes(data)
        if info.binary:
            skipped_binary += 1
            skipped += 1
            continue
        scanned += 1
        rel = relative_display(root, path)
        lines = info.text.splitlines()
        hits = [i for i, line in enumerate(lines) if rx.search(line)]
        if not hits:
            continue
        file_hits.append((rel, len(hits)))
        hit_paths.append(path)
        match_count += len(hits)

    quotas = _fair_quota([n for _, n in file_hits], req.max_matches) if want_rows else [0] * len(file_hits)
    for path, (rel, total_hits), quota in zip(hit_paths, file_hits, quotas):
        if not quota:
            continue
        try:
            lines = decode_bytes(path.read_bytes()).text.splitlines()
        except OSError:
            continue
        hits = [i for i, line in enumerate(lines) if rx.search(line)][:quota]
        if not hits:
            continue
        shown_matches += len(hits)
        count = f"{len(hits)} of {total_hits}" if len(hits) < total_hits else str(total_hits)
        out.append(f"=== {rel} ({count}) ===")
        selected: set[int] = set()
        windowed = req.blocks and want_rows and match_count <= 20
        for i in hits:
            if windowed:
                selected.update(_hit_window(lines, i))
            else:
                selected.update(range(max(0, i - req.context), min(len(lines), i + req.context + 1)))
        previous = None
        hit_set = set(hits)
        for idx in sorted(selected):
            if previous is not None and idx > previous + 1 and (req.context > 0 or windowed):
                out.append("--")
            marker = ":" if idx in hit_set else "-"
            out.append(f"{idx + 1}{marker} {lines[idx]}")  # path is in the === header ===
            previous = idx

    def _size(text: str) -> int:
        return len(text.encode("utf-8", errors="replace"))

    census_rows = [f"{rel} ({n})" for rel, n in file_hits]
    # The === headers name every file with rows; the list is needed only when some are cut or left out.
    rows_cut = not want_rows or any(q < n for q, (_, n) in zip(quotas, file_hits))
    census = "\n".join(census_rows) if rows_cut else ""
    full_rows = "\n".join(out)
    keep = None
    if artifacts.is_label(req.label):
        keep = (
            f"(no matches for {req.pattern})" if not file_hits else "\n".join(part for part in (census, full_rows) if part),
            ".grep.txt",
        )
    truncated, artifact, continuation = False, None, None
    if not file_hits:
        body = f"(no matches for {req.pattern})"
        full_bytes = _size(body)
    elif census and _size(census) + 1 > cap - 64:
        census_artifact = artifacts.put(census, ".grep-files.txt")
        artifact = census_artifact
        used = 0
        shown_census = 0
        for row in census_rows:
            if used + _size(row) + 1 > cap - 128:
                break
            used += _size(row) + 1
            shown_census += 1
        body_lines = census_rows[:shown_census]
        body_lines.append(f"[... {len(census_rows) - shown_census} more file(s); full list: {census_artifact}]")
        if out:
            rows_artifact = artifacts.put(full_rows, ".grep.txt")
            body_lines.append(f"[... match lines: {rows_artifact}]")
        body = "\n".join(body_lines)
        continuation = f"{census_artifact}:{shown_census + 1}-{len(file_hits)}"
        truncated = True
        full_bytes = _size(census) + (_size(full_rows) + 1 if out else 0)
    else:
        body = census
        full_bytes = _size(census) + (_size(full_rows) + 1 if out else 0)
        if out:
            clip = max(20, req.max_line)
            rows = [(i + 1, row if len(row) <= clip else f"{row[:clip]} …[+{len(row) - clip} chars]")
                    for i, row in enumerate(out)]
            shown = "\n".join(row for _, row in rows)
            room = cap - (_size(census) + 1 if census else 0)
            if _size(shown) > room:
                # Cut on a report line, keeping the full rows as an artifact the continuation reads by line.
                artifact = artifacts.put(full_rows, ".grep.txt")
                shown, truncated, continuation, _ = _fit_body(
                    shown, rows, room, len(out), lambda a, b: f"{artifact}:{a}-{b}"
                )
            body = f"{census}\n{shown}" if census else shown
    return ReadResult(
        id="read", kind="grep", label=req.label or f"grep:{req.pattern}",
        status="truncated" if truncated else ("ok" if file_hits else "no_match"),
        body=body, bytes_total=full_bytes, bytes_shown=len(body.encode("utf-8", errors="replace")),
        lines_total=len(out), lines_shown=shown_matches, truncated=truncated,
        message="; ".join(m for m in (
            literal_note or "",
            f"blocks skipped: {match_count} matches over 20; narrow the pattern or paths"
            if req.blocks and want_rows and match_count > 20 else "",
            f"showing {shown_matches} of {match_count} matches (max_matches={req.max_matches})"
            if want_rows and shown_matches < match_count else "",
            f"{len(files)} file(s) capped at max_files={req.max_files}" if truncated_listing else "",
            f"{excluded} file(s) excluded" if excluded else "",
            f"{skipped} file(s) skipped (binary, over 4MB, unreadable or outside cwd)" if skipped else "",
            f"{ignored_paths} gitignored path(s) not searched; add \"ignored\": true to a grep object to include them"
            if ignored_paths else "",
        ) if m) or None,
        artifact=artifact,
        keep=keep,
        found=[rel for rel, _ in file_hits],
        meta={
            "matches": match_count, "matches_shown": shown_matches, "files_with_hits": len(file_hits),
            "files_scanned": scanned,
            "files_candidates": len(files), "skipped_binary": skipped_binary, "files_skipped": skipped,
            "truncated_listing": truncated_listing, "excluded": excluded,
            **({"ignored_skipped": ignored_paths} if ignored_paths else {}),
            **({"continuation": continuation} if continuation else {}),
        },
    )


def _fair_quota(counts: list[int], total: int) -> list[int]:
    """Rows per file so no file starves the rest: an even share, small files' leftovers
    passed on; with more files than rows, one row each in file order."""
    quotas = [0] * len(counts)
    if total <= 0 or not counts:
        return quotas
    if len(counts) >= total:
        for i in range(total):
            quotas[i] = 1
        return quotas
    left = total
    order = sorted(range(len(counts)), key=lambda i: counts[i])
    for k, i in enumerate(order):
        quotas[i] = min(counts[i], left // (len(order) - k))
        left -= quotas[i]
    for i, n in enumerate(counts):  # integer-division remainder, in file order
        if left <= 0:
            break
        if quotas[i] < n:
            quotas[i] += 1
            left -= 1
    return quotas


def _git_listed(base: Path, ignored: bool = False) -> list[Path] | None:
    """Tracked plus untracked files under *base* (ignored ones only when *ignored*), or None outside git."""
    args = ["ls-files", "--cached", "--others", "-z"] if ignored else [
        "ls-files", "--cached", "--others", "--exclude-standard", "-z"]
    code, out, _ = _git(base, args)
    if code != 0:
        return None
    return [base / name for name in out.split("\0") if name and not name.endswith("/")]


def _expand_paths(root: Path, spec: str) -> list[Path]:
    if any(ch in spec for ch in "*?["):
        if Path(spec).is_absolute():
            return [Path(p) for p in globlib.iglob(spec, recursive=True)]
        return [root / p for p in globlib.iglob(spec, root_dir=str(root), recursive=True)]
    return [root / spec]


# ---------------------------------------------------------------------------
# Globs
# ---------------------------------------------------------------------------
def _glob_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    if not req.glob:
        raise SafetyError("glob requires a pattern")
    pattern = req.glob
    limit = max(1, min(req.max_files, 1000))
    entries: list[Path] = []
    total_matches = 0
    outside = 0
    ignored = 0
    seen_files: set[str] = set()
    if Path(pattern).is_absolute():
        iterator = globlib.iglob(pattern, recursive=True)
    else:
        iterator = globlib.iglob(pattern, root_dir=str(root), recursive=True)

    # Inside git, list only files git does not ignore (tracked plus untracked), as grep does;
    # git's own ignore rules decide, so no folder names are hard-coded here.
    keep: set[str] | None = None
    if not req.include_ignored:
        code, out, _ = _git(root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"])
        if code == 0:
            keep = {os.path.normcase(name.replace("\\", "/")) for name in out.split("\0") if name}

    # No folder filter otherwise: glob never matches a dot-name with * or **, so a hidden
    # folder only appears when the pattern names it (".github/**/*").
    for raw in iterator:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate = candidate.resolve()
        except OSError:
            continue
        key = os.path.normcase(str(candidate))
        if key in seen_files:
            continue
        seen_files.add(key)
        inside = path_is_within(root, candidate)
        if not inside and not req.allow_outside:
            outside += 1  # "../*" or an absolute pattern reaching outside cwd
            continue
        if not candidate.is_file():
            continue
        if keep is not None and inside and os.path.normcase(relative_display(root, candidate)) not in keep:
            ignored += 1
            continue
        total_matches += 1
        if len(entries) < limit:
            entries.append(candidate)

    entries.sort(key=lambda p: relative_display(root, p).lower())
    rows = [f"{format_bytes(p.stat().st_size):>9} {relative_display(root, p)}" for p in entries]
    more = total_matches - len(entries)
    body_parts = list(rows)  # the pattern is in the item header (label)
    if more > 0:
        body_parts.append(f"... {more} more matches not listed (max_files={limit})")
    if not entries:
        body_parts.append("(no files matched)")

    expanded = 0
    expanded_meta: list[dict[str, object]] = []
    if req.expand and entries:
        remaining_cap = max(1024, cap // max(2, len(entries)))
        for path in entries[: min(len(entries), 25)]:
            try:
                if path.stat().st_size > 256 * 1024:
                    continue
                data = path.read_bytes()
                info = decode_bytes(data)
                if info.binary:
                    continue
                rel = relative_display(root, path)
                text, _, _ = truncate_text(info.text, remaining_cap, style="head")
                body_parts.extend(["", f"=== {rel} ===", text])
                expanded += 1
                sha = sha256_bytes(data)
                expanded_meta.append({
                    "path": rel,
                    "hash": sha,
                    "handle": make_read_handle(rel, sha, None, None),
                })
            except OSError:
                continue

    body, truncated, full_bytes = truncate_text("\n".join(body_parts), cap, style="head")
    artifact = artifacts.put("\n".join(body_parts), ".glob.txt") if truncated else None
    keep = ("\n".join(body_parts), ".glob.txt") if artifacts.is_label(req.label) else None
    notes = []
    if more > 0:
        notes.append(f"{total_matches} match(es); listing capped at {limit}")
    if outside:
        notes.append(f"{outside} match(es) outside cwd skipped")
    if ignored:
        notes.append(f"{ignored} gitignored match(es) skipped; add \"ignored\": true to include them")
    return ReadResult(
        id="read", kind="glob", label=req.label or f"glob:{pattern}", status="truncated" if truncated else "ok",
        body=body, bytes_total=full_bytes, bytes_shown=len(body.encode("utf-8", errors="replace")),
        lines_total=len(entries), lines_shown=len(entries), truncated=truncated,
        message="; ".join(notes) or None,
        artifact=artifact,
        keep=keep,
        found=[relative_display(root, p) for p in entries],
        meta={"matches": total_matches, "listed": len(entries), "expanded": expanded,
              "handles": expanded_meta, "ignored_skipped": ignored},
    )


# ---------------------------------------------------------------------------
# Git
# ---------------------------------------------------------------------------
def _git(root: Path, args: list[str], timeout: float = 20.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "git is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", f"git timed out after {timeout:.0f}s"
    except OSError as exc:
        return 1, "", str(exc)


def _status_rows(out: str, root: Path, top: Path | None) -> list[str]:
    """Rows of ``git status --porcelain=v1 -z`` with paths made relative to cwd.

    Porcelain paths are relative to the repository root; with -z a rename or copy
    carries its source path in the next field, which is skipped here.
    """
    fields = out.split("\0")
    rows: list[str] = []
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        if "R" in status or "C" in status:
            i += 1
        if top is not None:
            try:
                path = Path(os.path.relpath(top / path, root)).as_posix()
            except ValueError:  # another drive
                pass
        rows.append(f"{status} {path}")
    return rows


def _git_history_spec(req: ReadRequest, root: Path) -> str:
    """The one pathspec a history read names: cwd-relative inside cwd, absolute outside it."""
    path = resolve_path(root, req.paths[0], allow_outside=req.allow_outside, must_exist=False)
    return relative_display(root, path)


def _git_history_result(
    req: ReadRequest, kind: str, label: str, out: str, cap: int, artifacts: ArtifactStore,
    suffix: str, meta: dict[str, object] | None = None, note: str = "log",
) -> ReadResult:
    """A history body cut on a line boundary; the full text is kept as an artifact the continuation reads."""
    _, truncated, full_bytes = truncate_text(out, cap, style="head")
    lines = out.split("\n")
    meta = dict(meta or {})
    if not truncated:
        return ReadResult(
            id="read", kind=kind, label=label, status="ok", body=out,
            bytes_total=full_bytes, bytes_shown=len(out.encode("utf-8", errors="replace")),
            lines_total=len(lines), lines_shown=len(lines), meta=meta,
        )
    kept = 0
    used = 0
    for line in lines:
        size = len(line.encode("utf-8", errors="replace")) + 1
        if used + size > max(64, cap - 64):
            break
        used += size
        kept += 1
    body = "\n".join(lines[:kept])
    artifact = artifacts.put(out, suffix)
    continuation = f"{artifact}:{kept + 1}-{len(lines)}"
    meta["continuation"] = continuation
    return ReadResult(
        id="read", kind=kind, label=label, status="truncated", body=body,
        bytes_total=full_bytes, bytes_shown=len(body.encode("utf-8", errors="replace")),
        lines_total=len(lines), lines_shown=kept, truncated=True, artifact=artifact,
        message=f"{note} truncated at {format_bytes(cap)}; continue with \"{continuation}\"",
        meta=meta,
    )


def _git_log_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    spec = _git_history_spec(req, root)
    label = req.label or f"git:log:{spec}" + (f":{req.range}" if req.range else "")
    if req.range:
        first, _, last = req.range.partition("-")
        args = ["--literal-pathspecs", "--no-pager", "log", "-L", f"{first},{last}:{spec}",
                "--format=%h %ad %s", "--date=short", "-n", "5"]
    else:
        args = ["--literal-pathspecs", "--no-pager", "log", "--follow", "--format=%h %ad %s",
                "--date=short", "-n", "15", "--", spec]
    code, out, err = _git(root, args)
    if code != 0:
        return ReadResult(id="read", kind="git_log", label=label, status="error",
                          message=err.strip() or f"git log failed ({code})")
    out = out.rstrip("\n")
    if not out.strip():
        return ReadResult(id="read", kind="git_log", label=label, status="ok",
                          body=f"(no commits touch {spec})")
    return _git_history_result(req, "git_log", label, out, cap, artifacts, ".log.txt")


def _git_cochange_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    spec = _git_history_spec(req, root)
    label = req.label or f"git:cochange:{spec}"
    args = ["--literal-pathspecs", "--no-pager", "log", "-z", "--full-diff", "--format=%x00%h", "--name-only",
            "--relative", "-n", "200", "--", spec]
    code, out, err = _git(root, args)
    if code != 0:
        return ReadResult(id="read", kind="git_cochange", label=label, status="error",
                          message=err.strip() or f"git log failed ({code})")
    # With -z each commit is `\0<hash>\0\n<name>\0<name>\0`; an empty field ends a commit, and a commit
    # that lists no files is only `\0<hash>\0`. Names are verbatim, edge spaces included.
    chunks: list[list[str]] = []
    in_commit = False
    for field in out.split("\0"):
        if not in_commit:
            if field:
                chunks.append([])
                in_commit = True
        elif not field:
            in_commit = False
        else:
            if not chunks[-1] and field.startswith("\n"):
                field = field[1:]
            chunks[-1].append(field)
    if not chunks:
        return ReadResult(id="read", kind="git_cochange", label=label, status="ok",
                          body=f"(no commits touch {spec})", found=[], meta={"commits": 0, "files": 0})
    counts: dict[str, int] = {}
    for names in chunks:
        for name in dict.fromkeys(names):
            if name != spec:
                counts[name] = counts.get(name, 0) + 1
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    rows = [f"{len(chunks)} commit(s) touch {spec} (newest 200 searched; files under cwd)"]
    rows.extend(f"  {count}x {name}" for name, count in ranked[:20])
    if len(ranked) > 20:
        rows.append(f"  ... {len(ranked) - 20} more file(s)")
    result = _git_history_result(
        req, "git_cochange", label, "\n".join(rows), cap, artifacts, ".cochange.txt",
        meta={"commits": len(chunks), "files": len(counts)}, note="cochange",
    )
    result.found = [name for name, _ in ranked]
    return result


def _git_diff_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    args = ["--no-pager", "diff", "--no-color", "--no-ext-diff",
            "--stat" if req.stat else f"-U{max(0, req.context)}"]
    if req.staged:
        args.append("--cached")
    if req.base and req.base != "HEAD":
        args.append(req.base)
    elif not req.staged:
        args.append("HEAD")
    if req.paths:
        args.extend(["--", *req.paths])
    code, out, err = _git(root, args)
    if code != 0:
        return ReadResult(id="read", kind="git_diff", label=req.label, status="error",
                          message=err.strip() or f"git diff failed ({code})")
    if not out.strip():
        return ReadResult(id="read", kind="git_diff", label=req.label, status="unchanged",
                          body="(no changes)", message="working tree matches the requested base")
    body, truncated, full_bytes = truncate_text(out, cap, style="head_tail")
    artifact = artifacts.put(out, ".diff") if truncated else None
    files = [] if req.stat else sorted({line[6:].strip() for line in out.splitlines()
                                        if line.startswith("+++ ") and line[6:].strip() not in ("/dev/null",)})
    return ReadResult(
        id="read", kind="git_diff", label=req.label, status="truncated" if truncated else "ok",
        body=body, bytes_total=full_bytes, bytes_shown=len(body.encode("utf-8", errors="replace")),
        truncated=truncated, artifact=artifact,
        message=f"diff truncated at {format_bytes(cap)}; artifact kept" if truncated else None,
        meta={"files": files, "file_count": len(files), "staged": req.staged, "base": req.base},
    )


def _git_changed_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    code, out, err = _git(root, ["--no-pager", "status", "--porcelain=v1", "-z", "--untracked-files=normal"])
    if code != 0:
        return ReadResult(id="read", kind="git_changed", label=req.label, status="error",
                          message=err.strip() or f"git status failed ({code})")
    rows = _status_rows(out, root, git_root_fast(root))
    body_text = "\n".join(rows) if rows else "(no local changes)"
    body, truncated, full_bytes = truncate_text(body_text, cap, style="head")
    artifact = artifacts.put(body_text, ".status.txt") if truncated else None
    return ReadResult(
        id="read", kind="git_changed", label=req.label,
        status="unchanged" if not rows else ("truncated" if truncated else "ok"),
        body=body, bytes_total=full_bytes, bytes_shown=len(body.encode("utf-8", errors="replace")),
        lines_total=len(rows), lines_shown=len(rows), truncated=truncated, artifact=artifact,
        found=[row[3:] for row in rows],
        meta={"changed": len(rows)},
    )


# ---------------------------------------------------------------------------
# Handles
# ---------------------------------------------------------------------------
def _handle_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    if not req.handle:
        raise SafetyError("handle read requires a handle")
    parsed = parse_read_handle(req.handle)
    path = resolve_path(root, str(parsed["path"]), allow_outside=req.allow_outside, must_exist=True)
    display = relative_display(root, path)
    native = _is_native(path)
    data = path.read_bytes()
    current = sha256_bytes(data)
    expected = str(parsed["sha"])
    if not current.startswith(expected):
        return ReadResult(
            id="read", kind="handle", label=req.label, path=display, status="stale",
            hash=current, bytes_total=len(data),
            message="file changed since the handle was issued; re-read the file"
            + (f"; {NATIVE_READER_NOTE}" if native else ""),
            meta={"expected_hash": expected, "handle": req.handle},
        )
    mode = "lines"
    range_value = None
    start, end = parsed["start"], parsed["end"]
    if start is not None and end is not None:
        range_value = f"{start}-{end}"
    child = ReadRequest(
        kind="file", path=display, mode=mode, range=range_value,
        encoding=req.encoding, max_bytes=req.max_bytes, priority=req.priority,
        allow_outside=req.allow_outside,
    )
    result = _read_file_request(child, root, cap, artifacts)
    result.kind = "handle"
    result.label = req.label
    result.message = "handle verified; file unchanged" + (f"; {NATIVE_TEXT_NOTE}" if native else "")
    result.meta["handle"] = req.handle
    return result


# ---------------------------------------------------------------------------
# Compare
# ---------------------------------------------------------------------------
def _load_for_compare(req: ReadRequest, root: Path) -> tuple[str, str, str | None]:
    """Return (display, text, error).  Reads the full text, ignoring inline output caps."""
    if req.kind == "handle":
        parsed = parse_read_handle(req.handle or "")
        path = resolve_path(root, str(parsed["path"]), allow_outside=req.allow_outside, must_exist=True)
        data = path.read_bytes()
        if not sha256_bytes(data).startswith(str(parsed["sha"])):
            return relative_display(root, path), "", "stale handle"
        info = decode_bytes(data, req.encoding)
        if info.binary:
            return relative_display(root, path), "", "binary file"
        text = info.text
        start, end = parsed["start"], parsed["end"]
        if isinstance(start, int) and isinstance(end, int):
            text = "\n".join(text.splitlines()[int(start) - 1:int(end)])
        return relative_display(root, path), text, None

    if req.kind == "file" and req.path:
        path = resolve_path(root, req.path, allow_outside=req.allow_outside, must_exist=True)
        data = path.read_bytes()
        info = decode_bytes(data, req.encoding)
        if info.binary:
            return relative_display(root, path), "", "binary file"
        text = info.text
        if req.range:
            lines = text.splitlines()
            selected = select_lines(lines, parse_range(req.range))
            text = "\n".join(line for _, line in selected)
        return relative_display(root, path), text, None
    return req.path or req.handle or "?", "", "compare children must be file or handle reads"


def _compare_request(req: ReadRequest, root: Path, cap: int, artifacts: ArtifactStore) -> ReadResult:
    if len(req.children) < 2:
        raise SafetyError("compare needs at least two children")
    loaded: list[tuple[str, str]] = []
    errors: list[str] = []
    native = False
    for child in req.children:
        display, text, error = _load_for_compare(child, root)
        native = native or _is_native(display)
        if error:
            errors.append(f"{display}: {error}")
        else:
            loaded.append((display, text))
    if errors:
        return ReadResult(id="read", kind="compare", label=req.label, status="error",
                          message="; ".join([*errors, *([NATIVE_READER_NOTE] if native else [])]),
                          meta={"children": len(req.children)})

    if len(loaded) == 2:
        (left_name, left), (right_name, right) = loaded
        if left == right:
            body = f"(identical: {left_name} and {right_name})"
            diff_text = body
        else:
            diff_text = "\n".join(difflib.unified_diff(
                left.splitlines(), right.splitlines(),
                fromfile=f"a/{left_name}", tofile=f"b/{right_name}", lineterm="",
            ))
            body = diff_text
    else:
        parts: list[str] = []
        for name, text in loaded:
            parts.extend([f"=== {name} ===", text, ""])
        diff_text = "\n".join(parts).rstrip()
        body = diff_text

    body, truncated, full_bytes = truncate_text(body, cap, style="head_tail")
    artifact = artifacts.put(diff_text, ".compare.diff") if truncated else None
    return ReadResult(
        id="read", kind="compare", label=req.label, status="truncated" if truncated else "ok",
        body=body, bytes_total=full_bytes, bytes_shown=len(body.encode("utf-8", errors="replace")),
        truncated=truncated, artifact=artifact,
        message="; ".join(m for m in (
            f"comparison truncated at {format_bytes(cap)}; artifact kept" if truncated else None,
            NATIVE_READER_NOTE if native else None,
        ) if m) or None,
        meta={"children": [n for n, _ in loaded], "identical": len(loaded) == 2 and loaded[0][1] == loaded[1][1]},
    )


# ---------------------------------------------------------------------------
# Survey
# ---------------------------------------------------------------------------
_RUN_STEP = re.compile(r"^(\s*)(?:-\s+)?run:\s*(.*)$")
_MAKE_TARGET = re.compile(
    r"^([A-Za-z0-9_][A-Za-z0-9_.-]*(?:[ \t]+[A-Za-z0-9_][A-Za-z0-9_.-]*)*)[ \t]*::?(?![=:])"
)


def _cut_command(text: str) -> str:
    return text if len(text) <= 160 else text[:157] + "..."


class _SourceNotRead(Exception):
    """A command source exists but was not read; the message says why."""


def _read_source(path: Path) -> str | None:
    """Return the text of `path`, or None when absent; raise _SourceNotRead when present but unread or its presence cannot be checked."""
    try:
        if not path.is_file():
            return None
        if path.stat().st_size > 1024 * 1024:
            raise _SourceNotRead("over 1 MB")
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise _SourceNotRead("unreadable") from exc


def _workflow_steps(text: str) -> list[str]:
    lines = text.splitlines()
    steps: list[str] = []
    i = 0
    while i < len(lines):
        m = _RUN_STEP.match(lines[i])
        i += 1
        if not m:
            continue
        column = lines[i - 1].index("run:")
        value = m.group(2).strip()
        if value[:1] in ("|", ">"):
            block: list[str] = []
            while i < len(lines):
                line = lines[i]
                if line.strip() and len(line) - len(line.lstrip()) <= column:
                    break
                if line.strip():
                    block.append(line.strip())
                i += 1
            if not block:
                continue
            if value[0] == "|":
                command = block[0] + (f" (+{len(block) - 1} more lines)" if len(block) > 1 else "")
            else:
                command = " ".join(block)
        else:
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if not value:
                continue
            command = value
        steps.append(_cut_command(command))
    return list(dict.fromkeys(steps))


def _survey_commands(root_p: Path) -> list[str]:
    rows: list[str] = []
    workflows = root_p / ".github" / "workflows"
    try:
        names = sorted(
            (p.name for p in workflows.iterdir() if p.suffix in (".yml", ".yaml")),
        ) if workflows.is_dir() else []
    except OSError:
        names = []
        rows.append("  .github/workflows: not read (unreadable)")
    for name in names[:5]:
        try:
            text = _read_source(workflows / name)
        except _SourceNotRead as exc:
            rows.append(f"  .github/workflows/{name}: steps not read ({exc})")
            continue
        steps = _workflow_steps(text) if text is not None else []
        if not steps:
            continue
        rows.append(f"  .github/workflows/{name}:")
        rows.extend(f"    {s}" for s in steps[:8])
        if len(steps) > 8:
            rows.append(f"    +{len(steps) - 8} more")
    if len(names) > 5:
        rows.append(f"  +{len(names) - 5} more workflow file(s)")

    for make_name in ("Makefile", "makefile", "GNUmakefile"):
        try:
            text = _read_source(root_p / make_name)
        except _SourceNotRead as exc:
            rows.append(f"  {make_name}: targets not read ({exc})")
            break
        if text is None:
            continue
        targets: list[str] = []
        for line in text.splitlines():
            if not line or line[0] in " \t":
                continue
            m = _MAKE_TARGET.match(line)
            if m:
                targets.extend(m.group(1).split())
        targets = list(dict.fromkeys(targets))
        if targets:
            shown = ", ".join(f"make {t}" for t in targets[:15])
            more = f", +{len(targets) - 15} more" if len(targets) > 15 else ""
            rows.append(f"  {make_name}: {shown}{more}")
        break

    try:
        text = _read_source(root_p / "package.json")
    except _SourceNotRead as exc:
        text = None
        rows.append(f"  package.json: scripts not read ({exc})")
    if text is not None:
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            rows.append("  package.json: scripts not read (invalid JSON)")
        else:
            scripts = data.get("scripts")
            items = [(k, v) for k, v in scripts.items() if isinstance(v, str)] if isinstance(scripts, dict) else []
            if items:
                rows.append("  package.json scripts:")
                rows.extend(f"    {k}: {_cut_command(v)}" for k, v in items[:15])
                if len(items) > 15:
                    rows.append(f"    +{len(items) - 15} more")
    if rows:
        rows.insert(0, "Commands (CI workflow steps, Makefile targets, package.json scripts):")
    return rows


def survey(
    root: str | Path,
    *,
    focus: list[str] | None = None,
    max_files: int = 2000,
    artifacts: ArtifactStore | None = None,
    max_bytes: int = 32 * 1024,
) -> Report:
    root_p = Path(root).resolve()
    report = Report(tool="batch_read", mode="survey", cwd=str(root_p))
    info = workspace_info(root_p)
    report.workspace = info

    files: list[Path] = []
    truncated_walk = False
    used_git_ls = False
    git_top_dirs: set[str] = set()
    git_top_files: set[str] = set()
    dir_counts: dict[str, int] = {}  # folder -> files anywhere under it
    dir_files: dict[str, int] = {}  # folder -> files directly in it
    dir_kids: dict[str, set[str]] = {}  # folder -> its folders

    def count_folders(rel_path: str) -> None:
        parts_f = rel_path.split("/")
        for depth in range(1, len(parts_f)):
            folder = "/".join(parts_f[:depth])
            dir_counts[folder] = dir_counts.get(folder, 0) + 1
            if depth > 1:
                dir_kids.setdefault("/".join(parts_f[:depth - 1]), set()).add(folder)
        if len(parts_f) > 1:
            parent = "/".join(parts_f[:-1])
            dir_files[parent] = dir_files.get(parent, 0) + 1

    def chain(folder: str) -> str:
        """A folder holding only one folder is shown with it: src/main/java as one row."""
        while not dir_files.get(folder) and len(dir_kids.get(folder, ())) == 1:
            folder = next(iter(dir_kids[folder]))
        return folder

    if info.git_root:
        code, out, _ = _git(root_p, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"])
        if code == 0:
            used_git_ls = True
            for raw_rel in out.split("\0"):
                if not raw_rel:
                    continue
                # Collect every top-level entry before the max_files cap so the listing stays
                # complete even when the walk is truncated.
                first, sep, _ = raw_rel.partition("/")
                if sep:
                    git_top_dirs.add(first + "/")
                else:
                    git_top_files.add(first)
                count_folders(raw_rel.replace("\\", "/"))
                if len(files) >= max_files:
                    truncated_walk = True
                    continue
                p = root_p / raw_rel
                files.append(p)

    if not used_git_ls:
        for dirpath, dirnames, filenames in os.walk(root_p):
            dirnames[:] = sorted(d for d in dirnames if not _skipped_dir(d))
            for name in sorted(filenames):
                files.append(Path(dirpath) / name)
                if len(files) >= max_files:
                    truncated_walk = True
                    break
            if truncated_walk:
                break
        for walked in files:
            count_folders(relative_display(root_p, walked))

    total_size = 0
    for path in files:
        try:
            total_size += path.stat().st_size
        except OSError:
            continue

    # Top-level entries come from the same file list as every other section, so gitignored
    # folders (build output, scratch, caches) cannot crowd real ones out of the capped list.
    if used_git_ls:
        top_dirs = sorted(git_top_dirs, key=str.lower)[:12]
        top_files = sorted(git_top_files, key=str.lower)[:15]
    else:
        top_level = sorted(root_p.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        top_dirs = [p.name + "/" for p in top_level
                    if p.is_dir() and not _skipped_dir(p.name)][:12]
        top_files = [p.name for p in top_level if p.is_file()][:15]

    focus_matches: list[Path] = []
    if focus:
        for path in files:
            rel = relative_display(root_p, path).lower()
            if any(fnmatch.fnmatch(rel, f.lower()) or f.lower() in rel for f in focus):
                focus_matches.append(path)

    changed: list[str] = []
    code, out, _ = _git(root_p, ["--no-pager", "status", "--porcelain=v1", "-z", "--untracked-files=normal",
                                 "--", "."])
    if code == 0:
        changed = _status_rows(out, root_p, Path(info.git_root) if info.git_root else None)

    line_counts: dict[str, str] = {}  # changed path -> "+added -deleted" against HEAD
    added_total = deleted_total = 0
    if info.git_root and changed:
        code, out, _ = _git(root_p, ["--no-pager", "diff", "--numstat", "--relative", "HEAD", "--", "."])
        if code == 0:
            for row in out.splitlines():
                cells = row.split("\t")
                if len(cells) != 3:
                    continue
                if cells[0].isdigit() and cells[1].isdigit():
                    added_total += int(cells[0])
                    deleted_total += int(cells[1])
                    line_counts[cells[2]] = f"+{cells[0]} -{cells[1]}"
                else:
                    line_counts[cells[2]] = "binary"

    recent: list[str] = []
    code, out, _ = _git(root_p, ["--no-pager", "log", "--oneline", "-5"])
    if code == 0:
        recent = [line for line in out.splitlines() if line.strip()]

    hot: list[tuple[str, int]] = []
    counts: dict[str, int] = {}
    hubs: set[str] = set()
    groups: list[tuple[int, list[str]]] = []
    commit_log: list[tuple[str, list[str]]] = []  # ("<hash> <date> <subject>", files), newest first
    log_ran = False
    code, out, _ = _git(root_p, ["--no-pager", "log", "--format=%x00%h %ad %s", "--date=short", "--name-only",
                                 "--relative", "-n", "200"])
    if code == 0:
        log_ran = True
        commits: list[list[str]] = []
        for chunk in out.split("\0"):
            if not chunk.strip():
                continue
            head, _, listing = chunk.partition("\n")
            names = list(dict.fromkeys(
                line.strip() for line in listing.splitlines()
                if line.strip() and not line.strip().startswith("(")
            ))
            if names:
                commits.append(names)
                commit_log.append((head.strip(), names))
        pair_counts: dict[tuple[str, str], int] = {}
        for names in commits:
            for name in names:
                counts[name] = counts.get(name, 0) + 1
            if len(names) > 30:
                continue
            ordered = sorted(names)
            for i, left in enumerate(ordered):
                for right in ordered[i + 1:]:
                    pair_counts[(left, right)] = pair_counts.get((left, right), 0) + 1
        hot = sorted(counts.items(), key=lambda pair: pair[1], reverse=True)[:10]
        hubs, groups = _cochange_groups(commits, counts, pair_counts)

    if not info.git_root:
        report.unknowns.append("no git repository: commit history, diff stat, and ls-files unavailable")
    if truncated_walk:
        report.unknowns.append(f"repository walk capped at max_files={max_files}")

    parts = [f"# Survey: {root_p}"]
    ws = "no git repository"
    if info.git_root:
        flags = "dirty" if info.dirty else "clean"
        ws = f"{info.branch or '?'} @ {info.head or '?'} ({flags}, {info.changed_count or 0} changed)"
    parts.append(f"Workspace: {ws}")
    parts.append(f"Files walked: {len(files)}" + (" (capped)" if truncated_walk else "")
                 + f", total size {format_bytes(total_size)}")
    if report.unknowns:  # first, so a cut survey still says what it could not see
        parts.append("Unknowns: " + "; ".join(report.unknowns))
    top_folders = sorted((f for f in dir_counts if "/" not in f), key=lambda f: (-dir_counts[f], f))
    if top_folders:
        churn: dict[str, int] = {}
        for name, count in counts.items():
            for folder in top_folders:
                if name.startswith(folder + "/"):
                    churn[folder] = churn.get(folder, 0) + count
                    break
        parts.append("Tree (files per folder, depth 2; churn = file changes in the last 200 commits):")
        shown_top: list[str] = []
        for folder in top_folders[:20]:
            label = chain(folder)
            shown_top.append(label)
            parts.append(f"  {label}/ {dir_counts[folder]}" + (f", churn {churn[folder]}" if churn.get(folder) else ""))
            kids = sorted(dir_kids.get(label, ()), key=lambda f: (-dir_counts[f], f))
            for kid in kids[:6]:
                parts.append(f"    {chain(kid)[len(label) + 1:]}/ {dir_counts[kid]}")
            if len(kids) > 6:
                parts.append(f"    +{len(kids) - 6} more folder(s)")
        if len(top_folders) > 20:
            parts.append(f"  +{len(top_folders) - 20} more folder(s)")
        parts.append('Zoom (batch_read): mode="survey" with cwd one of '
                     + json.dumps([str(root_p / label) for label in shown_top[:3]]))
    if top_files:
        parts.append("Top-level files: " + ", ".join(top_files))
    if files:
        by_ext: dict[str, int] = {}
        for path in files:
            ext = path.suffix.lower() or "(none)"
            by_ext[ext] = by_ext.get(ext, 0) + 1
        ranked_ext = sorted(by_ext.items(), key=lambda pair: (-pair[1], pair[0]))
        parts.append(("By extension (walked files only): " if truncated_walk else "By extension: ") + ", ".join(f"{ext} {n}" for ext, n in ranked_ext[:10])
                     + (f", +{len(ranked_ext) - 10} more" if len(ranked_ext) > 10 else ""))
    parts.extend(_survey_commands(root_p))
    if changed:
        totals = f" (+{added_total} -{deleted_total} vs HEAD)" if line_counts else ""
        parts.append(f"Changed files: {len(changed)}{totals}")
        for row in changed[:15]:
            counted = line_counts.get(row.split(None, 1)[-1])
            parts.append(f"  {row} {counted}" if counted else f"  {row}")
        if len(changed) > 15:
            parts.append(f"  ... {len(changed) - 15} more")
    if recent:
        parts.append("Recent commits:")
        parts.extend(f"  {row}" for row in recent)
    if hot:
        parts.append("Hot spots (last 200 commits; hub = in a quarter or more of them):")
        parts.extend(f"  {count:3d}x {path}" + (" (hub)" if path in hubs else "") for path, count in hot)
    if groups:
        parts.append("Co-change groups (files usually committed together; hubs left out):")
        for together, members in groups:
            shown = members[:5] + ([f"+{len(members) - 5} more"] if len(members) > 5 else [])
            parts.append(f"  {together} commits together: " + ", ".join(shown))
    if focus:
        changed_paths = {row.split(None, 1)[-1] for row in changed}
        parts.append(f"Focus {focus}: {len(focus_matches)} match(es)")
        for p in focus_matches[:25]:
            rel = relative_display(root_p, p)
            parts.append(f"  {rel} (changed)" if rel in changed_paths else f"  {rel}")
        if len(focus_matches) > 25:
            parts.append(f"  ... {len(focus_matches) - 25} more")
        if focus_matches and log_ran:
            matched = {relative_display(root_p, p) for p in focus_matches}
            parts.extend(_focus_history(matched, commit_log, hubs, [relative_display(root_p, p) for p in files]))

    text = "\n".join(parts)
    body, truncated, full_bytes = truncate_text(text, max_bytes, style="head")
    if truncated:
        body += f"\n[... survey truncated at {format_bytes(max_bytes)}]"
        if artifacts is not None:
            report.artifacts.append(artifacts.put(text, ".survey.md"))
    report.body = body
    report.budget_bytes = max_bytes
    report.used_bytes = len(body.encode("utf-8", errors="replace"))
    report.budget_tokens = estimate_tokens(body)
    report.coverage = Coverage(
        requested=1, read=1, ok=1, bytes_total=full_bytes, bytes_shown=report.used_bytes,
        truncated=1 if truncated else 0,
    )
    report.summary = {
        "files": len(files), "size": total_size,
        "changed": len(changed),
        "focus_matches": len(focus_matches), "truncated": truncated,
        "git_root": info.git_root,
    }
    return report


_TEST_FOLDERS = {"test", "tests", "spec", "specs", "__tests__"}


def _test_like(path: str) -> bool:
    *folders, name = path.split("/")
    if any(folder in _TEST_FOLDERS for folder in folders):
        return True
    stem = Path(name).stem
    return name.startswith("test_") or stem.endswith(("_test", ".test", ".spec"))


def _base_stem(path: str) -> str:
    stem = Path(path.rsplit("/", 1)[-1]).stem
    if stem.startswith("test_"):
        stem = stem[len("test_"):]
    for suffix in ("_test", ".test", ".spec"):
        if stem.endswith(suffix):
            stem = stem[:-len(suffix)]
            break
    return stem.lower()


def _focus_history(
    matched: set[str], commit_log: list[tuple[str, list[str]]], hubs: set[str], walked: list[str],
) -> list[str]:
    """Recent commits, co-changed files and related tests for the focus matches, from the survey's
    own newest-200 log (the same window and ranking as ``git:cochange``)."""
    touching = [(head, names) for head, names in commit_log if matched.intersection(names)]
    if not touching:
        return ["Focus history: no commit in the newest 200 touches a match"]
    rows = ["Focus recent commits (newest 5 touching a match):"]
    rows.extend(f"  {head}" for head, _ in touching[:5])
    together: dict[str, int] = {}
    for _, names in touching:
        for name in names:
            if name not in matched:
                together[name] = together.get(name, 0) + 1
    ranked = sorted(together.items(), key=lambda pair: (-pair[1], pair[0]))
    if ranked:
        rows.append("Focus co-change (files committed with a match; newest 200 commits):")
        rows.extend(f"  {count}x {name}" + (" (hub)" if name in hubs else "") for name, count in ranked[:10])
        if len(ranked) > 10:
            rows.append(f"  +{len(ranked) - 10} more")
    stems = {_base_stem(path) for path in matched if not _test_like(path)} - {""}
    tests = {name for name, _ in ranked if _test_like(name)}
    tests.update(path for path in walked if _test_like(path) and _base_stem(path) in stems)
    tests = sorted(tests - matched)
    if tests:
        rows.append("Focus related tests:")
        rows.extend(f"  {path}" for path in tests[:10])
        if len(tests) > 10:
            rows.append(f"  +{len(tests) - 10} more")
    return rows


HUB_SHARE = 0.25  # a file in this share of commits (or more) is a hub, not a co-change signal
GROUP_MIN_TOGETHER = 3
GROUP_MIN_JACCARD = 0.4


def _cochange_groups(
    commits: list[list[str]], counts: dict[str, int], pair_counts: dict[tuple[str, str], int],
) -> tuple[set[str], list[tuple[int, list[str]]]]:
    """Hubs, and groups of files that are mostly committed together.

    A pair joins a group when it was committed together at least GROUP_MIN_TOGETHER times and
    in at least GROUP_MIN_JACCARD of the commits touching either file; hubs (files in
    HUB_SHARE of all commits) pair with everything and are left out.  Groups are ranked by
    their strongest pair, members by how often each changed.
    """
    floor = max(5, int(len(commits) * HUB_SHARE + 0.999))
    hubs = {name for name, count in counts.items() if count >= floor}
    parent: dict[str, str] = {}

    def find(name: str) -> str:
        while parent.setdefault(name, name) != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    edges = [
        (left, right, together) for (left, right), together in pair_counts.items()
        if together >= GROUP_MIN_TOGETHER and left not in hubs and right not in hubs
        and together / (counts[left] + counts[right] - together) >= GROUP_MIN_JACCARD
    ]
    for left, right, _ in edges:
        a, b = find(left), find(right)
        if a != b:
            parent[a] = b
    strongest: dict[str, int] = {}
    for left, _, together in edges:
        root = find(left)
        strongest[root] = max(strongest.get(root, 0), together)
    members: dict[str, list[str]] = {}
    for name in parent:
        members.setdefault(find(name), []).append(name)
    ranked = [
        (strongest.get(root, 0), sorted(names, key=lambda n: (-counts.get(n, 0), n)))
        for root, names in members.items() if len(names) > 1
    ]
    ranked.sort(key=lambda pair: (-pair[0], pair[1][0]))
    return hubs, ranked[:4]


def collect_coverage(requested: int, results: list[ReadResult]) -> Coverage:
    coverage = Coverage(requested=requested, read=len(results))
    for result in results:
        if result.status == "ok":
            coverage.ok += 1
        elif result.status in ("truncated", "lossy"):
            coverage.ok += 1
            coverage.truncated += 1 if result.truncated else 0
            coverage.lossy += 1 if result.status == "lossy" else 0
        elif result.status == "missing":
            coverage.missing += 1
        elif result.status == "skipped":
            coverage.skipped += 1
        elif result.status == "binary":
            coverage.binary += 1
        elif result.status == "stale":
            coverage.stale += 1
        elif result.status == "unchanged":
            coverage.unchanged += 1
        elif result.status == "no_match":
            coverage.no_match += 1
        elif result.status == "deferred":
            coverage.deferred += 1
        else:
            coverage.failed += 1
        coverage.bytes_total += result.bytes_total or 0
        coverage.bytes_shown += result.bytes_shown
    return coverage
