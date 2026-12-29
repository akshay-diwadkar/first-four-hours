#!/usr/bin/env python3
"""Make one canon hub folder that git ignores, write the shipped hub into it, install a round's content, and report its index.html."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import hub_content
from canon_workspace import WorkspaceError, prepare_hub


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--content", type=Path)
    args = parser.parse_args()
    try:
        made = hub_content.plan(args.repo_root, args.slug, args.content) if args.content is not None else None
        path, git_ignored, existing = prepare_hub(args.repo_root, args.slug)
        if made is not None:
            hub_content.install(made)
    except (WorkspaceError, OSError, subprocess.SubprocessError) as exc:
        print(exc)
        return 1
    print(json.dumps({"path": str(path), "git_ignored": git_ignored, "existing": existing}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
