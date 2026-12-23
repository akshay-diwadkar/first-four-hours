"""Report how often batch-ops causes follow-up requests, from a project's Claude Code transcripts.

Read locally, print aggregates only: no transcript text, path, command, or prompt appears in the
output. The patterns below match what the batch-ops server and guard print, so a wording change
there must fail a test (tests/skills/provision/test_batch_ops.py) instead of reporting zero.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NoReturn

PREFIX = "mcp__batch-ops__"
TOOLS = ("batch_read", "batch_run", "batch_edit")
SKILL_PREFIX = "batch-ops:"
SKILL_NAME = re.compile(r"[A-Za-z0-9._-]+")
DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")
ITEM_HEAD = re.compile(r"^\[[A-Za-z]+\d+\] ")
RUN_LABEL = re.compile(r"\d+ms \S+ - (\S+)$")
OUTLINE_QUOTE = re.compile(r'"([^"]+?):1-\d+"')
TRIM_MARKER = re.compile(r'^\[\.\.\. \d+ earlier lines of passing output omitted: "artifact:([^":]+)(?::\d+-\d+)?"\]')
GREP_HEADER = re.compile(r"^=== (.+) \(\d+(?: of \d+)?\) ===$")
RANGE_TAIL = re.compile(r":\d+(?:-\d+)?$")
SPEC_PART = re.compile(r"@(outline|block|context|target)(?=$|:)")
LABEL_HEAD = re.compile(r"^\s*@[^\s:]+:\s*")
CITES_SPEC = re.compile(r"@cites(?::\d+)?$")
OTHER_SPECS = ("grep:", "glob:", "git:", "artifact:")
# What a batch_read item prints about the lines it shows.
READ_HEAD = re.compile(r"\((?:lines (\d+)-(\d+), )?(\d+) of (\d+) line\(s\)(?:, file [^()]*)?\)$")
CUT_MARKER = re.compile(r"^\[\.\.\. truncated: showed lines (\d+)-(\d+) of \d+;")
ROW_NUMBER = re.compile(r"^(\d+): ")
MATCH_NUMBER = re.compile(r"^(\d+)[:-] ")
SLICE_JOIN = " ||| "
READ_FEATURES = (
    "grep", "grep with blocks", "grep with context", "each", "label", "since", "compare", "survey mode",
    "@outline", "@block", "@context", "@target", "@cites", "git", "git:cochange", "artifact:", "budget", "no cwd",
)
RUN_FEATURES = ("slices", "label", "argv", "parallel", "fail_fast", "dry_run", "timeout", "no cwd")
EDIT_FEATURES = (
    "verify", "range edits", "replace as parts", "replace_all", "new_files", "manifest", "dry_run",
    "rollback_on_failure", "no cwd",
)
FEATURES = {"batch_read": READ_FEATURES, "batch_run": RUN_FEATURES, "batch_edit": EDIT_FEATURES}
ROLES = ("main", "subagent")


@dataclass
class Call:
    raw: str
    tool: str | None  # batch_read, batch_run or batch_edit; None for any other tool
    data: dict[str, Any]
    refused: bool = False
    outlines: list[str] = field(default_factory=list)  # files named by outline-only items
    trimmed: list[tuple[str, str | None]] = field(default_factory=list)  # artifact name, label
    grep_files: set[str] = field(default_factory=set)
    reads: list[tuple[str, set[int]]] = field(default_factory=list)  # file version, lines an item showed


@dataclass
class Request:
    id: str = ""
    usage: dict[str, Any] | None = None
    calls: list[Call] = field(default_factory=list)

    @property
    def cost(self) -> float:
        return request_cost(self.usage)


@dataclass
class Item:
    head: str
    pre: list[str] = field(default_factory=list)  # lines before the first fenced body
    bodies: list[tuple[str, list[str]]] = field(default_factory=list)  # label line, fenced lines


@dataclass
class Role:
    sessions: int = 0
    requests: int = 0
    cost: float = 0.0
    counts: Counter[str] = field(default_factory=Counter)
    costs: defaultdict[str, float] = field(default_factory=lambda: defaultdict(float))
    calls: Counter[str] = field(default_factory=Counter)
    uses: Counter[tuple[str, str]] = field(default_factory=Counter)
    skills: Counter[str] = field(default_factory=Counter)
    skill_sessions: Counter[str] = field(default_factory=Counter)
    charged: defaultdict[str, set[str]] = field(default_factory=lambda: defaultdict(set))  # follow-up cost taken, by request id


def request_cost(usage: dict[str, Any] | None) -> float:
    """Input + 1.25 x 5-minute cache writes + 2 x 1-hour writes + 0.1 x cache reads + 5 x output."""
    if not usage:
        return 0.0

    def num(value: object) -> float:
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0

    split = usage.get("cache_creation")
    if isinstance(split, dict) and any(k in split for k in ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")):
        creation = 1.25 * num(split.get("ephemeral_5m_input_tokens")) + 2 * num(split.get("ephemeral_1h_input_tokens"))
    else:
        creation = 1.25 * num(usage.get("cache_creation_input_tokens"))
    return (num(usage.get("input_tokens")) + creation + 0.1 * num(usage.get("cache_read_input_tokens"))
            + 5 * num(usage.get("output_tokens")))


def parse_time(text: str) -> datetime:
    value = datetime.fromisoformat(text.strip())
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def base_name(path: str) -> str:
    return re.split(r"[\\/]", path)[-1]


def specs_of(data: dict[str, Any]) -> list[Any]:
    specs = data.get("specs")
    return specs if isinstance(specs, list) else []


def spec_text(spec: Any) -> str | None:
    """The string a spec reads: itself, or a path object's path."""
    if isinstance(spec, dict):
        spec = spec.get("path")
    return spec.split(SLICE_JOIN)[0].strip() if isinstance(spec, str) else None


def is_cites(spec: Any) -> bool:
    """Whether a spec reads what a document cites: PATH@cites, PATH@cites:N or {"path": PATH, "mode": "cites"}."""
    if isinstance(spec, dict):
        return spec.get("mode") == "cites" and isinstance(spec.get("path"), str)
    text = spec_text(spec)
    return text is not None and not text.startswith(OTHER_SPECS) and CITES_SPEC.search(text) is not None


def spec_path(spec: Any) -> str | None:
    """The file a path spec names, without its range or @ part, or None for any other spec. A cites read
    is no read of its document."""
    text = spec_text(spec)
    if not text or text.startswith(OTHER_SPECS) or is_cites(spec):
        return None
    part = SPEC_PART.search(text)
    if part:
        text = text[:part.start()]
    return RANGE_TAIL.sub("", text) or None


def artifact_refs(spec: Any) -> set[str]:
    """The artifacts a spec names: itself, a path object's path, or the paths a grep searches."""
    paths = spec.get("paths") if isinstance(spec, dict) else None
    if isinstance(spec, str) and spec.strip().startswith("grep:"):
        paths = spec.rpartition(" in ")[2].split()  # "grep:RE in PATH [PATH..]"
    texts = [spec_text(s) for s in [spec, *(paths if isinstance(paths, list) else [])]]
    return {ref for text in texts if text and text.startswith("artifact:")
            if (ref := RANGE_TAIL.sub("", text[len("artifact:"):].strip()))}


def has_grep(data: dict[str, Any]) -> bool:
    return any(isinstance(s, dict) and "grep" in s or isinstance(s, str) and s.strip().startswith("grep:")
               for s in specs_of(data))


def command_key(entry: Any) -> tuple[Any, ...] | None:
    """Equal for commands that match after dropping a leading @label: and any ||| slices."""
    if isinstance(entry, dict):
        argv = entry.get("argv")
        if isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv):
            return ("argv", *argv)
        entry = entry.get("cmd")
    if not isinstance(entry, str):
        return None
    text = LABEL_HEAD.sub("", entry).split(SLICE_JOIN)[0].strip()
    return ("cmd", text) if text else None


def commands_of(data: dict[str, Any]) -> list[Any]:
    commands = data.get("commands")
    return commands if isinstance(commands, list) else []


def split_items(text: str) -> list[Item]:
    """Split a batch_read or batch_run report into its `[ID] status ...` items and their fenced bodies."""
    items: list[Item] = []
    lines = text.replace("\r", "").split("\n")
    current: Item | None = None
    last = ""
    inside = False
    for index, line in enumerate(lines):
        if inside:
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if line == "~~~" and (not following or following.startswith(" ") or ITEM_HEAD.match(following)):
                inside = False
            elif current is not None:
                current.bodies[-1][1].append(line)
        elif ITEM_HEAD.match(line):
            current = Item(line)
            items.append(current)
            last = ""
        elif current is not None:
            if line == "~~~":
                inside = True
                current.bodies.append((last, []))
            else:
                if line.strip():
                    last = line.strip()
                if not current.bodies:
                    current.pre.append(line)
    return items


def scan_read(text: str, grepped: bool) -> tuple[list[str], set[str]]:
    """Files of the outline-only items, and the files with grep headers when the call grepped."""
    outlines: list[str] = []
    files: set[str] = set()
    for item in split_items(text):
        pre = "\n".join(item.pre)
        quoted = OUTLINE_QUOTE.search(pre)
        if "outline only:" in pre and quoted:
            outlines.append(base_name(quoted.group(1)))
        if grepped:
            for _, body in item.bodies:
                for line in body:
                    header = GREP_HEADER.match(line)
                    if header:
                        files.add(base_name(header.group(1)))
    return outlines, files


def shown_lines(item: Item) -> tuple[str, set[int]] | None:
    """The file version a batch_read item shows and the line numbers it shows of it, or None when it is no read
    of a file's lines. A row's own number is trusted only where the head cannot give the lines."""
    words = item.head.split()
    status = words[1] if len(words) > 1 else ""
    sha = next((line[len("  sha: "):].strip() for line in item.pre if line.startswith("  sha: ")), "")
    if status not in ("ok", "truncated", "lossy") or not sha or any("outline only:" in line for line in item.pre):
        return None
    head = READ_HEAD.search(item.head)
    rows = item.bodies[0][1] if item.bodies else []
    end = len(rows)
    span: tuple[int, int] | None = None
    if status == "truncated":
        for index, row in enumerate(rows):
            marker = CUT_MARKER.match(row)
            if marker:
                span, end = (int(marker.group(1)), int(marker.group(2))), index
    if span is None and head and head.group(1):
        span = (int(head.group(1)), int(head.group(2)))
    lines: set[int] = set()
    if span and head:
        first, last = span[0], min(span[1], int(head.group(4)))
        if int(head.group(3)) == last - first + 1:
            lines = set(range(first, last + 1))
        else:  # gaps or another order: a numbered row sets the position, each other row follows the one above
            at: int | None = None
            for row in rows[:end]:
                number = ROW_NUMBER.match(row)
                at = int(number.group(1)) if number else (None if at is None else at + 1)
                if at is not None:
                    lines.add(at)
    elif any(line.startswith("  matches: ") for line in item.pre):
        lines = {int(number.group(1)) for row in rows if (number := MATCH_NUMBER.match(row))}
    elif head and head.group(3) == head.group(4):
        lines = set(range(1, int(head.group(4)) + 1))
    return (sha, lines) if lines else None


def scan_run(text: str) -> list[tuple[str, str | None]]:
    """Artifact name and label of every command whose passing stdout was trimmed."""
    found: list[tuple[str, str | None]] = []
    for item in split_items(text):
        label = RUN_LABEL.search(item.head)
        for kind, body in item.bodies:
            marker = TRIM_MARKER.match(body[0]) if kind == "stdout:" and body else None
            if marker:
                found.append((marker.group(1), label.group(1) if label else None))
    return found


def result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def attach_result(call: Call, block: dict[str, Any]) -> None:
    text = result_text(block.get("content"))
    call.refused = (block.get("is_error") is True and text.startswith(f"PreToolUse:{call.raw} hook error: ")
                    and "goes through mcp__batch-ops__" in text)
    if call.tool == "batch_read":
        call.outlines, call.grep_files = scan_read(text, has_grep(call.data))
        call.reads = [shown for item in split_items(text) if (shown := shown_lines(item))]
    elif call.tool == "batch_run":
        call.trimmed = scan_run(text)


def make_call(block: dict[str, Any]) -> Call:
    raw = block.get("name")
    raw = raw if isinstance(raw, str) else ""
    data = block.get("input")
    short = raw[len(PREFIX):] if raw.startswith(PREFIX) else ""
    return Call(raw, short if short in TOOLS else None, data if isinstance(data, dict) else {})


def read_session(path: Path, since: datetime, until: datetime) -> tuple[list[Request], bool]:
    """The requests of a transcript's in-range records, and whether any of them mentions batch-ops."""
    requests: dict[str, Request] = {}
    calls: dict[str, Call] = {}
    mentioned = False
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                    stamp = parse_time(record["timestamp"])
                except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                    continue
                if not isinstance(record, dict) or not since <= stamp < until:
                    continue
                mentioned = mentioned or PREFIX in line
                message = record.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                if not isinstance(message, dict) or not isinstance(content, list):
                    continue
                if (record.get("type") or message.get("role")) == "assistant":
                    message_id = message.get("id")
                    if not isinstance(message_id, str) or not message_id:
                        continue
                    request = requests.setdefault(message_id, Request(message_id))
                    if isinstance(message.get("usage"), dict):
                        request.usage = message["usage"]
                    for block in content:
                        call_id = block.get("id") if isinstance(block, dict) else None
                        if isinstance(call_id, str) and block.get("type") == "tool_use" and call_id not in calls:
                            calls[call_id] = make_call(block)
                            request.calls.append(calls[call_id])
                else:
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "tool_result":
                            call_id = block.get("tool_use_id")
                            call = calls.get(call_id) if isinstance(call_id, str) else None
                            if call is not None:
                                attach_result(call, block)
    except OSError:
        pass
    return list(requests.values()), mentioned


def used(value: Any) -> bool:
    return bool(value)


def read_features(data: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    if data.get("mode") == "survey":
        found.add("survey mode")
    if used(data.get("budget")):
        found.add("budget")
    for spec in specs_of(data):
        if is_cites(spec):
            found.add("@cites")
        if isinstance(spec, dict):
            if "grep" in spec:
                found.add("grep")
                if used(spec.get("blocks")):
                    found.add("grep with blocks")
                if used(spec.get("context")):
                    found.add("grep with context")
            found.update(name for name in ("each", "label", "since", "compare") if used(spec.get(name)))
            if "git" in spec:
                found.add("git")
                if spec.get("git") == "cochange":
                    found.add("git:cochange")
        text = spec_text(spec)
        if text is None:
            continue
        if text.startswith("grep:"):
            found.add("grep")
        elif text.startswith("git:"):
            found.add("git")
            if text.startswith("git:cochange"):
                found.add("git:cochange")
        elif text.startswith("artifact:"):
            found.add("artifact:")
        elif not text.startswith(OTHER_SPECS):
            part = SPEC_PART.search(text)
            if part:
                found.add("@" + part.group(1))
    return found


def run_features(data: dict[str, Any]) -> set[str]:
    found = {name for name in ("parallel", "fail_fast", "dry_run", "timeout") if used(data.get(name))}
    for entry in commands_of(data):
        text = entry.get("cmd") if isinstance(entry, dict) else entry
        if isinstance(entry, dict):
            if isinstance(entry.get("argv"), list):
                found.add("argv")
            if used(entry.get("slices")):
                found.add("slices")
            if used(entry.get("label")):
                found.add("label")
            if used(entry.get("timeout")):
                found.add("timeout")
        if isinstance(text, str):
            if SLICE_JOIN in text:
                found.add("slices")
            if LABEL_HEAD.match(text):
                found.add("label")
    return found


def edit_features(data: dict[str, Any]) -> set[str]:
    found = {name for name in ("verify", "new_files", "manifest", "dry_run", "rollback_on_failure")
             if used(data.get(name))}
    edits = data.get("edits")
    for edit in edits if isinstance(edits, list) else []:
        if isinstance(edit, dict):
            if "range" in edit:
                found.add("range edits")
            if isinstance(edit.get("replace"), list):
                found.add("replace as parts")
            if used(edit.get("replace_all")):
                found.add("replace_all")
    return found


def features_of(call: Call) -> set[str]:
    if call.tool == "batch_read":
        found = read_features(call.data)
    elif call.tool == "batch_run":
        found = run_features(call.data)
    elif call.tool == "batch_edit":
        found = edit_features(call.data)
    else:
        return set()
    cwd = call.data.get("cwd")
    if cwd is None or isinstance(cwd, str) and not cwd.strip():
        found.add("no cwd")
    return found


def names_batch_ops(call: Call) -> bool:
    query = call.data.get("query")
    return isinstance(query, str) and ("batch-" in query or "batch_" in query)


def add_session(role: Role, requests: list[Request], fresh: set[str]) -> None:
    """Fold one counted session or subagent run into its role's figures.

    Only the requests whose ids are in `fresh` count; the others are copies of requests already counted,
    kept so that a follow-up window still runs over the transcript's full order."""
    role.sessions += 1
    count = len(requests)
    reads = [{base_name(p) for c in r.calls if c.tool == "batch_read" for s in specs_of(c.data)
              if (p := spec_path(s))} for r in requests]
    refs = [{ref for c in r.calls if c.tool == "batch_read" for s in specs_of(c.data) for ref in artifact_refs(s)}
            for r in requests]
    reruns = [{cmd for c in r.calls if c.tool == "batch_run" for e in commands_of(c.data) if (cmd := command_key(e))}
              for r in requests]
    followed: dict[str, set[int]] = {"outline": set(), "trimmed": set(), "grep": set()}
    loaded: set[str] = set()
    shown: defaultdict[str, set[int]] = defaultdict(set)  # lines this transcript has shown, by file version
    for index, request in enumerate(requests):
        repeating = False
        for sha, lines in (read for call in request.calls for read in call.reads):
            if request.id in fresh:
                role.counts["reads_total"] += 1
                if not lines.isdisjoint(shown[sha]):
                    role.counts["reads_repeated"] += 1
                    repeating = True
            shown[sha] |= lines
        if request.id not in fresh:
            continue
        if repeating:
            role.costs["reads_repeated"] += request.cost
        role.requests += 1
        role.cost += request.cost
        calls = request.calls
        if calls and all(c.raw == "ToolSearch" and names_batch_ops(c) for c in calls):
            role.counts["schema"] += 1
            role.costs["schema"] += request.cost
        if calls and all(c.refused for c in calls):
            role.counts["refusal"] += 1
            role.costs["refusal"] += request.cost
        grep_files: set[str] = set()
        for call in calls:
            if call.tool:
                role.calls[call.tool] += 1
                for feature in features_of(call):
                    role.uses[(call.tool, feature)] += 1
            skill = call.data.get("skill")
            if call.raw == "Skill" and isinstance(skill, str) and skill.startswith(SKILL_PREFIX):
                rest = skill[len(SKILL_PREFIX):]
                name = skill if SKILL_NAME.fullmatch(rest) else "other"
                role.skills[name] += 1
                loaded.add(name)
            for file in call.outlines:
                role.counts["outline_shown"] += 1
                later = next((j for j in range(index + 1, min(index + 3, count)) if file in reads[j]), None)
                if later is not None:
                    role.counts["outline_followed"] += 1
                    followed["outline"].add(later)
            keys = {cmd for e in commands_of(call.data) if (cmd := command_key(e))} if call.tool == "batch_run" else set()
            for name, label in call.trimmed:
                role.counts["trimmed_total"] += 1
                later = next((j for j in range(index + 1, min(index + 4, count))
                              if {name, name.split(".")[0], label} & refs[j] or keys & reruns[j]), None)
                if later is not None:
                    role.counts["trimmed_followed"] += 1
                    followed["trimmed"].add(later)
            grep_files |= call.grep_files
        if grep_files:
            role.counts["grep_total"] += 1
            if index + 1 < count and grep_files & reads[index + 1]:
                role.counts["grep_followed"] += 1
                followed["grep"].add(index + 1)
    for kind, figure in (("outline", "outline_followed"), ("trimmed", "trimmed_followed"), ("grep", "grep_followed")):
        for j in sorted(followed[kind]):
            if requests[j].id not in role.charged[kind]:
                role.charged[kind].add(requests[j].id)
                role.costs[figure] += requests[j].cost
    role.skill_sessions.update(loaded)


def report_role(role: Role, title: str) -> list[str]:
    out = [title]
    if not role.sessions:
        return out + ["  no counted sessions in this range"]
    requests = role.requests

    def rate(count: int) -> str:
        return f"{1000 * count / requests:.2f} per 1,000 requests" if requests else "0.00 per 1,000 requests"

    def share(cost: float) -> str:
        return f"{100 * cost / role.cost:.2f}% of cost" if role.cost else "0.00% of cost"

    def figure(label: str, key: str, cost: str, of: str = "") -> str:
        return f"  {label}: {role.counts[key]}{of}; {rate(role.counts[key])}; {share(role.costs[cost])}"

    out.append(f"  sessions: {role.sessions}; requests: {requests}")
    out.append(figure("schema loads", "schema", "schema"))
    out.append(figure("outlines read again", "outline_followed", "outline_followed",
                      f" of {role.counts['outline_shown']} shown"))
    out.append(figure("trimmed outputs followed up", "trimmed_followed", "trimmed_followed",
                      f" of {role.counts['trimmed_total']} trimmed"))
    out.append(figure("guard refusals", "refusal", "refusal"))
    out.append(figure("greps then read", "grep_followed", "grep_followed",
                      f" of {role.counts['grep_total']} grep requests"))
    out.append(figure("reads repeating lines", "reads_repeated", "reads_repeated",
                      f" of {role.counts['reads_total']} reads"))
    out.append("  feature use (share of that tool's calls):")
    for tool, features in FEATURES.items():
        calls = role.calls[tool]
        out.append(f"    {tool}: {calls} calls")
        for feature in features:
            uses = role.uses[(tool, feature)]
            out.append(f"      {feature}: {100 * uses / calls if calls else 0:.1f}% ({uses} of {calls})")
    if not role.skills:
        out.append("  batch-ops skills: none were loaded")
    for name in sorted(role.skills):
        out.append(f"  skill {name}: {role.skills[name]} loads; {rate(role.skills[name])}; "
                   f"{100 * role.skill_sessions[name] / role.sessions:.1f}% of sessions")
    return out


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        print(f"batch_ops_report: {message}", file=sys.stderr)
        raise SystemExit(2)


def bound(text: str) -> tuple[datetime, bool]:
    """A date or date and time, and whether it was a date alone."""
    try:
        return parse_time(text), bool(DATE_ONLY.fullmatch(text.strip()))
    except ValueError:
        raise argparse.ArgumentTypeError("not an ISO date or date and time") from None


def default_folder() -> Path:
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", os.getcwd())


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description="Count batch-ops follow-ups and feature use in Claude Code transcripts.")
    parser.add_argument("--since", required=True, type=bound, help="inclusive ISO date or date and time (UTC)")
    parser.add_argument("--until", required=True, type=bound,
                        help="exclusive ISO date and time; a date alone includes that whole day")
    parser.add_argument("--transcripts", type=Path, help="transcript folder (default: this directory's)")
    args = parser.parse_args(argv)
    since = args.since[0]
    until = args.until[0] + timedelta(days=1) if args.until[1] else args.until[0]
    if until <= since:
        print("batch_ops_report: --until must be after --since", file=sys.stderr)
        return 2
    folder = args.transcripts or default_folder()
    if not folder.is_dir():
        print("batch_ops_report: transcript folder not found; pass --transcripts FOLDER", file=sys.stderr)
        return 2
    sources = {
        "main": sorted(folder.glob("*.jsonl")),
        "subagent": sorted(folder.glob("*/subagents/**/*.jsonl")),
    }
    roles = {name: Role() for name in ROLES}
    qualified: dict[str, list[tuple[Path, list[Request]]]] = {name: [] for name in ROLES}
    for name, paths in sources.items():
        for path in paths:
            requests, mentioned = read_session(path, since, until)
            if mentioned:
                qualified[name].append((path, requests))
    # A resumed or forked session copies the requests before it into a new transcript. Each request counts once,
    # in the transcript with the most requests, main sessions before subagent runs, ties by path.
    counted: set[str] = set()
    for name in ROLES:
        for _, requests in sorted(qualified[name], key=lambda item: (-len(item[1]), item[0])):
            fresh = {r.id for r in requests} - counted
            if requests and not fresh:
                continue
            counted |= fresh
            add_session(roles[name], requests, fresh)
    if not any(role.sessions for role in roles.values()):
        print("No session in this range used batch-ops.")
        return 1
    lines = [
        "batch-ops transcript report",
        f"range: {since.isoformat()} to {until.isoformat()} (start inclusive, end exclusive)",
        "A cost share is the whole cost of the requests that followed up, an estimate of what they cost, "
        "not of what a fix would save.",
        "",
    ]
    lines += report_role(roles["main"], "main sessions") + [""]
    lines += report_role(roles["subagent"], "subagent runs")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
