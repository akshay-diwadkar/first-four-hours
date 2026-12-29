"""Prepare the repository-local ignored canon folders under .first-four-hours/: verdict workspaces and hubs."""

from __future__ import annotations

import contextlib
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

ARTIFACT_ROOT = ".first-four-hours"
WORKSPACE_PARTS = (ARTIFACT_ROOT, "canon-verdicts")
WORKSPACE_DIR = "/".join(WORKSPACE_PARTS)
WORKSPACE_RULE = f"/{WORKSPACE_DIR}/"
RESULT_FILENAME = "verdict.json"
HUB_PARTS = (ARTIFACT_ROOT, "canon")
HUB_DIR = "/".join(HUB_PARTS)
HUB_RULE = f"/{HUB_DIR}/"
HUB_FILENAME = "index.html"
ROUNDS_FILENAME = "rounds.json"
ASSET_DIR = Path(__file__).resolve().parent.parent / "assets" / "hub"
HUB_ASSETS = (
    "index.html",
    "hub.css",
    "hub.js",
    "fonts/Inter.ttf",
    "fonts/JetBrainsMono-Regular.woff2",
    "fonts/JetBrainsMono-Bold.woff2",
    "fonts/Inter-OFL.txt",
    "fonts/JetBrainsMono-OFL.txt",
)
GIT_TIMEOUT_SECONDS = 30


class WorkspaceError(Exception):
    """A named workspace defect with its smallest credible repair."""


def normalize_slug(name: str, label: str = "verdict slug") -> str:
    """Normalize one human name to a safe lower-kebab path segment."""
    normalized = name.strip().casefold()
    slug = re.sub(r"-+", "-", "".join(character if character.isalnum() else "-" for character in normalized)).strip("-")
    if not slug:
        raise WorkspaceError(f"{label} must contain at least one letter or digit; choose a short descriptive slug")
    return slug


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_SECONDS, check=False
    )


def _is_link(path: Path) -> bool:
    """Return whether path itself is a symlink or Windows reparse point such as a junction."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISLNK(info.st_mode) or bool(reparse)


def _refuse_unconfirmed(root: Path, detail: str) -> None:
    """Refuse a hub when git confirms no work tree although a .git entry says there is one."""
    if any(os.path.lexists(folder / ".git") for folder in (root, *root.parents)):
        raise WorkspaceError(
            f"git does not confirm a work tree, so the {HUB_DIR}/ folder might not be ignored; repair it and retry: {detail}"
        )


def _git_exclude(root: Path, namespace: str = WORKSPACE_DIR, before: str = "sealing", strict: bool = False) -> Path | None:
    """Return the worktree-local exclude path, or None for a non-Git target.

    A strict caller is refused, not told there is no repository, when a .git entry exists here or above.
    """
    try:
        probe = _git(root, "rev-parse", "--is-inside-work-tree", "--show-toplevel", "--git-path", "info/exclude")
    except FileNotFoundError as exc:
        if strict:
            _refuse_unconfirmed(root, str(exc))
        if os.path.lexists(root / ".git"):
            raise WorkspaceError("git is unavailable for a Git target; install Git and retry") from None
        return None
    probe_lines = probe.stdout.strip().splitlines()
    if probe.returncode == 0 and len(probe_lines) == 3 and probe_lines[0].strip() == "true":
        # One process answers all three questions in a worktree; anything else replays the separate checks.
        top_text = probe_lines[1].strip()
        if Path(top_text).resolve() != root:
            raise WorkspaceError(f"repo-root must be the Git worktree root (expected {top_text}); pass the top-level directory")
        result = probe
        raw = probe_lines[2].strip()
    else:
        try:
            inside = _git(root, "rev-parse", "--is-inside-work-tree")
        except FileNotFoundError as exc:
            if strict:
                _refuse_unconfirmed(root, str(exc))
            if os.path.lexists(root / ".git"):
                raise WorkspaceError("git is unavailable for a Git target; install Git and retry") from None
            return None
        if inside.returncode != 0 or inside.stdout.strip() != "true":
            if strict:
                _refuse_unconfirmed(root, inside.stderr.strip() or f"rev-parse --is-inside-work-tree said {inside.stdout.strip()}")
            return None
        top = _git(root, "rev-parse", "--show-toplevel")
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root:
            raise WorkspaceError(f"repo-root must be the Git worktree root (expected {top.stdout.strip()}); pass the top-level directory")
        result = _git(root, "rev-parse", "--git-path", "info/exclude")
        raw = result.stdout.strip()
    if result.returncode != 0 or not raw:
        raise WorkspaceError("Git repository has no resolvable worktree-local info/exclude path; repair Git metadata and retry")
    exclude = Path(raw)
    if not exclude.is_absolute():
        exclude = root / exclude
    resolved_exclude = exclude.resolve(strict=False)
    # Resolving changes the path exactly when the file or a directory on its path is a link.
    through_link = os.path.normcase(str(resolved_exclude)) != os.path.normcase(os.path.abspath(exclude))
    if _is_link(exclude) or through_link or exclude.exists() and not exclude.is_file():
        raise WorkspaceError(
            f"Git exclude path is linked or not a regular file: {exclude}; repair it before {before}"
        )
    exclude = resolved_exclude
    tracked = _git(root, "ls-files", "--", f":(icase){namespace}")
    if tracked.returncode != 0:
        raise WorkspaceError(f"cannot establish whether the {namespace}/ namespace is tracked; repair Git metadata and retry")
    if tracked.stdout.strip():
        raise WorkspaceError(
            f"the {namespace}/ namespace already contains tracked project files; resolve that project conflict before {before}"
        )
    return exclude


def _ensure_ignored(root: Path, exclude: Path, relative: str, rule: str) -> None:
    def ignored() -> int:
        return _git(root, "check-ignore", "--no-index", "--quiet", "--", relative).returncode

    status = ignored()
    if status == 0:
        return
    if status != 1:
        raise WorkspaceError("cannot query the repository ignore boundary; repair Git ignore metadata and retry")
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    lines = {line.strip() for line in existing.replace("\r\n", "\n").splitlines()}
    if rule not in lines and rule.removeprefix("/") not in lines:
        separator = "" if not existing or existing.endswith(("\n", "\r")) else "\n"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=exclude.parent, delete=False) as temp:
            temp.write(existing + separator + rule + "\n")
        os.replace(temp.name, exclude)
    if ignored() != 0:
        raise WorkspaceError(
            f"the local Git exclude does not cover {relative}; repair the negating ignore rule and retry"
        )


def _existing_root(repo_root: Path) -> Path:
    root = repo_root.resolve()
    if not root.is_dir():
        raise WorkspaceError(f"repo-root is not an existing directory: {repo_root}")
    return root


def _real_folders(root: Path, namespace: str, slug: str, label: str) -> tuple[Path, ...]:
    """Return the folders down to <namespace>/<slug>, refusing any that is linked or not a directory."""
    folders = (root / ARTIFACT_ROOT, root / namespace, root / namespace / slug)
    for path in folders:
        if _is_link(path) or path.exists() and not path.is_dir():
            raise WorkspaceError(f"{label} entry is not a real directory: {path}; replace it with a directory")
    return folders


def prepare_workspace(repo_root: Path, slug: str) -> tuple[Path, bool]:
    """Create .first-four-hours/canon-verdicts/<slug>/, ignore it locally for Git targets, and return (output path, git_ignored)."""
    root = _existing_root(repo_root)
    normalized = normalize_slug(slug)
    exclude = _git_exclude(root)
    relative = f"{WORKSPACE_DIR}/{normalized}/{RESULT_FILENAME}"
    _real_folders(root, WORKSPACE_DIR, normalized, "Canon verdict workspace")
    if exclude is not None:
        _ensure_ignored(root, exclude, relative, WORKSPACE_RULE)
    destination = root / relative
    if _is_link(destination) or destination.exists() and not destination.is_file():
        raise WorkspaceError(f"{destination} is not a regular file; remove it before sealing")
    destination.parent.mkdir(parents=True, exist_ok=True)
    return destination, exclude is not None


def _write_assets(folder: Path) -> None:
    """Write the shipped hub files over the hub folder, each only when it differs, and nothing else."""
    for name in HUB_ASSETS:
        target = folder / name
        if _is_link(target) or target.exists() and not target.is_file() or _is_link(target.parent):
            raise WorkspaceError(f"{target} is not a regular file; remove it before using the hub folder")
        data = (ASSET_DIR / name).read_bytes()
        if not target.is_file() or target.read_bytes() != data:
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(data)


def prepare_hub(repo_root: Path, slug: str) -> tuple[Path, bool, bool]:
    """Create .first-four-hours/canon/<slug>/, prove git ignores it, write the shipped hub files into it, and return
    (page path, git_ignored, whether the folder already held rounds.json)."""
    root = _existing_root(repo_root)
    normalized = normalize_slug(slug, f"the slug of the {HUB_DIR}/<slug>/ folder")
    relative = f"{HUB_DIR}/{normalized}"
    exclude = _git_exclude(root, HUB_DIR, before=f"using the {relative}/ folder", strict=True)
    folders = _real_folders(root, HUB_DIR, normalized, f"Canon hub folder {relative}/")
    destination = root / relative / HUB_FILENAME
    if _is_link(destination) or destination.exists() and not destination.is_file():
        raise WorkspaceError(f"{destination} is not a regular file; remove it before using the {relative}/ folder")
    existing = (root / relative / ROUNDS_FILENAME).is_file()
    if destination.is_file() and not existing and destination.read_bytes() != (ASSET_DIR / HUB_FILENAME).read_bytes():
        raise WorkspaceError(
            f"{root / relative} holds a hub made before this version, whose earlier rounds would be overwritten; "
            f"use a new slug, or delete {root / relative}"
        )
    made: list[Path] = []
    try:
        for folder in folders:
            if not folder.is_dir():
                folder.mkdir()
                made.append(folder)
        # Git answers for an ignored folder only once it exists, and only without a trailing slash.
        if exclude is not None:
            _ensure_ignored(root, exclude, relative, HUB_RULE)
    except Exception:
        for folder in reversed(made):
            with contextlib.suppress(OSError):
                folder.rmdir()
        raise
    _write_assets(root / relative)
    return destination, exclude is not None, existing
