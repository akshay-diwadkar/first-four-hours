#!/usr/bin/env python3
"""Check one judge-authored canon verdict and, given a slug, seal a surface verdict."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from canon_workspace import WorkspaceError, prepare_workspace
from check_canon import REQUIRED, check, entries, kind_of, motion_timing, quality_bar_met, scroll_range, visible_lines

SKILL_ROOT = Path(__file__).resolve().parent.parent
CONTEXTS = "Viewing contexts"
VERDICTS = ("pass", "drift")
RULE_RE = re.compile(r"^(.+) #(\d+)$")
CONTEXT_RE = re.compile(r"^Viewing contexts #(\d+)$")
MOTION = "System > Motion"
MOTION_KEYS = {"rule", "frames_ms", "duration_ms", "delay_ms", "easing"}
SCROLL_KEYS = {"rule", "frames_px", "scroll_range", "easing"}
ANCHORING = "Anchoring test"
BAR_PARTS = ("No idea", "Not carried through", "Unfinished", "Ordinary", "Unearned boldness")
UNCHECKED_RE = re.compile(r"\bunchecked\b", re.IGNORECASE)
CATALOGUE_RE = re.compile(r"^- \*\*(.+?)\*\*:")
ADDITION_RE = re.compile(r"^- \d{4}-\d{2}-\d{2}: \*\*(.+?)\*\*:")


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8").removeprefix("﻿")


def rule_entries(text: str) -> dict[str, list[str]]:
    """Return the entries of every rule part of a canon, keyed by its section path."""
    content = [row for row in visible_lines(text) if row[0] not in ("#2", "#3")]
    found: dict[str, list[str]] = {}
    for section, children in REQUIRED:
        for child in children or [None]:
            if kind_of(section, child) != "rule":
                continue
            lines = [line for owner, sub, line in content if owner == section and (child is None or sub == child)]
            found[section if child is None else f"{section} > {child}"] = entries(lines)
    return found


def rule_counts(text: str) -> dict[str, int]:
    """Return the entry count of every rule part of a canon, keyed by its section path."""
    return {path: len(found) for path, found in rule_entries(text).items()}


def kept_conventions(text: str) -> set[str]:
    """Return the name of every rule entry whose reason opens with Convention:, as "Viewing contexts #2"."""
    return {
        f"{path} #{n}"
        for path, found in rule_entries(text).items()
        for n, entry in enumerate(found, start=1)
        if entry.partition("Rejected:")[2].partition("Reason:")[2].lstrip().startswith("Convention:")
    }


def named_rule(rule: Any, counts: dict[str, int]) -> str | None:
    """Return the canonical name of the rule entry a rule names, or None when it names none."""
    match = RULE_RE.match(rule) if isinstance(rule, str) else None
    if match is None or match.group(1) not in counts or not 1 <= int(match.group(2)) <= counts[match.group(1)]:
        return None
    return f"{match.group(1)} #{int(match.group(2))}"


def motion_timings(text: str) -> list[dict[str, str]]:
    """Return the timing labels each System > Motion entry of a canon states, in entry order."""
    content = [row for row in visible_lines(text) if row[0] not in ("#2", "#3")]
    lines = [line for owner, sub, line in content if owner == "System" and sub == "Motion"]
    return [motion_timing(entry) or {} for entry in entries(lines)]


def slop_names(repo_root: Path) -> set[str]:
    names: set[str] = set()
    for path, pattern in (
        (SKILL_ROOT / "references" / "slop-catalogue.md", CATALOGUE_RE),
        (repo_root / ".canon" / "slop-additions.md", ADDITION_RE),
    ):
        if not path.is_file():
            continue
        for line in read_text(path).splitlines():
            match = pattern.match(line)
            if match:
                names.add(match.group(1))
    return names


def existing_file(value: Any) -> bool:
    try:
        return isinstance(value, str) and bool(value) and Path(value).is_absolute() and Path(value).is_file()
    except (OSError, ValueError):
        return False


def blank(value: Any) -> bool:
    return not isinstance(value, str) or not value.strip()


def same_file(left: Any, right: Any) -> bool:
    try:
        return existing_file(left) and existing_file(right) and os.path.samefile(left, right)
    except (OSError, ValueError):
        return False


def number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def motion_shape_ok(motion: Any) -> bool:
    return (
        isinstance(motion, dict)
        and set(motion) == MOTION_KEYS
        and isinstance(motion["rule"], str)
        and isinstance(motion["frames_ms"], list)
        and all(number(time) for time in motion["frames_ms"])
        and number(motion["duration_ms"])
        and number(motion["delay_ms"])
        and not blank(motion["easing"])
    )


def scrolled_motion(motion: Any) -> bool:
    return isinstance(motion, dict) and ("frames_px" in motion or "scroll_range" in motion)


def scroll_shape_ok(motion: dict[str, Any]) -> bool:
    return (
        set(motion) == SCROLL_KEYS
        and isinstance(motion["rule"], str)
        and isinstance(motion["frames_px"], list)
        and all(number(position) for position in motion["frames_px"])
        and isinstance(motion["scroll_range"], str)
        and scroll_range(motion["scroll_range"]) is not None
        and not blank(motion["easing"])
    )


def squash(value: str) -> str:
    return "".join(value.split()).lower()


def same_time(left: float, right: float) -> bool:
    return math.isclose(left, right, rel_tol=1e-5, abs_tol=1e-9)


KEYWORDS = {
    "ease": "cubic-bezier(0.25, 0.1, 0.25, 1)",
    "ease-in": "cubic-bezier(0.42, 0, 1, 1)",
    "ease-out": "cubic-bezier(0, 0, 0.58, 1)",
    "ease-in-out": "cubic-bezier(0.42, 0, 0.58, 1)",
    "linear": "linear(0, 1)",
    "step-start": "steps(1, start)",
    "step-end": "steps(1, end)",
}
STEP_POSITIONS = {
    "end": "end",
    "jump-end": "end",
    "start": "start",
    "jump-start": "start",
    "jump-none": "jump-none",
    "jump-both": "jump-both",
}
NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?"
NUMBER_RE = re.compile(NUMBER)
PERCENT_RE = re.compile(rf"({NUMBER})%")
FUNCTION_RE = re.compile(r"(cubic-bezier|steps|linear)\s*\((.*)\)", re.DOTALL)


def linear_points(stops: list[str]) -> list[float] | None:
    """Return the filled (output, input) pairs of a linear() easing as one flat list, or None when malformed."""
    points: list[list[float | None]] = []
    for stop in stops:
        parts = stop.split()
        if not 1 <= len(parts) <= 3 or NUMBER_RE.fullmatch(parts[0]) is None:
            return None
        inputs = [PERCENT_RE.fullmatch(part) for part in parts[1:]]
        if any(match is None for match in inputs):
            return None
        output = float(parts[0])
        points.extend([output, float(match.group(1))] for match in inputs) if inputs else points.append([output, None])
    if points[0][1] is None:
        points[0][1] = 0.0
    if points[-1][1] is None:
        points[-1][1] = 100.0
    largest = points[0][1]
    for point in points:
        if point[1] is not None:
            point[1] = largest = max(point[1], largest)
    start = 0
    while start < len(points):
        if points[start][1] is not None:
            start += 1
            continue
        end = start
        while points[end][1] is None:
            end += 1
        low, high = points[start - 1][1], points[end][1]
        for k in range(start, end):
            points[k][1] = low + (high - low) * (k - start + 1) / (end - start + 1)
        start = end
    return [value for point in points for value in point]


def easing_form(text: str) -> tuple[str, str, list[float]] | None:
    """Return an easing's (kind, step position, numbers), or None when it is none of the CSS forms."""
    lowered = text.strip().lower()
    match = FUNCTION_RE.fullmatch(KEYWORDS.get(lowered, lowered))
    if match is None:
        return None
    name, inner = match.group(1), [part.strip() for part in match.group(2).split(",")]
    if name == "linear":
        numbers = linear_points(inner) if len(inner) >= 2 else None
        return None if numbers is None else (name, "", numbers)
    if any(NUMBER_RE.fullmatch(part) is None for part in inner[: 4 if name == "cubic-bezier" else 1]):
        return None
    if name == "cubic-bezier":
        return (name, "", [float(part) for part in inner]) if len(inner) == 4 else None
    if len(inner) == 1:
        return (name, "end", [float(inner[0])])
    return (name, STEP_POSITIONS[inner[1]], [float(inner[0])]) if len(inner) == 2 and inner[1] in STEP_POSITIONS else None


def easing_agrees(measured: str, stated: str) -> bool:
    left, right = easing_form(measured), easing_form(stated)
    if left is None or right is None:
        return left is None and right is None and squash(measured) == squash(stated)
    if left[:2] != right[:2] or len(left[2]) != len(right[2]):
        return False
    close = (lambda a, b: a == b) if left[0] == "steps" else same_time
    return all(close(a, b) for a, b in zip(left[2], right[2]))


def range_agrees(measured: str, stated: str) -> bool:
    """Whether two well-formed scroll ranges name the same ends at the same places, however each is spelled."""
    return all(
        left[0] == right[0] and same_time(left[1], right[1]) and same_time(left[2], right[2])
        for left, right in zip(scroll_range(measured) or [], scroll_range(stated) or [])
    )


def timing_problems(label: str, motion: dict[str, Any], stated: dict[str, str]) -> list[str]:
    """Each way a captured motion, timed or driven by scrolling, contradicts what its rule states."""
    rule, scrolling = motion["rule"], scrolled_motion(motion)
    problems: list[str] = []
    for field, name in (("duration_ms", "Duration"), ("delay_ms", "Delay"), ("easing", "Easing"), ("scroll_range", "Scroll range")):
        if name not in stated:
            continue
        if scrolling and name in ("Duration", "Delay"):
            problems.append(
                f"{label}: a motion driven by scrolling contradicts {rule}'s {name} {stated[name]}; record a drift naming {rule}"
            )
            continue
        if not scrolling and name == "Scroll range":
            problems.append(
                f"{label}: a timed motion contradicts {rule}'s scroll range {stated[name]}; record a drift naming {rule}"
            )
            continue
        measured = motion[field]
        if field == "easing":
            agrees = easing_agrees(measured, stated[name])
        elif field == "scroll_range":
            agrees = range_agrees(measured, stated[name])
        else:
            agrees = same_time(float(measured), float(stated[name].removesuffix("ms")))
        if not agrees:
            problems.append(
                f"{label}: measured {field} {measured} contradicts {rule}'s {stated[name]}; record a drift naming {rule}"
            )
    return problems


def capture_problems(
    label: str, result: dict[str, Any], n: int, counts: dict[str, int], timings: list[dict[str, str]], subjects: list[Any]
) -> list[str]:
    has_state, has_motion = "state" in result, "motion" in result
    if has_state and has_motion:
        return [f"{label}: a result captures a state or a motion, not both"]
    problems: list[str] = []
    has_fold = "fold" in result
    if has_fold and result["fold"] is not True:
        problems.append(f"{label}: fold must be true")
    if has_fold and (has_state or has_motion):
        problems.append(f"{label}: a result captures one of a state, a motion, or a first screen")
    if has_state and blank(result["state"]):
        problems.append(f"{label}: state must name the state captured")
    motion = result.get("motion")
    if has_motion:
        scrolling = scrolled_motion(motion)
        if scrolling and not scroll_shape_ok(motion):
            problems.append(
                f"{label}: a motion driven by scrolling must hold exactly rule, frames_px, scroll_range, and easing, "
                "positions in px of 0 or more, scroll_range as two ends such as entry 0% cover 40%, and easing not blank"
            )
        elif not scrolling and not motion_shape_ok(motion):
            problems.append(
                f"{label}: motion must hold exactly rule, frames_ms, duration_ms, delay_ms, and easing, "
                "times in ms of 0 or more and easing not blank"
            )
        else:
            match = RULE_RE.match(motion["rule"])
            entry = int(match.group(2)) if match is not None and match.group(1) == MOTION else 0
            frames = motion["frames_px" if scrolling else "frames_ms"]
            if not 1 <= entry <= counts.get(MOTION, 0):
                problems.append(f'{label}: motion rule must name a System > Motion entry of the canon, as "System > Motion #1"')
            rising = len(frames) >= 6 and all(left < right for left, right in zip(frames, frames[1:]))
            if scrolling:
                if not rising:
                    problems.append(f"{label}: motion frames_px must rise through six or more positions")
            elif not (
                rising
                and frames[0] == 0
                and (
                    frames[-1] >= motion["delay_ms"] + motion["duration_ms"]
                    or same_time(frames[-1], motion["delay_ms"] + motion["duration_ms"])
                )
            ):
                problems.append(f"{label}: motion frames_ms must rise through six or more times from 0 to at least delay_ms + duration_ms")
            findings = result.get("findings")
            named = result.get("verdict") == "drift" and isinstance(findings, list) and any(
                isinstance(finding, dict) and finding.get("kind") == "canon" and finding.get("rule") == motion["rule"]
                for finding in findings
            )
            if 1 <= entry <= counts.get(MOTION, 0) and not named:
                problems.extend(timing_problems(label, motion, timings[entry - 1]))
    if has_state or has_motion:
        m = next((m for m, subject in enumerate(subjects, start=1) if m != n and same_file(result.get("subject"), subject)), None)
        if m is not None:
            problems.append(f"{label}: a state or motion capture must be its own file, but repeats result {m}")
    if has_fold:
        m = next((m for m, subject in enumerate(subjects, start=1) if m != n and same_file(result.get("subject"), subject)), None)
        if m is not None:
            problems.append(f"{label}: a first-screen capture must be its own file, but repeats result {m}")
    return problems


def finding_problems(
    label: str,
    finding: Any,
    surface: bool,
    counts: dict[str, int],
    slop: set[str],
    own: Any,
    known: list[str],
    target: list[str],
    apart: list[Any],
    barred: bool,
) -> list[str]:
    if not isinstance(finding, dict):
        return [f"{label} must be an object"]
    fields = ("kind", "rule", "where", "fix")
    problems = [f"{label}: unknown field: {key}" for key in finding if key not in fields]
    problems.extend(f"{label}: missing field: {key}" for key in fields if key not in finding)
    kind = finding.get("kind")
    if "kind" in finding and kind not in (("canon", "slop", "craft", "bar") if surface else ("slop", "same", "copy", "bar")):
        problems.append(f"{label}: kind must be canon, slop, craft or bar" if surface else f"{label}: kind must be slop, same, copy or bar")
    if surface and kind == "bar" and not barred:
        problems.append(f'{label}: the canon does not say "Quality bar: met", so its surfaces are not held to the bar')
    if "rule" in finding:
        rule = finding["rule"]
        if blank(rule):
            problems.append(f"{label}: rule names nothing")
        elif kind == "canon" and surface:
            if named_rule(rule, counts) is None:
                problems.append(f'{label}: rule must name an entry of the canon, as "System > Colour #2"')
        elif kind == "slop" and rule not in slop and not (surface and rule == ANCHORING):
            problems.append(
                f'{label}: rule must name a slop catalogue entry or "{ANCHORING}"'
                if surface
                else f"{label}: rule must name a slop catalogue entry"
            )
        elif kind == "same" and not surface:
            if same_file(rule, own) or not any(same_file(rule, path) for path in known):
                problems.append(f"{label}: rule must name another passing sample or a sibling")
            elif not target:
                target.append(rule)
            elif not same_file(rule, target[0]):
                problems.append(f"{label}: every same finding must name one sample")
        elif kind == "copy" and not surface:
            if not existing_file(rule) or any(same_file(rule, path) for path in apart):
                problems.append(f"{label}: rule must name an existing file apart from every subject, sibling, and capture")
        elif kind == "bar" and rule not in BAR_PARTS:
            problems.append(f"{label}: rule must name a part of the quality bar: {', '.join(BAR_PARTS[:-1])}, or {BAR_PARTS[-1]}")
    if "where" in finding and not existing_file(finding["where"]):
        problems.append(f"{label}: where must be an absolute path to an existing file")
    if "fix" in finding and blank(finding["fix"]):
        problems.append(f"{label}: fix must not be blank")
    return problems


def canon_finding_problems(
    label: str, item: Any, counts: dict[str, int], kept: set[str], raised: dict[str, str]
) -> list[str]:
    if not isinstance(item, dict):
        return [f"{label} must be an object"]
    fields = ("rule", "where", "fix")
    problems = [f"{label}: unknown field: {key}" for key in item if key not in fields]
    problems.extend(f"{label}: missing field: {key}" for key in fields if key not in item)
    if "rule" in item:
        name = named_rule(item["rule"], counts)
        if name is None:
            problems.append(f'{label}: rule must name an entry of the canon, as "System > Colour #2"')
        elif name in kept:
            problems.append(f"{label}: rule names a kept convention; never raise it again")
        elif name in raised:
            problems.append(f"{label}: rule repeats {raised[name]}")
        else:
            raised[name] = label
    if "where" in item and not existing_file(item["where"]):
        problems.append(f"{label}: where must be an absolute path to an existing file")
    if "fix" in item and blank(item["fix"]):
        problems.append(f"{label}: fix must not be blank")
    return problems


def result_problems(
    n: int,
    result: Any,
    surface: bool,
    counts: dict[str, int],
    kept: set[str],
    raised: dict[str, str],
    slop: set[str],
    known: list[str],
    siblings: list[str],
    subjects: list[Any],
    timings: list[dict[str, str]],
    captures: list[tuple[int, int, Any]],
    barred: bool,
) -> list[str]:
    label = f"result {n}"
    earlier = subjects[: n - 1]
    if not isinstance(result, dict):
        return [f"{label} must be an object"]
    fields = ("subject", "verdict", "findings", "context") if surface else ("subject", "verdict", "findings")
    optional = ("state", "motion", "fold", "canon_findings") if surface else ("captures",)
    problems = [f"{label}: unknown field: {key}" for key in result if key not in (*fields, *optional)]
    problems.extend(f"{label}: missing field: {key}" for key in fields if key not in result)
    if "subject" in result:
        if not existing_file(result["subject"]):
            problems.append(f"{label}: subject must be an absolute path to an existing file")
        elif not surface:
            if any(same_file(result["subject"], path) for path in siblings):
                problems.append(f"{label}: subject must not be a sibling")
            m = next((m for m, subject in enumerate(earlier, start=1) if same_file(result["subject"], subject)), None)
            if m is not None:
                problems.append(f"{label}: subject repeats result {m}")
    verdict = result.get("verdict")
    valid = isinstance(verdict, str) and verdict in VERDICTS
    if "verdict" in result and not valid:
        problems.append(f"{label}: verdict must be pass or drift")
    if surface and "context" in result:
        context = result["context"]
        match = CONTEXT_RE.match(context) if isinstance(context, str) else None
        if match is None or not 1 <= int(match.group(1)) <= counts.get(CONTEXTS, 0):
            problems.append(f'{label}: context must name a viewing context, as "Viewing contexts #1"')
    findings = result.get("findings")
    if "findings" in result and not isinstance(findings, list):
        problems.append(f"{label}: findings must be a list")
    elif isinstance(findings, list):
        target: list[str] = []
        apart = [*subjects, *siblings, *(path for _, _, path in captures)]
        for m, finding in enumerate(findings, start=1):
            problems.extend(
                finding_problems(
                    f"{label} finding {m}", finding, surface, counts, slop, result.get("subject"), known, target, apart, barred
                )
            )
        if valid and verdict == "pass" and findings:
            problems.append(f"{label}: a pass has no findings")
        if valid and verdict == "drift" and not findings:
            problems.append(f"{label}: a drift needs at least one finding")
    if surface and "canon_findings" in result:
        canon_findings = result["canon_findings"]
        if not isinstance(canon_findings, list):
            problems.append(f"{label}: canon_findings must be a list")
        else:
            for m, item in enumerate(canon_findings, start=1):
                problems.extend(canon_finding_problems(f"{label} canon finding {m}", item, counts, kept, raised))
    if surface:
        problems.extend(capture_problems(label, result, n, counts, timings, subjects))
    elif "captures" in result:
        if not isinstance(result["captures"], list):
            problems.append(f"{label}: captures must be a list")
        else:
            for k, path in enumerate(result["captures"], start=1):
                if (
                    not existing_file(path)
                    or any(same_file(path, subject) for subject in subjects)
                    or any(same_file(path, sibling) for sibling in siblings)
                    or any((j, i) != (n, k) and same_file(path, other) for j, i, other in captures)
                ):
                    problems.append(
                        f"{label}: capture {k} must be its own existing file, apart from every subject, sibling, and other capture"
                    )
    return problems


def unrendered_problems(unrendered: Any, results: list[Any], counts: dict[str, int]) -> list[str]:
    if not isinstance(unrendered, list) or not unrendered:
        return ["unrendered must be a non-empty list of viewing contexts"]
    rendered: dict[int, int] = {}
    for m, result in enumerate(results, start=1):
        context = result.get("context") if isinstance(result, dict) else None
        match = CONTEXT_RE.match(context) if isinstance(context, str) else None
        if match is not None:
            rendered.setdefault(int(match.group(1)), m)
    problems: list[str] = []
    for k, name in enumerate(unrendered, start=1):
        match = CONTEXT_RE.match(name) if isinstance(name, str) else None
        context = int(match.group(1)) if match is not None else 0
        if match is None or not 1 <= context <= counts.get(CONTEXTS, 0) or name != f"{CONTEXTS} #{context}":
            problems.append(f'unrendered {k} must name a viewing context, as "Viewing contexts #2"')
            continue
        j = next((j for j, earlier in enumerate(unrendered[: k - 1], start=1) if earlier == name), None)
        if j is not None:
            problems.append(f"unrendered {k} repeats unrendered {j}")
        elif context in rendered:
            problems.append(f"unrendered {k} names the context of result {rendered[context]}")
    return problems


def unchecked_problems(unchecked: Any, counts: dict[str, int]) -> list[str]:
    if not isinstance(unchecked, list):
        return [
            "unchecked must list each System > Motion entry whose motion the canon says is unchecked "
            "and a judged surface carries, or be []"
        ]
    problems: list[str] = []
    for k, name in enumerate(unchecked, start=1):
        if not isinstance(name, str) or named_rule(name, counts) != name or not name.startswith(f"{MOTION} #"):
            problems.append(f'unchecked {k} must name a System > Motion entry of the canon, as "System > Motion #2"')
            continue
        j = next((j for j, earlier in enumerate(unchecked[: k - 1], start=1) if earlier == name), None)
        if j is not None:
            problems.append(f"unchecked {k} repeats unchecked {j}")
    return problems


def shape_problems(
    data: Any,
    has_canon: bool,
    counts: dict[str, int],
    kept: set[str],
    slop: set[str],
    timings: list[dict[str, str]],
    barred: bool,
    unchecked_motion: bool,
) -> list[str]:
    if not isinstance(data, dict):
        return ["verdict must be a JSON object"]
    mode = data.get("mode")
    if mode not in ("surface", "fork"):
        return ["mode must be surface or fork"]
    surface = mode == "surface"
    if surface and not has_canon:
        return ["a surface verdict needs --canon"]
    if not surface and has_canon:
        return ["a fork verdict takes no --canon"]
    fields = ("mode", "results", "siblings")
    problems = [f"unknown field: {key}" for key in data if key not in (*fields, *(("unrendered", "unchecked") if surface else ()))]
    problems.extend(f"missing field: {key}" for key in (fields if surface else fields[:2]) if key not in data)
    siblings = data.get("siblings")
    if "siblings" in data:
        if not isinstance(siblings, list):
            problems.append("siblings must be a list of absolute paths to existing files")
        else:
            for k, sibling in enumerate(siblings, start=1):
                if not existing_file(sibling):
                    problems.append(f"sibling {k} must be an absolute path to an existing file")
                elif not surface:
                    j = next((j for j, earlier in enumerate(siblings[: k - 1], start=1) if same_file(sibling, earlier)), None)
                    if j is not None:
                        problems.append(f"sibling {k} repeats sibling {j}")
    results = data.get("results")
    if not isinstance(results, list) or not results:
        return [*problems, "results must be a non-empty list"]
    known = [path for path in siblings if existing_file(path)] if isinstance(siblings, list) else []
    known.extend(
        result["subject"]
        for result in results
        if isinstance(result, dict) and result.get("verdict") == "pass" and existing_file(result.get("subject"))
    )
    subjects = [result.get("subject") if isinstance(result, dict) else None for result in results]
    captures = [
        (j, i, path)
        for j, result in enumerate(results, start=1)
        if isinstance(result, dict) and isinstance(result.get("captures"), list)
        for i, path in enumerate(result["captures"], start=1)
    ]
    raised: dict[str, str] = {}
    for n, result in enumerate(results, start=1):
        problems.extend(
            result_problems(
                n,
                result,
                surface,
                counts,
                kept,
                raised,
                slop,
                known,
                [path for path in siblings if existing_file(path)] if isinstance(siblings, list) else [],
                subjects,
                timings,
                captures,
                barred,
            )
        )
    unrendered = data.get("unrendered")
    if surface and "unrendered" in data:
        problems.extend(unrendered_problems(unrendered, results, counts))
    if not problems and surface and all(result["verdict"] == "pass" for result in results):
        covered = {
            int(result["context"].rpartition("#")[2]) for result in results
            if "state" not in result and "motion" not in result and "fold" not in result
        }
        covered.update(int(name.rpartition("#")[2]) for name in unrendered or [])
        missing = [n for n in range(1, counts[CONTEXTS] + 1) if n not in covered]
        if missing:
            problems.append(
                "a verdict without drift must render or list as unrendered every viewing context; missing: "
                + ", ".join(f"{CONTEXTS} #{n}" for n in missing)
            )
    if surface and (unchecked_motion or "unchecked" in data):
        problems.extend(unchecked_problems(data.get("unchecked"), counts))
    return problems


def digest(path: str) -> dict[str, str]:
    resolved = Path(path).resolve()
    return {"path": str(resolved), "sha256": hashlib.sha256(resolved.read_bytes()).hexdigest()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--verdict", type=Path, required=True)
    parser.add_argument("--canon", type=Path)
    parser.add_argument("--slug")
    args = parser.parse_args()
    repo_root = args.repo_root.resolve()
    skill_root = SKILL_ROOT

    def fail(message: str) -> int:
        print(message)
        return 1

    def protected_root(path: Path) -> str | None:
        if path == skill_root or skill_root in path.parents:
            return "installed skill"
        if path == repo_root or repo_root in path.parents:
            return "target repository"
        return None

    if not args.verdict.is_file():
        return fail(f"verdict must be an existing regular JSON file: {args.verdict}")
    verdict_path = args.verdict.resolve(strict=True)
    boundary = protected_root(verdict_path)
    if boundary is not None:
        return fail(f"verdict must be outside the {boundary}")
    try:
        data = json.loads(read_text(verdict_path))
    except (OSError, ValueError):
        return fail(f"verdict must be UTF-8 JSON: {args.verdict}")
    counts: dict[str, int] = {}
    kept: set[str] = set()
    timings: list[dict[str, str]] = []
    barred = False
    unchecked_motion = False
    if args.canon is not None:
        if not args.canon.is_file():
            return fail(f"canon must be an existing UTF-8 text file: {args.canon}")
        canon_path = args.canon.resolve(strict=True)
        try:
            canon_text = read_text(canon_path)
        except (OSError, ValueError):
            return fail(f"canon must be an existing UTF-8 text file: {args.canon}")
        if check(canon_text, canon_path.parent):
            return fail("canon fails check: run check on it")
        counts = rule_counts(canon_text)
        kept = kept_conventions(canon_text)
        timings = motion_timings(canon_text)
        barred = quality_bar_met(canon_text)
        unchecked_motion = any(UNCHECKED_RE.search(entry) for entry in rule_entries(canon_text)[MOTION])
    if args.slug is not None and args.canon is None:
        return fail("--slug seals a surface verdict and needs --canon")
    if args.slug is not None and isinstance(data, dict) and data.get("mode") == "fork":
        return fail("only a surface verdict is sealed")
    try:
        slop = slop_names(repo_root)
    except (OSError, ValueError):
        return fail("slop catalogue must be UTF-8 text: the shipped catalogue and .canon/slop-additions.md")
    problems = shape_problems(data, args.canon is not None, counts, kept, slop, timings, barred, unchecked_motion)
    if problems:
        print("\n".join(problems))
        return 1
    results = data["results"]
    unrendered = data.get("unrendered")
    overall = "drift" if any(result["verdict"] == "drift" for result in results) else "incomplete" if unrendered else "pass"
    if args.slug is None:
        summary = [
            {
                "subject": result["subject"],
                "verdict": result["verdict"],
                **(
                    {}
                    if data["mode"] != "fork" or result["verdict"] != "drift"
                    else {"slop": True}
                    if any(item["kind"] == "slop" for item in result["findings"])
                    else {"problems": result["findings"]}
                ),
                **({"canon_findings": [item["rule"] for item in result["canon_findings"]]} if result.get("canon_findings") else {}),
            }
            for result in results
        ]
        extra = {key: data[key] for key in ("unrendered", "unchecked") if key in data}
        print(json.dumps({"mode": data["mode"], "verdict": overall, **extra, "results": summary}))
        return 0
    try:
        destination, git_ignored = prepare_workspace(repo_root, args.slug)
    except (WorkspaceError, OSError, subprocess.SubprocessError) as exc:
        return fail(str(exc))
    if any(path != destination for path in destination.parent.iterdir()):
        return fail(f"{destination.parent} contains artifacts other than verdict.json; remove them or choose a fresh slug")
    temporary_path: Path | None = None
    try:
        sealed = {
            "mode": "surface",
            "verdict": overall,
            "canon": digest(str(args.canon)),
            "unrendered": unrendered or [],
            "unchecked": data.get("unchecked", []),
            "siblings": [digest(sibling) for sibling in data["siblings"]],
            "results": [
                {
                    "subject": digest(result["subject"]),
                    "context": result["context"],
                    "verdict": result["verdict"],
                    "findings": result["findings"],
                    "canon_findings": result.get("canon_findings", []),
                    **{key: result[key] for key in ("state", "motion", "fold") if key in result},
                }
                for result in results
            ],
        }
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=destination.parent, delete=False) as temp:
            temporary_path = Path(temp.name)
            temp.write(json.dumps(sealed, indent=2, ensure_ascii=False) + "\n")
        os.replace(temporary_path, destination)
    except OSError as exc:
        return fail(f"publication failed: {exc}")
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    print(json.dumps({"path": str(destination), "git_ignored": git_ignored, "verdict": overall}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
