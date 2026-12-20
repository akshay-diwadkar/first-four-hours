#!/usr/bin/env python3
"""Record each judge result with the bytes it depends on, resume from the results still valid, and write the verdict once no render remains."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from check_verdict import SKILL_ROOT, existing_file, read_text, same_file

LEDGER_SUFFIX = ".progress.json"


def fingerprint(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    except OSError:
        return None


CONTEXT_PARTS = (
    ("mode", "mode"),
    ("renders", "renders"),
    ("canon", "canon"),
    ("slop_catalogue", "slop catalogue"),
    ("slop_additions", "slop additions"),
    ("siblings", "siblings"),
    ("compared", "compared files"),
)


def result_inputs(result: dict[str, Any]) -> list[str]:
    """Return every file a result was judged against besides the call's renders: its subject, captures, and same rule files."""
    found: list[Any] = [result.get("subject")]
    captures = result.get("captures")
    if isinstance(captures, list):
        found.extend(captures)
    findings = result.get("findings")
    for item in findings if isinstance(findings, list) else []:
        if isinstance(item, dict) and item.get("kind") == "same":
            found.append(item.get("rule"))
    return [value for value in found if isinstance(value, str)]


def result_outputs(result: dict[str, Any]) -> list[str]:
    """Return every file a result's findings point at."""
    found: list[Any] = []
    for key in ("findings", "canon_findings"):
        items = result.get(key)
        found.extend(item.get("where") for item in (items if isinstance(items, list) else []) if isinstance(item, dict))
    return [value for value in found if isinstance(value, str)]


def same_rules(result: dict[str, Any]) -> list[str]:
    findings = result.get("findings")
    return [
        item["rule"]
        for item in (findings if isinstance(findings, list) else [])
        if isinstance(item, dict) and item.get("kind") == "same" and isinstance(item.get("rule"), str)
    ]


def entry_shape_ok(entry: Any) -> bool:
    def pairs_ok(value: Any) -> bool:
        return isinstance(value, list) and all(
            isinstance(item, list) and len(item) == 2 and all(isinstance(part, str) for part in item) for item in value
        )

    return (
        isinstance(entry, dict)
        and set(entry) == {"result", "inputs", "outputs"}
        and isinstance(entry["result"], dict)
        and isinstance(entry["result"].get("subject"), str)
        and pairs_ok(entry["inputs"])
        and pairs_ok(entry["outputs"])
    )


def load_ledger(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """Return the ledger's context and entries, or None when it is missing or not in the shape this script writes."""
    try:
        data = json.loads(read_text(path))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or set(data) != {"context", "results"} or not isinstance(data["results"], list):
        return None
    if not isinstance(data["context"], dict) or set(data["context"]) != {key for key, _ in CONTEXT_PARTS}:
        return None
    if not all(entry_shape_ok(entry) for entry in data["results"]):
        return None
    return data["context"], data["results"]


def write_atomic(path: Path, text: str) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as temp:
            temporary = Path(temp.name)
            temp.write(text)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--verdict", type=Path, required=True)
    parser.add_argument("--render", action="append", required=True)
    parser.add_argument("--sibling", action="append", default=[])
    parser.add_argument("--compared", action="append", default=[])
    parser.add_argument("--canon", type=Path)
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    repo_root = args.repo_root.resolve()
    verdict_path = args.verdict.resolve()

    def fail(message: str) -> int:
        print(message)
        return 1

    for root, name in ((SKILL_ROOT, "installed skill"), (repo_root, "target repository")):
        if verdict_path == root or root in verdict_path.parents:
            return fail(f"verdict must be outside the {name}")
    if verdict_path.is_dir():
        return fail(f"verdict: {args.verdict} is a directory")
    if not verdict_path.parent.is_dir():
        return fail(f"verdict: the parent folder {verdict_path.parent} does not exist")

    renders: list[str] = []
    for render in args.render:
        if not any(same_file(render, kept) for kept in renders):
            renders.append(render)

    seen: dict[str, str | None] = {}

    def digest(path: str | Path) -> str | None:
        key = str(Path(path).resolve())
        if key not in seen:
            seen[key] = fingerprint(Path(key))
        return seen[key]

    def pair(path: str | Path) -> list[str | None]:
        return [str(Path(path).resolve()), digest(path)]

    def bind(paths: list[str]) -> list[list[str | None]]:
        bound: list[list[str | None]] = []
        for path in paths:
            if pair(path) not in bound:
                bound.append(pair(path))
        return bound

    new: dict[str, Any] | None = None
    if args.result is not None:
        try:
            new = json.loads(read_text(args.result))
        except (OSError, ValueError):
            new = None
        if not isinstance(new, dict) or not isinstance(new.get("subject"), str):
            return fail("result must be a JSON object naming its subject")
        if not any(same_file(new["subject"], render) for render in renders):
            return fail("result subject must be one of the renders")
        missing = next((value for value in [*result_inputs(new), *result_outputs(new)] if not existing_file(value)), None)
        if missing is not None:
            return fail(f"result names a file that does not exist: {missing}")

    surface = args.canon is not None
    context: dict[str, Any] = {
        "mode": "surface" if surface else "fork",
        "renders": sorted(str(Path(render).resolve()) for render in renders),
        "canon": digest(args.canon) if surface else None,
        "slop_catalogue": digest(SKILL_ROOT / "references" / "slop-catalogue.md"),
        "slop_additions": digest(repo_root / ".canon" / "slop-additions.md"),
        "siblings": sorted(pair(sibling) for sibling in args.sibling),
        "compared": sorted(pair(path) for path in args.compared),
    }
    ledger_path = verdict_path.with_name(verdict_path.name + LEDGER_SUFFIX)
    ledger = load_ledger(ledger_path)
    entries: list[dict[str, Any]] = ledger[1] if ledger is not None else []
    dropped: list[dict[str, str]] = []

    def drop(entry: dict[str, Any], reason: str) -> None:
        dropped.append({"subject": entry["result"]["subject"], "reason": reason})

    def changed(pairs: list[list[str]]) -> str | None:
        return next((path for path, recorded_digest in pairs if digest(path) != recorded_digest), None)

    part = None
    if ledger is not None:
        part = next((label for key, label in CONTEXT_PARTS if ledger[0][key] != context[key]), None)
    stale = None if part is not None else next((path for entry in entries if (path := changed(entry["inputs"]))), None)
    if part is not None or stale is not None:
        for entry in entries:
            drop(entry, f"the {part} changed" if part is not None else f"changed: {stale}")
        entries = []

    kept: list[dict[str, Any]] = []
    for entry in entries:
        subject = entry["result"]["subject"]
        output = changed(entry["outputs"])
        if not any(same_file(subject, render) for render in renders):
            drop(entry, "render no longer given")
        elif any(same_file(subject, other["result"]["subject"]) for other in kept):
            drop(entry, "duplicate result for its render")
        elif output is not None:
            drop(entry, f"changed: {output}")
        else:
            kept.append(entry)
    entries = kept

    if new is not None:
        bound = {
            "result": new,
            "inputs": bind([*result_inputs(new), *renders]),
            "outputs": bind(result_outputs(new)),
        }
        index = next((i for i, entry in enumerate(entries) if same_file(new["subject"], entry["result"]["subject"])), None)
        if index is None:
            entries.append(bound)
        else:
            entries[index] = bound

    if not surface:
        passes = [entry["result"]["subject"] for entry in entries if entry["result"].get("verdict") == "pass"]
        kept = []
        for entry in entries:
            unmet = next(
                (rule for rule in same_rules(entry["result"]) if not any(same_file(rule, path) for path in [*args.sibling, *passes])),
                None,
            )
            if unmet is None:
                kept.append(entry)
            else:
                drop(entry, f"same rule names no sibling or recorded pass: {unmet}")
        entries = kept

    def render_of(entry: dict[str, Any]) -> str:
        return next(render for render in renders if same_file(entry["result"]["subject"], render))

    recorded = [render_of(entry) for entry in entries]
    passed = [render_of(entry) for entry in entries if entry["result"].get("verdict") == "pass"]
    remaining = [render for render in renders if render not in recorded]
    try:
        write_atomic(ledger_path, json.dumps({"context": context, "results": entries}, indent=2, ensure_ascii=False) + "\n")
        if remaining:
            verdict_path.unlink(missing_ok=True)
        else:
            verdict = {
                "mode": context["mode"],
                "siblings": list(args.sibling),
                "results": [entry["result"] for entry in entries],
            }
            write_atomic(verdict_path, json.dumps(verdict, indent=2, ensure_ascii=False) + "\n")
    except OSError as exc:
        return fail(f"progress could not be written: {exc}")
    print(json.dumps({"recorded": recorded, "passed": passed, "remaining": remaining, "dropped": dropped}))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
