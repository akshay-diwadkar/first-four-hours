from __future__ import annotations

import asyncio
import errno
import hashlib
import importlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tools.validation.git_test_support import seed_git

ROOT = Path(__file__).resolve().parents[3]
SERVER = ROOT / "skills" / "workbench" / "provision" / "assets" / "batch-ops" / "batch_ops_server.py"
GUARD = SERVER.parent / "batch_ops_guard.py"
ENVELOPE = "batch_ops/envelope"
REPORT = ROOT / "tools" / "batch_ops_report.py"
SYSTEM_TEMP = tempfile.gettempdir()  # before the test points tempfile at tmp_path
BR, BRUN, BEDIT = (f"mcp__batch-ops__{name}" for name in ("batch_read", "batch_run", "batch_edit"))
SCHEMA = {"query": "select:mcp__batch-ops__batch_read,mcp__batch-ops__batch_run"}


def _text(result) -> str:
    return "\n".join(c.text for c in result.content if getattr(c, "text", None))


def _items(result) -> list[dict]:
    return result.meta[ENVELOPE]["items"]


def _bodies(result) -> list[str]:
    return re.findall(r"(?ms)^~~~\n(.*?)\n~~~$", _text(result).replace("\r", ""))


class _Transcript:
    """A synthetic Claude Code transcript: one record per content block, results in a user record."""

    made = 0  # transcripts built so far: each gets its own ids, so only a deliberate copy of records shares them

    def __init__(self, day=5):
        _Transcript.made += 1
        self.serial = _Transcript.made
        self.day, self.records, self.requests, self.total, self.ticks = day, [], 0, 0, 0

    def ask(self, *calls, cost=100, at=None):
        """One request of `cost` that makes calls of (tool, input, result), a result being text or (text, is_error).

        Returns the records it wrote, which another transcript may copy."""
        start = len(self.records)
        self.requests += 1
        self.total += cost
        self.ticks += 1
        stamp = at or f"2026-12-{self.day:02d}T10:{self.ticks // 60:02d}:{self.ticks % 60:02d}.000Z"
        mid = f"msg_{self.serial}_{self.requests}"
        usage = {"input_tokens": cost, "output_tokens": 0}
        blocks = [{"type": "tool_use", "id": f"{mid}_{i}", "name": call[0], "input": call[1]}
                  for i, call in enumerate(calls)] or [{"type": "text", "text": "thinking"}]
        for block in blocks:
            self.records.append({"type": "assistant", "timestamp": stamp,
                                 "message": {"id": mid, "role": "assistant", "content": [block], "usage": usage}})
        answers = []
        for i, call in enumerate(calls):
            if len(call) > 2:
                text, error = (call[2], False) if isinstance(call[2], str) else call[2]
                answers.append({"type": "tool_result", "tool_use_id": f"{mid}_{i}", "is_error": error,
                                "content": [{"type": "text", "text": text}]})
        if answers:
            self.records.append({"type": "user", "timestamp": stamp, "message": {"role": "user", "content": answers}})
        return self.records[start:]

    def save(self, path, tail=""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in self.records) + tail, encoding="utf-8")


def _check_transcript_report(tmp_path, live, refusal_reason):
    """Run tools/batch_ops_report.py on synthetic transcripts built around what the server and guard really printed."""
    base = tmp_path / "transcripts"
    seen: list[str] = []
    day = ("--since", "2026-12-05", "--until", "2026-12-05")

    def run(*args, cwd=None, env=None):
        done = subprocess.run([sys.executable, str(REPORT), *args], capture_output=True, text=True,
                              encoding="utf-8", cwd=cwd or tmp_path, env=env, timeout=60)
        seen.append(done.stdout + done.stderr)
        return done

    def report(folder, *args):
        done = run("--transcripts", str(folder), *(args or day))
        assert done.returncode == 0 and not done.stderr, done.stderr
        main, _, subagents = done.stdout.partition("\nsubagent runs\n")
        return main.splitlines(), subagents.splitlines()

    def share(part, whole):
        return f"{100 * part / whole:.2f}% of cost"

    def rate(count, requests):
        return f"{1000 * count / requests:.2f} per 1,000 requests"

    # Main and subagent runs are reported apart, and a subagent transcript at any depth is read.
    loads = _Transcript()
    loads.ask(("ToolSearch", SCHEMA))
    loads.save(base / "roles" / "s1.jsonl")
    for name, count in (("a", 2), ("x/y/b", 1)):
        nested = _Transcript()
        for _ in range(count):
            nested.ask(("ToolSearch", SCHEMA))
        nested.save(base / "roles" / "s1" / "subagents" / f"{name}.jsonl")
    main, subagents = report(base / "roles")
    assert "  sessions: 1; requests: 1" in main and "  schema loads: 1; 1000.00 per 1,000 requests; 100.00% of cost" in main
    assert "  sessions: 2; requests: 3" in subagents and "  schema loads: 3; 1000.00 per 1,000 requests; 100.00% of cost" in subagents

    # A record is kept by its own timestamp: since is inclusive, a date-only until covers its day, a timed one does not.
    edges = _Transcript()
    for stamp in ("2026-12-01T23:59:59.000Z", "2026-12-02T00:00:00.000Z", "2026-12-03T23:59:59.000Z",
                  "2026-12-04T11:59:59.000Z", "2026-12-04T12:00:00.000Z"):
        edges.ask(("ToolSearch", SCHEMA), at=stamp)
    edges.save(base / "edges" / "s1.jsonl")
    main, subagents = report(base / "edges", "--since", "2026-12-02", "--until", "2026-12-03")
    assert "  sessions: 1; requests: 2" in main and "  schema loads: 2; 1000.00 per 1,000 requests; 100.00% of cost" in main
    assert "  no counted sessions in this range" in subagents
    main, _ = report(base / "edges", "--since", "2026-12-02", "--until", "2026-12-04T12:00:00Z")
    assert "  sessions: 1; requests: 3" in main and "  schema loads: 3; 1000.00 per 1,000 requests; 100.00% of cost" in main

    # One message id over two records is one request, priced from its last usage.
    final = {"input_tokens": 3, "cache_creation_input_tokens": 400, "output_tokens": 20, "cache_read_input_tokens": 1000,
             "cache_creation": {"ephemeral_5m_input_tokens": 100, "ephemeral_1h_input_tokens": 300}}
    priced = _Transcript()
    priced.ask(("ToolSearch", SCHEMA), cost=72)
    priced.records[:0] = [
        {"type": "assistant", "timestamp": "2026-12-05T09:00:00.000Z", "message": {
            "id": "split", "role": "assistant", "content": [{"type": "text", "text": "hm"}],
            "usage": {"input_tokens": 1, "output_tokens": 1}}},
        {"type": "assistant", "timestamp": "2026-12-05T09:00:01.000Z", "message": {
            "id": "split", "role": "assistant", "usage": final,
            "content": [{"type": "tool_use", "id": "split_0", "name": BR, "input": {"specs": ["a.txt"]}}]}},
    ]
    priced.save(base / "priced" / "s1.jsonl")
    main, _ = report(base / "priced")
    assert "  sessions: 1; requests: 2" in main
    assert "  schema loads: 1; 500.00 per 1,000 requests; 7.20% of cost" in main  # 3 + 125 + 600 + 100 + 100 of 1000

    # A guard refusal is a hook error saying so, on every call of its request; a quote of the reason is not one.
    assert "goes through mcp__batch-ops__" in refusal_reason
    refused = (f"PreToolUse:Read hook error: {refusal_reason}", True)
    guard_log = _Transcript()
    guard_log.ask(("ToolSearch", SCHEMA))
    guard_log.ask(("ToolSearch", SCHEMA), ("Read", {"file_path": "a.txt"}, "text"))
    guard_log.ask(("Read", {"file_path": "a.txt"}, refused))
    guard_log.ask(("Read", {"file_path": "a.txt"}, refused), ("Read", {"file_path": "b.txt"}, "text"))
    guard_log.ask((BRUN, {"commands": ["echo hi"]}, (f"# batch_run error build x\nfailed after: {refusal_reason}", True)))
    guard_log.ask(("Read", {"file_path": "a.txt"}, refused), ("Read", {"file_path": "b.txt"}, refused))
    guard_log.ask(("ToolSearch", {"query": "select:Other"}))
    guard_log.save(base / "guard" / "s1.jsonl")
    main, _ = report(base / "guard")
    assert f"  schema loads: 1; {rate(1, 7)}; {share(100, 700)}" in main
    assert f"  guard refusals: 2; {rate(2, 7)}; {share(200, 700)}" in main

    # Features are read from the parsed input, so a path that spells grep is not a grep and a string `specs` is no feature.
    features = _Transcript()
    features.ask((BR, {"specs": ["grep_notes.txt"]}))
    features.ask((BR, {"specs": ["grep:needle in src", "a.txt@outline"]}))
    features.ask((BR, {"specs": [{"grep": "x", "paths": ["."], "blocks": True, "context": 2},
                                 {"each": "l", "read": "@outline"}]}))
    features.ask((BR, {"specs": "grep:zz"}))
    features.ask((BRUN, {"commands": ["echo hi ||| tail:3"]}))
    features.ask((BRUN, {"commands": [{"argv": ["x"], "label": "l"}]}))
    features.ask((BRUN, {"commands": "echo hi ||| tail:3"}))
    features.ask((BEDIT, {"edits": [{"path": "a", "range": "1-2", "replace": ["x", {"path": "b", "range": "1-2"}]}],
                          "verify": "pytest"}))
    features.ask((BEDIT, {"edits": "bad"}))
    features.records.insert(2, [1, 2])
    features.records.insert(3, {"type": "assistant"})
    features.save(base / "features" / "s1.jsonl", tail='{"type": "assistant", "timestamp": "2026-12-05T1')
    main, _ = report(base / "features")
    for want in (
        "    batch_read: 4 calls", "      grep: 50.0% (2 of 4)", "      grep with blocks: 25.0% (1 of 4)",
        "      grep with context: 25.0% (1 of 4)", "      each: 25.0% (1 of 4)", "      @outline: 25.0% (1 of 4)",
        "      git: 0.0% (0 of 4)", "    batch_run: 3 calls", "      slices: 33.3% (1 of 3)", "      argv: 33.3% (1 of 3)",
        "      label: 33.3% (1 of 3)", "      timeout: 0.0% (0 of 3)", "    batch_edit: 2 calls",
        "      verify: 50.0% (1 of 2)", "      range edits: 50.0% (1 of 2)", "      replace as parts: 50.0% (1 of 2)",
    ):
        assert want in main

    # Only a batch-ops skill with a plain name is printed; the rest are counted together.
    for name, skills in (("s1", ("batch-ops:guide", "batch-ops:guide", "other:batch-ops:x", "batch-ops:evil name",
                                 "batch-ops:../up")), ("s2", ("batch-ops:guide",))):
        loaded = _Transcript()
        loaded.ask((BR, {"specs": ["a.txt"]}))
        for skill in skills:
            loaded.ask(("Skill", {"skill": skill}))
        loaded.save(base / "skills" / f"{name}.jsonl")
    quiet = _Transcript()
    quiet.ask((BR, {"specs": ["a.txt"]}))
    quiet.save(base / "skills" / "s1" / "subagents" / "a.jsonl")
    main, subagents = report(base / "skills")
    assert f"  skill batch-ops:guide: 3 loads; {rate(3, 8)}; 100.0% of sessions" in main
    assert f"  skill other: 2 loads; {rate(2, 8)}; 50.0% of sessions" in main
    assert "  batch-ops skills: none were loaded" in subagents and not any("none were loaded" in x for x in main)
    assert not any(word in "\n".join(main) for word in ("evil", "../up", "other:batch-ops"))

    # The three follow-up figures, on the live outline, trimmed run and grep results.
    outline = live["outline"]
    assert "outline only:" in outline and '"big.txt:1-630"' in outline
    trimmed_name = re.search(r'omitted: "artifact:([^":]+):1-387"', live["trim"]).group(1)
    cut_file = re.search(r"=== (\S*hits\S*) \(\d+ of \d+\) ===", live["grep"]).group(1)
    assert re.search(r"=== \S*a\.txt \(1\) ===", live["grep"])

    def trimmed(digest):
        return live["trim"].replace(trimmed_name, f"{digest * 16}.stdout.txt")

    ok = "# batch_read (files) build x\n\n[R1] ok f.txt (1 of 1 line(s))\n~~~\n1: x\n~~~\n"
    in_body = ('# batch_read (files) build x\n\n[R1] ok fake.txt (3 of 3 line(s), file 40B)\n  sha: abc\n~~~\n'
               'a file saying outline only: 3 lines, 40B; or "fake.txt:1-3" for all of it\n~~~\n')
    grep_call = (BR, {"specs": [{"grep": "needle_token", "paths": ["src"]},
                                {"grep": "needle_census", "paths": ["hits"], "max_matches": 5}]}, live["grep"])
    chains = _Transcript()
    chains.records.append({"type": "user", "timestamp": "2026-12-05T09:00:00.000Z",
                           "message": {"role": "user", "content": "PLANTED_PROMPT_7f3a please"}})

    def filler():
        chains.ask(("Bash", {"command": "echo PLANTED_CMD_7f3a"}, "ok"))

    # Outlines: read again by the next request, not on the third; an outline in a file's own text is none;
    # a request that follows two outlines is counted once for cost.
    chains.ask((BR, {"specs": ["big.txt"]}, outline))
    chains.ask((BR, {"specs": ["big.txt:1-630"]}, ok), cost=110)
    chains.ask((BR, {"specs": ["wide.txt"]}, outline.replace("big.txt", "wide.txt")))
    filler()
    chains.ask((BR, {"specs": ["PLANTED_PATH_7f3a/z.txt"]}, ok))
    chains.ask((BR, {"specs": ["wide.txt:1-9"]}, ok))
    chains.ask((BR, {"specs": ["p.txt"]}, outline.replace("big.txt", "p.txt")),
               (BR, {"specs": ["q.txt"]}, outline.replace("big.txt", "q.txt")))
    chains.ask((BR, {"specs": ["p.txt:1-5", "q.txt@outline"]}, ok), cost=250)
    chains.ask((BR, {"specs": ["fake.txt"]}, in_body))
    chains.ask((BR, {"specs": ["fake.txt:1-3"]}, ok))
    # Trimmed outputs: followed by an artifact read (name with a range, label with a slice, bare id, a search over it) or a rerun
    # with its label and slices dropped, counted once; not by the label's stderr or another argv command.
    chains.ask((BRUN, {"commands": [{"argv": ["t1a"], "label": "okexit"}, {"argv": ["t1b"], "label": "folded"}]},
                trimmed("1")))
    chains.ask((BR, {"specs": [f"artifact:{'1' * 16}.stdout.txt:387-388"]}, ok), cost=120)
    chains.ask((BRUN, {"commands": [{"argv": ["t2"], "label": "folded"}]}, trimmed("2")))
    filler()
    chains.ask((BR, {"specs": ["artifact:folded ||| tail:3"]}, ok), cost=130)
    chains.ask((BRUN, {"commands": [{"argv": ["t3"], "label": "folded"}]}, trimmed("3")))
    chains.ask((BR, {"specs": ["artifact:folded.stderr"]}, ok))
    filler()
    filler()
    chains.ask((BRUN, {"commands": ["@x: pytest -q ||| tail:5", {"argv": ["tool", "z"]}]}, trimmed("4")))
    chains.ask((BRUN, {"commands": ["pytest -q"]}), cost=140)
    filler()
    filler()
    chains.ask((BRUN, {"commands": [{"argv": ["tool", "a"]}]}, trimmed("5")))
    chains.ask((BRUN, {"commands": [{"argv": ["tool", "b"]}]}))
    filler()
    filler()
    chains.ask((BRUN, {"commands": [{"cmd": "make test"}]}, trimmed("6")))
    chains.ask((BR, {"specs": [f"artifact:{'6' * 16}.stdout.txt:1-5"]}, ok), (BRUN, {"commands": ["make test"]}), cost=150)
    chains.ask((BRUN, {"commands": ["make test"]}), cost=155)
    filler()
    filler()
    chains.ask((BRUN, {"commands": [{"argv": ["t7"]}]}, trimmed("7")))
    chains.ask((BR, {"specs": [f"artifact:{'7' * 16}:1-3"]}, ok), cost=160)
    chains.ask((BRUN, {"commands": [{"argv": ["t8"]}]}, trimmed("8")))
    chains.ask((BR, {"specs": [f"grep:a in b|c in artifact:{'8' * 16}.stdout.txt"]}, ok), cost=165)
    # Greps: the next request reads a file named by a header, by base name and in the `N of M` form too.
    chains.ask(grep_call)
    chains.ask((BR, {"specs": ["C:\\work\\src\\a.txt:1-5"]}, ok), cost=170)
    chains.ask(grep_call)
    chains.ask((BR, {"specs": [f"{cut_file}:1-3"]}, ok), cost=180)
    chains.ask(grep_call)
    chains.ask((BR, {"specs": ["other.txt"]}, ok))
    chains.ask((BR, {"specs": ["grep:zz_absent in src"]},
                "# batch_read (files) build x\n\n[R1] no_match grep:zz_absent in src (0 match(es) in 0 file(s))\n"))
    chains.ask(grep_call)
    filler()
    chains.ask((BR, {"specs": ["src/a.txt"]}, ok))
    chains.save(base / "chains" / "PLANTED_SESSION_7f3a.jsonl", tail='{"type": "assis')
    main, subagents = report(base / "chains")
    n, total = chains.requests, chains.total
    assert f"  sessions: 1; requests: {n}" in main
    assert f"  outlines read again: 3 of 4 shown; {rate(3, n)}; {share(110 + 250, total)}" in main
    assert f"  trimmed outputs followed up: 6 of 8 trimmed; {rate(6, n)}; {share(120 + 130 + 140 + 150 + 160 + 165, total)}" in main
    assert f"  greps then read: 2 of 4 grep requests; {rate(2, n)}; {share(170 + 180, total)}" in main
    assert f"  schema loads: 0; {rate(0, n)}; 0.00% of cost" in main
    assert "  no counted sessions in this range" in subagents

    # A request copied into a resumed or forked transcript counts once, in the transcript with the most requests.
    pool = _Transcript()
    sent = {}
    for name, cost, call in (
        ("P1", 101, (BR, {"specs": ["big.txt"]}, outline)),
        ("P2", 202, (BR, {"specs": ["big.txt:1-630"]}, ok)),
        ("P3", 303, ("ToolSearch", SCHEMA)),
        ("B1", 404, ("Bash", {"command": "echo b1"}, "ok")),
        ("B2", 505, ("Bash", {"command": "echo b2"}, "ok")),
        ("N1", 606, ("ToolSearch", {"query": "select:mcp__batch-ops__batch_edit"})),
        ("N2", 707, (BR, {"specs": ["big.txt"]}, outline)),
        ("Q1", 808, ("Bash", {"command": "echo q1"}, "ok")),
        ("Q2", 909, (BR, {"specs": ["other.txt"]}, ok)),
        ("Z1", 11, ("Bash", {"command": "echo z1"}, "ok")),
        ("Z2", 12, ("Bash", {"command": "echo z2"}, "ok")),
        ("S1", 1010, ("ToolSearch", {"query": "select:mcp__batch-ops__batch_run"})),
    ):
        sent[name] = pool.ask(call, cost=cost)

    def copy(path, *names):
        part = _Transcript()
        part.records = [record for name in names for record in sent[name]]
        part.save(path)

    copies = base / "copies"
    copy(copies / "a.jsonl", "P1")
    copy(copies / "b.jsonl", "P1", "P2", "P3", "B1", "B2")
    copy(copies / "c.jsonl", "P1", "N1", "N2", "P2")
    copy(copies / "d.jsonl", "Q1", "Q2")
    copy(copies / "0.jsonl", "Q1", "Z1", "Z2")
    for name in ("x", "y"):
        copy(copies / "b" / "subagents" / f"{name}.jsonl", "P3", "S1")
    main, subagents = report(copies)
    whole = 101 + 202 + 303 + 404 + 505 + 606 + 707 + 808 + 909
    assert "  sessions: 3; requests: 9" in main
    assert f"  schema loads: 2; {rate(2, 9)}; {share(303 + 606, whole)}" in main
    assert f"  outlines read again: 2 of 2 shown; {rate(2, 9)}; {share(202, whole)}" in main
    assert "    batch_read: 4 calls" in main
    assert "  sessions: 1; requests: 1" in subagents
    assert f"  schema loads: 1; {rate(1, 1)}; {share(1010, 1010)}" in subagents

    # Exit codes: 1 for a range without sessions, 2 for a bad argument or a missing folder, each a single stderr line.
    nothing = run("--transcripts", str(base / "chains"), "--since", "2026-11-01", "--until", "2026-11-02")
    assert nothing.returncode == 1 and not nothing.stderr and nothing.stdout.strip()
    gone = run("--transcripts", str(base / "nowhere_7f3a"), *day)
    assert gone.returncode == 2 and "--transcripts" in gone.stderr and len(gone.stderr.splitlines()) == 1
    assert "nowhere_7f3a" not in gone.stderr
    for bad in (("--since", "2026-12-05", "--until", "2026-12-05T00:00:00Z"), ("--since", "soon", "--until", "2026-12-06"),
                ("--since", "2026-12-05")):
        refused_run = run("--transcripts", str(base / "chains"), *bad)
        assert refused_run.returncode == 2 and len(refused_run.stderr.splitlines()) == 1 and not refused_run.stdout

    # Without --transcripts it reads the folder named after the working directory: a space, `_` and `.` become `-`.
    # The project folder sits in the system temp folder, not tmp_path: its transcript folder repeats its path,
    # which would pass Windows's path limit under a deep tmp_path.
    project_dir = Path(tempfile.mkdtemp(prefix="my proj_", suffix=".v1", dir=SYSTEM_TEMP))
    try:
        home = tmp_path / "h"
        cwd = subprocess.run([sys.executable, "-c", "import os; print(os.getcwd())"], capture_output=True, text=True,
                             cwd=project_dir, check=True).stdout.strip()
        assert re.search(r" .*_.*\.", Path(cwd).name)
        own = _Transcript()
        own.ask(("ToolSearch", SCHEMA))
        own.save(home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", cwd) / "s1.jsonl")
        done = run(*day, cwd=project_dir, env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)})
        assert done.returncode == 0 and "  schema loads: 1; 1000.00 per 1,000 requests; 100.00% of cost" in done.stdout
    finally:
        shutil.rmtree(project_dir, ignore_errors=True)

    # Reads repeating lines: each item's lines are settled from what it prints, per file version.
    def renumbered(text):
        head, fence, rest_of = text.replace("\r", "").partition("~~~\n")
        body, end, tail_of = rest_of.partition("\n~~~")
        rows = [row if row.startswith(f"{n}: ") else f"{n}: {row}" for n, row in enumerate(body.split("\n"), 1)]
        return head + fence + "\n".join(rows) + end + tail_of

    def repeats(name, requests, total, repeated, cost):
        log = _Transcript()
        for n, texts in enumerate(requests):
            log.ask(*[(BR, {"specs": ["big.txt"]}, text) for text in texts], cost=100 + 10 * n)
        log.save(base / name / "s1.jsonl")
        main, _ = report(base / name)
        assert (f"  reads repeating lines: {repeated} of {total} reads; {rate(repeated, len(requests))}; "
                f"{share(cost, log.total)}") in main, name

    assert "big.txt:" in live["cut"] and "truncated" in live["cut"]
    other_version = re.sub(r"sha: \w+", "sha: 000000000000", live["later"])
    for name, first in (("repeat", live["long"]), ("every", renumbered(live["long"]))):
        repeats(name, [[first], [live["later"]], [live["apart"]], [other_version]], 4, 1, 110)
    repeats("continued", [[live["cut"]], [live["rest"]]], 2, 0, 0)
    repeats("gaps", [[live["gaps"]], [live["gap_line"]], [live["second_range"]]], 3, 1, 120)
    repeats("not_lines", [[outline], [live["grep_read"]], [live["each_outline"]], [live["no_match"]],
                          [live["blocks"]], [live["top"]], [live["in_block"]]], 3, 1, 160)
    repeats("once", [[live["long"]], [live["later"], live["later"]]], 3, 2, 110)

    # A cites read is no read of its document, and both it and a call without cwd are counted as features.
    features_new = _Transcript()
    features_new.ask((BR, {"specs": ["a.md"], "cwd": "r"}, outline.replace("big.txt", "a.md")))
    features_new.ask((BR, {"specs": ["a.md@cites"], "cwd": "r"}, live["cites"]))
    features_new.ask((BR, {"specs": [{"path": "a.md", "mode": "cites"}]}, live["cites"]))
    features_new.ask((BR, {"specs": ["other.md:1-2"], "cwd": "  "}))
    features_new.ask((BRUN, {"commands": ["x"], "cwd": None}))
    features_new.ask((BRUN, {"commands": ["x"], "cwd": "r"}))
    features_new.ask((BEDIT, {"edits": [], "cwd": "r"}))
    features_new.ask((BEDIT, {"edits": []}))
    features_new.save(base / "new_features" / "s1.jsonl")
    main, _ = report(base / "new_features")
    assert f"  outlines read again: 0 of 1 shown; {rate(0, 8)}; 0.00% of cost" in main
    at = main.index("    batch_read: 4 calls")
    read_uses, run_at = main[at:], main.index("    batch_run: 2 calls")
    assert "      @cites: 50.0% (2 of 4)" in read_uses and "      no cwd: 50.0% (2 of 4)" in main[at:run_at]
    edit_at = main.index("    batch_edit: 2 calls")
    assert "      no cwd: 50.0% (1 of 2)" in main[run_at:edit_at] and "      no cwd: 50.0% (1 of 2)" in main[edit_at:]

    assert not any("PLANTED" in output for output in seen)  # no prompt, path, command or session name is printed


def test_batch_ops_stdio_session(tmp_path, monkeypatch):
    monkeypatch.delenv("BATCH_OPS_ARTIFACT_DIR", raising=False)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    monkeypatch.syspath_prepend(str(SERVER.parent))
    ArtifactStore = importlib.import_module("batch_ops.artifacts").ArtifactStore
    SafetyError = importlib.import_module("batch_ops.safety").SafetyError

    if sys.platform == "win32":
        store = ArtifactStore()
        assert store.root == tmp / "batch_ops"
        assert store.get(store.put(b"x")) == b"x"
    else:
        store = ArtifactStore()
        default_root = tmp / f"batch_ops-{os.geteuid()}"
        assert store.root == default_root
        assert stat.S_IMODE(default_root.lstat().st_mode) == 0o700
        assert store.get(store.put(b"x")) == b"x"
        default_root.chmod(0o755)
        with pytest.raises(SafetyError):
            ArtifactStore()
        shutil.rmtree(default_root)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        default_root.symlink_to(elsewhere, target_is_directory=True)
        with pytest.raises(SafetyError):
            ArtifactStore()
        default_root.unlink()

    repo = tmp_path / "repo"
    fixture = {
        ".gitignore": "ignored/\n",
        "src/a.txt": "needle_token here\n",
        "notes.txt": "seed\n",
        "big.txt": "".join(
            f"block {k}:\n" + "".join(f"    body {k}-{j} filler text to take up room\n" for j in range(1, 21))
            for k in range(1, 31)
        ),
        "doc.md": "# Title\n\nIntro.\n\n## Setup (local)\n\nsetup paragraph\n\n## Next\n\nnext paragraph\n\n"
                  "Under Line\n==========\n\nunder text\n\n- bullet one\n- bullet two\n",
    }
    fixture["cut.md"] = (
        "# Top\n\n" + "".join(f"para {i}\n" for i in range(3, 399)) + "\n\n"
        + "".join(f"more {i}\n" for i in range(9))
    )
    fixture["many.md"] = "".join(
        f"## Heading {i}\n\nbody text line for section {i} padded out a bit more\n\n" for i in range(400)
    )
    fixture["aa/ab/x.txt"] = "x\n"
    fixture["blocks.txt"] = (
        "alpha:\n    beta one\n    target_mark first\n    target_mark again\n    beta two\n"
        "gamma:\n    delta\n    target_mark second\n    delta tail\nwide:\n"
        + "".join(f"    {'target_mark deep' if n == 120 else f'row {n}'}\n" for n in range(1, 151))
    )
    for i in range(1, 31):
        fixture[f"hits/f{i:02d}.txt"] = "".join(f"needle_census {n}\n" for n in range(1, 11))
    fixture[".github/workflows/ci.yml"] = (
        "name: ci\njobs:\n  t:\n    steps:\n      - run: pytest -q\n"
        "      - name: lint\n        run: |\n          ruff check .\n          ruff format --check .\n          echo done\n"
        "      - name: ship\n        run: >-\n          deploy --env prod\n          --fast\n"
    )
    fixture["Makefile"] = (
        ".PHONY: build test lint\nVAR := x\nbuild: deps\n\tcc -o app main.c\ntest lint:\n\techo t\n%.o: %.c\n"
    )
    fixture["package.json"] = '{"scripts": {"test": "vitest run", "build": "tsc"}}\n'
    fixture["src/package.json"] = "{bad\n"
    fixture["src/Makefile"] = "big:\n" + "#" * (1024 * 1024)
    fixture["src/GNUmakefile"] = "fallback:\n"
    fixture["src/fail.py"] = "".join(f"v{n} = {n}\n" for n in range(1, 13))
    fixture["src/other.txt"] = "o1\no2\no3\n"
    fixture["tests/test_misc.py"] = "x = 1\n"
    seed_git(repo, fixture)
    reader = importlib.import_module("batch_ops.reader")
    denied = {repo / ".github" / "workflows" / "ci.yml", repo / "package.json"}
    original_stat = Path.stat

    def guarded_stat(self, *args, **kwargs):
        if self in denied:
            raise PermissionError(errno.EACCES, "Permission denied")
        return original_stat(self, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "stat", guarded_stat)
        rows = reader._survey_commands(repo)
    assert "  .github/workflows/ci.yml: steps not read (unreadable)" in rows
    assert "  package.json: scripts not read (unreadable)" in rows
    assert "  Makefile: make build, make test, make lint" in rows
    (repo / "later.txt").write_text("later\n", encoding="utf-8")
    for git_args in (["add", "later.txt"], ["commit", "-qm", "later only"]):
        subprocess.run(["git", *git_args], cwd=repo, check=True, capture_output=True)
    (repo / "tests" / "a_test.py").write_text("y = 1\n", encoding="utf-8")
    notes = repo / "notes.txt"
    notes.write_bytes(b"keep\r\nold line\r\n")
    (repo / "ignored").mkdir(exist_ok=True)
    (repo / "ignored" / "hit.txt").write_text("needle_token\n", encoding="utf-8")
    (repo / "ignored" / "two.txt").write_text("needle_token\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"keep\n")
    proc = tmp_path / "proc"
    proc.mkdir()
    # Parent and child each append a tick every 50 ms (for at most 30 s), so a tree the timeout
    # failed to kill keeps growing its tick files.
    tick_loop = "import time\nfor _ in range(600):\n    open({!r}, 'a').write('t'); time.sleep(0.05)\n"
    child_script = tick_loop.format(str(proc / "child_ticks"))
    parent_script = (
        "import subprocess, sys\n"
        f"subprocess.Popen([sys.executable, '-c', {child_script!r}])\n"
        + tick_loop.format(str(proc / "parent_ticks"))
    )
    # The server keeps its artifacts under this test's temp folder, never the caller's real store,
    # whose size would otherwise set the cost of every call.
    server_env = {"PYTHONDONTWRITEBYTECODE": "1", "TEMP": str(tmp), "TMP": str(tmp), "TMPDIR": str(tmp)}
    if os.name == "nt":
        # No bash on PATH outside %SystemRoot%, so the default shell must be found through Git.
        system_root = os.path.normcase(os.environ.get("SystemRoot", ""))
        server_env["PATH"] = os.pathsep.join(
            entry for entry in os.environ.get("PATH", "").split(os.pathsep)
            if not (entry and (Path(entry) / "bash.exe").is_file()
                    and not os.path.normcase(entry).startswith(system_root))
        )
    params = StdioServerParameters(
        command=sys.executable, args=[str(SERVER)], cwd=str(repo), env=server_env
    )

    apply_slices = importlib.import_module("batch_ops.slices").apply_slices
    document = '{"items": [{"n": 1, "v": "a"}, {"n": 2, "v": "b"}, {"n": 3}]}'
    assert apply_slices(document, ["json:items[*].n"]) == ("1\n2\n3", [])
    assert apply_slices(document, ["json:items[*].v"]) == ("a\nb", [])
    actions = '{"Action":"pass"}\n{"Action":"fail"}\n{"Action":"pass"}\n'
    assert apply_slices(actions, ["json:Action", "uniq"]) == ("2 pass\n1 fail", [])
    assert apply_slices(actions, ['countby:"Action":"(\\w+)"']) == ("2 pass\n1 fail", [])
    numbered = "x10\nnone\nx9\nx-1\n"
    assert apply_slices(numbered, ["sort:n"]) == ("x-1\nx9\nx10\nnone", [])
    assert apply_slices(numbered, ["sort:-n"]) == ("x10\nx9\nx-1\nnone", [])
    assert apply_slices("a b  c\nd e f\n", ["cut::2"]) == ("b\ne", [])
    assert apply_slices("a,b,c\nx,y\n", ["cut:,:3"]) == ("c", [])
    assert apply_slices("a\tb\tc\nd\n", ["cut:\\t:2"]) == ("b", [])
    assert apply_slices("not json\n", ["json:a"]) == ("not json", ["json: input is neither JSON nor JSON Lines"])
    # Shell text written after ' ||| ' is parsed as a slice; the error must say it never ran.
    _, shell_errors = apply_slices("a\nb\n", ["tail:8; git diff --stat"])
    assert len(shell_errors) == 1 and "`; git diff --stat` was read as a slice and never ran" in shell_errors[0]
    for shell_op, shell_text in [
        ("tail:8 && make", "&& make"),
        ("head:3 || true", "|| true"),
        ("tail:5 | wc -l", "| wc -l"),
        ("lines:1-20; git diff --stat", "; git diff --stat"),
        ("raw:x; ls", "; ls"),
        ("target:x && ls", "&& ls"),
        ("lines:5-2,1; ls", "; ls"),
        ("num:x; ls", "; ls"),
        ("cut:;:2; ls", "; ls"),
        ("cut:,:2; echo a:b", "; echo a:b"),
        ("cut:&&:2 ; echo a:b", "; echo a:b"),
        ("cut: | :1 | grep a:b", "| grep a:b"),
        ("json:items[0]; ls", "; ls"),
        ("json:items; ls .", "; ls ."),
        ("json:a;b[x]", ";b[x]"),
    ]:
        _, hinted = apply_slices("a\nb\n", [shell_op])
        assert len(hinted) == 1 and f"`{shell_text}` was read as a slice and never ran" in hinted[0], shell_op
    for plain_op, plain_errors in [
        ("tail:x", ["tail:x: expected an integer"]),
        ("num:1|2", ["num:1|2: invalid literal for int() with base 10: '1|2'"]),
        ("cut:;:x", ["cut:;:x: N must be a positive integer"]),
        ("cut:;", ["cut:;: expected cut:SEP:N"]),
        ("cut:||:x", ["cut:||:x: N must be a positive integer"]),
    ]:
        assert apply_slices("a\nb\n", [plain_op])[1] == plain_errors, plain_op

    run_commands = importlib.import_module("batch_ops.runner").run_commands
    read_batch = importlib.import_module("batch_ops.reader").read_batch
    specs_mod = importlib.import_module("batch_ops.specs")
    parse_run_spec, parse_read_spec = specs_mod.parse_run_spec, specs_mod.parse_read_spec
    budget_mod = importlib.import_module("batch_ops.budget")
    Budget, BudgetTracker = budget_mod.Budget, budget_mod.BudgetTracker
    alias_store = ArtifactStore(tmp_path / "alias_store")
    alias_root = repo.resolve()

    def run_labelled(specs, **kwargs):
        requests = [parse_run_spec(spec, index) for index, spec in enumerate(specs, start=1)]
        return asyncio.run(run_commands(requests, root=alias_root, tracker=BudgetTracker(Budget()),
                                        artifacts=alias_store, bind_labels=True, **kwargs))

    def read_many(specs, budget=None, root=alias_root):
        return asyncio.run(read_batch([parse_read_spec(spec) for spec in specs], root=root,
                                      tracker=BudgetTracker(budget or Budget()), artifacts=alias_store))

    def read_labelled(spec, budget=None):
        return read_many([spec], budget)

    # Every read of a native-only file names the native file reader; plain text files carry no note.
    native = tmp_path / "native"
    native.mkdir()
    for name, content in {
        "big.PDF": "x" * 100 + "\n",
        "big.txt": "x" * 100 + "\n",
        "a.txt": "plain\n",
        "b.txt": "first\n",
        "n.ipynb": '{"cells": []}\n',
        "m.ipynb": '{"cells": [1]}\n',
        "locked.png": "short\n",
        "locked.txt": "short\n",
    }.items():
        (native / name).write_text(content, encoding="utf-8")
    (native / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00\n")
    (native / "blob.bin").write_bytes(b"\x00\x01\n")
    with monkeypatch.context() as m:
        m.setattr(reader, "MAX_FILE_BYTES", 64)
        notebook, moved, plain, first = read_many(["n.ipynb", "m.ipynb", "a.txt", "b.txt"], root=native.resolve())
        (native / "m.ipynb").write_text('{"cells": [2]}\n', encoding="utf-8")
        (native / "b.txt").write_text("second\n", encoding="utf-8")
        specs = [
            "big.PDF", "big.txt", "a.txt", "a.txt:1-1", "n.ipynb:1-1", "n.ipynb@outline", "n.ipynb@grep:cells",
            "n.ipynb@grep:zzz", "n.ipynb@block:cells", "n.ipynb@context:cells:1", "n.ipynb@target:1-1",
            "n.ipynb@raw:1-1", {"path": "n.ipynb", "max_bytes": 8}, "n.ipynb@list",
            {"path": "n.ipynb", "since": notebook.hash[:12]}, {"handle": notebook.handle},
            {"handle": moved.handle}, {"compare": ["shot.png", "shot.png"]},
            {"compare": ["n.ipynb", "m.ipynb"]}, {"compare": ["a.txt", "a.txt"]},
            str((tmp_path / "out.png").resolve()), str((tmp_path / "out.txt").resolve()),
            "a.txt@list", {"path": "a.txt", "since": plain.hash[:12]}, {"handle": plain.handle},
            {"handle": first.handle}, {"compare": ["blob.bin", "blob.bin"]}, "a.txt@outline", "a.txt@grep:plain",
            "a.txt@block:plain", "a.txt@context:plain:1", "a.txt@target:1-1", "a.txt@raw:1-1",
        ]
        results = read_many(specs, root=native.resolve())
        assert [(r.status, "native file reader" in (r.message or "")) for r in results] == [
            ("error", True), ("error", False), ("ok", False), ("ok", False), ("ok", True), ("ok", True),
            ("ok", True), ("no_match", True), ("ok", True), ("ok", True), ("ok", True), ("ok", True),
            ("truncated", True), ("ok", True), ("unchanged", True), ("ok", True), ("stale", True),
            ("error", True), ("ok", True), ("ok", False), ("error", True), ("error", False),
            ("ok", False), ("unchanged", False), ("ok", False), ("stale", False), ("error", False),
            ("ok", False), ("ok", False), ("ok", False), ("ok", False), ("ok", False), ("ok", False),
        ]
        assert "body truncated" in results[12].message
        original_read_bytes = Path.read_bytes

        def locked_read_bytes(self):
            if self.name in ("locked.png", "locked.txt"):
                raise PermissionError(errno.EACCES, "Permission denied")
            return original_read_bytes(self)

        with monkeypatch.context() as inner:
            inner.setattr(Path, "read_bytes", locked_read_bytes)
            locked_png, locked_txt = read_many(["locked.png", "locked.txt"], root=native.resolve())
        assert (locked_png.status, locked_txt.status) == ("error", "error")
        assert "PermissionError" in locked_png.message and "native file reader" in locked_png.message
        assert "PermissionError" in locked_txt.message and "native file reader" not in locked_txt.message

    def alias_text(name):
        record = alias_store.resolve(alias_root, name)
        if record is None:
            return None
        return alias_store.get_text(str(record["target"])).replace("\r\n", "\n")

    def py(code, **extra):
        return {"argv": [sys.executable, "-c", code], **extra}

    def failing_bind(*args, **kwargs):
        raise OSError("simulated save failure")

    # a. json: on stderr is skipped when stderr is not JSON; stdout errors and JSON stderr stay.
    json_a = py("import sys; print('{\"a\": 1}'); sys.stderr.write('warn')", slices=["json:a"])
    json_b = py("import sys; print('not json'); sys.stderr.write('{\"a\": 2}')", slices=["json:a"])
    res_a, res_b = run_labelled([json_a, json_b])
    assert res_a.stdout.strip() == "1" and "warn" in res_a.stderr and res_a.slice_errors == []
    assert res_b.slice_errors == ["stdout json: input is neither JSON nor JSON Lines"]
    assert res_b.stderr.strip() == "2"

    # b. a dry run leaves both aliases untouched.
    rb_cmd = py("import sys; print('out1'); sys.stderr.write('err1')", label="rb_cmd")
    run_labelled([rb_cmd])
    run_labelled([py("print('dry')", label="rb_cmd")], dry_run=True)
    assert alias_text("rb_cmd").strip() == "out1" and alias_text("rb_cmd.stderr") == "err1"

    # c. merged streams rebind the label and drop the stale stderr alias.
    run_labelled([{**rb_cmd, "merge_streams": True}])
    merged = alias_text("rb_cmd")
    assert "out1" in merged and "err1" in merged
    assert alias_store.resolve(alias_root, "rb_cmd.stderr") is None

    # d. a failed save on the command side removes both aliases.
    run_labelled([rb_cmd])
    assert alias_text("rb_cmd.stderr") == "err1"
    with monkeypatch.context() as m:
        m.setattr(alias_store, "bind", failing_bind)
        run_labelled([rb_cmd])
    assert alias_store.resolve(alias_root, "rb_cmd") is None
    assert alias_store.resolve(alias_root, "rb_cmd.stderr") is None

    # e. a failed save on the read side removes the alias while the read succeeds.
    rb_grep = {"grep": "needle_token", "paths": ["src"], "label": "rb_grep"}
    read_labelled(rb_grep)
    assert "needle_token here" in alias_text("rb_grep")
    with monkeypatch.context() as m:
        m.setattr(alias_store, "bind", failing_bind)
        (grep_result,) = read_labelled(rb_grep)
    assert grep_result.status == "ok"
    assert alias_store.resolve(alias_root, "rb_grep") is None

    # f. a timed-out command keeps its partial output under its label.
    (slow,) = run_labelled([py("import time; print('partial', flush=True); time.sleep(30)",
                               label="rb_slow", timeout=2)])
    assert slow.status == "timeout" and "partial" in alias_text("rb_slow")

    # A command whose turn comes after the batch deadline is skipped, never started: its marker file stays absent.
    started_late = tmp_path / "started_late.txt"
    queued = [parse_run_spec(spec, index) for index, spec in enumerate([
        py("import time; time.sleep(30)", timeout=1),
        py(f"open({str(started_late)!r}, 'w').close()", timeout=1),
    ], start=1)]
    overran, queued_late = asyncio.run(run_commands(
        queued, root=alias_root, tracker=BudgetTracker(Budget(time_s=1)), artifacts=alias_store, parallel=1))
    assert overran.status == "timeout"
    assert (queued_late.status, queued_late.message) == ("skipped", "batch deadline reached before start")
    assert not started_late.exists()

    # g. an abandoned read binds nothing, then or later.
    read_labelled(rb_grep)
    assert "needle_token here" in alias_text("rb_grep")
    original_grep = reader._grep_request

    def slow_grep(*args, **kwargs):
        time.sleep(1.5)  # past the 1 s floor on a read batch's deadline
        return original_grep(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(reader, "_grep_request", slow_grep)
        (late,) = read_labelled(rb_grep, Budget(time_s=1))
    assert late.status == "error" and "timed out" in late.message
    assert alias_store.resolve(alias_root, "rb_grep") is None

    # h. an item-limit skip drops the alias; a deferred read keeps the one its full read made.
    read_labelled(rb_grep)
    assert "needle_token here" in alias_text("rb_grep")
    first_read, skipped_read = read_many([{"glob": "src/*.txt"}, rb_grep], Budget(max_items=1))
    assert skipped_read.status == "skipped"
    assert alias_store.resolve(alias_root, "rb_grep") is None
    defer_root = tmp_path / "defer_root"
    defer_root.mkdir()
    (defer_root / "big.txt").write_text("needle_token here\n" * 400, encoding="utf-8")
    _, deferred_read = read_many(
        [{"grep": "needle_token", "label": "rb_d1"}, {"grep": "needle_token", "label": "rb_d2"}],
        Budget(tokens=500), root=defer_root.resolve(),
    )
    assert deferred_read.status == "deferred"
    assert alias_store.resolve(defer_root.resolve(), "rb_d1") is not None
    assert alias_store.resolve(defer_root.resolve(), "rb_d2") is not None

    # i. a read or a command labelled with a reserved stderr name never replaces the stderr alias.
    run_labelled([rb_cmd])
    assert alias_text("rb_cmd.stderr") == "err1"
    run_labelled([py("print('evil')", label="rb_cmd.stderr")])
    (reserved_grep,) = read_labelled({"grep": "needle_token", "paths": ["src"], "label": "rb_cmd.stderr"})
    assert reserved_grep.status == "ok"
    (reserved_glob,) = read_labelled({"glob": "src/*.txt", "label": "rb_cmd.stderr"})
    assert reserved_glob.status == "ok"
    assert alias_text("rb_cmd.stderr") == "err1"

    # j. artifact reads take slices after a range, in a string, in a list, or in an object.
    run_labelled([py("print('a'); print('b'); print('c'); print('d')", label="rb_lines")])

    def body_of(spec):
        (result,) = read_labelled(spec)
        return result.body.replace("\r\n", "\n").strip()

    assert body_of("artifact:rb_lines:2-3 ||| sort:-") == "c\nb"
    assert body_of({"artifact": "rb_lines", "slices": "sort:- ||| head:2"}) == "d\nc"
    assert body_of({"artifact": "rb_lines", "slices": ["sort:-", "head:2"]}) == "d\nc"
    with pytest.raises(specs_mod.SpecError, match="slices apply only to artifact reads"):
        parse_read_spec({"path": "src/other.txt", "slices": ["head:1"]})
    with pytest.raises(specs_mod.SpecError, match="use a grep: slice instead of pattern"):
        parse_read_spec({"artifact": "rb_lines", "slices": ["head:1"], "pattern": "x"})

    # k. in sort:n a minus sign joined to a word character is a hyphen, not a sign.
    hyphens = "build-10\nbuild-2\nbuild-30\n"
    assert apply_slices(hyphens, ["sort:n"]) == ("build-2\nbuild-10\nbuild-30", [])
    assert apply_slices(hyphens, ["sort:-n"]) == ("build-30\nbuild-10\nbuild-2", [])
    assert apply_slices("t 3\n-7\nt -5\nrun_-4\n", ["sort:n"]) == ("-7\nt -5\nt 3\nrun_-4", [])

    # l. each reads every file its source found, bounded by limit and the 32-file call cap.
    def slash(path):
        return (path or "").replace("\\", "/")

    bounded = read_many([
        {"grep": "needle_census", "paths": ["hits"], "max_matches": 5, "label": "hs"},
        {"each": "hs", "read": ":10-10", "limit": 30},
        {"glob": "hits/*.txt", "label": "hg"},
        {"each": "hg"},
    ])
    assert len(bounded) == 36
    assert [r.kind for r in (bounded[0], bounded[1], bounded[32], bounded[33])] == ["grep", "each", "glob", "each"]
    assert bounded[1].meta["expanded"] == 30 and bounded[1].message == "30 file(s) listed by hs; 30 read"
    assert [slash(r.path) for r in bounded[2:32]] == [f"hits/f{i:02d}.txt" for i in range(1, 31)]
    assert all(r.status == "ok" and "needle_census 10" in r.body and "needle_census 9" not in r.body
               for r in bounded[2:32])
    assert bounded[33].meta["expanded"] == 2 and bounded[33].meta["over_cap"] == 6
    assert bounded[33].message == "30 file(s) listed by hg; 2 read; 22 past limit 8; 6 past the 32-file call cap"
    assert [slash(r.path) for r in bounded[34:]] == ["hits/f01.txt", "hits/f02.txt"]
    assert all(all(f"needle_census {n}" in r.body for n in range(1, 11)) for r in bounded[34:])

    # m. an expansion the report has no room for is deferred, listed whole in next: as a literal spec.
    for suffix in (":2-9", "@context:census:2"):
        crowded = read_many(
            [{"glob": "hits/*.txt", "label": "hb"}, {"each": "hb", "read": suffix}], Budget(tokens=600))
        deferred = [r for r in crowded if r.status == "deferred"]
        assert deferred and all(
            r.kind == "file" and r.meta["continuation"] == f"{r.path}{suffix}" for r in deferred)

    # n. git sources expand over files that exist now, and over every co-changed file, not the 20 shown.
    git_repo = tmp_path / "git_repo"
    seed_git(git_repo, {
        "keep.txt": "k\n", "edit.txt": "e1\n", "gone.txt": "g\n", "more.txt": "m\n",
        " lead.txt": "l\n", "caf\u00e9.txt": "a\n",
        **{f"c{i:02d}.txt": f"c{i}\n" for i in range(1, 21)},
    })
    (git_repo / "keep.txt").write_text("k2\n", encoding="utf-8")
    (git_repo / "more.txt").write_text("m2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(git_repo), "commit", "-qam", "second"], check=True, capture_output=True)
    (git_repo / "edit.txt").write_text("e2\n", encoding="utf-8")
    (git_repo / "gone.txt").unlink()
    (git_repo / "new").mkdir()
    (git_repo / "new" / "n.txt").write_text("n\n", encoding="utf-8")
    from_git = read_many([
        {"git": "changed", "label": "ch"},
        {"each": "ch", "read": ":1-1"},
        {"git": "cochange", "paths": ["keep.txt"], "label": "co"},
        {"each": "co", "read": ":1-1", "limit": 24},
    ], root=git_repo.resolve())
    assert len(from_git) == 29
    assert from_git[1].meta["expanded"] == 1 and from_git[1].meta["skipped"] == 2
    assert from_git[1].message == "3 file(s) listed by ch; 1 read; 2 not a file now or outside cwd"
    assert slash(from_git[2].path) == "edit.txt" and "e2" in from_git[2].body
    assert from_git[3].meta["commits"] == 2 and "2x more.txt" in from_git[3].body
    assert from_git[4].meta["expanded"] == 24 and from_git[4].meta["skipped"] == 0
    assert from_git[4].meta["over_limit"] == 1
    assert from_git[4].message == "25 file(s) listed by co; 24 read; 1 past limit 24"
    assert [slash(r.path) for r in from_git[5:]] == (
        ["more.txt", " lead.txt"] + [f"c{i:02d}.txt" for i in range(1, 21)] + ["caf\u00e9.txt", "edit.txt"])

    # the batch deadline stops the walk: paths after it are counted, not checked, and the real deadline is passed.
    ticks = iter([0.0])
    with monkeypatch.context() as m:
        m.setattr(reader, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(ticks, 9.0))})())
        timed_item, timed_reads, _ = reader._each_item(
            parse_read_spec({"each": "ch"}), [parse_read_spec({"git": "changed", "label": "ch"})],
            [from_git[0]], git_repo.resolve(), 32, 5.0)
    assert timed_item.status == "ok"
    assert timed_item.message == "3 file(s) listed by ch; 1 read; 2 not checked by the batch deadline"
    assert timed_item.meta["unchecked"] == 2 and timed_item.meta["skipped"] == 0
    assert [slash(r.path) for r in timed_reads] == ["edit.txt"]
    seen_args: list = []
    original_each = reader._each_item

    def spy_each(*args):
        seen_args.append(args[-1])
        return original_each(*args)

    with monkeypatch.context() as m:
        m.setattr(reader, "_each_item", spy_each)
        read_many([{"git": "changed", "label": "ch"}, {"each": "ch"}], root=git_repo.resolve())
    assert len(seen_args) == 1 and 0 < seen_args[0] - time.monotonic() <= Budget().time_s

    # names git escapes are listed verbatim, and a commit that lists no files still counts.
    quoted_repo = tmp_path / "quoted_repo"
    seed_git(quoted_repo, {"s.txt": "s\n"})
    (quoted_repo / "s.txt").write_text("s2\n", encoding="utf-8")

    def git_in(repo_dir, *args, stdin=None):
        return subprocess.run(["git", "-C", str(repo_dir), *args], input=stdin, check=True,
                              capture_output=True, text=True).stdout.strip()

    git_in(quoted_repo, "add", "s.txt")
    blob = git_in(quoted_repo, "hash-object", "-w", "--stdin", stdin="x\n")
    escaped = ["b\\ack.txt", "n\nl.txt", "q\"uote.txt", "t\tab.txt"]
    for name in escaped:
        git_in(quoted_repo, "-c", "core.protectNTFS=false", "update-index", "--add",
               "--cacheinfo", f"100644,{blob},{name}")
    git_in(quoted_repo, "commit", "-qm", "names")
    [verbatim] = read_many([{"git": "cochange", "paths": ["s.txt"]}], root=quoted_repo.resolve())
    assert verbatim.found == escaped and verbatim.meta["commits"] == 2
    real_git = reader._git

    def fileless_git(root, args, *rest, **kw):
        if "log" in args:
            return 0, "\x00aaaaaaa\x00\x00bbbbbbb\x00\nkeep.txt\x00x.txt\x00", ""
        return real_git(root, args, *rest, **kw)

    with monkeypatch.context() as m:
        m.setattr(reader, "_git", fileless_git)
        [fileless] = read_many([{"git": "cochange", "paths": ["keep.txt"]}], root=git_repo.resolve())
    assert fileless.meta["commits"] == 2 and fileless.found == ["x.txt"]

    # o. an unknown, later, non-source, ambiguous or failed source is an error item; bad templates are refused.
    refused = read_many([
        {"each": "later"}, {"glob": "src/*.txt", "label": "later"},
        {"path": "notes.txt", "label": "plain"}, {"each": "plain"},
        {"glob": "src/*.txt", "label": "dup"}, {"grep": "needle_token", "label": "dup"}, {"each": "dup"},
        {"grep": "needle_token", "paths": [str(tmp_path)], "label": "bad"}, {"each": "bad"},
    ])
    assert len(refused) == 9
    assert [(refused[i].kind, refused[i].status) for i in (0, 3, 6, 8)] == [("each", "error")] * 4
    for bad_each in (
        {"each": "x", "read": "grep:a"}, {"each": "x", "read": "@diff"}, {"each": "x", "read": "@block:a@b"},
        {"each": "x", "limit": 33}, {"each": ""}, {"each": "x", "path": "notes.txt"},
    ):
        with pytest.raises(specs_mod.SpecError):
            parse_read_spec(bad_each)

    # c1. PATH@cites reads every file and line range a document names, and lists what no longer resolves.
    # An absolute path that holds a space stays one name, unless a word of it names a file.
    cite_repo = tmp_path / "cite_repo"
    numbered = lambda count: "".join(f"row {n}\n" for n in range(1, count + 1))
    (tmp_path / "outside_cite.txt").write_text("SECRET_OUTSIDE\n", encoding="utf-8")
    brief = (
        "# Brief\n\n"
        "**src/alpha_unique.txt** and `src/alpha_unique.txt`, also alpha_unique.txt.\n"
        "See [beside](beside.md#anchor), `has space.txt` and `src/$id.tsx:2`.\n"
        "Range `src/ranged.txt:2-3` then src/ranged.txt:5.\n"
        "<!-- abc1234:src/hashed.txt#L2-L3 and tests/test_x.py::test_a -->\n"
        "Small src/small.txt, also src/small.txt:2. Large src/large.txt and src/large.txt:3.\n"
        "Gone: src/gone.txt, src/nowhere.qqq, absent.zzq, dup.txt.\n"
        "Lines: src/past.txt:20-30, src/part.txt:4-9, src/rev.txt:4-2.\n"
        "Outside: `../../outside_cite.txt` and `../../no_outside.txt`, //host/share/x.txt\n"
        "Not files: https://example.com/file.txt src/*.txt src/<name>.txt src/ and/or os.environ\n"
    )
    live_cites = "".join(f"many/n{n:02d}.txt\n" for n in range(1, 9)) + "many/ranged.txt:1-30,50-90\n"
    seed_git(cite_repo, {
        "docs/brief.md": brief,
        "docs/beside.md": "# Head\nbody\n",
        "docs/has space.txt": "spaced\n",
        "src/alpha_unique.txt": "alpha\n",
        "src/$id.tsx": numbered(3),
        "src/ranged.txt": numbered(10),
        "src/hashed.txt": numbered(5),
        "src/small.txt": numbered(3),
        "src/large.txt": "".join(f"part {k}:\n" + "    filler text to take up room in the part\n" * 20
                                 for k in range(1, 15)),
        "src/gone.txt": "gone\n", "src/data.zzq": "z\n", "a/dup.txt": "a\n", "b/dup.txt": "b\n",
        "src/past.txt": numbered(5), "src/part.txt": numbered(5), "src/rev.txt": numbered(5),
        "tests/test_x.py": "def test_a():\n    pass\n",
        "thirty.md": "".join(f"many/n{n:02d}.txt\n" for n in range(1, 34)),
        "live.md": live_cites,
        "nothing.md": "Plain words, and/or os.environ.\n",
        "many/ranged.txt": "".join(f"r{n} padded out to take up some room\n" for n in range(1, 101)),
        **{f"many/n{n:02d}.txt": f"n{n}\n" for n in range(1, 34)},
    })
    (cite_repo / "src" / "gone.txt").unlink()
    home_cites = cite_repo.resolve()
    item, *cited = read_many(["docs/brief.md@cites"], root=home_cites)
    assert (item.kind, item.status) == ("cites", "ok"), item.message
    assert [(r.path, r.range) for r in cited] == [
        ("src/alpha_unique.txt", None), ("docs/beside.md", None), ("docs/has space.txt", None),
        ("src/$id.tsx", (2, 2)), ("src/ranged.txt", (2, 5)), ("src/hashed.txt", (2, 3)), ("tests/test_x.py", None),
        ("src/small.txt", None), ("src/large.txt", None), ("src/large.txt", (3, 3)), ("src/part.txt", (4, 5)),
    ]
    assert cited[4].body == "2: row 2\n3: row 3\n5: row 5"
    assert cited[8].meta.get("outline_first") and cited[9].body == "3:     filler text to take up room in the part"
    past = "lines past the end (the file has 5 line(s))"
    rows_before_outside = [
        "src/gone.txt - not found", "src/nowhere.qqq - not found", "absent.zzq - not found",
        "dup.txt - 2 listed files end with it", f"src/past.txt:20-30 - {past}", f"src/part.txt:4-9 - {past}",
        "src/rev.txt:4-2 - not a line range",
    ]
    assert item.body.split("\n") == rows_before_outside + [
        "../../outside_cite.txt - outside cwd", "../../no_outside.txt - outside cwd", "//host/share/x.txt - outside cwd"]
    assert item.message == "12 file(s) cited; 10 follow; 10 unresolved"
    assert not any("SECRET_OUTSIDE" in (r.body or "") for r in (item, *cited))

    hosts_reached: list = []
    real_realpath, real_stat = os.path.realpath, os.stat
    (tmp_path / "far away").mkdir()
    far = tmp_path / "far away" / "cited.txt"
    far.write_text("FAR_AWAY\n", encoding="utf-8")
    through = (home_cites / "src old" / "a.txt").as_posix() + ":3"
    (cite_repo / "docs" / "spaced.md").write_text(
        f"`{far.as_posix()}`\n`{through}`\n`/usr/bin/tool src/small.txt`\n"
        "`/usr/bin/tool.exe src/gone.txt` and `/command src/gone.txt`\n`//host/share dir/x.txt`\n", encoding="utf-8")

    def is_host(path):
        return isinstance(path, (str, os.PathLike)) and re.match(r"[\\/]{2}host", os.fsdecode(path))

    def watched_realpath(path, *args, **kwargs):
        if is_host(path):
            hosts_reached.append(path)
            return os.fsdecode(path)
        return real_realpath(path, *args, **kwargs)

    def watched_stat(path, *args, **kwargs):
        if is_host(path):
            hosts_reached.append(path)
            raise FileNotFoundError(path)
        return real_stat(path, *args, **kwargs)

    # Without allow_outside, nothing under tmp_path but outside cite_repo is asked whether it is a file or folder.
    asked_outside: list = []
    around, inside = (os.path.normcase(str(folder)) + os.sep for folder in (tmp_path.resolve(), home_cites))

    def watched(real):
        def asked(path):
            if isinstance(path, (str, os.PathLike)):
                text = os.path.normcase(os.path.normpath(os.fsdecode(path))) + os.sep
                if text != around and text.startswith(around) and not text.startswith(inside):
                    asked_outside.append(path)
            return real(path)
        return asked

    with monkeypatch.context() as m:
        m.setattr(os.path, "realpath", watched_realpath)
        m.setattr(os, "stat", watched_stat)
        inside_only = read_many(["docs/brief.md@cites"], root=home_cites)[0]
        object_form = read_many([{"path": "docs/brief.md", "mode": "cites"}], root=home_cites)[0]
        allowed_request = parse_read_spec("docs/brief.md@cites")
        allowed_request.allow_outside = True
        allowed_item, *allowed = asyncio.run(read_batch(
            [allowed_request], root=home_cites, tracker=BudgetTracker(Budget()), artifacts=alias_store))
        with monkeypatch.context() as watching:
            for name in ("isfile", "isdir"):
                watching.setattr(os.path, name, watched(getattr(os.path, name)))
            spaced, *spaced_reads = read_many(["docs/spaced.md@cites"], root=home_cites)
        allowed_request = parse_read_spec("docs/spaced.md@cites")
        allowed_request.allow_outside = True
        spaced_far, *far_reads = asyncio.run(read_batch(
            [allowed_request], root=home_cites, tracker=BudgetTracker(Budget()), artifacts=alias_store))
    assert not hosts_reached and inside_only.body == item.body == object_form.body
    assert not asked_outside, asked_outside
    missing_through, host_row = f"{reader._clip(through)} - not found", "//host/share dir/x.txt - outside cwd"
    assert spaced.body.split("\n") == [
        f"{reader._clip(far.as_posix())} - outside cwd", missing_through,
        "/usr/bin/tool.exe - outside cwd", "src/gone.txt - not found", host_row]
    assert [(r.path, r.range) for r in spaced_reads] == [("src/small.txt", None)]
    assert spaced_far.body.split("\n") == [
        missing_through, "/usr/bin/tool.exe - not found", "src/gone.txt - not found", host_row]
    assert [r.path.split("/")[-2:] for r in far_reads] == [["far away", "cited.txt"], ["src", "small.txt"]]
    assert far_reads[0].body == "1: FAR_AWAY"
    assert allowed_item.body.split("\n") == rows_before_outside + [
        "../../no_outside.txt - not found", "//host/share/x.txt - outside cwd"]
    assert [r.body for r in allowed if r.path.endswith("outside_cite.txt")] == ["1: SECRET_OUTSIDE"]

    first_page, *page_reads = read_many(["thirty.md@cites"], root=home_cites)
    assert len(page_reads) == 32 and first_page.meta["continuation"] == "thirty.md@cites:33"
    _, last_read = read_many([first_page.meta["continuation"]], root=home_cites)
    assert last_read.path == "many/n33.txt" and "n33" in last_read.body
    empty, folder, lost = read_many(["nothing.md@cites", "src@cites", "brief.md@cites"], root=home_cites)
    assert (empty.status, folder.status, lost.status) == ("no_match", "error", "missing")
    assert lost.meta["continuation"] == "docs/brief.md@cites"
    (beyond,) = read_many([str(tmp_path / "outside_cite.txt") + "@cites"], root=home_cites)
    assert beyond.status == "error" and "escapes" in beyond.message
    late, _ = reader._cites_item(parse_read_spec("docs/brief.md@cites"), home_cites, 0.0)
    assert late.status == "error" and "deadline" in late.message
    for refused_spec in ("a.md@cites:0", {"each": "x", "read": "@cites"}, {"compare": ["a.md@cites", "a.md"]}):
        with pytest.raises(specs_mod.SpecError):
            parse_read_spec(refused_spec)
    plain_dir = tmp_path / "plain_cites"
    (plain_dir / "sub").mkdir(parents=True)
    (plain_dir / "sub" / "short.txt").write_text("s\n", encoding="utf-8")
    (plain_dir / "doc.md").write_text("See short.txt\n", encoding="utf-8")
    with monkeypatch.context() as m:
        m.setattr(reader, "SUGGEST_SCAN_LIMIT", 1)
        (uncounted,) = read_many(["doc.md@cites"], root=plain_dir.resolve())
    assert uncounted.body == "short.txt - not looked up"

    # A name that touches other text is read, a name joined into a longer one never is, and a JSON document's
    # strings are read as it holds them.
    def cites(name, document, budget=None):
        (cite_repo / name).write_text(document, encoding="utf-8")
        item, *reads = read_many([f"{name}@cites"], budget, root=home_cites)
        return item, reads

    def shown(reads):
        return [(r.path, None if r.range is None else [int(row.split(":")[0]) for row in r.body.split("\n")])
                for r in reads]

    def missing(*names):
        return "\n".join(f"{name} - not found" for name in names)

    item, reads = cites("ticket.json", json.dumps({
        "path": "docs/has space.txt",
        "body": "- src/small.txt\n- src/$id.tsx:2\n- src/gone.txt\nThen src/ranged.txt:1, 3-4\nSee docs/beside.md",
    }))
    assert shown(reads) == [
        ("docs/has space.txt", None), ("src/small.txt", None), ("src/$id.tsx", [2]), ("src/ranged.txt", [1, 3, 4]),
        ("docs/beside.md", None)]
    assert item.body == missing("src/gone.txt")
    item, reads = cites(
        "touching.md",
        "alpha_unique.txt's see\u2014hashed.txt **src/ranged.txt**:5 |src/part.txt|src/nowhere.qqq| "
        "HEAD:src/past.txt src/rev.txt-style @docs/beside.md tests/test_x.py\\nsrc/small.txt\n")
    assert shown(reads) == [
        ("src/alpha_unique.txt", None), ("src/hashed.txt", None), ("src/ranged.txt", [5]), ("src/part.txt", None),
        ("src/past.txt", None), ("src/rev.txt", None), ("docs/beside.md", None), ("tests/test_x.py", None),
        ("src/small.txt", None)]
    assert item.body == missing("src/nowhere.qqq", "src/rev.txt-style", "@docs/beside.md")
    longer = ["_small.txt", "src/small.txt.bak", "docs/gone/beside.md", "docs/@small.txt", "tools\\nsmall.txt"]
    item, reads = cites(
        "longer.md", " ".join([*longer, "src/*.txt", "*/small.txt", "https://example.com/?f=src/large.txt"]) + "\n")
    assert not reads and item.body == missing(*longer), item.body
    item, reads = cites("two.md", "|src/gone.txt|src/nowhere.qqq|\n")
    assert not reads and item.body == missing("src/gone.txt", "src/nowhere.qqq")
    item, reads = cites(
        "tails.md",
        "`tests/test_x.py::test_a src/hashed.txt::test_b`\n`docs/has space.txt:1: a | b`\n"
        '"src/ranged.txt:10: the caller in src/part.txt changes too"\n'
        "src/small.txt::a,src/past.txt:2|src/rev.txt:3\n")
    assert shown(reads) == [
        ("tests/test_x.py", None), ("src/hashed.txt", None), ("docs/has space.txt", [1]), ("src/ranged.txt", [10]),
        ("src/part.txt", None), ("src/small.txt", None), ("src/past.txt", [2]), ("src/rev.txt", [3])]
    assert not item.body, item.body
    item, reads = cites(
        "lists.md", "src/ranged.txt:1, 3-4 and (src/hashed.txt:1,\n3). |src/part.txt:1, 3|\n")
    assert shown(reads) == [("src/ranged.txt", [1, 3, 4]), ("src/hashed.txt", [1, 3]), ("src/part.txt", [1, 3])]
    assert not item.body, item.body
    # A name after a line list and a comma is not taken for a line, whatever digit it starts with.
    for name, body in (("src/2.txt", "two\n"), ("src/001_init.txt", "init\n"), ("www.conf", "conf\n")):
        (cite_repo / name).write_text(body, encoding="utf-8")
    item, reads = cites(
        "after_lists.md",
        "docs/beside.md:1, 2.txt\nsrc/ranged.txt:4, 001_init.txt\nsrc/part.txt:2, 9-gone.txt\n"
        "src/past.txt:3, 3.5 MB\nsrc/rev.txt:1, 2|\nsrc/hashed.txt:1, 3-4\\n-\n"
        "src/small.txt:2/3\nexample.com:8080/path\nedit www.conf first\n")
    assert shown(reads) == [
        ("docs/beside.md", [1]), ("src/2.txt", None), ("src/ranged.txt", [4]), ("src/001_init.txt", None),
        ("src/part.txt", [2]), ("src/past.txt", [3]), ("src/rev.txt", [1, 2]), ("src/hashed.txt", [1, 3, 4]),
        ("src/small.txt", [2]), ("www.conf", None)]
    assert item.body == missing("9-gone.txt"), item.body
    # In a code span too, a name after a line list is read as a name; a path inside a URL is none.
    item, reads = cites("listed_name.md", "`src/ranged.txt:4, 001_init.txt`\n")
    assert shown(reads) == [("src/ranged.txt", [4]), ("src/001_init.txt", None)] and not item.body, item.body
    item, reads = cites("url_path.md", "x=https://example.com/a=/src/small.txt\n")
    assert not reads and not item.body, (item.body, reads)
    # A long name resolves as a short one does, and nothing outside cwd is asked about however long it is.
    pad, deep = "./" * 600, "x/" * 600
    leaving = [f"../{pad}outside_cite.txt", f"../{pad}no_outside.txt", f"../{deep}a.txt"]
    item, reads = cites("long_names.md", "\n".join([f"src/{pad}small.txt", *leaving, f"{deep}a.txt"]) + "\n")
    assert shown(reads) == [("src/small.txt", None)], item.body
    assert item.body.split("\n") == [f"{reader._clip(name)} - outside cwd" for name in leaving] + [
        f"{reader._clip(deep + 'a.txt')} - not found"]
    item, reads = cites("command.md", "`/usr/bin/tool --in=src/small.txt`\n")
    assert shown(reads) == [("src/small.txt", None)] and not item.body, item.body
    # A line range is read in each of its forms; one that is not understood names the whole file.
    item, reads = cites("forms.md", "\n\n".join([
        "src/ranged.txt#L3-5", "[x](src/hashed.txt#L2\u2013L4)", "src/small.txt:1-L2", "src/part.txt#L2,L4",
        "src/past.txt:2:5-4:3", "src/rev.txt:2..4", "docs/beside.md:1-2nd", "src/large.txt:12-based"]) + "\n")
    assert shown(reads) == [
        ("src/ranged.txt", [3, 4, 5]), ("src/hashed.txt", [2, 3, 4]), ("src/small.txt", [1, 2]),
        ("src/part.txt", [2, 4]), ("src/past.txt", [2, 3, 4]), ("src/rev.txt", [2, 3, 4]), ("docs/beside.md", None),
        ("src/large.txt", [12])]
    assert not item.body, item.body
    # A number after white space may be a count: it is read when the file has it, and listed only when a mark holds
    # the citation and nothing else.
    (cite_repo / "src" / "3+4.txt").write_text("sum\n", encoding="utf-8")
    item, reads = cites("measures.md", "\n\n".join([
        "src/small.txt:2, 75 ms per call", "src/part.txt:3, 90% of it", "src/past.txt:3, 4,000 rows",
        "- src/rev.txt:2,\n7. next item", "src/hashed.txt:1, 3 for the rule", "src/$id.tsx:1 - 2 rows",
        "src/ranged.txt:4, 75.", "| docs/beside.md:1, 9 | ms |\nsrc/alpha_unique.txt", "src/large.txt:1,", "3 more",
        "tests/test_x.py:1, 3+4.txt", "url=https://example.com/blob/src/gone.txt"]) + "\n")
    assert not item.body, item.body
    assert shown(reads) == [
        ("src/small.txt", [2]), ("src/part.txt", [3]), ("src/past.txt", [3, 4]), ("src/rev.txt", [2]),
        ("src/hashed.txt", [1, 3]), ("src/$id.tsx", [1, 2]), ("src/ranged.txt", [4]), ("docs/beside.md", [1]),
        ("src/alpha_unique.txt", None), ("src/large.txt", [1]), ("tests/test_x.py", [1]), ("src/3+4.txt", None)]
    item, reads = cites("marked.md", "\n\n".join([
        "`src/ranged.txt:4, 75`", "[x](docs/beside.md:1, 9)", '"src/part.txt:2 - 77"', "`src/small.txt:1, 90%`"]) + "\n")
    assert item.body.split("\n") == [
        "src/ranged.txt:4, 75 - lines past the end (the file has 10 line(s))",
        "docs/beside.md:1, 9 - lines past the end (the file has 2 line(s))",
        "src/part.txt:2 - 77 - lines past the end (the file has 5 line(s))"]
    assert shown(reads) == [
        ("src/ranged.txt", [4]), ("docs/beside.md", [1]), ("src/part.txt", [2, 3, 4, 5]), ("src/small.txt", [1])]
    # A pair of _ or ~ runs around words is no part of a name; a name as written wins, and a lone run stays.
    (cite_repo / "src" / "_init.txt").write_text("init\n", encoding="utf-8")
    item, reads = cites("emphasis.md", "\n\n".join([
        "_See src/small.txt_", "__src/ranged.txt:2, 4__", "_src/part.txt and src/gone.txt._",
        "~~src/past.txt~~:3 and ~~src/nowhere.qqq~~", "_init.txt and docs/beside.md_", "_small.txt"]) + "\n")
    assert item.body == missing("src/gone.txt", "src/nowhere.qqq", "_small.txt")
    assert shown(reads) == [
        ("src/small.txt", None), ("src/ranged.txt", [2, 4]), ("src/part.txt", None), ("src/past.txt", [3]),
        ("src/_init.txt", None), ("docs/beside.md", None)]
    # A name keeps its own _ when no run can be told to close a pair, though the name without it exists.
    item, reads = cites("own_underscore.md", "\n\n".join([
        "Edit _small.txt:2 and keep every test_ name.", "See _ranged.txt's head; names end in rows_*.",
        "_src/past.txt is the entry point_", "_hashed.txt is old.", "This too._", "_rev.txt and `a._`",
        "_src/part.txt is the old (one)_", f"_{home_cites / 'docs' / 'beside.md'} is the entry point_"]) + "\n")
    assert item.body == missing("_small.txt:2", "_ranged.txt", "_src/past.txt", "_hashed.txt", "_rev.txt"), item.body
    assert shown(reads) == [("src/part.txt", None), ("docs/beside.md", None)]
    # An unmarked absolute path goes on through the spaces of the folders it names, in cwd or above it.
    for folder in ("src", "old notes", "docs"):
        (tmp_path / "my home" / "repo" / folder).mkdir(parents=True)
    spaced_repo = (tmp_path / "my home" / "repo").resolve()
    for name, body in (("src/a.txt", numbered(6)), ("old notes/b.txt", "b\n"), ("old notes/c.txt", numbered(3)),
                       ("docs/has space.txt", "spaced\n"), ("../other.txt", "other\n")):
        (spaced_repo / name).write_text(body, encoding="utf-8")
    gone, other = spaced_repo / "old notes" / "gone.txt", spaced_repo.parent / "other.txt"
    doubled = f"{spaced_repo.parent.parent}{os.sep * 2}{Path('my home', 'repo', 'old notes', 'c.txt')}"
    (spaced_repo / "doc.md").write_text(
        f"{spaced_repo / 'src' / 'a.txt'}:3, 5 and\n\n--in={spaced_repo / 'old notes' / 'b.txt'}\n\n"
        f"({spaced_repo / 'docs' / 'has space.txt'}).\n\n`tool {spaced_repo / 'old notes' / 'c.txt'}:2`\n\n"
        f"{gone}\n\n{other}\n\n{doubled}:3\n", encoding="utf-8")
    item, *reads = read_many(["doc.md@cites"], root=spaced_repo)
    assert item.body.split("\n") == [
        f"{reader._clip(str(gone))} - not found", f"{reader._clip(str(other))} - outside cwd"]
    assert shown(reads) == [
        ("src/a.txt", [3, 5]), ("old notes/b.txt", None), ("docs/has space.txt", None),
        ("old notes/c.txt", [2, 3])]
    # An absolute path with a space ends before a ; that a second name follows.
    (spaced_repo / "joined.md").write_text(f"`{spaced_repo / 'old notes' / 'c.txt'};src/a.txt`\n", encoding="utf-8")
    item, *reads = read_many(["joined.md@cites"], root=spaced_repo)
    assert shown(reads) == [("old notes/c.txt", None), ("src/a.txt", None)] and not item.body, item.body
    # JSON with escapes that stands beside other text is read as it holds its strings.
    item, reads = cites("beside_json.md", "".join((
        json.dumps({"body": "```\nsrc/small.txt\nsrc/ranged.txt\n```\nSee\ndocs/beside.md"}), "\n",
        json.dumps({"body": "src/gone.txt\nsrc/part.txt:2"}), "\n\n",
        "A sentence.\n\n```json\n", json.dumps({"body": "first\nsrc/past.txt"}, indent=2), "\n```\n\n",
        json.dumps("src/hashed.txt\nsrc/large.txt"), "\n\n", '"src\\rev.txt"\n')))
    assert shown(reads) == [
        ("src/small.txt", None), ("src/ranged.txt", None), ("docs/beside.md", None), ("src/part.txt", [2]),
        ("src/past.txt", None), ("src/hashed.txt", None), ("src/large.txt", None), ("src/rev.txt", None)]
    assert item.body == missing("src/gone.txt"), item.body
    # A quoted string that may be a path or JSON gets a row as written only when an escape cut or made a name in a
    # row of its decoded text, or that text names nothing and the string ends in a suffix. The files it names are
    # read, and make no row.
    (cite_repo / "lib").mkdir()
    (cite_repo / "lib" / "otes.md").write_text("otes\n", encoding="utf-8")
    item, reads = cites("quoted.md", "\n\n".join([
        r'"src\new.txt"', r'`"src\tools\rows.txt:4"`', r'"old notes\new.txt"', r'"src\new.txt\readme"',
        r'"\temp\notes.txt"', r'"..\new.txt"', r'"src/3\u002b4.txt"', r'"See\ndocs/beside.md"',
        r'"Steps:\nsrc/gone.txt"', r'"We changed src/small.txt\nand docs/beside.md"',
        r'`"Changed src/part.txt\nChanged src/gone.py\n"`', r'"docs\notes.md"', r'"src\n.txt"']) + "\n")
    assert item.body.split("\n") == [
        *missing(r"src\new.txt", r"src\tools\rows.txt:4", r"old notes\new.txt", r"src\new.txt\readme").split("\n"),
        r"\temp\notes.txt - outside cwd", r"..\new.txt - outside cwd",
        *missing("src/gone.txt", "src/gone.py", r"src\n.txt").split("\n")]
    assert shown(reads) == [
        ("src/3+4.txt", None), ("docs/beside.md", None), ("src/small.txt", None), ("src/part.txt", None),
        ("lib/otes.md", None)]
    item, reads = cites("found.md", "\n\n".join([
        r'"Update docs\n\notes.md lists them"', r'"See src\\small.txt for details"',
        r'"See [x](src/3%2B4.txt)\nnow"', r'"Uses src/part.txt in\nos.environ"']) + "\n")
    assert shown(reads) == [
        ("lib/otes.md", None), ("src/small.txt", None), ("src/3+4.txt", None), ("src/part.txt", None)], item.body
    assert not item.body, item.body
    item, reads = cites(
        "sentence.md", r'"Fix parser\n\nTouches src/part.txt and src/gone.py, see docs/beside.md"' + "\n")
    assert shown(reads) == [("src/part.txt", None), ("docs/beside.md", None)], item.body
    assert item.body == missing("src/gone.py"), item.body
    item, reads = cites("only_path.md", r'"src\rev.txt"' + "\n")
    assert shown(reads) == [("src/rev.txt", None)] and not item.body, item.body
    item, reads = cites("only_gone.md", r'"src\new.txt"' + "\n")
    assert not reads and item.body == missing(r"src\new.txt"), item.body

    # The scan's cost follows the document's size, in time and in memory.
    for heavy in (
        "".join(f"[link](a{' ' * 30000}b)\n" for _ in range(5)),
        "a".join("`" * run for run in range(1, 1501)),
        "(" * 20000,
        "src/small.txt::" * 2000,
        "_a " * 20000 + "b__ " * 20000,
        f"{cite_repo}/x " * 3000,
        '[{"a\\n": ' * 4000,
        "/" * 100000,
        '"' + "a\\n" * 10000 + '"',
    ):
        item, reads = cites("heavy.md", f"docs/beside.md\n{heavy}\n", Budget(time_s=10))
        assert item.status == "ok" and reads[0].path == "docs/beside.md", item.message
    (cite_repo / "image.md").write_text(
        f"docs/beside.md ![inline](data:image/png;base64,{'A' * (1 << 20)})\n", encoding="utf-8")
    tracemalloc.start()
    try:
        item, _ = reader._cites_item(parse_read_spec("image.md@cites"), home_cites, time.monotonic() + 30)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert item.status == "ok" and peak < 50 << 20, (item.message, peak)

    # A listed path that now runs through a link out of the root is not a file to read, to count the lines of, or
    # to take a suffix from.
    jump_repo, far_jump = tmp_path / "jump_repo", tmp_path / "far_jump"
    seed_git(jump_repo, {"jump/inner.zzl": "in\n", "doc.md": "inner.zzl:99 absent.zzl\n"})
    far_jump.mkdir()
    (far_jump / "inner.zzl").write_text("row\n" * 7, encoding="utf-8")
    shutil.rmtree(jump_repo / "jump")
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(far_jump), str(jump_repo / "jump"))
    else:
        (jump_repo / "jump").symlink_to(far_jump, target_is_directory=True)
    item, *reads = read_many(["doc.md@cites"], root=jump_repo.resolve())
    assert not reads and item.body == "inner.zzl:99 - outside cwd", (item.body, reads)
    (jump_repo / "long.md").write_text(f"jump/{deep}a.txt\n", encoding="utf-8")
    item, *reads = read_many(["long.md@cites"], root=jump_repo.resolve())
    assert not reads and item.body == f"{reader._clip(f'jump/{deep}a.txt')} - outside cwd", (item.body, reads)

    # p. edit text may be a list of parts copied from files as read and from kept results, all resolved first.
    types_mod = importlib.import_module("batch_ops.types")
    editor_mod = importlib.import_module("batch_ops.editor")
    render_mod = importlib.import_module("batch_ops.render")
    parts = tmp_path / "parts"
    parts.mkdir()
    mv_bytes = b"import os\r\ndef keep():\r\n    return 1\r\ndef moved():\r\n    return 2\r\n"
    (parts / "mv.py").write_bytes(mv_bytes)
    (parts / "other.txt").write_bytes(b"o1\no2\no3\n")
    sha = hashlib.sha256(mv_bytes).hexdigest()[:12]
    alias_store.bind(parts.resolve(), "gen", b"g1\ng2\n", ".txt", "parts test")

    def apply_parts(edits=(), new_files=(), deletes=(), renames=()):
        bundle = types_mod.EditRequestBundle(
            edits=[specs_mod.parse_edit_spec(e) for e in edits],
            new_files=specs_mod.parse_new_files(list(new_files)),
            deletes=list(deletes), renames=[specs_mod.parse_rename(r) for r in renames], cwd=str(parts),
        )
        return asyncio.run(editor_mod.apply_edits(bundle, root=parts, artifacts=alias_store))

    def file_part(path, span, since=None):
        return {"path": path, "range": span, "since": since or sha}

    stale = apply_parts(edits=[{"path": "other.txt", "search": "o2\n", "replace": [file_part("mv.py", "4-5", "0" * 12)]}])
    assert not stale.ok and any("changed since it was read" in error for error in stale.errors)
    assert (parts / "other.txt").read_bytes() == b"o1\no2\no3\n"

    outside_sha = hashlib.sha256(outside.read_bytes()).hexdigest()[:12]
    bin_bytes, latin_bytes = b"a\x00b\n", b"caf\xe9\n"
    (parts / "bin.dat").write_bytes(bin_bytes)
    (parts / "lat.txt").write_bytes(latin_bytes)
    bin_sha = hashlib.sha256(bin_bytes).hexdigest()[:12]
    latin_sha = hashlib.sha256(latin_bytes).hexdigest()[:12]
    copy_new = lambda source, since=None, span="1": [{"path": "cp.txt", "content": [file_part(source, span, since)]}]
    for refused_args in (
        {"new_files": copy_new("mv.py"), "deletes": ["mv.py"]},
        {"new_files": copy_new("mv.py"), "renames": [{"from": "mv.py", "to": "mv3.py"}]},
        {"new_files": [{"path": "mv.py", "content": "x\n", "overwrite": True}, *copy_new("mv.py")]},
        {"new_files": copy_new("../outside.txt", outside_sha)},
        {"new_files": copy_new("bin.dat", bin_sha)},
        {"new_files": copy_new("lat.txt", latin_sha)},
        {"new_files": copy_new("gone.txt", sha)},
        {"new_files": copy_new("mv.py", sha, "4-9")},
    ):
        assert not apply_parts(**refused_args).ok
        assert (parts / "mv.py").read_bytes() == mv_bytes and outside.read_bytes() == b"keep\n"
        assert not (parts / "cp.txt").exists() and not (parts / "mv3.py").exists()
    binary = apply_parts(new_files=copy_new("bin.dat", bin_sha))
    assert not binary.ok and any("binary source" in error for error in binary.errors)

    moved = apply_parts(
        edits=[
            {"path": "mv.py", "range": "4-5", "since": sha, "replace": ""},
            {"path": "mv.py", "range": "1", "since": sha,
             "replace": [file_part("mv.py", "1-1"), "from mv2 import moved\n"]},
            {"path": "other.txt", "search": "o2\n", "replace": [file_part("mv.py", "3-3")]},
        ],
        new_files=[{"path": "mv2.py", "content": ["# moved\n", file_part("mv.py", "4-5"), {"artifact": "gen:2-2"}]}],
    )
    assert moved.ok, moved.errors
    assert (parts / "mv.py").read_bytes() == b"import os\r\nfrom mv2 import moved\r\ndef keep():\r\n    return 1\r\n"
    assert (parts / "mv2.py").read_bytes() == b"# moved\r\ndef moved():\r\n    return 2\r\ng2\r\n"
    assert (parts / "other.txt").read_bytes() == b"o1\n    return 1\no3\n"
    moved_text = render_mod.render_edit_report(moved)
    assert "copied 2 line(s) from mv.py:4-5" in moved_text
    assert "copied 1 line(s) from artifact:gen:2-2" in moved_text
    assert not any("return 2" in (change.message or "") for change in moved.changes)

    for bad_parts in (
        {"path": "mv.py", "search": "x", "replace": []},
        {"path": "mv.py", "search": "x", "replace": [{**file_part("mv.py", "1"), "lines": "1"}]},
    ):
        with pytest.raises(specs_mod.SpecError):
            specs_mod.parse_edit_spec(bad_parts)

    cli_src = b"c1\nc2\n"
    (parts / "cli_src.txt").write_bytes(cli_src)
    cli_part = file_part("cli_src.txt", "2-2", hashlib.sha256(cli_src).hexdigest()[:12])
    cli_mod = importlib.import_module("batch_ops.cli")
    dict_payload = {"new_files": {"cli_dict.txt": [cli_part]}}
    assert cli_mod.main(["edit", "--root", str(parts), "--payload", json.dumps(dict_payload)]) == 1
    assert not (parts / "cli_dict.txt").exists()
    cli_payload = {"new_files": [{"path": "cli_copy.txt", "content": [cli_part]}]}
    assert cli_mod.main(["edit", "--root", str(parts), "--payload", json.dumps(cli_payload)]) == 0
    assert (parts / "cli_copy.txt").read_bytes() == b"c2\n"
    (parts / "cli_rb.txt").write_bytes(b"a\n")
    cli_fail = ["--verify", "exit 1"]
    rb_payload = {"edits": [{"path": "cli_rb.txt", "search": "a", "replace": "b"}]}
    assert cli_mod.main(["edit", "--root", str(parts), "--payload", json.dumps(rb_payload), *cli_fail]) != 0
    assert (parts / "cli_rb.txt").read_bytes() == b"b\n"
    rb_payload = {"edits": [{"path": "cli_rb.txt", "search": "b", "replace": "c"}]}
    assert cli_mod.main(["edit", "--root", str(parts), "--payload", json.dumps(rb_payload), *cli_fail,
                         "--rollback"]) != 0
    assert (parts / "cli_rb.txt").read_bytes() == b"b\n"

    async def call(session, name, args):
        return await asyncio.wait_for(session.call_tool(name, args), 20)

    live: dict[str, str] = {}  # live server results the transcript report below must recognise

    # A call that leaves out cwd runs in CLAUDE_PROJECT_DIR, else the server's folder, and says which.
    server = importlib.import_module("batch_ops.server")

    def served(tool, **args):
        return _text(asyncio.run(tool(**args))).replace("\r", "").split("\n")

    def listed():
        return [t.description for t in asyncio.run(server.mcp.list_tools())]

    def rootless(report):
        return not any(line.startswith("root: ") for line in report)

    elsewhere_cwd = tmp_path / "elsewhere_cwd"
    elsewhere_cwd.mkdir()
    (elsewhere_cwd / "only_here.txt").write_text("here\n", encoding="utf-8")
    home = repo.resolve()
    shows = "import os; print(os.getcwd()); print('project', os.environ.get('CLAUDE_PROJECT_DIR'))"
    with monkeypatch.context() as m:
        m.chdir(elsewhere_cwd)
        m.setenv("CLAUDE_PROJECT_DIR", str(repo))
        report = served(server.batch_read, specs=["notes.txt"])
        assert report[1] == f"root: {home}" and "1: keep" in report
        assert all(f"cwd: omit for {home}, else absolute." in text for text in listed())
        report = served(server.batch_run, commands=[{"argv": [sys.executable, "-c", shows]}])
        assert report[1] == f"root: {home}" and str(home) in report and "project None" in report
        report = served(server.batch_run, commands=[
            {"argv": [sys.executable, "-c", shows], "env": {"CLAUDE_PROJECT_DIR": "own"}}])
        assert "project own" in report
        report = served(server.batch_edit, new_files={"rootless.txt": "r\n"},
                        verify={"argv": [sys.executable, "-c", shows + "; raise SystemExit(1)"]})
        assert report[1] == f"root: {home}" and str(home) in report and "project None" in report
        (repo / "rootless.txt").unlink()
        report = served(server.batch_read, specs=[], cwd="  ")
        assert report[0].startswith("# batch_read error") and report[1] == f"root: {home}"
        for extra in ({}, {"specs": ["notes.txt"]}):
            report = served(server.batch_read, mode="survey", **extra)
            assert report[1] == f"root: {home}" and sum(line.startswith("root: ") for line in report) == 1
        report = served(server.batch_read, specs=["only_here.txt"], cwd=str(elsewhere_cwd))
        assert "1: here" in report and rootless(report)
        m.setenv("CLAUDE_PROJECT_DIR", str(tmp_path / "gone_root"))
        texts = listed()
        assert len(texts) == 3 and all("cwd: absolute working directory." in text for text in texts)
        for tool, args in ((server.batch_read, {"specs": ["notes.txt"]}),
                           (server.batch_run, {"commands": ["git --version"]}),
                           (server.batch_edit, {"new_files": {"n.txt": "n\n"}})):
            report = served(tool, **args)
            assert any("cwd does not exist" in line for line in report) and rootless(report)
        m.delenv("CLAUDE_PROJECT_DIR")
        assert all(f"cwd: omit for {elsewhere_cwd.resolve()}, else absolute." in text for text in listed())
        report = served(server.batch_read, specs=["only_here.txt"])
        assert report[1] == f"root: {elsewhere_cwd.resolve()}" and "1: here" in report

    # A read stopped at the deadline keeps its path, and next: repeats it.
    (cite_repo / "slow.md").write_text("src/small.txt and src/ranged.txt:2-3\n", encoding="utf-8")
    real_read = reader._read_one

    def slow_read(*args):
        time.sleep(1.5)  # past the 1 s floor on a read batch's deadline
        return real_read(*args)

    with monkeypatch.context() as m:
        m.setattr(reader, "_read_one", slow_read)
        report = served(server.batch_read, specs=["slow.md@cites"], budget={"time_s": 1}, cwd=str(cite_repo))
    assert [line for line in report if line.startswith(("[R2]", "[R3]"))] == [
        "[R2] error src/small.txt src/small.txt", "[R3] error src/ranged.txt:2-3 src/ranged.txt"], report
    (again,) = [line.partition("specs=")[2] for line in report if line.startswith("next: ")]
    assert json.loads(again) == ["src/small.txt", "src/ranged.txt:2-3"]
    assert "  2 file(s) cited; 2 follow; 0 unresolved" in report
    report = served(server.batch_read, specs=json.loads(again), cwd=str(cite_repo))
    assert {"1: row 1", "3: row 3", "2: row 2"} <= set(report) and not any(" error " in line for line in report)

    async def session_run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await asyncio.wait_for(session.initialize(), 20)
                assert "prefixed names" in (init.instructions or "")
                assert "load all three in one request" in (init.instructions or "")

                tools = await asyncio.wait_for(session.list_tools(), 20)
                assert sorted(t.name for t in tools.tools) == ["batch_edit", "batch_read", "batch_run"]
                removed = {
                    "batch_read": ["requests", "tokens", "item_tokens", "time_s", "max_output", "max_files"],
                    "batch_run": ["specs", "tokens", "item_tokens", "time_s", "max_output"],
                    "batch_edit": ["max_files", "tokens"],
                }
                for tool in tools.tools:
                    props = tool.inputSchema["properties"]
                    assert "budget" in props
                    assert not [name for name in removed[tool.name] if name in props]
                    if tool.name == "batch_edit":
                        assert "full_diff" in props and "diff" in props
                    if tool.name == "batch_run":
                        assert "slices" in (tool.description or "")

                res = await call(session, "batch_read", {
                    "specs": ["notes.txt", {"grep": "needle_token", "paths": ["."]}, {}, "grep:zz_absent_zz"],
                    "cwd": str(repo)})
                assert not res.isError and res.structuredContent is None
                items = _items(res)
                assert [i["status"] for i in items[1:]] == ["ok", "error", "no_match"]
                assert items[0]["status"] == "ok"
                text = _text(res).replace("\\", "/")
                assert re.match(r"# batch_read \(files\) build [0-9a-f]{7}\n", text)
                assert "must have exactly one of" in text and "unknown read kind" not in text
                assert "src/a.txt" in text and "ignored/hit.txt" not in text
                assert "1 gitignored path(s) not searched" in text
                res = await call(session, "batch_read", {
                    "specs": [{"grep": "needle_census", "paths": ["hits"], "mode": "files", "label": "hs2"},
                              {"each": "hs2", "read": ":1-1", "limit": 3}],
                    "cwd": str(repo)})
                each_items = _items(res)
                assert not res.isError and len(each_items) == 5
                assert all(i["status"] == "ok" for i in each_items)
                assert [slash(i["path"]) for i in each_items[2:]] == ["hits/f01.txt", "hits/f02.txt", "hits/f03.txt"]
                assert "30 file(s) listed by hs2; 3 read; 27 past limit 3" in _text(res)
                res = await call(session, "batch_read", {
                    "specs": [{"grep": "needle_token", "paths": ["ignored"], "ignored": True}],
                    "cwd": str(repo)})
                assert not res.isError and _items(res)[0]["status"] == "ok"
                assert "ignored/hit.txt" in _text(res).replace("\\", "/")
                res = await call(session, "batch_read", {"specs": ["glob:**/a*/**/*.txt"], "cwd": str(repo)})
                text = _text(res).replace("\\", "/")
                assert "matches: 1" in text and text.count("aa/ab/x.txt") == 1
                res = await call(session, "batch_read", {
                    "specs": ["big.txt@context:block 1:0", {"grep": "needle_census [37]$", "paths": ["hits/f01.txt"]}],
                    "cwd": str(repo)})
                text = _text(res).replace("\r", "")
                assert "block 19:" in text and "3: needle_census 3" in text and "--" not in text.split("\n")
                res = await call(session, "batch_read", {"specs": [items[0]["handle"] + ":2-2"], "cwd": str(repo)})
                assert "2: old line" in _text(res) and "1: keep" not in _text(res)

                res = await call(session, "batch_read", {
                    "specs": ["notes.txt"], "budget": {"tokenz": 5}, "cwd": str(repo)})
                assert res.isError and "tokenz" in _text(res)
                assert re.match(r"# batch_read error build [0-9a-f]{7}\n", _text(res))
                res = await call(session, "batch_read", {"specs": [], "cwd": str(repo)})
                assert res.isError and re.match(r"# batch_read error build [0-9a-f]{7}\n", _text(res))

                res = await call(session, "batch_read", {"specs": ["notes.txt@target:1-2"], "cwd": str(repo)})
                assert (
                    "~~~\n=== [target lines 1-2: copy verbatim as search, or edit by range with since] ===\n"
                    "keep\nold line\n=== [end target] ==="
                ) in _text(res).replace("\r", "")

                res = await call(session, "batch_read", {"specs": ["big.txt"], "cwd": str(repo)})
                text = _text(res)
                assert "outline only" in text and "body 1-1 filler" not in text and '"big.txt:1-630" for all of it' in text
                live["outline"] = text
                res = await call(session, "batch_read", {"specs": ["big.txt:1-630"], "cwd": str(repo)})
                text = _text(res)
                assert "body 1-1 filler" in text and _items(res)[0]["status"] == "ok"
                (repo / "plain.csv").write_text("".join(f"{i},{2 * i},{3 * i}\n" for i in range(1, 1501)),
                                                encoding="utf-8")
                res = await call(session, "batch_read", {"specs": ["plain.csv"], "cwd": str(repo)})
                assert _items(res)[0]["status"] == "ok" and "1499,2998,4497" in _text(res)

                def block_groups(count):
                    return "".join(
                        f"block {k}:\n" + "".join(f"    body {k}-{j} filler text to take up room\n" for j in range(1, 21))
                        for k in range(1, count + 1))

                (repo / "mid.txt").write_text(block_groups(10), encoding="utf-8")
                res = await call(session, "batch_read", {"specs": ["mid.txt"], "cwd": str(repo)})
                assert "outline only" in _text(res)
                (repo / "small.txt").write_text(block_groups(6), encoding="utf-8")
                res = await call(session, "batch_read", {"specs": ["small.txt"], "cwd": str(repo)})
                assert _items(res)[0]["status"] == "ok" and "body 6-20 filler" in _text(res)
                res = await call(session, "batch_read", {
                    "specs": ["big.txt"], "budget": {"tokens": 4000}, "cwd": str(repo)})
                text = _text(res)
                assert "outline only" in text and '"big.txt:1-630" in parts' in text
                res = await call(session, "batch_read", {
                    "specs": ["big.txt:1-300", "big.txt:301-630", {"path": "big.txt", "range": "301-630"},
                              "big.txt:331-360", "big.txt:1-630"],
                    "budget": {"tokens": 5000}, "cwd": str(repo)})
                assert not res.isError
                assert [i["status"] for i in _items(res)] == ["ok", "deferred", "deferred", "ok", "deferred"]
                text = _text(res)
                assert "300:     body 15-5 filler" in text
                assert "\nheld back: 3 of 5 item(s), to fit the report limit; none of them failed. Read them with batch_read" in text
                next_line = [ln for ln in text.split("\n") if ln.startswith("next: call batch_read with specs=")]
                assert next_line and '"big.txt:301-630"' in next_line[0] and '"range": "301-630"' in next_line[0] and '"big.txt:1-630"' in next_line[0]

                res = await call(session, "batch_read", {"specs": ["doc.md@block:## Setup (local"], "cwd": str(repo)})
                text = _text(res)
                assert "## Setup (local)" in text and "setup paragraph" in text and "## Next" not in text
                res = await call(session, "batch_read", {"specs": ["doc.md@outline"], "cwd": str(repo)})
                text = _text(res)
                assert "## Setup (local)" in text and "## Next" in text and "Under Line" in text
                assert "bullet" not in text
                res = await call(session, "batch_read", {"specs": ["cut.md@block:# Top"], "cwd": str(repo)})
                assert 'read "cut.md:399-409" to continue' in _text(res)
                assert all(re.match(r"\d+: ", row) for row in _bodies(res)[0].split("\n"))

                # A long read numbers its first line, every 10th and the first after a gap; a short one numbers all.
                (repo / "sparse.txt").write_text("".join(f"line {n}\n" for n in range(1, 26)), encoding="utf-8")
                short_lines = [f"line {n}" for n in range(1, 26)]
                big_lines = (repo / "big.txt").read_text(encoding="utf-8").splitlines()

                def rows(lines, spans, numbered=None):
                    """The lines of the 1-based spans, those in `numbered` (None: all of them) with their number."""
                    return "\n".join(
                        f"{n}: {lines[n - 1]}" if numbered is None or n in numbered else lines[n - 1]
                        for first, last in spans for n in range(first, last + 1))

                res = await call(session, "batch_read", {
                    "specs": ["sparse.txt", "big.txt:15-75", "big.txt:15-74", "sparse.txt:1-999",
                              "big.txt@lines:1-35,101-135", "big.txt@lines:101-135,1-35"], "cwd": str(repo)})
                assert _bodies(res) == [
                    rows(short_lines, [(1, 25)], {1, 10, 20}),
                    rows(big_lines, [(15, 75)], {15, 20, 30, 40, 50, 60, 70}),
                    rows(big_lines, [(15, 74)]),
                    rows(short_lines, [(1, 25)]),
                    rows(big_lines, [(1, 35), (101, 135)], {1, 10, 20, 30, 101, 110, 120, 130}),
                    rows(big_lines, [(101, 135), (1, 35)], {101, 110, 120, 130, 1, 10, 20, 30}),
                ]

                # A cut read of several ranges continues with only the lines not yet shown.
                spec, got, followed = "big.txt@lines:1-40,601-630", [], []
                while spec and len(followed) < 20:
                    res = await call(session, "batch_read", {
                        "specs": [spec], "budget": {"tokens": 500}, "cwd": str(repo)})
                    shown = _bodies(res)[0].split("\n[... truncated:")[0]
                    got += [re.sub(r"^\d+: ", "", row) for row in shown.split("\n")]
                    more = re.search(r"(?m)^next: call batch_read with specs=(.*)$", _text(res).replace("\r", ""))
                    spec = json.loads(more.group(1))[0] if more else ""
                    followed.append(spec)
                assert re.fullmatch(r"big\.txt@lines:\d+-40,601-630", followed[0])
                assert got == [big_lines[n - 1] for n in (*range(1, 41), *range(601, 631))]

                res = await call(session, "batch_run", {"commands": [
                    {"argv": [sys.executable, "-c", "for n in range(1, 71): print('row', n)"], "label": "seventy"}],
                    "cwd": str(repo)})
                res = await call(session, "batch_read", {"specs": ["artifact:seventy"], "cwd": str(repo)})
                assert _bodies(res) == [rows([f"row {n}" for n in range(1, 71)], [(1, 70)], {1, *range(10, 71, 10)})]

                async def printed(specs, **extra):
                    return _text(await call(session, "batch_read", {"specs": specs, "cwd": str(repo), **extra}))

                # One report of each kind of item, for the transcript report to settle the shown lines from.
                live["long"] = await printed(["big.txt:1-300"])
                live["later"] = await printed(["big.txt:291-310"])
                live["apart"] = await printed(["big.txt:331-360"])
                live["cut"] = await printed(["big.txt:1-300"], budget={"tokens": 600})
                rest = re.search(r"(?m)^next: call batch_read with specs=(.*)$", live["cut"].replace("\r", ""))
                live["rest"] = await printed(json.loads(rest.group(1)))
                live["gaps"] = await printed(["big.txt@lines:1-70,201-270"])
                live["gap_line"] = await printed(["big.txt:100-100"])
                live["second_range"] = await printed(["big.txt:205-205"])
                live["grep_read"] = await printed([{"grep": "block 1:", "paths": ["big.txt"]}])
                live["each_outline"] = await printed(
                    [{"glob": "big.txt", "label": "bg"}, {"each": "bg", "read": "@outline"}])
                live["no_match"] = await printed(["big.txt@grep:zz_absent_zz"])
                live["blocks"] = await printed(["big.txt@block:block (12|25):"])
                live["top"] = await printed(["big.txt:1-3"])
                live["in_block"] = await printed(["big.txt:510-510"])

                # Items are sized as they render, so ten small files that fit a 4.4KB budget all show.
                res = await call(session, "batch_read", {
                    "specs": [f"hits/f{i:02d}.txt" for i in range(1, 11)], "budget": {"tokens": 1100}, "cwd": str(repo)})
                assert [i["status"] for i in _items(res)] == ["ok"] * 10
                assert len(_text(res).encode("utf-8")) <= 4400

                # A failed read is never held back, so the agent sees its error now, not after passing next: back.
                res = await call(session, "batch_read", {
                    "specs": [f"hits/f{i:02d}.txt" for i in range(1, 4)] + [f"nofile_{i:02d}.txt" for i in range(10)],
                    "budget": {"tokens": 600}, "cwd": str(repo)})
                assert [i["status"] for i in _items(res)][3:] == ["missing"] * 10

                # Failures after content fitting the budget, and failures still showing when they alone overflow it.
                (repo / "bins").mkdir()
                for n in range(16):
                    (repo / "bins" / f"b{n:02d}.dat").write_bytes(b"a\x00b\n")
                bin_specs = ["hits/f01.txt", "big.txt:1-630", *[f"bins/b{n:02d}.dat" for n in range(16)]]
                res = await call(session, "batch_read", {"specs": bin_specs, "budget": {"tokens": 1024}, "cwd": str(repo)})
                text = _text(res)
                bin_items = _items(res)
                assert bin_items[0]["status"] == "ok"
                assert [i["status"] for i in bin_items[2:18]] == ["binary"] * 16
                assert len(text.encode("utf-8")) <= 4096 and "report truncated" not in text
                res = await call(session, "batch_read", {"specs": bin_specs, "budget": {"tokens": 256}, "cwd": str(repo)})
                assert [i["status"] for i in _items(res)[2:18]] == ["binary"] * 16
                shutil.rmtree(repo / "bins")

                # No floor on the room: held-back notices and report lines fit the budget, uncut by the final cap.
                small = [f"hits/f{i:02d}.txt" for i in range(1, 31)]
                res = await call(session, "batch_read", {
                    "specs": small[:12], "budget": {"tokens": 600}, "cwd": str(repo)})
                text = _text(res)
                statuses = [i["status"] for i in _items(res)]
                assert len(text.encode("utf-8")) <= 2400 and "report truncated" not in text
                assert statuses[0] == "ok" and "deferred" in statuses
                res = await call(session, "batch_read", {
                    "specs": ["big.txt:1-630", *small[:11]], "budget": {"tokens": 600}, "cwd": str(repo)})
                text = _text(res)
                statuses = [i["status"] for i in _items(res)]
                assert len(text.encode("utf-8")) <= 2400 and "report truncated" not in text
                assert statuses[0] == "truncated" and "deferred" in statuses[1:]
                # The final cap cuts this report, which the first item's 512-byte minimum accepts, so its size is not asserted.
                res = await call(session, "batch_read", {
                    "specs": ["big.txt:1-630", *small[:20]], "budget": {"tokens": 600}, "cwd": str(repo)})
                crowded_items = _items(res)
                assert crowded_items[0]["status"] == "truncated" and crowded_items[0]["bytes_shown"] <= 512
                assert {i["status"] for i in crowded_items[1:]} == {"deferred"}

                # A held-back item shows its spec and that it was held back, with no counts from a read that never ran.
                res = await call(session, "batch_read", {
                    "specs": [
                        "big.txt:1-630",
                        "grep:needle_census in hits",
                        {"grep": "needle_census", "paths": ["hits"]},
                        {"glob": "hits/*.txt", "label": "held_glob"},
                        {"path": "big.txt", "range": "2-40"},
                    ],
                    "budget": {"tokens": 600}, "cwd": str(repo)})
                held_parts = _text(res).replace("\r", "").split("\n\n")
                held_note = "\n  held back to fit the report; listed whole in next:"
                for head in (
                    "[R2] deferred grep:needle_census in hits",
                    '[R3] deferred {"grep": "needle_census", "paths": ["hits"]}',
                    "[R4] deferred held_glob",
                    '[R5] deferred {"path": "big.txt", "range": "2-40"} big.txt',
                ):
                    assert head + held_note in held_parts

                res = await call(session, "batch_read", {
                    "specs": ["many.md"], "budget": {"tokens": 500}, "cwd": str(repo)})
                text = _text(res).replace("\r", "")
                next_line = [ln for ln in text.split("\n") if ln.startswith("next: call batch_read with specs=")]
                found = re.findall(r'"(artifact:[^:"]+:(\d+)-400)"', next_line[0]) if next_line else []
                assert len(found) == 1
                spec, first = found[0][0], int(found[0][1])
                assert first > 1
                assert f'more outline line(s): "{spec}"' in text
                assert f": ## Heading {first - 2}\n" in text and f": ## Heading {first - 1}\n" not in text
                res = await call(session, "batch_read", {"specs": [spec], "cwd": str(repo)})
                assert f"{first}: {4 * (first - 1) + 1}: ## Heading {first - 1}" in _text(res)
                assert ": ## Heading 399" in _text(res)
                assert all(re.match(r"\d+: \d+: ", row) for row in _bodies(res)[0].split("\n"))

                res = await call(session, "batch_read", {
                    "specs": ["big.txt:1-630"], "budget": {"tokens": 1000}, "cwd": str(repo)})
                assert not res.isError
                text = _text(res)
                lines = text.replace("\r", "").split("\n")
                assert re.search(r"(?m)^\d+: block 15:$", text)
                assert "    body 15-5 filler" not in text
                next_lines = [ln for ln in lines if ln.startswith("next: call batch_read with specs=")]
                assert next_lines and "big.txt:" in next_lines[0] and "cwd=" not in next_lines[0]
                assert not [ln for ln in lines if ln.startswith(("cwd:", "workspace:"))]
                assert [ln for ln in lines if ln.startswith("budget:")]
                assert "artifact:" not in text

                res = await call(session, "batch_read", {
                    "specs": ["big.txt@context:body:0"], "budget": {"tokens": 1000}, "cwd": str(repo)})
                assert "artifact:" in _text(res)

                res = await call(session, "batch_read", {"specs": ["git:log::(top)big.txt"], "cwd": str(repo / "hits")})
                assert not res.isError
                assert "(no commits touch" in _text(res)

                grep = {"grep": "needle_census", "paths": ["hits"], "max_matches": 5}
                res = await call(session, "batch_read", {"specs": [grep], "cwd": str(repo)})
                text = _text(res).replace("\\", "/")
                assert "300 match(es) in 30 file(s)" in text
                for i in range(1, 31):
                    assert f"hits/f{i:02d}.txt (10)" in text
                assert "=== hits/f05.txt (1 of 10) ===" in text and "=== hits/f06.txt" not in text

                res = await call(session, "batch_read", {"specs": ["grep:needle_census in hits/f02.txt hits/f03.txt"], "cwd": str(repo)})
                assert "20 match(es) in 2 file(s)" in _text(res)

                res = await call(session, "batch_read", {"specs": [{"git": "diff", "stat": True}], "cwd": str(repo)})
                assert "notes.txt |" in _text(res) and "@@" not in _text(res)

                res = await call(session, "batch_read", {"specs": [{**grep, "mode": "files"}], "cwd": str(repo)})
                text = _text(res).replace("\\", "/")
                for i in range(1, 31):
                    assert f"hits/f{i:02d}.txt (10)" in text
                assert "===" not in text and "needle_census 1" not in text

                bgrep = {"grep": "target_mark", "paths": ["blocks.txt"]}
                res = await call(session, "batch_read", {"specs": [{**bgrep, "blocks": True}], "cwd": str(repo)})
                text = _text(res).replace("\r", "")
                assert text.count("1- alpha:") == 1
                for row in ("3:     target_mark first", "9-     delta tail", "10- wide:", "125- ", "135- ",
                            "130:     target_mark deep"):
                    assert row in text
                assert not re.search(r"(?m)^(124|136|60)- ", text)
                assert "--" in text.split("\n")
                res = await call(session, "batch_read", {"specs": [bgrep], "cwd": str(repo)})
                assert "1- alpha:" not in _text(res)
                res = await call(session, "batch_read", {"specs": [{**grep, "blocks": True}], "cwd": str(repo)})
                text = _text(res).replace("\\", "/")
                assert "blocks skipped: 300 matches over 20" in text and "=== hits/f05.txt (1 of 10) ===" in text
                assert not re.search(r"(?m)^\d+- ", text)  # plain rows: no window lines past 20 matches

                start = time.monotonic()
                res = await call(session, "batch_run", {"commands": [
                    {"argv": [sys.executable, "-c", parent_script], "label": "slow", "timeout": 2},
                    {"argv": [sys.executable, "-c", "raise SystemExit(3)"], "label": "bad"},
                    {"argv": [sys.executable, "-c",
                              "import sys; sys.stdout.write(''.join(f'a\\x00b{i}\\n' for i in range(700)))"],
                     "label": "nul"},
                    {"cmd": "git --version ||| count", "label": "objslice"},
                    {"argv": [sys.executable, "-c", "print('x')"], "slices": ["grep:zzz"], "label": "emptied"},
                    {"argv": [sys.executable, "-c", "import sys; sys.stdout.write("
                              "'\\x1b[31mred\\x1b[0m\\n10%\\r50%\\r100%\\n' + 'same\\n' * 5)"], "label": "noisy"},
                ], "cwd": str(repo)})
                assert time.monotonic() - start < 15
                by_label = {i["label"]: i for i in _items(res)}
                ticks = {name: (proc / name).stat().st_size for name in ("parent_ticks", "child_ticks")}
                killed_at = time.monotonic()
                res_default = await call(session, "batch_run", {"commands": [
                    {"cmd": "echo shell_probe | tr a-z A-Z", "label": "auto"},
                    {"argv": [sys.executable, "-c", "print('hit 1'); print('x'); print('hit 2')"],
                     "slices": ["context:hit:0"], "label": "ctx0"},
                ], "cwd": str(repo)})
                default_text = _text(res_default).replace("\r", "")
                assert "3: hit 2" in default_text and "--" not in default_text.split("\n")
                assert {i["label"]: i["status"] for i in _items(res_default)}["auto"] == "ok"
                assert "SHELL_PROBE" in default_text
                assert re.search(r"ms bash - auto" if os.name == "nt" else r"ms sh - auto", default_text)
                assert by_label["slow"]["status"] == "timeout"
                assert by_label["bad"]["status"] == "error" and by_label["bad"]["exit_code"] == 3
                run_text = _text(res)
                assert by_label["nul"]["status"] == "ok"
                assert "a\\0b699" in run_text and "NUL bytes shown as" in run_text
                assert by_label["objslice"]["status"] == "ok" and by_label["objslice"]["exit_code"] == 0
                assert "git version" not in run_text
                assert "slices kept none of" in run_text and by_label["emptied"]["artifact"]
                assert "red\n100%\nsame\n[... repeated 4 more times]" in run_text.replace("\r", "")
                assert "\x1b" not in run_text and "50%" not in run_text and by_label["noisy"]["artifact"]
                nul_read = await call(session, "batch_read", {
                    "specs": [by_label["nul"]["artifact"] + ":1-2"], "cwd": str(repo)})
                assert "a\\0b0" in _text(nul_read)
                assert ticks["child_ticks"] > 0  # the child ran before the timeout
                await asyncio.sleep(max(0.0, killed_at + 1 - time.monotonic()))
                # The timeout killed the whole tree: neither process ticked again.
                assert {name: (proc / name).stat().st_size for name in ticks} == ticks

                res = await call(session, "batch_run", {"commands": [
                    "echo ran > split_str.txt && echo a ||| b",
                    {"cmd": "echo ran > split_obj.txt && echo a ||| b"},
                    {"cmd": "echo 'a ||| b' | tr '|' x", "slices": [], "label": "literal"},
                    "echo ok ||| count ||| tail:3",
                ], "cwd": str(repo)})
                split_items = _items(res)
                assert split_items[0]["status"] == "error" and split_items[1]["status"] == "error"
                assert "nothing ran" in _text(res)
                assert not (repo / "split_str.txt").exists() and not (repo / "split_obj.txt").exists()
                assert split_items[2]["status"] == "ok" and "a xxx b" in _text(res)
                assert split_items[3]["status"] == "ok"

                res = await call(session, "batch_run", {"commands": [
                    {"argv": [sys.executable, "-c", "raise SystemExit(1)"], "ok_exit": [0, 1], "label": "okexit"},
                    {"argv": [sys.executable, "-c",
                              "import sys; sys.stdout.write('same\\n' * 300 + "
                              "''.join(f'unique line number {i} padded padded\\n' for i in range(400)))"],
                     "label": "folded"},
                    {"argv": [sys.executable, "-c",
                              "print('a'); print('-' * 40); print('b\\x0cc'); print('d')"],
                     "slices": ["target:2-3"], "label": "dashes"},
                ], "cwd": str(repo)})
                by_label = {i["label"]: i for i in _items(res)}
                assert not res.isError and by_label["okexit"]["status"] == "ok"
                run_text = _text(res).replace("\r", "")
                assert ("=== [target: copy verbatim to batch_edit] ===\n" + "-" * 40
                        + "\nb\x0cc\n=== [end target] ===") in run_text
                live["trim"] = run_text
                hint = re.search(r'omitted: "(artifact:[^"]+):1-387"', run_text)
                assert hint
                res_tail = await call(session, "batch_read", {"specs": [hint.group(1) + ":387-388"], "cwd": str(repo)})
                assert "387: unique line number 384 padded padded" in _text(res_tail)
                assert "388: unique line number 385 padded padded" in _text(res_tail)
                raw_lines = [ln for ln in run_text.split("\n") if "output condensed" in ln and 'raw: "artifact:' in ln]
                assert raw_lines
                raw_ref = re.search(r'raw: "(artifact:[^"]+)"', raw_lines[0])
                assert raw_ref and raw_ref.group(1) != hint.group(1)
                assert run_text.count("output condensed") == 1

                ref_script = (
                    "print('ignored/hit.txt:1: x'); print('missing.py:3: x'); "
                    f"print({str(outside)!r} + ':1: x'); print('src/a.txt:99: x'); "
                    "print('  File \"src/fail.py\", line 5, in f'); print('src/fail.py:6: AssertionError'); "
                    "print('src/other.txt(2,7): error X'); print('src/fail.py:12: late'); raise SystemExit(1)"
                )
                res = await call(session, "batch_run", {"commands": [
                    {"argv": [sys.executable, "-c", ref_script], "label": "fails"},
                    {"argv": [sys.executable, "-c", "print('src/fail.py:1: note')"], "label": "passref"},
                ], "cwd": str(repo)})
                ref_text = _text(res).replace("\r", "")
                marker = "source now (> marks cited lines):"
                assert ref_text.count(marker) == 1
                shown = ref_text.split(marker)[1]
                for want in ("src/fail.py:2-9", "> 5  v5 = 5", "> 6  v6 = 6", "  9  v9 = 9",
                             "src/other.txt:1-3", "> 2  o2"):
                    assert want in shown
                for unwanted in ("ignored/hit.txt:", "missing.py:", "outside.txt:", "src/a.txt:",
                                 "v12 = 12", "src/fail.py:1-"):
                    assert unwanted not in shown.replace("\\", "/").split("stdout")[0]
                snap_script = (
                    "print('FAILED test_snapshot: received data:image/png;base64,' + 'QUJD' * 15000"
                    " + ' at src/fail.py:5'); raise SystemExit(1)"
                )
                start = time.monotonic()
                res = await call(session, "batch_run", {"commands": [
                    {"argv": [sys.executable, "-c", snap_script], "label": "snapshot"},
                ], "cwd": str(repo)})
                assert time.monotonic() - start < 5
                snap_text = _text(res).replace("\r", "")
                for want in ("source now (> marks cited lines):", "src/fail.py:2-8", "> 5  v5 = 5"):
                    assert want in snap_text

                uni_name = chr(0x6570) + chr(0x636e) + ".py"
                uni_src = repo / "src" / uni_name
                uni_ign = repo / "ignored" / (chr(0x6570) + ".txt")
                uni_src.write_text("".join(f"w{n} = {n}\n" for n in range(1, 10)), encoding="utf-8")
                (repo / "ignored").mkdir(exist_ok=True)
                uni_ign.write_text("secret_row\n", encoding="utf-8")
                uni_script = (
                    "import sys; sys.stdout.reconfigure(encoding='utf-8'); "
                    "print('ignored/\\u6570.txt:1: x'); print('src/\\u6570\\u636e.py:5: boom'); raise SystemExit(1)"
                )
                try:
                    res = await call(session, "batch_run", {"commands": [
                        {"argv": [sys.executable, "-c", uni_script], "label": "short"},
                    ], "cwd": str(repo)})
                finally:
                    uni_src.unlink()
                    uni_ign.unlink()
                uni_text = _text(res).replace("\r", "")
                assert "source now (> marks cited lines):" in uni_text
                assert "src/" + uni_name + ":2-8" in uni_text
                assert "> 5  w5 = 5" in uni_text
                assert "secret_row" not in uni_text and "source lines dropped" not in uni_text

                (repo / "src" / "other.txt").write_bytes(b"o1\no2\no3\n")
                res = await call(session, "batch_edit", {
                    "edits": [{"path": "src/other.txt", "search": "o3", "replace": "o4"}],
                    "verify": {"argv": [sys.executable, "-c", "print('src/fail.py:5: boom'); raise SystemExit(1)"]},
                    "cwd": str(repo)})
                assert res.isError and "boom" in _text(res) and "source now" not in _text(res)

                lf = repo / "lf.txt"
                lf.write_bytes(b"one\n")
                res = await call(session, "batch_edit", {
                    "manifest": "diff --git a/lf.txt b/lf.txt\n--- a/lf.txt\n+++ b/lf.txt\n@@ -1 +1 @@\n-one\n+two\n",
                    "cwd": str(repo)})
                assert not res.isError
                assert lf.read_bytes().replace(b"\r\n", b"\n") == b"two\n"
                res = await call(session, "batch_edit", {
                    "edits": [{"path": "lf.txt", "search": "two", "replace": "three"}],
                    "verify": {"argv": [sys.executable, "-c", "raise SystemExit(1)"]},
                    "cwd": str(repo)})
                kept = _text(res).replace("\r", "").split("\n")
                assert res.isError and "-two" in kept and "+three" in kept
                assert lf.read_bytes().replace(b"\r\n", b"\n") == b"three\n"
                (repo / "mkeep.txt").write_bytes(b"m1\n")
                res = await call(session, "batch_edit", {
                    "manifest": "diff --git a/mkeep.txt b/mkeep.txt\n--- a/mkeep.txt\n+++ b/mkeep.txt\n@@ -1 +1 @@\n-m1\n+m2\n",
                    "verify": {"argv": [sys.executable, "-c", "raise SystemExit(1)"]}, "cwd": str(repo)})
                assert res.isError
                assert (repo / "mkeep.txt").read_bytes().replace(b"\r\n", b"\n") == b"m2\n"
                res = await call(session, "batch_edit", {
                    "edits": [{"path": "lf.txt", "search": "three", "replace": "four"}],
                    "verify": "git --version ||| count", "cwd": str(repo)})
                assert not res.isError and "hint: no verify ran" not in _text(res)
                res = await call(session, "batch_edit", {
                    "edits": [{"path": "lf.txt", "search": "four", "replace": "five"}],
                    "verify": {"cmd": "git --version ||| count"}, "cwd": str(repo)})
                assert not res.isError
                assert lf.read_bytes().replace(b"\r\n", b"\n") == b"five\n"
                for name, verify in (("split_verify.txt", "echo ran > split_verify.txt ||| b"),
                                     ("split_vobj.txt", {"cmd": "echo ran > split_vobj.txt ||| b"})):
                    res = await call(session, "batch_edit", {
                        "edits": [{"path": "lf.txt", "search": "five", "replace": "six"}],
                        "verify": verify, "cwd": str(repo)})
                    assert res.isError and "nothing ran" in _text(res)
                    assert lf.read_bytes().replace(b"\r\n", b"\n") == b"five\n"
                    assert not (repo / name).exists()
                res = await call(session, "batch_edit", {
                    "edits": [{"path": "lf.txt", "search": "five", "replace": "six"}],
                    "verify": {"cmd": "echo 'v ||| w' | tr '|' x", "slices": []}, "cwd": str(repo)})
                assert not res.isError
                assert lf.read_bytes().replace(b"\r\n", b"\n") == b"six\n"

                mcp_src = b"m1\nm2\n"
                (parts / "mcp_src.txt").write_bytes(mcp_src)
                res = await call(session, "batch_edit", {
                    "new_files": [{"path": "mcp_copy.txt", "content": [
                        file_part("mcp_src.txt", "2-2", hashlib.sha256(mcp_src).hexdigest()[:12])]}],
                    "cwd": str(parts)})
                assert not res.isError
                assert (parts / "mcp_copy.txt").read_bytes() == b"m2\n"

                # A path wrapped in quotes names the unquoted file; a failed write names its path and cause.
                res = await call(session, "batch_edit", {"new_files": {'"q/quoted.txt"': "q\n"}, "cwd": str(parts)})
                assert not res.isError, _text(res)
                assert (parts / "q" / "quoted.txt").read_bytes() == b"q\n"
                res = await call(session, "batch_edit", {"new_files": {"'sq.txt'": "s\n"}, "cwd": str(parts)})
                assert not res.isError, _text(res)
                assert (parts / "'sq.txt'").read_bytes() == b"s\n"
                res = await call(session, "batch_edit", {
                    "manifest": '<<<NEWFILE: "q/block.txt">>>\nb\n<<<END>>>\n', "cwd": str(parts)})
                assert not res.isError, _text(res)
                assert (parts / "q" / "block.txt").read_bytes() == b"b\n"
                (parts / "wf.txt").write_bytes(b"w\n")
                res = await call(session, "batch_edit", {
                    "edits": [{"path": "wf.txt", "search": "w", "replace": "x"}],
                    "new_files": {"wf.txt/child.txt": "c\n"}, "cwd": str(parts)})
                assert res.isError
                assert "write failed for wf.txt/child.txt: " in _text(res)
                assert "all changes were rolled back" in _text(res)
                assert (parts / "wf.txt").read_bytes() == b"w\n"

                sub = str(repo / "src")
                res = await call(session, "batch_edit", {
                    "manifest": "diff --git a/src/new.txt b/src/new.txt\nnew file mode 100644\n--- /dev/null\n+++ b/src/new.txt\n@@ -0,0 +1 @@\n+x\ndiff --git a/notes.txt b/copied.txt\nsimilarity index 100%\ncopy from notes.txt\ncopy to copied.txt\n",
                    "cwd": sub})
                assert res.isError
                assert not (repo / "copied.txt").exists()
                assert not (repo / "src" / "new.txt").exists()

                res = await call(session, "batch_edit", {
                    "manifest": "--- /dev/null\n+++ b/src/new.txt\n@@ -0,0 +1 @@\n+x\n--- /dev/null\n+++ /outside2.txt\n@@ -0,0 +1 @@\n+y\n",
                    "cwd": sub})
                assert res.isError
                assert not (repo / "outside2.txt").exists()
                assert not (repo / "src" / "new.txt").exists()

                res = await call(session, "batch_edit", {
                    "manifest": "diff --git a/notes.txt b/copied.txt\nsimilarity index 100%\ncopy from notes.txt\ncopy to copied.txt\n",
                    "verify": {"argv": [sys.executable, "-c", "raise SystemExit(1)"]},
                    "rollback_on_failure": True, "cwd": str(repo)})
                assert res.isError
                assert [(i["kind"], i["path"]) for i in _items(res) if i["kind"] != "verify"] == [("create", "copied.txt")]
                assert not (repo / "copied.txt").exists()

                edit = {"path": "notes.txt", "search": "old line", "replace": "new line"}
                res = await call(session, "batch_edit", {
                    "edits": [edit], "new_files": {"deep/er/made.txt": "x\n"},
                    "verify": {"argv": [sys.executable, "-c", "raise SystemExit(1)"]},
                    "rollback_on_failure": True, "cwd": str(repo)})
                assert res.isError
                assert "-old line" in _text(res).replace("\r", "").split("\n")
                assert notes.read_bytes() == b"keep\r\nold line\r\n"
                assert not (repo / "deep").exists()

                res = await call(session, "batch_edit", {
                    "new_files": {"deep2/made.txt": "x\n"},
                    "verify": {"argv": [sys.executable, "-c", "import pathlib; pathlib.Path('deep2/keep.txt').write_text('k'); raise SystemExit(1)"]},
                    "rollback_on_failure": True, "cwd": str(repo)})
                assert res.isError
                assert (repo / "deep2" / "keep.txt").exists()
                assert not (repo / "deep2" / "made.txt").exists()
                assert "rollback could not remove directory" in _text(res)

                res = await call(session, "batch_edit", {"edits": [edit], "dry_run": True, "cwd": str(repo)})
                assert not res.isError
                assert " keep" in _text(res).replace("\r", "").split("\n")
                assert notes.read_bytes() == b"keep\r\nold line\r\n"

                res = await call(session, "batch_edit", {"edits": [edit], "cwd": str(repo)})
                assert not res.isError
                assert notes.read_bytes() == b"keep\r\nnew line\r\n"
                edit_lines = _text(res).replace("\r", "").split("\n")
                assert "+new line" not in edit_lines and "@@" not in _text(res)
                assert "1 replacement(s)" in _text(res) and "hash " in _text(res)
                assert "hint: no verify ran" not in _text(res)  # a doc edit alone gets no verify hint

                res = await call(session, "batch_edit", {
                    "edits": [{"path": "notes.txt", "search": "new line", "replace": "old line"}],
                    "full_diff": True, "cwd": str(repo)})
                assert not res.isError
                assert " keep" in _text(res).replace("\r", "").split("\n")

                res = await call(session, "batch_edit", {
                    "edits": [{"path": "../outside.txt", "search": "keep", "replace": "gone"},
                              {"path": "nope.txt", "search": "a", "replace": "b"}], "cwd": str(repo)})
                assert res.isError and "nope.txt: file not found" in _text(res)
                assert outside.read_bytes() == b"keep\n"

                sha = _items(await call(session, "batch_read", {"specs": ["notes.txt"], "cwd": str(repo)}))[0]["hash"]
                ranged = {"path": "notes.txt", "range": "2", "replace": "ranged"}
                res = await call(session, "batch_edit", {"edits": [{**ranged, "since": "0" * 12}], "cwd": str(repo)})
                assert res.isError and "changed since it was read" in _text(res)
                assert notes.read_bytes() == b"keep\r\nold line\r\n"
                res = await call(session, "batch_edit", {"edits": [{**ranged, "since": sha[:12]}], "cwd": str(repo)})
                assert not res.isError and notes.read_bytes() == b"keep\r\nranged\r\n"

                ff = repo / "ff.txt"
                ff.write_bytes(b"a\x0cb\nc\n")
                ff_hash = _items(await call(session, "batch_read", {"specs": ["ff.txt"], "cwd": str(repo)}))[0]["hash"]
                res = await call(session, "batch_edit", {
                    "edits": [{"path": "ff.txt", "range": "1", "since": ff_hash[:12], "replace": "X"}],
                    "cwd": str(repo)})
                assert not res.isError and ff.read_bytes() == b"X\nb\nc\n"

                sql = repo / "q.sql"
                sql.write_bytes(b"select 1;\n-- old note\nselect 2;\n")
                res = await call(session, "batch_edit", {
                    "edits": [{"path": "q.sql", "search": "-- old note\n", "replace": ""}],
                    "diff": "hunks", "cwd": str(repo)})
                assert not res.isError and sql.read_bytes() == b"select 1;\nselect 2;\n"
                sql_lines = _text(res).replace("\r", "").split("\n")
                assert "--- old note" in sql_lines and "--- a/q.sql" not in sql_lines
                # A code edit without verify says to pass its tests as verify next time.
                assert "hint: no verify ran; pass the tests covering these files as verify" in _text(res)

                res = await call(session, "batch_read", {"mode": "survey", "cwd": str(repo)})
                assert not res.isError
                text = _text(res).replace("\\", "/")
                assert re.match(r"# batch_read \(survey\) build [0-9a-f]{7}\n# Survey: ", text)
                assert re.search(r"M notes\.txt \+\d+ -\d+", text) and "Diff stat" not in text
                survey_text = text.replace("\r", "")
                assert "  .github/workflows/ci.yml:\n    pytest -q\n    ruff check . (+2 more lines)\n    deploy --env prod --fast\n" in survey_text
                assert "  Makefile: make build, make test, make lint\n" in survey_text
                assert "  package.json scripts:\n    test: vitest run\n    build: tsc\n" in survey_text
                assert "make VAR" not in survey_text and "make deps" not in survey_text and "cc -o" not in survey_text
                res = await call(session, "batch_read", {"mode": "survey", "cwd": str(repo / "src")})
                assert "package.json: scripts not read (invalid JSON)" in _text(res)
                assert "Makefile: targets not read (over 1 MB)" in _text(res) and "make fallback" not in _text(res)
                res = await call(session, "batch_read", {"mode": "survey", "cwd": str(repo / "hits")})
                assert "notes.txt" not in _text(res) and "Commands (" not in _text(res)

                res = await call(session, "batch_read", {
                    "mode": "survey", "specs": ["later.txt", "grep:zz_absent_zz"], "cwd": str(repo)})
                text = _text(res).replace("\\", "/")
                assert re.match(r"# batch_read \(survey\) build [0-9a-f]{7}\n# Survey: ", text)
                assert "\n# batch_read (files) build " in text.partition("# Survey: ")[2]
                assert "[R1] ok later.txt" in text
                assert [i["status"] for i in _items(res)] == ["ok", "no_match"]
                res = await call(session, "batch_read", {
                    "mode": "survey", "focus": ["src/a.txt"], "cwd": str(repo)})
                text = _text(res).replace("\\", "/").replace("\r", "")
                focus_text = text.partition("\nFocus ['src/a.txt']: 1 match(es)\n")[2]
                assert re.search(
                    r"Focus recent commits \(newest 5 touching a match\):\n  [0-9a-f]{7,} \d{4}-\d{2}-\d{2} fixture\n",
                    focus_text)
                assert "  1x .github/workflows/ci.yml\n" in focus_text
                assert "Focus related tests:\n  tests/a_test.py\n  tests/test_misc.py\n" in focus_text
                assert "later" not in focus_text
                assert not re.search(r"(?m)^ +\d+x [0-9a-f]{7,} ", text)
                res = await call(session, "batch_read", {
                    "mode": "survey", "focus": ["tests/a_test.py"], "cwd": str(repo)})
                text = _text(res)
                assert "Focus history: no commit in the newest 200 touches a match" in text
                assert "Focus related tests:" not in text

                kept_code = (
                    "import os, sys; [print('{\"n\": \"%s\"}' % n) for n in os.environ['KEPT_N'].split(',')]; "
                    "sys.stderr.write(os.environ.get('KEPT_ERR', ''))  # kept-cmd"
                )

                def kept(values, err=""):
                    return {"argv": [sys.executable, "-c", kept_code], "label": "kept",
                            "env": {"KEPT_N": values, "KEPT_ERR": err}}

                passing = {"argv": [sys.executable, "-c", "print(1)"], "label": "gone"}
                res = await call(session, "batch_run", {"commands": [kept("beta-v1,alpha-v1", "warn1"), passing],
                                                         "cwd": str(repo)})
                assert not res.isError
                res = await call(session, "batch_read", {
                    "specs": ["artifact:kept ||| json:n ||| sort", "artifact:kept.stderr", "artifact:gone"],
                    "cwd": str(repo)})
                text = _text(res).replace("\r", "")
                assert [i["status"] for i in _items(res)] == ["ok", "ok", "ok"]
                assert "alpha-v1\nbeta-v1" in text and "warn1" in text
                assert "ago from: " in text and "kept-cmd" in text

                res = await call(session, "batch_read", {
                    "specs": [{"grep": "needle_token", "paths": ["src"], "label": "gr_tok"},
                              {"glob": "src/*.txt", "label": "gl_txt"},
                              {"grep": "needle_token", "paths": [str(tmp_path)], "label": "kept.stderr"},
                              {"grep": "needle_census", "paths": ["hits"], "max_matches": 5, "label": "gr_cut"}],
                    "cwd": str(repo)})
                assert [i["status"] for i in _items(res)] == ["ok", "ok", "error", "ok"]
                live["grep"] = _text(res)
                res = await call(session, "batch_read", {
                    "specs": ["artifact:gr_tok", "artifact:gl_txt", "artifact:kept.stderr",
                              "artifact:gr_cut ||| grep:\\(10\\)$ ||| count",
                              "artifact:gr_cut ||| grep:needle_census ||| count"],
                    "cwd": str(repo)})
                text = _text(res).replace("\\", "/")
                assert "needle_token here" in text and "a.txt" in text
                assert "warn1" in text  # an invalid label never unbinds the runner's .stderr alias
                assert re.search(r"(?m)^30$", text)  # a cut grep keeps every file's count
                assert re.search(r"(?m)^5$", text)  # and only the rows within max_matches
                res = await call(session, "batch_read", {
                    "specs": [{"grep": "needle_token", "paths": [str(tmp_path)], "label": "gr_tok"}],
                    "cwd": str(repo)})
                assert _items(res)[0]["status"] == "error"
                res = await call(session, "batch_read", {"specs": ["artifact:gr_tok"], "cwd": str(repo)})
                assert _items(res)[0]["status"] == "missing"  # a labelled read that kept nothing drops its old result

                res = await call(session, "batch_run", {
                    "commands": [kept("gamma-v2"), {**passing, "cwd": "no_such_dir"}], "cwd": str(repo)})
                assert res.isError  # the setup error
                res = await call(session, "batch_read", {
                    "specs": ["artifact:kept ||| json:n", "artifact:kept.stderr", "artifact:gone"],
                    "cwd": str(repo)})
                text = _text(res)
                assert [i["status"] for i in _items(res)] == ["ok", "missing", "missing"]
                assert "gamma-v2" in text and "alpha-v1" not in text and "warn1" not in text
                res = await call(session, "batch_read", {"specs": ["artifact:kept"], "cwd": str(repo / "src")})
                assert _items(res)[0]["status"] == "missing"

                specs, got, lines = ["live.md@cites"], set(), []
                for _ in range(30):
                    res = await call(session, "batch_read", {
                        "specs": specs, "budget": {"tokens": 500}, "cwd": str(cite_repo)})
                    got |= {i["path"] for i in _items(res) if i["kind"] == "file" and i["status"] != "deferred"}
                    text = _text(res).replace("\r", "")
                    live.setdefault("cites", text)
                    for section in re.split(r"(?m)^(?=\[R\d+\] )", text):
                        head = section.split("\n")[0]
                        body = re.search(r"(?ms)^~~~\n(.*?)\n~~~$", section)
                        if "many/ranged.txt" in head and " deferred " not in head and body:
                            shown = body.group(1).split("\n[... truncated:")[0]
                            lines += [re.sub(r"^\d+: ", "", row) for row in shown.split("\n")]
                    more = re.search(r"(?m)^next: call batch_read with specs=(.*)$", text)
                    specs = json.loads(more.group(1)) if more else []
                    if not specs:
                        break
                assert not specs and got == {f"many/n{n:02d}.txt" for n in range(1, 9)} | {"many/ranged.txt"}
                assert lines == [f"r{n} padded out to take up some room" for n in (*range(1, 31), *range(50, 91))]

                assert sum((t.description or "").count(str(home)) for t in tools.tools) == 3
                listed_chars = sum(len(json.dumps(t.inputSchema)) + len(t.description or "") for t in tools.tools)
                assert listed_chars - 3 * len(str(home)) <= 5600  # the root's own characters aside

        (repo / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00")
        (repo / "n.ipynb").write_text('{"cells": []}', encoding="utf-8")
        (repo / "blob.bin").write_bytes(b"\x00\x01")
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await asyncio.wait_for(session.initialize(), 20)
                assert "images, PDFs, or notebooks" in (init.instructions or "")
                assert "background" in (init.instructions or "")
                res = await call(session, "batch_read", {"specs": ["artifact:kept ||| json:n"], "cwd": str(repo)})
                assert "gamma-v2" in _text(res) and "alpha-v1" not in _text(res)
                res = await call(session, "batch_read", {"specs": ["shot.png", "n.ipynb", "blob.bin"], "cwd": str(repo)})
                assert [i["status"] for i in _items(res)] == ["binary", "ok", "binary"]
                assert '"cells"' in _text(res)
                assert _text(res).count("native file reader") == 2  # rejects a message on every binary file or none on the notebook

    asyncio.run(session_run())  # each call and initialize has its own 20 s cap

    # The guard Provision installs beside the server refuses native tools only while batch-ops is
    # connected, and never strands a subagent, a path outside the project, or a disconnected session.
    # The checks run the hooks as the references document them, in a non-ASCII project whose own
    # json.py must never load.
    project = tmp_path / "guardé"
    project.mkdir()
    (project / "json.py").write_text('raise SystemExit("project json.py imported")\n', encoding="utf-8")
    references = ROOT / "skills" / "workbench" / "provision" / "references"
    lines = (references / "batch-ops.md").read_text(encoding="utf-8").splitlines()
    after = next(i for i, line in enumerate(lines) if line.startswith("6. **Guard.**"))
    fence = next(i for i in range(after, len(lines)) if lines[i].strip() == "```text")
    launcher = lines[fence + 1].strip()

    def hook(name):
        text = (references / name).read_text(encoding="utf-8")
        line = next(line for line in text.splitlines() if line.startswith("- **Guard:**"))
        return json.loads(re.search(r'`(\{"matcher"[^`]*)`', line).group(1))["hooks"][0]

    claude_hook, codex_hook = hook("claude-code.md"), hook("codex.md")
    agents_line = next(line for line in (references / "claude-code.md").read_text(encoding="utf-8").splitlines()
                       if line.startswith("- **batch-ops agents:**"))
    agent_hooks = json.loads(re.search(r'`(\{"PreToolUse"[^`]*)`', agents_line).group(1))["PreToolUse"]
    assert agent_hooks[0]["matcher"] == "Read"
    agent_hook = agent_hooks[0]["hooks"][0]
    claude_guard_line = next(line for line in (references / "claude-code.md").read_text(encoding="utf-8").splitlines()
                             if line.startswith("- **Guard:**"))
    claude_matcher = json.loads(re.search(r'`(\{"matcher"[^`]*)`', claude_guard_line).group(1))["matcher"].split("|")
    assert {"Monitor", "Bash", "PowerShell"} <= set(claude_matcher)  # Monitor reaches the guard as itself, shells stay guarded
    transcript = tmp_path / "session.jsonl"

    def delta(change):
        attachment = {"type": "mcp_instructions_delta", change: ["batch-ops"]}
        return json.dumps({"type": "attachment", "attachment": attachment}) + "\n"

    def guard(tool_input, tool="Read", codex=False, guard_path=GUARD, entry=None, **extra):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
                 "cwd": str(project), "transcript_path": str(transcript), "permission_mode": "default", **extra}

        def fill(text):
            return text.replace("<python>", sys.executable).replace("<launcher>", launcher).replace("<guard>", str(guard_path))

        run = {"input": json.dumps(event, ensure_ascii=False).encode("utf-8"), "capture_output": True,
               "cwd": project, "env": {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}, "timeout": 30}
        if codex:
            done = subprocess.run(fill(codex_hook["command"]), shell=True, **run)
        else:
            entry = entry or claude_hook
            done = subprocess.run([fill(entry["command"]), *map(fill, entry["args"])], **run)
        stdout, stderr = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
        assert done.returncode == 0 and not stderr
        return json.loads(stdout)["hookSpecificOutput"] if stdout else None

    inside = {"file_path": str(project / "a.txt")}
    assert guard(inside) is None  # no transcript yet: what it cannot read allows the call
    transcript.write_text(delta("addedNames"), encoding="utf-8")
    refused = guard(inside)
    assert refused["permissionDecision"] == "deny"
    assert "mcp__batch-ops__batch_read" in refused["permissionDecisionReason"]
    refusal_reason = refused["permissionDecisionReason"]
    assert "ToolSearch" not in refusal_reason  # tools that loaded upfront need no load step
    assert guard({"command": "git status"}, tool="Bash")["permissionDecision"] == "deny"
    assert guard(inside, agent_id="sub") is None  # subagents keep native tools
    assert guard({"file_path": str(tmp_path / "outside.txt")}) is None
    assert guard({"file_path": str(project / "shot.PNG")}) is None  # media keeps the native reader
    assert guard({"command": "git status", "run_in_background": True}, tool="Bash") is None
    assert guard({"command": "git status", "description": "watch", "timeout_ms": 30000}, tool="Monitor") is None
    moved = tmp_path / "moved" / "batch_ops_guard.py"  # a removed guard must not refuse every tool
    assert guard(inside, guard_path=moved) is None
    assert guard({"command": "git status"}, tool="Bash", codex=True, guard_path=moved) is None

    def agent(tool_input, **extra):  # a batch-ops-restricted subagent's own hook
        return guard(tool_input, entry=agent_hook, agent_id="sub", agent_type="ffh-evidence", **extra)

    denied = agent(inside)
    assert denied["permissionDecision"] == "deny" and "mcp__batch-ops__batch_read" in denied["permissionDecisionReason"]
    outside_denied = agent({"file_path": str(tmp_path / "outside.txt")})
    assert outside_denied["permissionDecision"] == "deny"
    assert "mcp__batch-ops__batch_read" in outside_denied["permissionDecisionReason"]
    assert "allow_outside" not in outside_denied["permissionDecisionReason"]
    assert agent({"file_path": str(project / "shot.PNG")}) is None  # only the native-only types keep the native reader
    assert agent(inside, guard_path=moved) is None
    with transcript.open("a", encoding="utf-8") as stream:
        stream.write(delta("removedNames"))
    assert guard(inside) is None  # a disconnect lifts the guard
    assert agent(inside)["permissionDecision"] == "deny"  # but not a restricted agent's
    assert agent(inside, transcript_path=str(tmp_path / "missing.jsonl"))["permissionDecision"] == "deny"

    def mutant(name, old):  # the guard with one rule removed, to prove each assertion below discriminates
        text = GUARD.read_text(encoding="utf-8")
        assert text.count(old) == 1
        path = tmp_path / "mutants" / name / "batch_ops_guard.py"
        path.parent.mkdir(parents=True)
        path.write_text(text.replace(old, ""), encoding="utf-8")
        shutil.copy(GUARD.parent / "native-only.json", path.parent)
        return path

    with transcript.open("a", encoding="utf-8") as stream:
        stream.write(delta("readdedNames"))  # a reconnect after the disconnect restores the guard
    assert guard(inside)["permissionDecision"] == "deny"
    own_list = tmp_path / "own_list"  # a copy beside a list without .png: the guard reads its list, never keeps its own
    own_list.mkdir()
    shutil.copy(GUARD, own_list / "batch_ops_guard.py")
    listed = json.loads((GUARD.parent / "native-only.json").read_text(encoding="utf-8"))["extensions"]
    (own_list / "native-only.json").write_text(
        json.dumps({"extensions": [ext for ext in listed if ext != ".png"]}), encoding="utf-8")
    shot = {"file_path": str(project / "shot.PNG")}
    assert agent(shot, guard_path=own_list / "batch_ops_guard.py")["permissionDecision"] == "deny"
    assert guard(shot, guard_path=own_list / "batch_ops_guard.py")["permissionDecision"] == "deny"
    readded = mutant("readded", '+ (delta.get("readdedNames") or [])')
    assert guard(inside, guard_path=readded) is None
    deferred_only = {"type": "deferred_tools_delta", "addedNames": [
        "mcp__batch-ops__batch_edit", "mcp__batch-ops__batch_read", "mcp__batch-ops__batch_run"]}
    transcript.write_text(json.dumps({"type": "attachment", "attachment": deferred_only}) + "\n", encoding="utf-8")
    refused = guard(inside)
    assert refused["permissionDecision"] == "deny"  # a deferred-only announcement connects it
    assert "ToolSearch" in refused["permissionDecisionReason"]  # and deferred tools still need loading
    deferred = mutant("deferred", ', "deferred_tools_delta": "mcp__batch-ops__batch_read"')
    assert guard(inside, guard_path=deferred) is None

    def deferred_delta(**changes):
        return json.dumps({"type": "attachment", "attachment": {"type": "deferred_tools_delta", **changes}}) + "\n"

    names = deferred_only["addedNames"]
    for later in (delta("addedNames"),  # connected instructions do not mean the tools loaded upfront
                  deferred_delta(removedNames=names) + deferred_delta(readdedNames=names)):  # deferred again on readd
        with transcript.open("a", encoding="utf-8") as stream:
            stream.write(later)
        refused = guard(inside)
        assert refused["permissionDecision"] == "deny" and "ToolSearch" in refused["permissionDecisionReason"]
    for later in (deferred_delta(removedNames=names) + delta("addedNames"),  # reconnected with no new deferral
                  deferred_delta(addedNames=names, surfacedNames=names)):  # connected late, loaded upfront
        with transcript.open("a", encoding="utf-8") as stream:
            stream.write(later)
        refused = guard(inside)
        assert refused["permissionDecision"] == "deny" and "ToolSearch" not in refused["permissionDecisionReason"]
    # Codex hooks see no connections, so its guard refuses the shell regardless, but not patches elsewhere.
    assert guard({"command": "git status"}, tool="Bash", codex=True)["permissionDecision"] == "deny"
    elsewhere = f"*** Begin Patch\n*** Add File: {tmp_path / 'x.txt'}\n+x\n*** End Patch"
    assert guard({"command": elsewhere}, tool="apply_patch", codex=True) is None
    moving = (f"*** Begin Patch\n*** Update File: {tmp_path / 'x.txt'}\n*** Move to: {project / 'moved.txt'}\n"
              "@@\n-x\n+y\n*** End Patch")
    assert guard({"command": moving}, tool="apply_patch", codex=True)["permissionDecision"] == "deny"
    move = mutant("move", ', "*** Move to: "')
    assert guard({"command": moving}, tool="apply_patch", codex=True, guard_path=move) is None

    # The OpenCode plugin copies the list, so it must agree with the file extension by extension.
    node = shutil.which("node")
    assert node, "Node.js is required to test Provision's OpenCode guard"
    plugin = GUARD.parent / "batch_ops_guard_opencode.js"
    oc = tmp_path / "opencode"
    oc.mkdir()
    shutil.copy(plugin, oc / "guard.mjs")
    (oc / "driver.mjs").write_text("""import guard from "./guard.mjs"
let hook
await guard.setup({
  tool: { hook: async (name, fn) => { if (name === "execute.before") hook = fn } },
  location: { project: { directory: process.argv[2] }, directory: process.argv[2] },
  mcp: { list: async () => ({ data: [{ name: "batch-ops", status: { status: "connected" } }] }) },
  agent: { get: async ({ agentID }) => ({ data: { mode: agentID === "sub" ? "subagent" : "primary" } }) },
})
const refused = []
for (const one of JSON.parse(process.argv[3])) {
  try {
    await hook({ tool: "read", agent: one.agent, input: { path: one.path } })
    refused.push(false)
  } catch {
    refused.push(true)
  }
}
console.log(JSON.stringify(refused))
""", encoding="utf-8")
    cases = [("build", f"x{ext}", False) for ext in listed] + [("build", f"x{ext.upper()}", False) for ext in listed]
    cases += [("build", "a.txt", True), ("build", "x.svg", True), ("sub", "a.txt", False)]
    done = subprocess.run(
        [node, str(oc / "driver.mjs"), str(project),
         json.dumps([{"agent": agent_id, "path": str(project / name)} for agent_id, name, _ in cases])],
        capture_output=True, text=True, encoding="utf-8", cwd=oc, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [refused for _, _, refused in cases]
    copied = re.search(r"new Set\((\[[^\]]*\])\)", plugin.read_text(encoding="utf-8"))
    assert copied and json.loads(copied.group(1)) == listed  # rejects a copy with an extra extension

    # The transcript report recognises what the server and guard really printed above.
    _check_transcript_report(tmp_path, live, refusal_reason)
