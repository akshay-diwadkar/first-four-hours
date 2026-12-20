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


def pair(path: str | Path) -> list[str | None]:
    resolved = Path(path).resolve()
    return [str(resolved), fingerprint(resolved)]


def named_files(result: dict[str, Any]) -> list[str]:
    """Return every string path a result depends on besides its subject: captures, wheres, and same rules."""
    found: list[Any] = []
    captures = result.get("captures")
    if isinstance(captures, list):
        found.extend(captures)
    for key in ("findings", "canon_findings"):
        items = result.get(key)
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            found.append(item.get("where"))
            if key == "findings" and item.get("kind") == "same":
                found.append(item.get("rule"))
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
        and set(entry) == {"result", "subject", "files"}
        and isinstance(entry["result"], dict)
        and isinstance(entry["result"].get("subject"), str)
        and pairs_ok([entry["subject"]])
        and pairs_ok(entry["files"])
    )


def load_ledger(path: Path, context: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Return the ledger's entries and, when its context differs, the subjects it drops with them."""
    try:
        data = json.loads(read_text(path))
    except (OSError, ValueError):
        return [], []
    if not isinstance(data, dict) or set(data) != {"context", "results"} or not isinstance(data["results"], list):
        return [], []
    if not all(entry_shape_ok(entry) for entry in data["results"]):
        return [], []
    if data["context"] != context:
        return [], [entry["result"]["subject"] for entry in data["results"]]
    return data["results"], []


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
        missing = next((value for value in named_files(new) if not existing_file(value)), None)
        if missing is not None:
            return fail(f"result names a file that does not exist: {missing}")

    surface = args.canon is not None
    context: dict[str, Any] = {
        "mode": "surface" if surface else "fork",
        "canon": fingerprint(args.canon.resolve()) if surface else None,
        "slop_catalogue": fingerprint(SKILL_ROOT / "references" / "slop-catalogue.md"),
        "slop_additions": fingerprint(repo_root / ".canon" / "slop-additions.md"),
        "siblings": sorted(pair(sibling) for sibling in args.sibling),
    }
    ledger_path = verdict_path.with_name(verdict_path.name + LEDGER_SUFFIX)
    loaded, dropped = load_ledger(ledger_path, context)

    entries: list[dict[str, Any]] = []
    for entry in loaded:
        subject = entry["result"]["subject"]
        render = next((render for render in renders if same_file(subject, render)), None)
        valid = (
            render is not None
            and not any(same_file(subject, kept["result"]["subject"]) for kept in entries)
            and fingerprint(Path(render).resolve()) == entry["subject"][1]
            and all(fingerprint(Path(path)) == digest for path, digest in entry["files"])
        )
        if valid:
            entries.append(entry)
        else:
            dropped.append(subject)

    if new is not None:
        bound = {"result": new, "subject": pair(new["subject"]), "files": [pair(value) for value in named_files(new)]}
        index = next((i for i, entry in enumerate(entries) if same_file(new["subject"], entry["result"]["subject"])), None)
        if index is None:
            entries.append(bound)
        else:
            entries[index] = bound

    if not surface:
        passes = [entry["result"]["subject"] for entry in entries if entry["result"].get("verdict") == "pass"]
        kept: list[dict[str, Any]] = []
        for entry in entries:
            if all(
                any(same_file(rule, path) for path in [*args.sibling, *passes]) for rule in same_rules(entry["result"])
            ):
                kept.append(entry)
            else:
                dropped.append(entry["result"]["subject"])
        entries = kept

    recorded = [
        next(render for render in renders if same_file(entry["result"]["subject"], render)) for entry in entries
    ]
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
    print(json.dumps({"recorded": recorded, "remaining": remaining, "dropped": dropped}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
