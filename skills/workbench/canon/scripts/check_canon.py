#!/usr/bin/env python3
"""Check that one canon.md holds every agreed part, printing each missing or malformed part."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
from pathlib import Path

REQUIRED: list[tuple[str, list[str]]] = [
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
RULE_LEAVES = {"Viewing contexts", "Banned"}
HEADING_RE = re.compile(r"^(#{1,6}) (.*\S)\s*$")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]*)\)")
SPAN_RE = re.compile(r"`([^`]*)`")
CHANGE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}): (.*?) Reason:(.*)$")
DIGEST_RE = re.compile(r" Canon: ([0-9a-f]{12})\Z")
EXCEPTION_NAME_RE = re.compile(r"\*\*[^*]*[^*\s][^*]*\*\*: ")

SAMPLES_MESSAGE = "Samples: entry {n} must be one relative link to a file inside the canon folder"
GOVERNS_MESSAGE = "Governs: entry {n} must be one relative path or glob in backticks"
CHANGE_MESSAGE = 'Change log: entry {n} must read "YYYY-MM-DD: what changed Reason: why"'
EXCEPTION_MESSAGE = 'Exceptions: entry {n} must start with its name in bold, as "**Name**: "'
ART_MESSAGE = (
    'Art: entry {n} must open "Drawn scene: ", "Code art: ", or "Photo: ", '
    "then hold one relative link to a file inside the canon's art folder"
)
LICENCE_MESSAGE = (
    'Art: entry {n} is a photo, so after its link it must state "Licence: the user\'s own", '
    'or "Licence: " with its licence, "Maker: " with its maker, and "Source: " with its http or https URL'
)
ART_LABELS = ("Drawn scene: ", "Code art: ", "Photo: ")
OWN_PHOTO_RE = re.compile(r"Licence: *the user's own")
PHOTO_LABEL_RE = re.compile(r"(Licence|Maker|Source):")
PHOTO_URL_RE = re.compile(r"https?://\S")
MISSING_DIGEST_MESSAGE = (
    'Change log: the latest entry must end with "Canon: {digest}", the canon\'s digest; '
    "log any change made since that entry as a new entry first"
)
CHANGED_DIGEST_MESSAGE = (
    "Change log: the canon changed since its latest entry; "
    'log the change as a new entry with its reason, ending "Canon: {digest}"'
)
RULE_MESSAGE = '{path}: entry {n} must state a rule, then "Rejected: alternative", then "Reason: why"'
MOTION_MESSAGE = (
    "System > Motion: entry {n} may state Duration:, Delay:, Easing:, and Scroll range: only once each, "
    "each followed by its value in backticks, Duration and Delay as <number>ms, and Scroll range, "
    "never beside Duration or Delay, as two ends such as entry 0% cover 40%, or 0% 100%"
)
TIMING_LABEL_RE = re.compile(r"(Duration|Delay|Easing|Scroll range):")
TIMING_VALUE_RE = re.compile(r" *`([^`]*)`")
TIMING_MS_RE = re.compile(r"\d+(?:\.\d+)?ms")
DECIMAL = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
# One end of a scroll range: an optional name, then "calc(<percentage> +|- <px>)" or a single percentage or px.
RANGE_END = (
    r"(?:(cover|contain|entry-crossing|exit-crossing|entry|exit|scroll) )?"
    rf"(?:calc\( ?({DECIMAL})% ([+-]) ({DECIMAL})px ?\)|({DECIMAL})(%|px))"
)
SCROLL_RANGE_RE = re.compile(f"{RANGE_END} {RANGE_END}")
QUALITY_BAR_RE = re.compile(r"[\W\d_]*quality[ -]bar[\s*_]*(?::|(?:met|not)(?![^\W\d_]))", re.IGNORECASE)
# Outside Samples, only a whole line that states one of the two values; any other text may open with the words.
STATED_BAR_RE = re.compile(r"[\W\d_]*quality[ -]bar[\W_]*(?:met|not[\W_]+required)[\W_]*", re.IGNORECASE)
QUALITY_BAR_LINES = ("Quality bar: met", "Quality bar: not required")
QUALITY_BAR_MESSAGE = (
    'Samples: the quality bar line must read "Quality bar: met" or "Quality bar: not required", once, under Samples'
)

Line = tuple[str | None, str | None, str]


def visible_lines(text: str) -> list[Line]:
    """Return each visible non-heading line with its section and subsection, plus heading markers."""
    rows: list[Line] = []
    fence: str | None = None
    section: str | None = None
    subsection: str | None = None
    for line in re.split(r"\r\n|\r|\n", text):
        stripped = line.lstrip()
        if fence is not None:
            if stripped.startswith(fence):
                fence = None
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence = stripped[:3]
            continue
        match = HEADING_RE.match(line)
        if match:
            level = len(match.group(1))
            name = match.group(2).rstrip()
            if level == 1:
                section, subsection = None, None
            elif level == 2:
                section, subsection = name, None
                rows.append(("#2", name, ""))
            elif level == 3:
                subsection = name
                rows.append(("#3", name, section or ""))
            continue
        rows.append((section, subsection, line))
    return rows


def quality_bar_lines(text: str) -> list[str | None]:
    """Return each quality bar line outside the change log, trimmed when well formed and None otherwise.

    Under Samples that is any line or heading opening as one, apart from the words inside a sample bullet's link; elsewhere,
    only a heading, line, or whole bullet that states one of the two values.
    """
    found: list[str | None] = []
    elsewhere: list[str] = []
    in_bullet = in_sample = False
    for first, second, third in visible_lines(text):
        heading = first in ("#2", "#3")
        section = first if not heading else third if first == "#3" else None
        read = (second or "") if heading else third
        wraps = not heading and bool(read.strip()) and read[:1] in (" ", "\t")
        if section in ("Samples", "Change log"):
            in_bullet = False
            in_sample = not heading and (read.startswith("- ") or (in_sample and wraps))
            # The letter stands for the link, so text after a link never counts as opening the line.
            opening = LINK_RE.sub("x", read) if in_sample else read
            if section == "Samples" and QUALITY_BAR_RE.match(opening):
                stated = read.strip()
                found.append(stated if not heading and stated in QUALITY_BAR_LINES else None)
        elif in_bullet and wraps:
            elsewhere[-1] += " " + read.strip()
        else:
            elsewhere.append(read)
            in_bullet = not heading and read.startswith("- ")
    found.extend(None for item in elsewhere if STATED_BAR_RE.fullmatch(item))
    return found


def quality_bar_met(text: str) -> bool:
    """Return whether a canon that passes check says its samples met the quality bar."""
    return quality_bar_lines(text) == [QUALITY_BAR_LINES[0]]


def entries(lines: list[str]) -> list[str]:
    found: list[str] = []
    current: list[str] | None = None
    for line in lines:
        if line.startswith("- "):
            current = [line[2:].strip()]
            found.append("")
        elif current is not None and line.strip() and line[:1] in (" ", "\t"):
            current.append(line.strip())
        else:
            current = None
            continue
        found[-1] = " ".join(part for part in current if part)
    return found


def scroll_range(text: str) -> list[tuple[str, float, float]] | None:
    """Return a scroll range's two ends, each a name (empty when bare), a percentage, and px, or None when malformed."""
    match = SCROLL_RANGE_RE.fullmatch(" ".join(text.lower().split()))
    if match is None:
        return None
    ends: list[tuple[str, float, float]] = []
    for first in (1, 7):
        name, percent, sign, px, alone, unit = (match.group(first + at) for at in range(6))
        if unit is None:
            ends.append((name or "", float(percent), float(px) if sign == "+" else -float(px)))
        else:
            ends.append((name or "", float(alone) if unit == "%" else 0.0, float(alone) if unit == "px" else 0.0))
    return ends if bool(ends[0][0]) == bool(ends[1][0]) else None


def motion_timing(rule_text: str) -> dict[str, str] | None:
    """Return the Duration, Delay, Easing, and Scroll range a Motion rule states before its first Rejected:, or None when
    malformed."""
    text = rule_text.partition("Rejected:")[0]
    found: dict[str, str] = {}
    position = 0
    while (label := TIMING_LABEL_RE.search(text, position)) is not None:
        value = TIMING_VALUE_RE.match(text, label.end())
        name = label.group(1)
        if value is None or name in found:
            return None
        stated = value.group(1)
        if name == "Easing":
            valid = bool(stated.strip())
        elif name == "Scroll range":
            valid = scroll_range(stated) is not None
        else:
            valid = TIMING_MS_RE.fullmatch(stated) is not None
        if not valid:
            return None
        found[name] = stated
        position = value.end()
    if "Scroll range" in found and ("Duration" in found or "Delay" in found):
        return None
    return found


def rule_shaped(text: str) -> bool:
    rule, rejected, rest = text.partition("Rejected:")
    alternative, reason_marker, reason = rest.partition("Reason:")
    return not (
        not rejected
        or not reason_marker
        or "Reason:" in rule
        or not rule.strip()
        or not alternative.strip()
        or not reason.strip()
    )


def _safe_relative(target: str) -> bool:
    return bool(target) and not target.startswith("/") and "\\" not in target and ":" not in target and ".." not in target.split("/")


def check_content(path: str, kind: str, lines: list[str], canon_dir: Path) -> list[str]:
    if kind == "thesis":
        return [] if any(line.strip() for line in lines) else [f"{path}: has no text"]
    items = entries(lines)
    if not items:
        return [f"{path}: has no entries"]
    problems: list[str] = []
    for number, text in enumerate(items, start=1):
        if kind == "text":
            if not text.strip():
                problems.append(f"{path}: entry {number} has no text")
        elif kind == "rule":
            if not rule_shaped(text):
                problems.append(RULE_MESSAGE.format(path=path, n=number))
            elif path == "System > Motion" and motion_timing(text.partition("Rejected:")[0]) is None:
                problems.append(MOTION_MESSAGE.format(n=number))
        elif kind == "samples":
            links = LINK_RE.findall(text)
            ok = len(links) == 1 and _safe_relative(links[0])
            if ok:
                try:
                    resolved = (canon_dir / links[0]).resolve()
                    ok = resolved.is_file() and resolved.is_relative_to(canon_dir)
                except (OSError, ValueError):
                    ok = False
            if not ok:
                problems.append(SAMPLES_MESSAGE.format(n=number))
        elif kind == "governs":
            spans = SPAN_RE.findall(text)
            if len(spans) != 1 or not _safe_relative(spans[0].strip()):
                problems.append(GOVERNS_MESSAGE.format(n=number))
        elif kind == "changes":
            match = CHANGE_RE.match(DIGEST_RE.sub("", text))
            ok = match is not None and bool(match.group(2).strip()) and bool(match.group(3).strip())
            if ok and match is not None:
                try:
                    datetime.date.fromisoformat(match.group(1))
                except ValueError:
                    ok = False
            if not ok:
                problems.append(CHANGE_MESSAGE.format(n=number))
    return problems


def kind_of(section: str, subsection: str | None) -> str:
    if subsection == "Thesis":
        return "thesis"
    if subsection == "Personality":
        return "text"
    if subsection is not None or section in RULE_LEAVES:
        return "rule"
    return {"Samples": "samples", "Governs": "governs", "Change log": "changes"}[section]


def digest_text(text: str) -> str:
    """Return the canon text the digest covers: normalized lines, minus the whole change log."""
    kept: list[str] = []
    fence: str | None = None
    in_log = False
    for line in re.split(r"\r\n|\r|\n", text.removeprefix("\ufeff")):
        line = line.rstrip()
        stripped = line.lstrip()
        if fence is not None:
            if stripped.startswith(fence):
                fence = None
        elif stripped.startswith("```") or stripped.startswith("~~~"):
            fence = stripped[:3]
        else:
            match = HEADING_RE.match(line)
            if match and len(match.group(1)) <= 2:
                in_log = len(match.group(1)) == 2 and match.group(2).rstrip() == "Change log"
        if not in_log:
            kept.append(line)
    while kept and not kept[0]:
        kept.pop(0)
    while kept and not kept[-1]:
        kept.pop()
    return "\n".join(kept)


def canon_digest(text: str, targets: list[str], samples: list[bytes]) -> str:
    """Return the 12-character digest of the canon outside its change log and each linked sample's and art file's bytes."""
    digest = hashlib.sha256()
    parts = [digest_text(text).encode("utf-8")]
    for target, data in zip(targets, samples):
        if b"\0" not in data:
            data = data.replace(b"\r\n", b"\n")
        parts += [target.encode("utf-8"), data]
    for part in parts:
        digest.update(len(part).to_bytes(8, "big") + part)
    return digest.hexdigest()[:12]


def check(text: str, canon_dir: Path) -> list[str]:
    rows = visible_lines(text)
    section_counts: dict[str, int] = {}
    subsection_counts: dict[tuple[str, str], int] = {}
    for marker, name, parent in rows:
        if marker == "#2" and name is not None:
            section_counts[name] = section_counts.get(name, 0) + 1
        elif marker == "#3" and name is not None and parent:
            subsection_counts[(parent, name)] = subsection_counts.get((parent, name), 0) + 1
    content = [(section, subsection, line) for section, subsection, line in rows if section not in ("#2", "#3")]
    problems: list[str] = []
    for section, children in REQUIRED:
        count = section_counts.get(section, 0)
        if count == 0:
            problems.append(f"missing section: {section}")
            problems.extend(f"missing section: {section} > {child}" for child in children)
            continue
        if count > 1:
            problems.append(f"duplicate section: {section}")
            continue
        if not children:
            lines = [line for owner, _sub, line in content if owner == section]
            problems.extend(check_content(section, kind_of(section, None), lines, canon_dir))
            continue
        for child in children:
            path = f"{section} > {child}"
            child_count = subsection_counts.get((section, child), 0)
            if child_count == 0:
                problems.append(f"missing section: {path}")
            elif child_count > 1:
                problems.append(f"duplicate section: {path}")
            else:
                lines = [line for owner, sub, line in content if owner == section and sub == child]
                problems.extend(check_content(path, kind_of(section, child), lines, canon_dir))
    problems.extend(check_exceptions(section_counts.get("Exceptions", 0), content))
    problems.extend(check_art(section_counts.get("Art", 0), content, canon_dir))
    bar_lines = quality_bar_lines(text)
    if len(bar_lines) > 1 or None in bar_lines:
        problems.append(QUALITY_BAR_MESSAGE)
    if problems:
        return problems
    sample_lines = [line for owner, _sub, line in content if owner == "Samples"]
    targets = [LINK_RE.findall(item)[0] for item in entries(sample_lines)]
    samples: list[bytes] = []
    for number, target in enumerate(targets, start=1):
        try:
            samples.append((canon_dir / target).read_bytes())
        except OSError:
            return [SAMPLES_MESSAGE.format(n=number)]
    art_lines = [line for owner, _sub, line in content if owner == "Art"]
    art_targets = [LINK_RE.findall(item)[0] for item in entries(art_lines)]
    art_files: list[bytes] = []
    for number, target in enumerate(art_targets, start=1):
        try:
            art_files.append((canon_dir / target).read_bytes())
        except OSError:
            return [ART_MESSAGE.format(n=number)]
    digest = canon_digest(text, targets + art_targets, samples + art_files)
    log_lines = [line for owner, _sub, line in content if owner == "Change log"]
    logged = DIGEST_RE.search(entries(log_lines)[-1])
    if logged is None:
        return [MISSING_DIGEST_MESSAGE.format(digest=digest)]
    if logged.group(1) != digest:
        return [CHANGED_DIGEST_MESSAGE.format(digest=digest)]
    return []


def art_link(text: str, canon_dir: Path) -> re.Match[str] | None:
    """Return the entry's only link when it targets an existing file inside both the canon folder and its art folder."""
    links = list(LINK_RE.finditer(text))
    if len(links) != 1 or not _safe_relative(links[0].group(1)):
        return None
    try:
        root = canon_dir.resolve()
        resolved = (canon_dir / links[0].group(1)).resolve()
        inside = resolved.is_file() and resolved.is_relative_to(root) and resolved.is_relative_to((canon_dir / "art").resolve())
    except (OSError, ValueError):
        return None
    return links[0] if inside else None


def photo_label_valued(label: str, value: str) -> bool:
    """Return whether one photo label's own value, the text after it up to the next label, is a valid licence, maker, or source."""
    value = value.lstrip(" ")
    if not value or value[0].isspace():
        return False
    if label == "Source":
        return PHOTO_URL_RE.match(value) is not None
    if label == "Maker" and PHOTO_URL_RE.match(value) is not None:
        return False
    return any(char.isalnum() for char in value)


def photo_sourced(after_link: str) -> bool:
    """Return whether a photo entry's text after its link says the photo is the user's own or gives every label its own value."""
    if OWN_PHOTO_RE.search(after_link) is not None:
        return True
    labels = list(PHOTO_LABEL_RE.finditer(after_link))
    found: set[str] = set()
    for index, label in enumerate(labels):
        end = labels[index + 1].start() if index + 1 < len(labels) else len(after_link)
        if not photo_label_valued(label.group(1), after_link[label.end() : end]):
            return False
        found.add(label.group(1))
    return found == {"Licence", "Maker", "Source"}


def check_art(count: int, content: list[Line], canon_dir: Path) -> list[str]:
    if count == 0:
        return []
    if count > 1:
        return ["duplicate section: Art"]
    items = entries([line for owner, _sub, line in content if owner == "Art"])
    if not items:
        return ["Art: has no entries"]
    problems: list[str] = []
    for number, text in enumerate(items, start=1):
        link = art_link(text, canon_dir)
        if link is None or not text.startswith(ART_LABELS):
            problems.append(ART_MESSAGE.format(n=number))
        elif text.startswith("Photo: ") and not photo_sourced(text[link.end() :]):
            problems.append(LICENCE_MESSAGE.format(n=number))
    return problems


def check_exceptions(count: int, content: list[Line]) -> list[str]:
    if count == 0:
        return []
    if count > 1:
        return ["duplicate section: Exceptions"]
    items = entries([line for owner, _sub, line in content if owner == "Exceptions"])
    if not items:
        return ["Exceptions: has no entries"]
    problems: list[str] = []
    for number, text in enumerate(items, start=1):
        name = EXCEPTION_NAME_RE.match(text)
        if name is None:
            problems.append(EXCEPTION_MESSAGE.format(n=number))
        elif not rule_shaped(text[name.end() :]):
            problems.append(RULE_MESSAGE.format(path="Exceptions", n=number))
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canon", required=True)
    args = parser.parse_args()
    path = Path(args.canon)
    try:
        if not path.is_file():
            raise ValueError
        text = path.read_bytes().decode("utf-8")
    except (OSError, ValueError):
        print(f"canon must be a UTF-8 text file: {args.canon}")
        return 1
    text = text.removeprefix("﻿")
    resolved = path.resolve()
    problems = check(text, resolved.parent)
    if problems:
        print("\n".join(problems))
        return 1
    print(json.dumps({"canon": str(resolved), "valid": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
