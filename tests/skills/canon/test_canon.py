from __future__ import annotations

import hashlib
import json
import re
import shutil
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
RULE_MESSAGE = '{path}: entry {n} must state a rule, then "Rejected: alternative", then "Reason: why"'
EXCEPTION_NAME = 'Exceptions: entry {n} must start with its name in bold, as "**Name**: "'
MISSING = (
    'Change log: the latest entry must end with "Canon: {digest}", the canon\'s digest; '
    "log any change made since that entry as a new entry first"
)
CHANGED = (
    "Change log: the canon changed since its latest entry; "
    'log the change as a new entry with its reason, ending "Canon: {digest}"'
)
LEGAL_FOOTER = (
    "- **Legal footer**: the legal footer may use system type. Rejected: the brand face. "
    "Reason: the legal text must match the filed document.\n"
)
SAMPLES = "Samples: entry {n} must be one relative link to a file inside the canon folder"
GOVERNS = "Governs: entry {n} must be one relative path or glob in backticks"
CHANGES = 'Change log: entry {n} must read "YYYY-MM-DD: what changed Reason: why"'
ART = 'Art: entry {n} must open "Drawn scene: ", "Code art: ", or "Photo: ", then hold one relative link to a file inside the canon\'s art folder'
LICENCE = (
    'Art: entry {n} is a photo, so after its link it must state "Licence: the user\'s own", '
    'or "Licence: " with its licence, "Maker: " with its maker, and "Source: " with its http or https URL'
)
ART_SECTION = (
    "\n## Art\n\n"
    "- Drawn scene: [orchard](art/scene.svg) for the home hero.\n"
    "- Code art: [rain](art/draw.js) for the upload empty state.\n"
    "- Photo: [orchard](art/orchard.jpg) for the about page. Licence: the user's own.\n"
    "- Photo: [orchard](art/orchard.jpg) for the team page. Maker: Ana Ruiz. Source: https://example.org/orchard. "
    "Licence: CC BY 4.0.\n"
)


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
        body += "\n```text\n## Change log\n- no reason here\n```\n"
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
        lines.append("\n## Exceptions\n\n" + LEGAL_FOOTER)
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


def _assert_complete(result: tuple[int, dict[str, Any]]) -> None:
    code, envelope = result
    assert code == 0 and envelope["status"] == "complete", envelope


def _blocked_digest(result: tuple[int, dict[str, Any]], template: str) -> str:
    code, envelope = result
    assert code == 3 and envelope["status"] == "blocked", envelope
    lines = envelope["diagnostics"][0]["message"].splitlines()
    assert len(lines) == 1, lines
    prefix, suffix = template.split("{digest}")
    assert lines[0].startswith(prefix) and lines[0].endswith(suffix), lines
    digest = lines[0][len(prefix) : len(lines[0]) - len(suffix)]
    assert re.fullmatch(r"[0-9a-f]{12}", digest), digest
    return digest


def _logged(root: Path, canon: Path, text: str) -> str:
    digest = _blocked_digest(_check(root, canon, text), MISSING)
    entry = LEAF_BODIES["Change log"]
    assert text.count(entry) == 1
    logged = text.replace(entry, entry.rstrip("\n") + f" Canon: {digest}\n")
    canon.write_text(logged, encoding="utf-8")
    return logged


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

    code, envelope = _check(tmp_path, canon, _logged(tmp_path, canon, complete))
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
    bare = [RULE_MESSAGE.format(path=path, n=1) for path in rules] + [SAMPLES.format(n=1), GOVERNS.format(n=1), CHANGES.format(n=1)]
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
            "- 2026-11-28: blank reason Reason:\n"
            "- 2026-11-28: digest only Reason: Canon: 0123456789ab\n",
        ),
        (
            LEGAL_FOOTER,
            "- Footer uses system type. Rejected: a. Reason: b.\n- **Footer**: uses system type. Reason: b.\n"
            "- ** **: blank name. Rejected: a. Reason: b.\n- **Footer**: Rejected: a. Reason: b.\n",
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
            RULE_MESSAGE.format(path="Character > Voice", n=1),
            RULE_MESSAGE.format(path="System > Type", n=1),
            RULE_MESSAGE.format(path="System > Colour", n=1),
            RULE_MESSAGE.format(path="System > Spacing", n=1),
            RULE_MESSAGE.format(path="System > Imagery", n=1),
            RULE_MESSAGE.format(path="Media > Website", n=1),
            "Media > App: has no entries",
            "duplicate section: System > Motion",
            "missing section: Structure > Density",
            "missing section: States > Charts",
            SAMPLES.format(n=1),
            SAMPLES.format(n=2),
            *[GOVERNS.format(n=n) for n in range(1, 7)],
            *[CHANGES.format(n=n) for n in range(1, 7)],
            "duplicate section: Banned",
            EXCEPTION_NAME.format(n=1),
            RULE_MESSAGE.format(path="Exceptions", n=2),
            EXCEPTION_NAME.format(n=3),
            RULE_MESSAGE.format(path="Exceptions", n=4),
        ],
    )
    _assert_blocked(
        _check(tmp_path, canon, complete + "\n## Exceptions\n\n" + LEGAL_FOOTER),
        ["duplicate section: Exceptions"],
    )
    assert complete.count(LEGAL_FOOTER) == 1
    _assert_blocked(_check(tmp_path, canon, complete.replace(LEGAL_FOOTER, "")), ["Exceptions: has no entries"])
    motion_line = "- Motion rule. Rejected: Motion alternative. Reason: Motion reason.\n"
    assert complete.count(motion_line) == 1
    stated = (
        "- Panels slide in. Duration: `200ms` Delay: `0ms` Easing: `cubic-bezier(0.2, 0, 0, 1)` "
        "Rejected: a slow Duration: `9s` fade. Reason: Motion reason.\n"
        "- Cards reveal. Scroll range: `entry 0% cover 40%` Easing: `ease` Rejected: a timer. Reason: Motion reason.\n"
        "- A bar fills. Scroll range: `0% 100%` Rejected: a count. Reason: Motion reason.\n"
        "- Rails shift. Scroll range: `entry calc(50% + 20px) exit 0%` Rejected: a jump. Reason: Motion reason.\n"
    )
    code, envelope = _check(tmp_path, canon, _logged(tmp_path, canon, complete.replace(motion_line, stated)))
    assert code == 0 and envelope["status"] == "complete", envelope
    timings = (
        "Duration: 200ms.",
        "Delay: `0.1s`",
        "Easing: ` `",
        "Duration: `1ms` Duration: `2ms`",
        "Delay: `50ms` Easing: `ease-out`",
        "Scroll range: `0% 100%` Duration: `1ms`",
        "Scroll range: `0% 100%` Scroll range: `0% 100%`",
        "Scroll range: `entry 0%`",
        "Scroll range: `entry 0% 40%`",
        "Scroll range: `entry 0vh cover 40%`",
    )
    _assert_blocked(
        _check(
            tmp_path,
            canon,
            complete.replace(motion_line, "".join(f"- Panels move. {timing} Rejected: a. Reason: b.\n" for timing in timings)),
        ),
        [
            f"System > Motion: entry {n} may state Duration:, Delay:, Easing:, and Scroll range: only once each, "
            "each followed by its value in backticks, Duration and Delay as <number>ms, and Scroll range, "
            "never beside Duration or Delay, as two ends such as entry 0% cover 40%, or 0% 100%"
            for n in (1, 2, 3, 4, 6, 7, 8, 9, 10)
        ],
    )
    _assert_blocked(
        _check(tmp_path, canon, b"\xff\xfe# Shop canon\n"),
        [f"canon must be a UTF-8 text file: {canon.resolve()}"],
    )
    sample = LEAF_BODIES["Samples"]
    notes = "## Notes\n\nFree text.\n"
    assert complete.count(sample) == 1 and complete.count(notes) == 1

    def with_line(line: str) -> str:
        return complete.replace(sample, f"{sample}\n{line}\n")

    for line in ("Quality bar: met", "Quality bar: not required"):
        _assert_complete(_check(tmp_path, canon, _logged(tmp_path, canon, with_line(line))))
    unreadable = 'Samples: the quality bar line must read "Quality bar: met" or "Quality bar: not required", once, under Samples'
    for text in (
        with_line("Quality bar: Met"),
        with_line("**Quality bar:** met"),
        with_line("Quality bar: met\nQuality bar: not required"),
        complete.replace(notes, f"{notes}\nQuality bar: met\n"),
        with_line("### Quality bar: met"),
        with_line("Quality bar met"),
        with_line("Quality-bar: met"),
        with_line("**Quality bar**: met"),
        with_line("Quality bar: yes"),
        with_line("Quality bar: met, as [home](samples/home.png) shows"),
        with_line("Quality bar: met\nQuality bar: not required for [home](samples/home.png)"),
        with_line("[Quality bar: met](samples/home.png)"),
        complete.replace(notes, f"{notes}\n**Quality bar**: Met\n"),
        complete.replace(notes, f"{notes}\n- Quality-bar not required.\n"),
    ):
        _assert_blocked(_check(tmp_path, canon, text), [unreadable])
    own_words = with_line("Quality bar notes follow the samples.\n\nQuality bar: met")
    for old, new in (
        (notes, f"{notes}\nQuality bar: every page meets WCAG AA.\n\nQuality bar not met by a page is fixed first.\n"),
        (
            LEGAL_FOOTER,
            f"{LEGAL_FOOTER}- **Quality bar**: settings stays plain. Rejected: a scene. Reason: people come to change one thing.\n"
            "- **Quality bar: billing page**: stays plain. Rejected: a scene. Reason: people come to pay.\n"
            "- **Quality bar**: not required\n  on the legal page. Rejected: a scene. Reason: the text is filed.\n",
        ),
        ("![home]", "![Quality bar: home]"),
    ):
        assert own_words.count(old) == 1, old
        own_words = own_words.replace(old, new)
    _assert_complete(_check(tmp_path, canon, _logged(tmp_path, canon, own_words)))

    (folder / "art").mkdir()
    for name in ("scene.svg", "draw.js", "orchard.jpg"):
        (folder / "art" / name).write_bytes(b"art")
    _assert_complete(_check(tmp_path, canon, _logged(tmp_path, canon, complete + ART_SECTION)))
    art_entries = (
        "- [scene](art/scene.svg) for the hero.\n"
        "- Drawn scene: [home](samples/home.png) for the hero.\n"
        "- Code art: [rain](art/missing.js) for the upload empty state.\n"
        "- Photo: [orchard](art/orchard.jpg) and [scene](art/scene.svg) for the about page. Licence: the user's own.\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page.\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. Licence:\n"
        "- Drawn scene: [home](art/../samples/home.png) for the hero.\n"
        "- Photo: [Licence: n/a](art/orchard.jpg) for the hero.\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. Licence: CC BY 4.0\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. Licence: CC BY 4.0 Maker: Ana Ruiz\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. Licence: CC BY 4.0 Source: https://example.org/orchard\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. "
        "Licence: CC BY 4.0 Maker: https://example.org/orchard Source: https://example.org/orchard\n"
        "- Photo: [Maker: Ana Ruiz](art/orchard.jpg) for the about page. "
        "Licence: CC BY 4.0 Source: https://example.org/orchard\n"
        "- Photo: [Source: https://example.org/orchard](art/orchard.jpg) for the about page. "
        "Licence: CC BY 4.0 Maker: Ana Ruiz\n"
        "- Photo: [Licence: the user's own](art/orchard.jpg) for the about page. Licence: CC BY 4.0\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. "
        "Licence: https://creativecommons.org/licenses/by/4.0/ Maker: Ana Ruiz\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. "
        "Licence: CC BY 4.0 Maker: Ana Ruiz Source: the photographer's site\n"
        "- Photo: [orchard](art/../art/orchard.jpg) for the about page. Licence: the user's own.\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. "
        "Licence: Maker: Ana Ruiz Source: https://example.org/orchard\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. "
        "Licence: CC BY 4.0 Maker: Source: https://example.org/orchard\n"
        "- Photo: [orchard](art/orchard.jpg) for the team page. "
        "Maker: . Source: https://example.org/orchard. Licence: CC BY 4.0.\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. "
        "Licence: Source: https://example.org/orchard Maker: Ana Ruiz\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. "
        "Maker: Licence: CC BY 4.0 Source: https://example.org/orchard\n"
        "- Photo: [orchard](art/orchard.jpg) for the about page. "
        "Licence: CC BY 4.0 Maker: Ana Ruiz Source: https://example.org/orchard Licence:\n"
    )
    _assert_blocked(
        _check(tmp_path, canon, complete + "\n## Art\n\n" + art_entries),
        [ART.format(n=n) for n in (1, 2, 3, 4, 7, 18)]
        + [LICENCE.format(n=n) for n in (5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 19, 20, 21, 22, 23, 24)],
    )
    _assert_blocked(_check(tmp_path, canon, complete + ART_SECTION + ART_SECTION), ["duplicate section: Art"])
    _assert_blocked(_check(tmp_path, canon, complete + "\n## Art\n\nNo files yet.\n"), ["Art: has no entries"])


def test_check_refuses_a_canon_changed_without_a_logged_digest(tmp_path: Path) -> None:
    folder = tmp_path / ".canon" / "shop"
    (folder / "samples").mkdir(parents=True)
    sample = folder / "samples" / "home.png"
    sample.write_bytes(b"one\ntwo")
    canon = folder / "canon.md"
    base = _canon()

    d1 = _blocked_digest(_check(tmp_path, canon, base), MISSING)
    assert d1 == "e45c641b1995"
    first = LEAF_BODIES["Change log"]
    assert base.count(first) == 1
    first_logged = first.rstrip("\n") + f" Canon: {d1}\n"
    logged = base.replace(first, first_logged)
    _assert_complete(_check(tmp_path, canon, logged))

    type_rule = "- Type rule. Rejected: Type alternative. Reason: Type reason.\n"
    assert logged.count(type_rule) == 1
    sample.write_bytes(b"one\r\ntwo")
    rewritten = logged.replace(type_rule, type_rule.rstrip("\n") + "   \n").replace("\n", "\r\n")
    _assert_complete(_check(tmp_path, canon, rewritten.encode()))
    sample.write_bytes(b"one\ntwo")
    _assert_complete(_check(tmp_path, canon, logged.replace("\n", "\r").encode()))
    _assert_complete(_check(tmp_path, canon, "\n\n" + logged + "\n\n\n"))
    assert logged.count(first_logged) == 1
    _assert_complete(_check(tmp_path, canon, logged.replace(first_logged, "### History\n\n" + first_logged)))

    edits = (
        ("- Colour rule.", "- Colour rule, amended."),
        ("Free text.", "Other text."),
        ("\n- no reason here\n```", "\n- still no reason here\n```"),
        ("\n## Notes\n", "\n# Appendix\n\nAppendix text.\n\n## Notes\n"),
    )
    colour = ""
    d2 = ""
    for old, new in edits:
        assert logged.count(old) == 1, old
        edited = logged.replace(old, new)
        digest = _blocked_digest(_check(tmp_path, canon, edited), CHANGED)
        assert digest != d1
        if not colour:
            colour, d2 = edited, digest

    amendment = f"- 2026-12-01: Amendment: colour Reason: the user approved it Canon: {d2}\n"
    amended = colour.replace(first_logged, first_logged + amendment)
    _assert_complete(_check(tmp_path, canon, amended))
    assert f"approved direction Canon: {d1}\n" in amended
    assert amended.count("- Colour rule, amended.") == 1
    assert _blocked_digest(_check(tmp_path, canon, amended.replace("- Colour rule, amended.", "- Colour rule.")), CHANGED) == d1

    sample.write_bytes(b"one\nthree")
    assert _blocked_digest(_check(tmp_path, canon, amended), CHANGED) != d2
    sample.write_bytes(b"\0one\r\ntwo")
    nul = _blocked_digest(_check(tmp_path, canon, amended), CHANGED)
    assert nul != d2
    sample.write_bytes(b"\0one\ntwo")
    assert _blocked_digest(_check(tmp_path, canon, amended), CHANGED) not in (d2, nul)
    sample.write_bytes(b"one\ntwo")

    cookie = (
        "- **Cookie banner**: the cookie banner may use system type. Rejected: the brand face. "
        "Reason: the vendor controls it.\n"
    )
    assert amended.count(LEGAL_FOOTER) == 1
    excepted = amended.replace(LEGAL_FOOTER, LEGAL_FOOTER + cookie)
    d4 = _blocked_digest(_check(tmp_path, canon, excepted), CHANGED)
    exception = f"- 2026-12-02: Amendment: exception Reason: the user approved it Canon: {d4}\n"
    _assert_complete(_check(tmp_path, canon, excepted.replace(amendment, amendment + exception)))

    art = folder / "art"
    art.mkdir()
    for name, data in (("scene.svg", b"<svg/>"), ("draw.js", b"draw()"), ("orchard.jpg", b"jpg")):
        (art / name).write_bytes(data)
    with_art = excepted.replace(amendment, amendment + exception) + ART_SECTION
    d5 = _blocked_digest(_check(tmp_path, canon, with_art), CHANGED)
    entry = f"- 2026-12-03: Amendment: art Reason: the user approved it Canon: {d5}\n"
    assert with_art.count(exception) == 1
    arted = with_art.replace(exception, exception + entry)
    _assert_complete(_check(tmp_path, canon, arted))
    (art / "orchard.jpg").write_bytes(b"jpg2")
    assert _blocked_digest(_check(tmp_path, canon, arted), CHANGED) != d5
    (art / "orchard.jpg").write_bytes(b"jpg")
    _assert_complete(_check(tmp_path, canon, arted))
    (art / "draw.js").unlink()
    _assert_blocked(_check(tmp_path, canon, arted), [ART.format(n=2)])


def _verdict(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _run(project: Path, command: str, **inputs: Path | str | list[Path | str]) -> tuple[int, dict[str, Any]]:
    argv = [sys.executable, str(CLI), "--repo-root", str(project)]
    for name, value in inputs.items():
        for item in value if isinstance(value, list) else [value]:
            argv += ["--input", f"{name}={item}"]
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
    _logged(
        project,
        canon,
        canon_text.replace(
            context_rule,
            "- Viewing contexts rule. Convention: none. Rejected: Convention: a print layout. Reason: Viewing contexts reason. Convention: none.\n"
            "- Print rule. Rejected: Print alternative. Reason: Convention: the user keeps print as is.\n",
        ).replace(
            motion_rule,
            "- Panels slide in. Duration: `200ms` Delay: `0ms` Easing: `cubic-bezier(0.2, 0, 0, 1)` "
            "Rejected: a slow fade. Reason: Motion reason.\n"
            "- Panels fade out. Easing: `ease-out` Rejected: a snap. Reason: Motion reason.\n"
            "- Panels tick. Easing: `step-end` Rejected: a slide. Reason: Motion reason.\n"
            "- Panels ramp. Easing: `linear(0, 0.2, 0.4 60%, 0.5 50% 70%, 1)` Rejected: a curve. Reason: Motion reason.\n"
            "- Panels settle. Easing: `cubic-bezier(0.333333333, 1.23456789, 0.1234567, 12.3456789)` "
            "Rejected: a bounce. Reason: Motion reason.\n"
            "- Cards reveal. Scroll range: `entry 0% cover 40%` Rejected: a timer. Reason: Motion reason.\n"
            "- Rails shift. Scroll range: `entry calc(50% + 20px) exit 0%` Rejected: a jump. Reason: Motion reason.\n",
        ),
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
    ref, fourth, lone_sib = tmp_path / "ref.png", tmp_path / "fourth.png", tmp_path / "lone-sib.png"
    ref.write_bytes(b"ref")
    fourth.write_bytes(b"fourth")
    lone_sib.write_bytes(b"lone-sib")
    (tmp_path / "sub").mkdir()

    def finding(kind: str, rule: str) -> dict[str, str]:
        return {"kind": kind, "rule": rule, "where": str(crop), "fix": "Fix it."}

    def raised(rule: str, **changes: Any) -> dict[str, Any]:
        return {"rule": rule, "where": str(crop), "fix": "Give the rule a reason specific to this product.", **changes}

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

    def scroll(rule: str = "System > Motion #6", **changes: Any) -> dict[str, Any]:
        return {
            "rule": rule,
            "frames_px": [0, 100, 200, 300, 400, 500],
            "scroll_range": "entry 0% cover 40%",
            "easing": "linear",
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
                        finding("slop", "Anchoring test"),
                        finding("canon", "System > Colour #1"),
                        finding("canon", "Banned #1"),
                        finding("slop", "Card soup"),
                        finding("slop", "Hover glow"),
                        finding("craft", "uneven gutters"),
                    ],
                ),
                capture("hover.png", state="hover", canon_findings=[raised("Viewing contexts #1")]),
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
            {"subject": str(tmp_path / "hover.png"), "verdict": "pass", "canon_findings": ["Viewing contexts #1"]},
            {"subject": str(tmp_path / "slide.png"), "verdict": "pass"},
        ],
    }
    assert _files(project) == before
    kept = _verdict(
        tmp_path / "kept.json",
        {
            "mode": "surface",
            "siblings": [],
            "results": [
                {**result("pass", []), "canon_findings": [raised("Viewing contexts #1")]},
                {**result("pass", [], "Viewing contexts #2"), "subject": str(about)},
            ],
        },
    )
    code, envelope = _run(project, "verdict", verdict=kept, canon=canon)
    assert code == 0 and envelope["status"] == "complete", envelope
    assert envelope["result"] == {
        "mode": "surface",
        "verdict": "pass",
        "results": [
            {"subject": str(home), "verdict": "pass", "canon_findings": ["Viewing contexts #1"]},
            {"subject": str(about), "verdict": "pass"},
        ],
    }
    short = _verdict(tmp_path / "short.json", {"mode": "surface", "siblings": [str(home)], "results": [result("pass", [])]})
    coverage = "a verdict without drift must render or list as unrendered every viewing context; missing: Viewing contexts #2"
    _assert_blocked(_run(project, "verdict", verdict=short, canon=canon), [coverage])
    capture_only = _verdict(
        tmp_path / "capture-only.json",
        {
            "mode": "surface",
            "siblings": [],
            "results": [
                result("pass", []),
                capture("second.png", context="Viewing contexts #2", motion=motion()),
                capture("folded.png", context="Viewing contexts #2", fold=True),
            ],
        },
    )
    _assert_blocked(
        _run(project, "verdict", verdict=capture_only, canon=canon),
        [coverage],
    )

    def unrendered_verdict(name: str, results: list[dict[str, Any]], listed: Any) -> Path:
        return _verdict(tmp_path / name, {"mode": "surface", "siblings": [str(home)], "results": results, "unrendered": listed})

    two = "Viewing contexts #2"
    incomplete = unrendered_verdict("incomplete.json", [result("pass", [])], [two])
    code, envelope = _run(project, "verdict", verdict=incomplete, canon=canon)
    assert code == 0 and envelope["status"] == "complete", envelope
    assert envelope["result"] == {
        "mode": "surface",
        "verdict": "incomplete",
        "unrendered": [two],
        "results": [{"subject": str(home), "verdict": "pass"}],
    }
    drifting = unrendered_verdict("drifting.json", [result("drift", [finding("canon", "System > Colour #1")])], [two])
    code, envelope = _run(project, "verdict", verdict=drifting, canon=canon)
    assert code == 0 and envelope["status"] == "complete", envelope
    assert envelope["result"]["verdict"] == "drift", envelope
    slid = capture("slid.png", context=two, motion=motion())
    _assert_blocked(
        _run(project, "verdict", verdict=unrendered_verdict("waived.json", [slid], ["Viewing contexts #1"]), canon=canon),
        ["a verdict without drift must render or list as unrendered every viewing context; missing: Viewing contexts #2"],
    )
    _assert_blocked(
        _run(project, "verdict", verdict=unrendered_verdict("hidden.json", [slid], ["Viewing contexts #1", two]), canon=canon),
        ["unrendered 2 names the context of result 1"],
    )
    named = 'must name a viewing context, as "Viewing contexts #2"'
    _assert_blocked(
        _run(
            project,
            "verdict",
            verdict=unrendered_verdict(
                "bad-list.json",
                [result("pass", [])],
                ["Viewing contexts #1", two, two, "Viewing contexts #9", "Viewing contexts #02"],
            ),
            canon=canon,
        ),
        [
            "unrendered 1 names the context of result 1",
            "unrendered 3 repeats unrendered 2",
            f"unrendered 4 {named}",
            f"unrendered 5 {named}",
        ],
    )
    _assert_blocked(
        _run(project, "verdict", verdict=unrendered_verdict("empty.json", [result("pass", [])], []), canon=canon),
        ["unrendered must be a non-empty list of viewing contexts"],
    )

    play = tmp_path / "play"
    play_folder = play / ".canon" / "shop"
    (play_folder / "samples").mkdir(parents=True)
    (play_folder / "samples" / "home.png").write_bytes(b"png")
    subprocess.run(["git", "init", "-q", str(play)], check=True)
    play_canon = play_folder / "canon.md"
    _logged(
        play,
        play_canon,
        _canon().replace(
            motion_rule,
            "- Signature interaction: the hero tilts with the pointer. Its motion stays Unchecked. "
            "Rejected: a still hero. Reason: Motion reason.\n"
            "- Panels fade out. Rejected: a snap. Reason: Motion reason.\n",
        ),
    )

    def playful(name: str, verdict: str = "pass", **extra: Any) -> Path:
        findings = [finding("canon", "System > Colour #1")] if verdict == "drift" else []
        return _verdict(tmp_path / name, {"mode": "surface", "siblings": [], "results": [result(verdict, findings)], **extra})

    unlisted = (
        "unchecked must list each System > Motion entry whose motion the canon says is unchecked "
        "and a judged surface carries, or be []"
    )
    for verdict in ("pass", "drift"):
        _assert_blocked(_run(play, "verdict", verdict=playful(f"unlisted-{verdict}.json", verdict), canon=play_canon), [unlisted])
    for listed in (["System > Motion #1"], []):
        code, envelope = _run(play, "verdict", verdict=playful("listed.json", unchecked=listed), canon=play_canon)
        assert code == 0 and envelope["status"] == "complete", envelope
        assert envelope["result"]["verdict"] == "pass" and envelope["result"]["unchecked"] == listed, envelope
    wrong = [
        "System > Motion #3",
        "System > Motion #1",
        "System > Motion #1",
        "System > Motion #01",
        "System > Colour #1",
        5,
    ]
    not_motion = 'must name a System > Motion entry of the canon, as "System > Motion #2"'
    _assert_blocked(
        _run(play, "verdict", verdict=playful("wrong.json", unchecked=wrong), canon=play_canon),
        [*(f"unchecked {k} {not_motion}" for k in (1, 4, 5, 6)), "unchecked 3 repeats unchecked 2"],
    )
    text_list = playful("text.json", unchecked="System > Motion #1")
    _assert_blocked(_run(play, "verdict", verdict=text_list, canon=play_canon), [unlisted])
    accepted = playful("accepted.json", unchecked=["System > Motion #1"])
    code, envelope = _run(play, "seal", verdict=accepted, canon=play_canon, slug="home")
    assert code == 0 and envelope["status"] == "complete", envelope
    played = json.loads(Path(envelope["result"]["path"]).read_text(encoding="utf-8"))
    assert played["unchecked"] == ["System > Motion #1"] and played["verdict"] == "pass", played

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
                capture("fold-false.png", fold=False),
                capture("fold-hover.png", state="hover", fold=True),
                {**result("pass", []), "subject": first["subject"], "fold": True},
                capture("scroll-spelled.png", motion=scroll(scroll_range="ENTRY  0.0%   Cover 40.000%")),
                capture("scroll-calc.png", motion=scroll("System > Motion #7", scroll_range="entry CALC( 50.0% + 20.0px ) exit 0.0%")),
                capture("scroll-later.png", motion=scroll(frames_px=[800, 850, 900, 950, 1000, 1050])),
                capture("scroll-easing-only.png", motion=scroll("System > Motion #2", scroll_range="0% 100%", easing="ease-out")),
                capture(
                    "scroll-named.png",
                    "drift",
                    [finding("canon", "System > Motion #6")],
                    motion=scroll(scroll_range="entry 0% cover 90%"),
                ),
                capture("scroll-percent.png", motion=scroll(scroll_range="entry 0% cover 50%")),
                capture("scroll-name.png", motion=scroll(scroll_range="entry 0% contain 40%")),
                capture("scroll-timed.png", motion=motion(rule="System > Motion #6")),
                capture("scroll-clocked.png", motion=scroll("System > Motion #1", easing="cubic-bezier(0.2,0,0,1)")),
                capture("scroll-five.png", motion=scroll(frames_px=[0, 100, 200, 300, 400])),
                capture("scroll-falling.png", motion=scroll(frames_px=[500, 400, 300, 200, 100, 0])),
                capture("scroll-negative.png", motion=scroll(frames_px=[-100, 0, 100, 200, 300, 400])),
                capture("scroll-both.png", motion=scroll(frames_ms=[0, 40, 80, 120, 160, 200])),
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
            "result 34: fold must be true",
            "result 35: a result captures one of a state, a motion, or a first screen",
            "result 36: a first-screen capture must be its own file, but repeats result 1",
            "result 42: measured scroll_range entry 0% cover 50% contradicts System > Motion #6's entry 0% cover 40%; "
            "record a drift naming System > Motion #6",
            "result 43: measured scroll_range entry 0% contain 40% contradicts System > Motion #6's entry 0% cover 40%; "
            "record a drift naming System > Motion #6",
            "result 44: a timed motion contradicts System > Motion #6's scroll range entry 0% cover 40%; "
            "record a drift naming System > Motion #6",
            "result 45: a motion driven by scrolling contradicts System > Motion #1's Duration 200ms; "
            "record a drift naming System > Motion #1",
            "result 45: a motion driven by scrolling contradicts System > Motion #1's Delay 0ms; "
            "record a drift naming System > Motion #1",
            "result 46: motion frames_px must rise through six or more positions",
            "result 47: motion frames_px must rise through six or more positions",
            *[
                f"result {n}: a motion driven by scrolling must hold exactly rule, frames_px, scroll_range, and easing, "
                "positions in px of 0 or more, scroll_range as two ends such as entry 0% cover 40%, and easing not blank"
                for n in (48, 49)
            ],
        ],
    )

    held = tmp_path / "barred"
    (held / "samples").mkdir(parents=True)
    (held / "samples" / "home.png").write_bytes(b"png")
    barred = held / "canon.md"
    sample = LEAF_BODIES["Samples"]
    assert canon_text.count(sample) == 1
    met = _logged(held, barred, canon_text.replace(sample, f"{sample}\nQuality bar: met\n"))
    short_of = [finding("bar", "Ordinary"), finding("bar", "Not carried through")]
    flat = _verdict(tmp_path / "flat.json", {"mode": "surface", "siblings": [], "results": [result("drift", short_of)]})
    code, envelope = _run(held, "seal", verdict=flat, canon=barred, slug="barred")
    assert code == 0 and envelope["status"] == "complete", envelope["diagnostics"][0]["message"]
    assert json.loads(Path(envelope["result"]["path"]).read_text(encoding="utf-8"))["results"][0]["findings"] == short_of
    boring = _verdict(
        tmp_path / "boring.json",
        {"mode": "surface", "siblings": [], "results": [result("drift", [finding("bar", "Boring")])]},
    )
    _assert_blocked(
        _run(project, "verdict", verdict=boring, canon=barred),
        [
            "result 1 finding 1: rule must name a part of the quality bar: "
            "No idea, Not carried through, Unfinished, Ordinary, or Unearned boldness"
        ],
    )
    unbarred = 'the canon does not say "Quality bar: met", so its surfaces are not held to the bar'
    _logged(held, barred, canon_text.replace(sample, f"{sample}\nQuality bar: not required\n"))
    relogged = barred.read_text(encoding="utf-8")
    assert met != relogged and relogged.count("first canon Reason:") == 1
    _assert_complete(_check(held, barred, relogged.replace("first canon Reason:", "Quality bar: met Reason:")))
    _assert_blocked(
        _run(project, "verdict", verdict=flat, canon=barred),
        [f"result 1 finding {m}: {unbarred}" for m in (1, 2)],
    )

    bad = _verdict(
        tmp_path / "bad.json",
        {
            "mode": "surface",
            "siblings": [],
            "results": [
                {**result(0.8, []), "score": 0.8, "canon_findings": "x"},
                {
                    **result(
                        "drift",
                        [
                            finding("craft", ""),
                            finding("canon", "System > Colour #9"),
                            finding("slop", "Rainbow borders"),
                            finding("same", str(about)),
                            finding("copy", str(ref)),
                            finding("bar", "Ordinary"),
                        ],
                        "Viewing contexts #2",
                    ),
                    "canon_findings": [
                        raised("Viewing contexts #1"),
                        raised("Viewing contexts #02"),
                        raised("System > Type #9", where=str(tmp_path / "missing.png"), fix=" ", kind="canon"),
                        {"where": str(crop), "fix": "Fix it."},
                        "x",
                    ],
                },
                {**result("drift", []), "canon_findings": [raised("Viewing contexts #01")]},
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
            'result 2 finding 3: rule must name a slop catalogue entry or "Anchoring test"',
            "result 2 finding 4: kind must be canon, slop, craft or bar",
            "result 2 finding 5: kind must be canon, slop, craft or bar",
            f"result 2 finding 6: {unbarred}",
            "result 1: canon_findings must be a list",
            "result 2 canon finding 2: rule names a kept convention; never raise it again",
            'result 2 canon finding 3: rule must name an entry of the canon, as "System > Colour #2"',
            "result 2 canon finding 3: where must be an absolute path to an existing file",
            "result 2 canon finding 3: fix must not be blank",
            "result 2 canon finding 3: unknown field: kind",
            "result 2 canon finding 4: missing field: rule",
            "result 2 canon finding 5 must be an object",
            "result 3 canon finding 1: rule repeats result 2 canon finding 1",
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
    listing_fork = _verdict(tmp_path / "listing-fork.json", {**json.loads(fork.read_text(encoding="utf-8")), "unchecked": []})
    _assert_blocked(_run(project, "verdict", verdict=listing_fork), ["unknown field: unchecked"])
    assert not (project / ".first-four-hours").exists()

    def entry(subject: Path, verdict: str, findings: list[dict[str, str]]) -> dict[str, Any]:
        return {"subject": str(subject), "verdict": verdict, "findings": findings}

    fifth, sixth = tmp_path / "fifth.png", tmp_path / "sixth.png"
    fifth.write_bytes(b"fifth")
    sixth.write_bytes(b"sixth")
    set_fork = _verdict(
        tmp_path / "set.json",
        {
            "mode": "fork",
            "siblings": [str(sib)],
            "results": [
                {**entry(home, "pass", []), "captures": [str(capture("home-hover.png")["subject"])]},
                entry(about, "drift", [finding("same", str(tmp_path / "sub" / ".." / "home.png"))]),
                entry(third, "drift", [finding("same", str(sib))]),
                entry(fourth, "drift", [finding("copy", str(ref))]),
                entry(fifth, "drift", [finding("bar", "Ordinary"), finding("bar", "Unearned boldness")]),
                entry(sixth, "drift", [finding("bar", "Unfinished"), finding("slop", "Gradient brand"), finding("bar", "Ordinary")]),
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
            {"subject": str(about), "verdict": "drift", "problems": [finding("same", str(tmp_path / "sub" / ".." / "home.png"))]},
            {"subject": str(third), "verdict": "drift", "problems": [finding("same", str(sib))]},
            {"subject": str(fourth), "verdict": "drift", "problems": [finding("copy", str(ref))]},
            {
                "subject": str(fifth),
                "verdict": "drift",
                "problems": [finding("bar", "Ordinary"), finding("bar", "Unearned boldness")],
            },
            {"subject": str(sixth), "verdict": "drift", "slop": True},
        ],
    }
    bad_set = _verdict(
        tmp_path / "bad-set.json",
        {
            "mode": "fork",
            "siblings": [str(tmp_path / "sub" / ".." / "home.png"), str(tmp_path / "missing.png"), str(home), str(lone_sib)],
            "results": [
                entry(about, "pass", []),
                entry(home, "drift", [finding("same", str(home))]),
                entry(third, "drift", [finding("same", str(crop)), finding("same", str(home))]),
                {
                    **entry(
                        sib,
                        "drift",
                        [finding("same", str(third)), finding("canon", "Banned #1"), finding("slop", "Anchoring test")],
                    ),
                    "canon_findings": [],
                },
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
                entry(
                    tmp_path / "copier.png",
                    "drift",
                    [
                        finding("copy", str(about)),
                        finding("copy", str(tmp_path / "shared.png")),
                        finding("copy", str(tmp_path / "missing.png")),
                        finding("copy", str(home)),
                        finding("copy", str(lone_sib)),
                        finding("copy", str(ref)),
                        finding("bar", "Boring"),
                        finding("bar", "ordinary"),
                        finding("bar", "Ordinary"),
                    ],
                ),
            ],
        },
    )
    for name in ("own.png", "listless.png", "left.png", "right.png", "shared.png", "moving.png", "copier.png"):
        (tmp_path / name).write_bytes(name.encode())
    _assert_blocked(
        _run(project, "verdict", verdict=bad_set),
        [
            "sibling 2 must be an absolute path to an existing file",
            "result 2 finding 1: rule must name another passing sample or a sibling",
            "result 3 finding 1: rule must name another passing sample or a sibling",
            "result 4 finding 1: rule must name another passing sample or a sibling",
            "result 4 finding 2: kind must be slop, same, copy or bar",
            "result 4 finding 3: rule must name a slop catalogue entry",
            "result 4: unknown field: canon_findings",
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
            *[
                f"result 15 finding {k}: rule must name an existing file apart from every subject, sibling, and capture"
                for k in (1, 2, 3, 4, 5)
            ],
            *[
                f"result 15 finding {k}: rule must name a part of the quality bar: "
                "No idea, Not carried through, Unfinished, Ordinary, or Unearned boldness"
                for k in (7, 8)
            ],
        ],
    )

    sealed = project.resolve() / ".first-four-hours" / "canon-verdicts" / "home" / "verdict.json"
    saved = canon.read_bytes()
    assert saved.count(b"- Colour rule.") == 1
    canon.write_bytes(saved.replace(b"- Colour rule.", b"- Colour rule, amended."))
    _assert_blocked(_run(project, "verdict", verdict=drift, canon=canon), ["canon fails check: run check on it"])
    _assert_blocked(_run(project, "seal", verdict=drift, canon=canon, slug="home"), ["canon fails check: run check on it"])
    assert not sealed.exists()
    canon.write_bytes(saved)

    code, envelope = _run(project, "seal", verdict=drift, canon=canon, slug="home")
    assert code == 0 and envelope["status"] == "complete", envelope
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
    assert written["results"][1]["canon_findings"] == [raised("Viewing contexts #1")]
    assert written["results"][0]["canon_findings"] == []
    assert written["unrendered"] == []
    assert written["unchecked"] == []

    hubbed = tmp_path / "hubbed"
    subprocess.run(["git", "init", "-q", str(hubbed)], check=True)
    (hubbed / ".gitignore").write_bytes(b"*.html\r\n\r\n")
    shop = hubbed.resolve() / ".first-four-hours" / "canon" / "shop"
    code, envelope = _run(hubbed, "hub", slug="shop")
    assert code == 0 and envelope["status"] == "complete", envelope
    made = envelope["result"]
    assert Path(made["path"]) == shop / "index.html" and made["git_ignored"] is True and made["existing"] is False, made
    shipped = _files(REPO_ROOT / "skills" / "workbench" / "canon" / "assets" / "hub")
    assert len(shipped) == 8 and _files(shop) == shipped
    (shop / "reference.png").write_bytes(b"shot")
    assert subprocess.run(["git", "check-ignore", "-q", str(shop / "reference.png")], cwd=hubbed, check=False).returncode == 0
    (shop / "reference.png").unlink()

    originals = tmp_path / "originals"
    (originals / "rough").mkdir(parents=True)
    shot, other_shot = originals / "my screen.png", originals / "other.png"
    shot.write_bytes(b"png")
    other_shot.write_bytes(b"other")
    (originals / "rough" / "index.html").write_bytes(b"<p>rough</p>")
    (originals / "rough" / "more.css").write_bytes(b"p{}")

    def content(n: int, status: str = "open", screen: Path = shot, product: str = "Shop", page: Path | None = None, **round_: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "n": n, "kind": "Direction", "date": "2026-12-29", "status": status,
            "references": [{"name": "One", "maker": "Maker", "medium": "Website", "url": "https://example.com", "screens": [str(screen)]}],
            "roughs": [{"name": "Rough", "thesis": "A page.", "page": str(page or originals / "rough" / "index.html")}],
        }
        return {"product": product, "round": {**base, **round_}}

    def install(name: str, data: Any, slug: str = "shop", where: Path = tmp_path) -> tuple[int, dict[str, Any]]:
        (where / name).write_text(json.dumps(data), encoding="utf-8")
        return _run(hubbed, "hub", slug=slug, content=where / name)

    def blocked(result: tuple[int, dict[str, Any]], *words: str) -> None:
        assert result[0] == 3 and result[1]["status"] == "blocked", result
        message = result[1]["diagnostics"][0]["message"]
        assert all(word in message for word in words), message

    code, envelope = install("r1.json", content(1))
    assert code == 0 and envelope["status"] == "complete" and envelope["result"]["existing"] is False, envelope
    script = (shop / "content.js").read_text(encoding="utf-8")
    assert script.startswith("window.CANON_HUB = ") and script.endswith(";")
    hub_data = json.loads(script.removeprefix("window.CANON_HUB = ").removesuffix(";"))
    assert hub_data["slug"] == "shop" and hub_data["product"] == "Shop"
    entry = hub_data["rounds"][0]
    assert entry["references"][0]["screens"] == ["round-1/1-my-screen.png"] and entry["roughs"][0]["page"] == "round-1/2/index.html"
    assert all((shop / path).is_file() for path in (entry["references"][0]["screens"][0], entry["roughs"][0]["page"], "round-1/2/more.css"))
    assert json.loads((shop / "rounds.json").read_text(encoding="utf-8"))["rounds"] == [entry]
    code, envelope = install("r1b.json", content(1, screen=other_shot))
    assert code == 0 and envelope["result"]["existing"] is True, envelope
    assert not (shop / "round-1" / "1-my-screen.png").exists() and (shop / "round-1" / "1-other.png").is_file()

    second = hubbed.resolve() / ".first-four-hours" / "canon" / "second"
    code, envelope = install("s1.json", content(1, product="Second"), slug="second")
    assert code == 0 and envelope["status"] == "complete", envelope
    assert {name: data for name, data in _files(second).items() if name in shipped} == shipped
    assert (second / "content.js").read_bytes() != (shop / "content.js").read_bytes()

    (shop / "keep.txt").write_bytes(b"mine")
    (shop / "hub.css").write_bytes(b"tampered")
    hub_kept = {name: data for name, data in _files(shop).items() if name != "hub.css"}
    code, envelope = _run(hubbed, "hub", slug="shop")
    assert code == 0 and envelope["result"]["existing"] is True, envelope
    assert _files(shop) == {**hub_kept, "hub.css": shipped["hub.css"]}

    code, envelope = install("r1c.json", content(1, "approved", screen=other_shot))
    assert code == 0, envelope
    closed = _files(shop)
    closed_entry = json.loads((shop / "rounds.json").read_text(encoding="utf-8"))["rounds"][0]
    assert closed_entry["status"] == "approved"
    code, envelope = install("r1d.json", content(1, "approved", screen=other_shot))
    assert code == 0 and _files(shop) == closed, envelope
    changed = content(1, "approved", screen=other_shot)
    changed["round"]["roughs"][0]["thesis"] = "Another page."
    blocked(install("r1e.json", changed), "round 1 is closed")
    assert _files(shop) == closed

    shot_two, page_two = originals / "next_round.png", originals / "rough-next_round"
    page_two.mkdir()
    shot_two.write_bytes(b"next_round")
    (page_two / "index.html").write_bytes(b"<p>next_round</p>")
    next_round = content(2, screen=shot_two, page=page_two / "index.html")
    other_shot.unlink()
    shot.unlink()
    shutil.rmtree(originals / "rough")
    code, envelope = install("r2.json", next_round)
    assert code == 0 and envelope["status"] == "complete", envelope
    assert all(data == closed[name] for name, data in _files(shop).items() if name.startswith("round-1/"))
    assert {name for name in closed if name.startswith("round-1/")} == {name for name in _files(shop) if name.startswith("round-1/")}
    rounds = json.loads((shop / "rounds.json").read_text(encoding="utf-8"))["rounds"]
    assert rounds[0] == closed_entry and rounds[1]["n"] == 2
    twice = _files(shop)
    blocked(install("r3.json", content(3, screen=shot_two, page=page_two / "index.html")), "install round 2 again marked approved or declined")
    blocked(install("r4.json", content(4, screen=shot_two, page=page_two / "index.html")), "round.n")
    assert _files(shop) == twice

    old = hubbed.resolve() / ".first-four-hours" / "canon" / "old"
    old.mkdir()
    (old / "index.html").write_bytes(b"<h1>hub</h1>")
    blocked(_run(hubbed, "hub", slug="old"), "use a new slug, or delete")
    blocked(install("old.json", content(1, screen=shot_two, page=page_two / "index.html"), slug="old"), "use a new slug, or delete")
    assert _files(old) == {"index.html": b"<h1>hub</h1>"}

    fresh = hubbed.resolve() / ".first-four-hours" / "canon" / "fresh"
    duplicate = content(1, screen=shot_two, page=page_two / "index.html")
    duplicate["round"]["roughs"] *= 2
    scheme = content(1, screen=shot_two, page=page_two / "index.html")
    scheme["round"]["references"][0]["url"] = "javascript:alert(1)"
    unknown = content(1, screen=shot_two, page=page_two / "index.html", bogus=1)
    characterful = content(1, screen=shot_two, page=page_two / "index.html")
    characterful["round"]["roughs"][0]["character"] = "Calm."
    blocked(install("dup.json", duplicate, slug="fresh"), "roughs[1]", "Rough")
    blocked(install("scheme.json", scheme, slug="fresh"), "references[0].url")
    blocked(install("unknown.json", unknown, slug="fresh"), "$.round.bogus")
    blocked(install("character.json", characterful, slug="fresh"), "roughs[0].character")
    blocked(install("missing.json", content(1, screen=originals / "gone.png", page=page_two / "index.html"), slug="fresh"), "does not exist")
    blocked(install("inside.json", content(1, screen=shop / "round-2" / "1-next_round.png", page=page_two / "index.html"), slug="fresh"), "inside .first-four-hours/canon/")
    blocked(install("index-beside.json", content(1, screen=shot_two, page=page_two / "index.html"), slug="fresh", where=page_two), "holds .first-four-hours/canon/ or the content file")
    def render(rid: str) -> dict[str, Any]:
        return {"id": rid, "width": 1440, "height": 900, "look": str(shot_two)}

    def version(n: int, ids: list[str]) -> dict[str, Any]:
        return {"name": "Console", "thesis": "A console.", "version": n, "pages": [render(item) for item in ids]}

    def direction(**round_: Any) -> dict[str, Any]:
        return content(1, screen=shot_two, page=page_two / "index.html", **round_)

    def amendment(**change: Any) -> dict[str, Any]:
        return {"product": "Shop", "round": {"n": 1, "kind": "Amendment", "date": "2026-12-29", "status": "open",
                                             "change": {"part": "Nav", "reason": "Clearer.", **change}}}

    reused = "s1-app-desktop"
    blocked(install("dup-pages.json", direction(designs=[version(1, [reused, "s1-app-phone"]), version(2, [reused, reused])]), slug="fresh"), "designs[1].pages[1]", reused)
    blocked(install("dup-draft.json", direction(draft={"from": "Console", "text": "Draft.", "renders": [render(reused), render(reused)]}), slug="fresh"), "draft.renders[1]", reused)
    blocked(install("dup-before.json", amendment(before=[render(reused), render(reused)], after=[render(reused)]), slug="fresh"), "change.before[1]", reused)
    for built in (True, False):
        blocked(install("as-built.json", amendment(before=[render(reused)], after=[render(reused)], as_built=built), slug="fresh"), "change.as_built", "Override")
    blocked(install("dup-art.json", amendment(before=[render(reused)], after=[render(reused)], art=[{"file": "wave.svg", "status": "new"}, {"file": "wave.svg", "status": "changed"}]), slug="fresh"), "change.art[1]", "wave.svg")
    over = amendment(
        before=[render(reused)], after=[render(reused)], reason="r" * 197 + "語" * 2, reactions=["q" * 37], part="\u0d2e" * 41,
        art=[{"file": "\u0d2e" * 13 + ".svg", "status": "new"}, {"file": "\u0531" * 13 + ".svg", "status": "new"}] + [{"file": f"art-{k}.svg", "status": "new"} for k in range(3)],
    )
    blocked(install("over.json", over, slug="fresh"), "round.change.reason", "run to 241", "round.change.art:", "round.change.art[0].file", "runs to 30 characters", "round.change.part", "82 characters", "round.change.art[1].file")
    assert not fresh.exists()

    versions = hubbed.resolve() / ".first-four-hours" / "canon" / "versions"
    repeated = direction(
        designs=[version(1, [reused, "s1-app-phone"]), version(2, [reused, "s1-app-phone"])],
        draft={"from": "Console", "text": "Draft.", "renders": [render(reused)],
               "replaces": {"name": "Old", "date": "2026-12-01", "renders": [render(reused)]}},
    )
    code, envelope = install("versions.json", repeated, slug="versions")
    assert code == 0 and envelope["status"] == "complete", envelope
    kept_round = json.loads((versions / "rounds.json").read_text(encoding="utf-8"))["rounds"][0]
    assert [design["pages"][0]["id"] for design in kept_round["designs"]] == [reused, reused]
    assert kept_round["draft"]["renders"][0]["id"] == reused and kept_round["draft"]["replaces"]["renders"][0]["id"] == reused
    limits = amendment(
        before=[render(reused)], after=[render(reused)], reason="r" * 200, reactions=["q" * 37], part="語" * 40,
        art=[{"file": "語" * 6 + "ж" * 6 + "\u1ebf" * 6 + ".svg", "status": "new"}, {"file": "\u0d2e" * 12 + ".svg", "status": "changed"}, {"file": "\u2014" * 10 + "\u2026" * 14 + ".svg", "status": "new"}],
    )
    code, envelope = install("changed.json", limits, slug="changed")
    assert code == 0 and envelope["status"] == "complete", envelope
    overridden = amendment(before=[render(reused)], after=[render(reused)], as_built=True, art=[{"file": "wave.svg", "status": "new"}])
    overridden["round"]["kind"] = "Override"
    code, envelope = install("override.json", overridden, slug="override")
    assert code == 0 and envelope["status"] == "complete", envelope
    kept_override = json.loads((hubbed.resolve() / ".first-four-hours" / "canon" / "override" / "rounds.json").read_text(encoding="utf-8"))["rounds"][0]
    assert kept_override["change"]["as_built"] is True and kept_override["change"]["art"] == [{"file": "wave.svg", "status": "new"}]
    hub_files = _files(shop)
    (hubbed / ".gitignore").write_text("*\n!*/\n!*.png\n", encoding="utf-8")
    code, envelope = _run(hubbed, "hub", slug="other")
    assert code == 3 and envelope["status"] == "blocked", envelope
    assert not (shop.parent / "other").exists() and _files(shop) == hub_files
    subprocess.run(["git", "add", "-f", str(shop / "index.html")], cwd=hubbed, check=True)
    code, envelope = _run(hubbed, "hub", slug="other")
    assert code == 3 and envelope["status"] == "blocked", envelope
    assert "tracked" in envelope["diagnostics"][0]["message"], envelope
    assert not (shop.parent / "other").exists()
    plain, unreadable = tmp_path / "plain", tmp_path / "unreadable"
    plain.mkdir()
    (unreadable / ".git").mkdir(parents=True)
    code, envelope = _run(plain, "hub", slug="shop")
    assert code == 0 and envelope["status"] == "complete" and envelope["result"]["git_ignored"] is False, envelope
    code, envelope = _run(unreadable, "hub", slug="shop")
    assert code == 3 and envelope["status"] == "blocked", envelope
    assert not (unreadable / ".first-four-hours").exists()

    code, envelope = _run(project, "seal", verdict=incomplete, canon=canon, slug="partial")
    assert code == 0 and envelope["status"] == "complete", envelope
    partial = json.loads((sealed.parent.parent / "partial" / "verdict.json").read_text(encoding="utf-8"))
    assert partial["verdict"] == "incomplete" and partial["unrendered"] == [two]
    folded = unrendered_verdict("folded.json", [result("pass", []), capture("first-screen.png", fold=True)], [two])
    code, envelope = _run(project, "seal", verdict=folded, canon=canon, slug="folded")
    assert code == 0 and envelope["status"] == "complete", envelope
    kept = json.loads((sealed.parent.parent / "folded" / "verdict.json").read_text(encoding="utf-8"))
    assert kept["verdict"] == "incomplete" and kept["results"][1]["fold"] is True and "fold" not in kept["results"][0]

    prog = tmp_path / "prog"
    prog.mkdir()

    def at(path: Path) -> str:
        return str(path.resolve())

    def progress(
        renders: list[Path],
        recorded: Path | dict[str, Any] | None = None,
        *,
        verdict_path: Path = prog / "verdict.json",
        with_canon: bool = True,
        siblings: list[Path] | None = None,
        compared: list[Path] | None = None,
    ) -> dict[str, Any]:
        inputs: dict[str, Any] = {
            "verdict": verdict_path,
            "render": renders,
            "sibling": [sib] if siblings is None else siblings,
            "compared": compared or [],
        }
        if with_canon:
            inputs["canon"] = canon
        if recorded is not None:
            inputs["result"] = _verdict(prog / f"result-{len(list(prog.glob('result-*.json')))}.json", recorded)
        code, envelope = _run(project, "progress", **inputs)
        assert code == 0 and envelope["status"] == "complete", envelope
        return envelope["result"]

    def D(subject: Path, reason: str) -> dict[str, str]:
        return {"subject": at(subject), "reason": reason}

    def passed(subject: Path, context: str) -> dict[str, Any]:
        return {"subject": at(subject), "context": context, "verdict": "pass", "findings": []}

    one, two_context = "Viewing contexts #1", "Viewing contexts #2"
    ledger = prog / "verdict.json"
    stored = prog / "verdict.json.progress.json"
    home_crop = prog / "home-crop.png"
    home_crop.write_bytes(b"home crop")
    home_drift = {
        "subject": at(home),
        "context": one,
        "verdict": "drift",
        "findings": [{"kind": "canon", "rule": "System > Colour #1", "where": at(home_crop), "fix": "Fix it."}],
    }
    assert progress([home, about]) == {"recorded": [], "passed": [], "remaining": [at(home), at(about)], "dropped": []}
    assert not ledger.exists()
    assert progress([home, about], passed(home, one))["remaining"] == [at(about)]
    assert not ledger.exists()
    both = progress([home, about], passed(about, two_context))
    assert both == {"recorded": [at(home), at(about)], "passed": [at(home), at(about)], "remaining": [], "dropped": []}
    code, envelope = _run(project, "verdict", verdict=ledger, canon=canon)
    assert code == 0 and envelope["status"] == "complete" and envelope["result"]["verdict"] == "pass", envelope
    drifted = progress([home, about], home_drift)
    assert drifted["recorded"] == [at(home), at(about)] and drifted["passed"] == [at(about)]
    held = json.loads(ledger.read_text(encoding="utf-8"))["results"]
    assert [item["subject"] for item in held] == [at(home), at(about)] and held[0]["verdict"] == "drift"

    about.write_bytes(b"about changed")
    assert progress([home, about]) == {
        "recorded": [],
        "passed": [],
        "remaining": [at(home), at(about)],
        "dropped": [D(home, "changed: " + at(about)), D(about, "changed: " + at(about))],
    }
    assert not ledger.exists()
    progress([home, about], home_drift)
    progress([home, about], passed(about, two_context))

    additions = project / ".canon" / "slop-additions.md"
    additions_bytes, canon_bytes = additions.read_bytes(), canon.read_bytes()
    home_crop.write_bytes(b"home crop changed")
    assert progress([home, about], home_drift)["dropped"] == [D(home, "changed: " + at(home_crop))]
    sib.write_bytes(b"sib changed")
    assert D(home, "the siblings changed") in progress([home, about], home_drift)["dropped"]
    additions.unlink()
    assert D(home, "the slop additions changed") in progress([home, about], home_drift)["dropped"]
    additions.write_bytes(additions_bytes)
    assert D(home, "the slop additions changed") in progress([home, about], home_drift)["dropped"]
    canon.write_bytes(canon_bytes + b"\n")
    assert D(home, "the canon changed") in progress([home, about], home_drift)["dropped"]
    canon.write_bytes(canon_bytes)
    assert D(home, "the canon changed") in progress([home, about], home_drift)["dropped"]
    progress([home, about], passed(about, two_context))
    about2 = prog / "about2.png"
    about2.write_bytes(b"about two")
    renders_changed = [D(home, "the renders changed"), D(about, "the renders changed")]
    assert progress([about]) == {
        "recorded": [],
        "passed": [],
        "remaining": [at(about)],
        "dropped": renders_changed,
    }
    progress([home, about], home_drift)
    progress([home, about], passed(about, two_context))
    assert progress([about, home]) == {
        "recorded": [at(home), at(about)],
        "passed": [at(about)],
        "remaining": [],
        "dropped": [],
    }
    assert progress([home, about2]) == {
        "recorded": [],
        "passed": [],
        "remaining": [at(home), at(about2)],
        "dropped": renders_changed,
    }
    progress([home, about], home_drift)
    progress([home, about], passed(about, two_context))
    assert progress([home, about, about2]) == {
        "recorded": [],
        "passed": [],
        "remaining": [at(home), at(about), at(about2)],
        "dropped": renders_changed,
    }

    before_ledger = stored.read_bytes()
    stray = {**passed(third, one)}
    code, envelope = _run(
        project, "progress", verdict=ledger, render=[home, about], sibling=[sib], canon=canon, result=_verdict(prog / "third.json", stray)
    )
    _assert_blocked((code, envelope), ["result subject must be one of the renders"])
    assert stored.read_bytes() == before_ledger
    inside = project / "inside.json"
    code, envelope = _run(project, "progress", verdict=inside, render=[home, about], sibling=[sib], canon=canon)
    _assert_blocked((code, envelope), ["verdict must be outside the target repository"])
    assert not inside.exists() and not (project / "inside.json.progress.json").exists()
    absent = prog / "absent.json"
    for command, extra in (("verdict", {}), ("seal", {"slug": "resume"})):
        code, envelope = _run(project, command, verdict=absent, canon=canon, **extra)
        assert code == 3 and envelope["status"] == "blocked", envelope
        assert envelope["diagnostics"][0]["message"].startswith("verdict must be an existing regular JSON file"), envelope

    fork_verdict, cap, extra = prog / "fork.json", prog / "cap.png", prog / "extra.png"
    cap.write_bytes(b"cap")
    extra.write_bytes(b"extra")
    home_pass = {"subject": at(home), "verdict": "pass", "findings": []}
    third_drift = {
        "subject": at(third),
        "verdict": "drift",
        "findings": [{"kind": "same", "rule": at(home), "where": at(crop), "fix": "Fix it."}],
        "captures": [at(cap)],
    }
    home_drift_fork = {
        "subject": at(home),
        "verdict": "drift",
        "findings": [{"kind": "slop", "rule": "Gradient brand", "where": at(crop), "fix": "Fix it."}],
    }

    def fork(recorded: dict[str, Any] | None = None) -> dict[str, Any]:
        return progress([home, third], recorded, verdict_path=fork_verdict, with_canon=False, siblings=[], compared=[extra])

    fork(home_pass)
    recorded_both = fork(third_drift)
    assert recorded_both["recorded"] == [at(home), at(third)] and recorded_both["passed"] == [at(home)]
    cap.write_bytes(b"cap changed")
    both_changed_cap = [D(home, "changed: " + at(cap)), D(third, "changed: " + at(cap))]
    assert fork()["dropped"] == both_changed_cap
    fork(home_pass)
    fork(third_drift)
    cap.unlink()
    assert fork()["dropped"] == both_changed_cap
    cap.write_bytes(b"cap")
    fork(home_pass)
    extra.write_bytes(b"extra changed")
    assert fork()["dropped"] == [D(home, "the compared files changed")]
    fork(home_drift_fork)
    unmet = fork(third_drift)
    assert unmet["passed"] == [] and unmet["remaining"] == [at(third)]
    assert unmet["dropped"] == [D(third, "same rule names no sibling or recorded pass: " + at(home))]

    sibling_verdict = prog / "fork-sibling.json"
    third_same_sibling = {
        "subject": at(third),
        "verdict": "drift",
        "findings": [{"kind": "same", "rule": at(sib), "where": at(crop), "fix": "Fix it."}],
    }
    for recorded in (third_same_sibling, None):
        resumed = progress([third], recorded, verdict_path=sibling_verdict, with_canon=False, siblings=[sib], compared=[extra])
    assert resumed["recorded"] == [at(third)] and resumed["dropped"] == []
