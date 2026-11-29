#!/usr/bin/env python3
"""Check one judge-authored canon verdict and, given a slug, seal a surface verdict."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from canon_workspace import WorkspaceError, prepare_workspace
from check_canon import REQUIRED, check, entries, kind_of, visible_lines

SKILL_ROOT = Path(__file__).resolve().parent.parent
CONTEXTS = "Viewing contexts"
VERDICTS = ("pass", "drift")
RULE_RE = re.compile(r"^(.+) #(\d+)$")
CONTEXT_RE = re.compile(r"^Viewing contexts #(\d+)$")
CATALOGUE_RE = re.compile(r"^- \*\*(.+?)\*\*:")
ADDITION_RE = re.compile(r"^- \d{4}-\d{2}-\d{2}: \*\*(.+?)\*\*:")


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8").removeprefix("﻿")


def rule_counts(text: str) -> dict[str, int]:
    """Return the entry count of every rule part of a canon, keyed by its section path."""
    content = [row for row in visible_lines(text) if row[0] not in ("#2", "#3")]
    counts: dict[str, int] = {}
    for section, children in REQUIRED:
        for child in children or [None]:
            if kind_of(section, child) != "rule":
                continue
            lines = [line for owner, sub, line in content if owner == section and (child is None or sub == child)]
            counts[section if child is None else f"{section} > {child}"] = len(entries(lines))
    return counts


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


def finding_problems(
    label: str,
    finding: Any,
    surface: bool,
    counts: dict[str, int],
    slop: set[str],
    own: Any,
    known: list[str],
    target: list[str],
) -> list[str]:
    if not isinstance(finding, dict):
        return [f"{label} must be an object"]
    fields = ("kind", "rule", "where", "fix")
    problems = [f"{label}: unknown field: {key}" for key in finding if key not in fields]
    problems.extend(f"{label}: missing field: {key}" for key in fields if key not in finding)
    kind = finding.get("kind")
    if "kind" in finding and (kind not in ("canon", "slop", "craft") if surface else kind not in ("slop", "same")):
        problems.append(f"{label}: kind must be canon, slop or craft" if surface else f"{label}: kind must be slop or same")
    if "rule" in finding:
        rule = finding["rule"]
        if blank(rule):
            problems.append(f"{label}: rule names nothing")
        elif kind == "canon" and surface:
            match = RULE_RE.match(rule)
            if match is None or match.group(1) not in counts or not 1 <= int(match.group(2)) <= counts[match.group(1)]:
                problems.append(f'{label}: rule must name an entry of the canon, as "System > Colour #2"')
        elif kind == "slop" and rule not in slop:
            problems.append(f"{label}: rule must name a slop catalogue entry")
        elif kind == "same" and not surface:
            if same_file(rule, own) or not any(same_file(rule, path) for path in known):
                problems.append(f"{label}: rule must name another passing sample or a sibling")
            elif not target:
                target.append(rule)
            elif not same_file(rule, target[0]):
                problems.append(f"{label}: every same finding must name one sample")
    if "where" in finding and not existing_file(finding["where"]):
        problems.append(f"{label}: where must be an absolute path to an existing file")
    if "fix" in finding and blank(finding["fix"]):
        problems.append(f"{label}: fix must not be blank")
    return problems


def result_problems(
    n: int,
    result: Any,
    surface: bool,
    counts: dict[str, int],
    slop: set[str],
    known: list[str],
    siblings: list[str],
    earlier: list[Any],
) -> list[str]:
    label = f"result {n}"
    if not isinstance(result, dict):
        return [f"{label} must be an object"]
    fields = ("subject", "verdict", "findings", "context") if surface else ("subject", "verdict", "findings")
    problems = [f"{label}: unknown field: {key}" for key in result if key not in fields]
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
        for m, finding in enumerate(findings, start=1):
            problems.extend(
                finding_problems(f"{label} finding {m}", finding, surface, counts, slop, result.get("subject"), known, target)
            )
        if valid and verdict == "pass" and findings:
            problems.append(f"{label}: a pass has no findings")
        if valid and verdict == "drift" and not findings:
            problems.append(f"{label}: a drift needs at least one finding")
    return problems


def shape_problems(data: Any, has_canon: bool, counts: dict[str, int], slop: set[str]) -> list[str]:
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
    problems = [f"unknown field: {key}" for key in data if key not in fields]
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
    for n, result in enumerate(results, start=1):
        problems.extend(
            result_problems(
                n,
                result,
                surface,
                counts,
                slop,
                known,
                [path for path in siblings if existing_file(path)] if isinstance(siblings, list) else [],
                [earlier.get("subject") if isinstance(earlier, dict) else None for earlier in results[: n - 1]],
            )
        )
    if not problems and surface and all(result["verdict"] == "pass" for result in results):
        covered = {int(result["context"].rpartition("#")[2]) for result in results}
        missing = [n for n in range(1, counts[CONTEXTS] + 1) if n not in covered]
        if missing:
            problems.append(
                "a pass must cover every viewing context; missing: " + ", ".join(f"{CONTEXTS} #{n}" for n in missing)
            )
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
    if args.slug is not None and args.canon is None:
        return fail("--slug seals a surface verdict and needs --canon")
    if args.slug is not None and isinstance(data, dict) and data.get("mode") == "fork":
        return fail("only a surface verdict is sealed")
    try:
        slop = slop_names(repo_root)
    except (OSError, ValueError):
        return fail("slop catalogue must be UTF-8 text: the shipped catalogue and .canon/slop-additions.md")
    problems = shape_problems(data, args.canon is not None, counts, slop)
    if problems:
        print("\n".join(problems))
        return 1
    results = data["results"]
    overall = "drift" if any(result["verdict"] == "drift" for result in results) else "pass"
    if args.slug is None:
        summary = [{"subject": result["subject"], "verdict": result["verdict"]} for result in results]
        print(json.dumps({"mode": data["mode"], "verdict": overall, "results": summary}))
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
            "siblings": [digest(sibling) for sibling in data["siblings"]],
            "results": [
                {
                    "subject": digest(result["subject"]),
                    "context": result["context"],
                    "verdict": result["verdict"],
                    "findings": result["findings"],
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
