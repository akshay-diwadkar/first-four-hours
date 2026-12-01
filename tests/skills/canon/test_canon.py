from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from tools.validation.python_test_support import run_python

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI = REPO_ROOT / "skills" / "workbench" / "canon" / "scripts" / "cli.py"

PARTS: list[tuple[str, list[str]]] = [
    ("Character", ["Thesis", "Personality", "Voice"]),
    ("Media", ["Website", "App", "Document", "Slide deck"]),
    ("System", ["Type", "Colour", "Spacing", "Components", "Motion", "Imagery"]),
    ("Structure", ["Layout and reading order", "Density", "Surface separation", "Copy register"]),
    ("Viewing contexts", []),
    ("States", ["Empty", "Error", "Loading", "Dense data", "Long tables", "Charts", "Footnotes"]),
    ("Banned", []),
    ("Samples", []),
    ("Governs", []),
    ("Change log", []),
]
LEAF_BODIES = {
    "Samples": "- ![home](samples/home.png)\n",
    "Governs": "- `site/**`\n",
    "Change log": "- 2026-11-28: first canon Reason: approved direction\n",
}
RULE_MESSAGE = '{path}: entry 1 must state a rule, then "Rejected: alternative", then "Reason: why"'
SAMPLES = "Samples: entry {n} must be one relative link to a file inside the canon folder"
GOVERNS = "Governs: entry {n} must be one relative path or glob in backticks"
CHANGES = 'Change log: entry {n} must read "YYYY-MM-DD: what changed Reason: why"'


def _paths() -> list[str]:
    paths: list[str] = []
    for section, children in PARTS:
        paths.extend(f"{section} > {child}" for child in children) if children else paths.append(section)
    return paths


def _body(path: str, mode: str) -> str:
    name = path.rsplit(" > ", 1)[-1]
    if mode == "hollow":
        return ""
    if name == "Thesis":
        return "Quiet, exact, warm.\n"
    if mode == "bare":
        return "- x\n"
    if name == "Personality":
        return "- calm\n"
    if name == "Voice":
        return "- Voice rule.\n  Rejected: Voice alternative.\n  Reason: Voice reason.\n"
    if name in LEAF_BODIES:
        return LEAF_BODIES[name]
    body = f"- {name} rule. Rejected: {name} alternative. Reason: {name} reason.\n"
    if name == "Components":
        body += "\n```text\n## Banned\n- no reason here\n```\n"
    return body


def _canon(mode: str = "complete") -> str:
    lines = ["# Shop canon\n"]
    for section, children in PARTS:
        lines.append(f"\n## {section}\n")
        for path in [f"{section} > {child}" for child in children] or [section]:
            if children:
                lines.append(f"\n### {path.rsplit(' > ', 1)[-1]}\n")
            body = _body(path, mode)
            if body:
                lines.append("\n" + body)
    if mode == "complete":
        lines.append("\n## Notes\n\nFree text.\n")
    return "".join(lines)


def _files(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def _check(root: Path, canon: Path, content: str | bytes) -> tuple[int, dict[str, Any]]:
    if isinstance(content, bytes):
        canon.write_bytes(content)
    else:
        canon.write_text(content, encoding="utf-8")
    before = _files(root)
    argv = [sys.executable, str(CLI), "--repo-root", str(root), "--input", f"canon={canon}", "--format", "json", "check"]
    done = run_python(argv, capture_output=True, text=True, check=False)
    assert _files(root) == before
    return done.returncode, json.loads(done.stdout)


def _assert_blocked(result: tuple[int, dict[str, Any]], expected: list[str]) -> None:
    code, envelope = result
    assert code == 3 and envelope["status"] == "blocked", envelope
    lines = envelope["diagnostics"][0]["message"].splitlines()
    assert len(lines) == len(expected) and set(lines) == set(expected), lines


def test_check_accepts_a_complete_canon_and_names_each_missing_or_malformed_part(tmp_path: Path) -> None:
    folder = tmp_path / ".canon" / "shop"
    (folder / "samples").mkdir(parents=True)
    (folder / "samples" / "home.png").write_bytes(b"png")
    (tmp_path / ".canon" / "outside.png").write_bytes(b"png")
    canon = folder / "canon.md"
    complete = _canon()

    code, envelope = _check(tmp_path, canon, complete)
    assert code == 0 and envelope["status"] == "complete", envelope
    assert envelope["result"] == {"canon": str(canon.resolve()), "valid": True}

    missing = []
    for section, children in PARTS:
        missing.append(f"missing section: {section}")
        missing.extend(f"missing section: {section} > {child}" for child in children)
    assert len(missing) == 34
    _assert_blocked(_check(tmp_path, canon, "# Shop canon\n"), missing)

    hollow = ["Character > Thesis: has no text"] + [f"{path}: has no entries" for path in _paths() if path != "Character > Thesis"]
    assert len(hollow) == 29
    _assert_blocked(_check(tmp_path, canon, _canon("hollow")), hollow)

    rules = [path for path in _paths() if path not in ("Character > Thesis", "Character > Personality", *LEAF_BODIES)]
    assert len(rules) == 24
    bare = [RULE_MESSAGE.format(path=path) for path in rules] + [SAMPLES.format(n=1), GOVERNS.format(n=1), CHANGES.format(n=1)]
    _assert_blocked(_check(tmp_path, canon, _canon("bare")), bare)

    malformed = complete
    for old, new in (
        ("Quiet, exact, warm.\n", ""),
        ("- Voice rule.\n  Rejected: Voice alternative.\n  Reason: Voice reason.\n", "- Voice rule.\n"),
        ("- App rule. Rejected: App alternative. Reason: App reason.\n", ""),
        ("### Motion\n", "### Motion\n\n### Motion\n"),
        ("\n### Charts\n\n- Charts rule. Rejected: Charts alternative. Reason: Charts reason.\n", ""),
        ("- ![home](samples/home.png)\n", "- [up](../outside.png)\n- [gone](samples/missing.png)\n"),
        ("- `site/**`\n", "- `/site/**`\n- `site\\**`\n- `c:site/**`\n- `site/../x`\n- ` `\n- `site/**` and `docs/**`\n"),
        (
            LEAF_BODIES["Change log"],
            "- added colour Reason: approved\n"
            "- 20261128: compact date Reason: approved\n"
            "- 2026-02-30: impossible date Reason: approved\n"
            "- 2026-11-28:  Reason: approved\n"
            "- 2026-11-28: blank reason Reason:\n",
        ),
        ("- calm\n", "- \n"),
        ("- Type rule. Rejected: Type alternative. Reason: Type reason.\n", "- Type rule. Rejected: Type alternative. Reason:\n"),
        ("- Colour rule. Rejected: Colour alternative. Reason: Colour reason.\n", "- Rejected: Colour alternative. Reason: Colour reason.\n"),
        ("- Spacing rule. Rejected: Spacing alternative. Reason: Spacing reason.\n", "- Spacing rule. Reason: Spacing reason.\n"),
        ("- Imagery rule. Rejected: Imagery alternative. Reason: Imagery reason.\n", "- Imagery rule. Rejected: Reason: Imagery reason.\n"),
        (
            "- Website rule. Rejected: Website alternative. Reason: Website reason.\n",
            "- Website rule. Reason: early. Rejected: Website alternative. Reason: Website reason.\n",
        ),
        ("\n### Density\n\n- Density rule. Rejected: Density alternative. Reason: Density reason.\n", ""),
    ):
        assert malformed.count(old) == 1, old
        malformed = malformed.replace(old, new)
    malformed += "\n## Banned\n\n- no reason here\n"
    _assert_blocked(
        _check(tmp_path, canon, malformed),
        [
            "Character > Thesis: has no text",
            "Character > Personality: entry 1 has no text",
            RULE_MESSAGE.format(path="Character > Voice"),
            RULE_MESSAGE.format(path="System > Type"),
            RULE_MESSAGE.format(path="System > Colour"),
            RULE_MESSAGE.format(path="System > Spacing"),
            RULE_MESSAGE.format(path="System > Imagery"),
            RULE_MESSAGE.format(path="Media > Website"),
            "Media > App: has no entries",
            "duplicate section: System > Motion",
            "missing section: Structure > Density",
            "missing section: States > Charts",
            SAMPLES.format(n=1),
            SAMPLES.format(n=2),
            *[GOVERNS.format(n=n) for n in range(1, 7)],
            *[CHANGES.format(n=n) for n in range(1, 6)],
            "duplicate section: Banned",
        ],
    )
    motion_line = "- Motion rule. Rejected: Motion alternative. Reason: Motion reason.\n"
    assert complete.count(motion_line) == 1
    stated = (
        "- Panels slide in. Duration: `200ms` Delay: `0ms` Easing: `cubic-bezier(0.2, 0, 0, 1)` "
        "Rejected: a slow Duration: `9s` fade. Reason: Motion reason.\n"
    )
    code, envelope = _check(tmp_path, canon, complete.replace(motion_line, stated))
    assert code == 0 and envelope["status"] == "complete", envelope
    timings = (
        "Duration: 200ms.",
        "Delay: `0.1s`",
        "Easing: ` `",
        "Duration: `1ms` Duration: `2ms`",
        "Delay: `50ms` Easing: `ease-out`",
    )
    _assert_blocked(
        _check(
            tmp_path,
            canon,
            complete.replace(motion_line, "".join(f"- Panels move. {timing} Rejected: a. Reason: b.\n" for timing in timings)),
        ),
        [
            f"System > Motion: entry {n} may state Duration:, Delay:, and Easing: only once each, "
            "each followed by its value in backticks, Duration and Delay as <number>ms"
            for n in range(1, 5)
        ],
    )
    _assert_blocked(
        _check(tmp_path, canon, b"\xff\xfe# Shop canon\n"),
        [f"canon must be a UTF-8 text file: {canon.resolve()}"],
    )


def _verdict(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _run(project: Path, command: str, **inputs: Path | str) -> tuple[int, dict[str, Any]]:
    argv = [sys.executable, str(CLI), "--repo-root", str(project)]
    for name, value in inputs.items():
        argv += ["--input", f"{name}={value}"]
    done = run_python([*argv, "--format", "json", command], capture_output=True, text=True, check=False)
    return done.returncode, json.loads(done.stdout)


def test_verdict_check_refuses_unnamed_rules_and_seal_writes_one_ignored_verdict(tmp_path: Path) -> None:
    project = tmp_path / "project"
    folder = project / ".canon" / "shop"
    (folder / "samples").mkdir(parents=True)
    (folder / "samples" / "home.png").write_bytes(b"png")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    context_rule = "- Viewing contexts rule. Rejected: Viewing contexts alternative. Reason: Viewing contexts reason.\n"
    canon_text = _canon()
    assert canon_text.count(context_rule) == 1
    motion_rule = "- Motion rule. Rejected: Motion alternative. Reason: Motion reason.\n"
    assert canon_text.count(motion_rule) == 1
    canon = folder / "canon.md"
    canon.write_text(
        canon_text.replace(context_rule, context_rule + "- Print rule. Rejected: Print alternative. Reason: Print reason.\n").replace(
            motion_rule,
            "- Panels slide in. Duration: `200ms` Delay: `0ms` Easing: `cubic-bezier(0.2, 0, 0, 1)` "
            "Rejected: a slow fade. Reason: Motion reason.\n"
            "- Panels fade out. Easing: `ease-out` Rejected: a snap. Reason: Motion reason.\n"
            "- Panels tick. Easing: `step-end` Rejected: a slide. Reason: Motion reason.\n"
            "- Panels ramp. Easing: `linear(0, 0.2, 0.4 60%, 0.5 50% 70%, 1)` Rejected: a curve. Reason: Motion reason.\n"
            "- Panels settle. Easing: `cubic-bezier(0.333333333, 1.23456789, 0.1234567, 12.3456789)` "
            "Rejected: a bounce. Reason: Motion reason.\n",
        ),
        encoding="utf-8",
    )
    (project / ".canon" / "slop-additions.md").write_text(
        "# Slop additions\n\n- 2026-11-29: **Hover glow**: a glow on every hover. Reason: the user's call.\n", encoding="utf-8"
    )
    home, about, crop = tmp_path / "home.png", tmp_path / "about.png", tmp_path / "crop.png"
    home.write_bytes(b"home")
    about.write_bytes(b"about")
    crop.write_bytes(b"crop")
    sib, third = tmp_path / "sib.png", tmp_path / "third.png"
    sib.write_bytes(b"sib")
    third.write_bytes(b"third")
    (tmp_path / "sub").mkdir()

    def finding(kind: str, rule: str) -> dict[str, str]:
        return {"kind": kind, "rule": rule, "where": str(crop), "fix": "Fix it."}

    def result(verdict: Any, findings: list[dict[str, str]], context: str = "Viewing contexts #1") -> dict[str, Any]:
        return {"subject": str(home), "context": context, "verdict": verdict, "findings": findings}

    def motion(**changes: Any) -> dict[str, Any]:
        delay, duration = changes.get("delay_ms", 0), changes.get("duration_ms", 200)
        frames = changes.get("frames_ms") or [round((delay + duration) * step / 5) for step in range(6)]
        return {
            "rule": "System > Motion #1",
            "frames_ms": frames,
            "duration_ms": 200,
            "delay_ms": 0,
            "easing": "cubic-bezier(0.2,0,0,1)",
            **changes,
        }

    def capture(name: str, verdict: str = "pass", findings: list[dict[str, str]] | None = None, **extra: Any) -> dict[str, Any]:
        subject = tmp_path / name
        subject.write_bytes(name.encode())
        return {**result(verdict, findings or []), "subject": str(subject), **extra}

    drift = _verdict(
        tmp_path / "drift.json",
        {
            "mode": "surface",
            "siblings": [str(about)],
            "results": [
                result(
                    "drift",
                    [
                        finding("canon", "System > Colour #1"),
                        finding("canon", "Banned #1"),
                        finding("slop", "Card soup"),
                        finding("slop", "Hover glow"),
                        finding("craft", "uneven gutters"),
                    ],
                ),
                capture("hover.png", state="hover"),
                capture("slide.png", motion=motion()),
            ],
        },
    )
    before = _files(project)
    code, envelope = _run(project, "verdict", verdict=drift, canon=canon)
    assert code == 0 and envelope["status"] == "complete", envelope
    assert envelope["result"] == {
        "mode": "surface",
        "verdict": "drift",
        "results": [
            {"subject": str(home), "verdict": "drift"},
            {"subject": str(tmp_path / "hover.png"), "verdict": "pass"},
            {"subject": str(tmp_path / "slide.png"), "verdict": "pass"},
        ],
    }
    assert _files(project) == before
    short = _verdict(tmp_path / "short.json", {"mode": "surface", "siblings": [str(home)], "results": [result("pass", [])]})
    _assert_blocked(
        _run(project, "verdict", verdict=short, canon=canon),
        ["a pass must cover every viewing context; missing: Viewing contexts #2"],
    )
    capture_only = _verdict(
        tmp_path / "capture-only.json",
        {
            "mode": "surface",
            "siblings": [],
            "results": [result("pass", []), capture("second.png", context="Viewing contexts #2", motion=motion())],
        },
    )
    _assert_blocked(
        _run(project, "verdict", verdict=capture_only, canon=canon),
        ["a pass must cover every viewing context; missing: Viewing contexts #2"],
    )

    filled = "linear(0 0%, 0.2 30%, 0.4 60%, 0.5 60%, 0.5 70%, 1 100%)"
    first = capture("first.png", motion=motion(duration_ms=300))
    motions = _verdict(
        tmp_path / "motions.json",
        {
            "mode": "surface",
            "siblings": [],
            "results": [
                first,
                capture("linear.png", "drift", [finding("canon", "System > Colour #1")], motion=motion(easing="linear")),
                capture("one-frame.png", motion=motion(frames_ms=[0])),
                capture("colour.png", motion=motion(rule="System > Colour #1")),
                {**result("pass", []), "subject": first["subject"], "state": "focus"},
                capture("both.png", state="hover", motion=motion()),
                capture("bool.png", motion=motion(duration_ms=True)),
                capture("named.png", "drift", [finding("canon", "System > Motion #1")], motion=motion(duration_ms=300)),
                capture("blank.png", state=""),
                capture(
                    "fade.png",
                    motion=motion(
                        rule="System > Motion #2",
                        duration_ms=500,
                        delay_ms=70,
                        easing="EASE-OUT",
                        frames_ms=[0, 120, 240, 360, 480, 570],
                    ),
                ),
                capture("late.png", motion=motion(delay_ms=50, frames_ms=[0, 50, 100, 150, 200, 250])),
                capture("spelled.png", motion=motion(easing="cubic-bezier(.2, 0.0, 0, 1.000001)")),
                capture("noisy.png", motion=motion(duration_ms=200.00000000000003, frames_ms=[0, 40, 80, 120, 160, 200])),
                capture("keyword.png", motion=motion(rule="System > Motion #2", easing="cubic-bezier(0, 0, 0.58, 1)")),
                capture("steps-default.png", motion=motion(rule="System > Motion #3", easing="steps(1)")),
                capture("filled.png", motion=motion(rule="System > Motion #4", easing=filled)),
                capture(
                    "rounded.png",
                    motion=motion(rule="System > Motion #5", easing="cubic-bezier(0.333333, 1.23457, 0.123457, 12.3457)"),
                ),
                capture("steps-start.png", motion=motion(rule="System > Motion #3", easing="steps(1, start)")),
                capture("steps-both.png", motion=motion(rule="System > Motion #3", easing="steps(1, jump-both)")),
                capture("off-time.png", motion=motion(duration_ms=200.02, frames_ms=[0, 41, 82, 123, 164, 205])),
                capture("off-curve.png", motion=motion(easing="cubic-bezier(0.2, 0, 0, 0.9999)")),
                capture("extra-point.png", motion=motion(rule="System > Motion #4", easing=filled[:-1] + ", 1 100%)")),
                capture("moved-point.png", motion=motion(rule="System > Motion #4", easing=filled.replace("0.2 30%", "0.2 40%"))),
                capture("late-start.png", motion=motion(frames_ms=[10, 50, 90, 130, 170, 210])),
                capture("flat.png", motion=motion(frames_ms=[0, 40, 40, 120, 160, 200])),
                capture("short.png", motion=motion(frames_ms=[0, 30, 60, 90, 120, 150])),
                capture("endless.png", motion=motion(duration_ms=float("inf"), frames_ms=[0, 40, 80, 120, 160, 200])),
                capture("early.png", motion=motion(delay_ms=-1, frames_ms=[0, 40, 80, 120, 160, 200])),
                capture("unbounded.png", motion=motion(frames_ms=[0, 40, 80, 120, 160, float("inf")])),
                capture("extra-key.png", motion=motion(fps=60)),
                capture("no-easing.png", motion={key: value for key, value in motion().items() if key != "easing"}),
                capture("blank-easing.png", motion=motion(easing="  ")),
                capture("plain.png", captures=[str(home)]),
            ],
        },
    )
    _assert_blocked(
        _run(project, "verdict", verdict=motions, canon=canon),
        [
            "result 1: measured duration_ms 300 contradicts System > Motion #1's 200ms; record a drift naming System > Motion #1",
            "result 1: a state or motion capture must be its own file, but repeats result 5",
            "result 2: measured easing linear contradicts System > Motion #1's cubic-bezier(0.2, 0, 0, 1); "
            "record a drift naming System > Motion #1",
            "result 3: motion frames_ms must rise through six or more times from 0 to at least delay_ms + duration_ms",
            'result 4: motion rule must name a System > Motion entry of the canon, as "System > Motion #1"',
            "result 5: a state or motion capture must be its own file, but repeats result 1",
            "result 6: a result captures a state or a motion, not both",
            "result 7: motion must hold exactly rule, frames_ms, duration_ms, delay_ms, and easing, "
            "times in ms of 0 or more and easing not blank",
            "result 9: state must name the state captured",
            "result 11: measured delay_ms 50 contradicts System > Motion #1's 0ms; record a drift naming System > Motion #1",
            "result 18: measured easing steps(1, start) contradicts System > Motion #3's step-end; "
            "record a drift naming System > Motion #3",
            "result 19: measured easing steps(1, jump-both) contradicts System > Motion #3's step-end; "
            "record a drift naming System > Motion #3",
            "result 20: measured duration_ms 200.02 contradicts System > Motion #1's 200ms; record a drift naming System > Motion #1",
            "result 21: measured easing cubic-bezier(0.2, 0, 0, 0.9999) contradicts System > Motion #1's cubic-bezier(0.2, 0, 0, 1); "
            "record a drift naming System > Motion #1",
            f"result 22: measured easing {filled[:-1] + ', 1 100%)'} contradicts System > Motion #4's "
            "linear(0, 0.2, 0.4 60%, 0.5 50% 70%, 1); record a drift naming System > Motion #4",
            f"result 23: measured easing {filled.replace('0.2 30%', '0.2 40%')} contradicts System > Motion #4's "
            "linear(0, 0.2, 0.4 60%, 0.5 50% 70%, 1); record a drift naming System > Motion #4",
            *[
                f"result {n}: motion frames_ms must rise through six or more times from 0 to at least delay_ms + duration_ms"
                for n in (24, 25, 26)
            ],
            *[
                f"result {n}: motion must hold exactly rule, frames_ms, duration_ms, delay_ms, and easing, "
                "times in ms of 0 or more and easing not blank"
                for n in (27, 28, 29, 30, 31, 32)
            ],
            "result 33: unknown field: captures",
        ],
    )

    bad = _verdict(
        tmp_path / "bad.json",
        {
            "mode": "surface",
            "siblings": [],
            "results": [
                {**result(0.8, []), "score": 0.8},
                result(
                    "drift",
                    [
                        finding("craft", ""),
                        finding("canon", "System > Colour #9"),
                        finding("slop", "Rainbow borders"),
                        finding("same", str(about)),
                    ],
                    "Viewing contexts #2",
                ),
                result("drift", []),
            ],
        },
    )
    _assert_blocked(
        _run(project, "verdict", verdict=bad, canon=canon),
        [
            "result 1: unknown field: score",
            "result 1: verdict must be pass or drift",
            "result 2 finding 1: rule names nothing",
            'result 2 finding 2: rule must name an entry of the canon, as "System > Colour #2"',
            "result 2 finding 3: rule must name a slop catalogue entry",
            "result 2 finding 4: kind must be canon, slop or craft",
            "result 3: a drift needs at least one finding",
        ],
    )

    fork = _verdict(
        tmp_path / "fork.json",
        {
            "mode": "fork",
            "results": [
                {"subject": str(home), "verdict": "pass", "findings": []},
                {"subject": str(about), "verdict": "drift", "findings": [finding("slop", "Gradient brand")]},
            ],
        },
    )
    code, envelope = _run(project, "verdict", verdict=fork)
    assert code == 0 and envelope["result"]["verdict"] == "drift", envelope
    _assert_blocked(_run(project, "seal", verdict=fork, canon=canon, slug="fork"), ["only a surface verdict is sealed"])
    assert not (project / ".first-four-hours").exists()

    def entry(subject: Path, verdict: str, findings: list[dict[str, str]]) -> dict[str, Any]:
        return {"subject": str(subject), "verdict": verdict, "findings": findings}

    set_fork = _verdict(
        tmp_path / "set.json",
        {
            "mode": "fork",
            "siblings": [str(sib)],
            "results": [
                {**entry(home, "pass", []), "captures": [str(capture("home-hover.png")["subject"])]},
                entry(about, "drift", [finding("same", str(tmp_path / "sub" / ".." / "home.png"))]),
                entry(third, "drift", [finding("same", str(sib))]),
            ],
        },
    )
    code, envelope = _run(project, "verdict", verdict=set_fork)
    assert code == 0 and envelope["status"] == "complete", envelope
    assert envelope["result"] == {
        "mode": "fork",
        "verdict": "drift",
        "results": [
            {"subject": str(home), "verdict": "pass"},
            {"subject": str(about), "verdict": "drift"},
            {"subject": str(third), "verdict": "drift"},
        ],
    }
    bad_set = _verdict(
        tmp_path / "bad-set.json",
        {
            "mode": "fork",
            "siblings": [str(tmp_path / "sub" / ".." / "home.png"), str(tmp_path / "missing.png"), str(home)],
            "results": [
                entry(about, "pass", []),
                entry(home, "drift", [finding("same", str(home))]),
                entry(third, "drift", [finding("same", str(crop)), finding("same", str(home))]),
                entry(sib, "drift", [finding("same", str(third)), finding("canon", "Banned #1")]),
                entry(tmp_path / "gone.png", "pass", []),
                entry(tmp_path / "sub" / ".." / "about.png", "drift", [finding("same", str(home))]),
                entry(
                    tmp_path / "sub" / ".." / "third.png",
                    "drift",
                    [
                        finding("same", str(about)),
                        finding("same", str(home)),
                        finding("same", str(tmp_path / "sub" / ".." / "about.png")),
                    ],
                ),
                entry(about, "pass", []),
                {"verdict": "pass", "findings": []},
                {
                    **entry(tmp_path / "own.png", "pass", []),
                    "captures": [str(tmp_path / "own.png"), str(tmp_path / "nope.png"), str(sib)],
                },
                {**entry(tmp_path / "listless.png", "pass", []), "captures": "x"},
                {**entry(tmp_path / "left.png", "pass", []), "captures": [str(tmp_path / "shared.png")]},
                {**entry(tmp_path / "right.png", "pass", []), "captures": [str(tmp_path / "shared.png")]},
                {**entry(tmp_path / "moving.png", "pass", []), "state": "hover", "motion": motion()},
            ],
        },
    )
    for name in ("own.png", "listless.png", "left.png", "right.png", "shared.png", "moving.png"):
        (tmp_path / name).write_bytes(name.encode())
    _assert_blocked(
        _run(project, "verdict", verdict=bad_set),
        [
            "sibling 2 must be an absolute path to an existing file",
            "result 2 finding 1: rule must name another passing sample or a sibling",
            "result 3 finding 1: rule must name another passing sample or a sibling",
            "result 4 finding 1: rule must name another passing sample or a sibling",
            "result 4 finding 2: kind must be slop or same",
            "result 5: subject must be an absolute path to an existing file",
            "sibling 3 repeats sibling 1",
            "result 2: subject must not be a sibling",
            "result 6: subject repeats result 1",
            "result 7: subject repeats result 3",
            "result 8: subject repeats result 1",
            "result 7 finding 2: every same finding must name one sample",
            "result 9: missing field: subject",
            *[
                f"result 10: capture {k} must be its own existing file, apart from every subject, sibling, and other capture"
                for k in (1, 2, 3)
            ],
            "result 11: captures must be a list",
            "result 12: capture 1 must be its own existing file, apart from every subject, sibling, and other capture",
            "result 13: capture 1 must be its own existing file, apart from every subject, sibling, and other capture",
            "result 14: unknown field: state",
            "result 14: unknown field: motion",
        ],
    )

    code, envelope = _run(project, "seal", verdict=drift, canon=canon, slug="home")
    assert code == 0 and envelope["status"] == "complete", envelope
    sealed = project.resolve() / ".first-four-hours" / "canon-verdicts" / "home" / "verdict.json"
    assert Path(envelope["result"]["path"]) == sealed
    assert {name for name in _files(project) if not name.startswith(".git/")} - {name for name in before if not name.startswith(".git/")} == {
        ".first-four-hours/canon-verdicts/home/verdict.json"
    }
    assert subprocess.run(["git", "check-ignore", "-q", str(sealed)], cwd=project, check=False).returncode == 0
    written = json.loads(sealed.read_text(encoding="utf-8"))
    assert written["verdict"] == "drift"
    assert written["canon"]["sha256"] == hashlib.sha256(canon.read_bytes()).hexdigest()
    assert written["results"][0]["subject"]["sha256"] == hashlib.sha256(home.read_bytes()).hexdigest()
    assert "state" not in written["results"][0] and "motion" not in written["results"][0]
    assert written["results"][1]["state"] == "hover"
    assert written["results"][2]["motion"] == motion()
