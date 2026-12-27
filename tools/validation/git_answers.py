"""Reuse, within one test, a git answer while everything git read to give it is still the same.

Launching git sets most of the suite's cost, and a busy machine stretches each launch. Two kinds of
answer are kept: a read of objects named only by full hashes, in a form that depends on nothing outside
the repository's git folders and configuration, and where a repository's own folders are. An answer is
used again only while those folders' files, the user's git configuration, and the environment are as they
were when it was asked; git's own installed settings are taken not to change during a test. Every other
command runs each time, as does any that failed or whose output is not captured for the caller.
"""
from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

_HASHED = re.compile(r"[0-9a-f]{40}(?:\^\{\w+\}|:.*)?")
# The options each object read may carry. Others can bring in attributes, notes, references, or a file to write.
_OBJECT_READS: dict[str, frozenset[str]] = {
    "cat-file": frozenset({"-e", "-p", "-s", "-t", "blob", "tree", "commit"}),
    "show": frozenset(),
    "ls-tree": frozenset({"-d", "-r", "-t", "-z", "--name-only"}),
    "merge-base": frozenset({"--is-ancestor"}),
    "diff": frozenset({"--name-only", "--no-ext-diff", "--no-renames", "-z"}),
}
_PLACES = frozenset({"--show-toplevel", "--git-common-dir", "--is-inside-work-tree", "--git-path", "info/exclude"})
_CAPTURE_OPTIONS = frozenset({
    "capture_output", "check", "cwd", "encoding", "env", "errors", "stderr", "stdout", "text", "timeout",
    "universal_newlines",
})
# What the kept commands never read at the top of a git folder; a worktree's own folder is looked at by itself.
_UNREAD = frozenset({"COMMIT_EDITMSG", "FETCH_HEAD", "ORIG_HEAD", "hooks", "index", "logs", "worktrees"})
_MOST_FILES = 1000  # a larger repository costs more to look over than a launch saves
_native_run = subprocess.run
_answers: dict[object, subprocess.CompletedProcess[Any]] = {}


def _asked_in(words: list[str], cwd: str) -> str | None:
    """The folder a command whose answer may be kept is asked in, or None for any other command."""
    rest = words[1:]
    while len(rest) > 1 and rest[0] == "-C":
        cwd, rest = os.path.join(cwd, rest[1]), rest[2:]
    if not rest:
        return None
    command, arguments = rest[0], rest[1:]
    if command == "rev-parse":
        return cwd if arguments and set(arguments) <= _PLACES else None
    if command not in _OBJECT_READS:
        return None
    end = arguments.index("--") if "--" in arguments else len(arguments)
    named, paths = arguments[:end], arguments[end + 1:]
    revisions = [revision for name in named if name not in _OBJECT_READS[command]
                 for revision in re.split(r"\.{2,3}", name)]
    if not revisions or not all(map(_HASHED.fullmatch, revisions)):
        return None
    if any(path.startswith(":") and not path.startswith(":(literal)") for path in paths):
        return None  # other pathspec magic can read attributes
    if command == "show" and not all(":" in revision for revision in revisions):
        return None  # a commit is shown with its notes and references
    if command == "diff" and ("--name-only" not in named or len(revisions) != 2):
        return None  # attributes shape a full diff, and one revision is compared with the working tree
    return cwd


def _captured(options: Mapping[str, Any]) -> bool:
    """Whether all output comes back to the caller, so that a kept answer leaves nothing undone."""
    if not options.keys() <= _CAPTURE_OPTIONS:
        return False
    return bool(options.get("capture_output")) or (
        options.get("stdout") == subprocess.PIPE
        and options.get("stderr") in (subprocess.PIPE, subprocess.STDOUT, subprocess.DEVNULL))


def _configuration(git_folders: list[Path], env: Mapping[str, str]) -> list[bytes | None]:
    """The text of each configuration file that belongs to the repository or the user."""
    homes = {env.get("HOME", ""), env.get("USERPROFILE", ""), env.get("HOMEDRIVE", "") + env.get("HOMEPATH", "")}
    files = [folder / name for folder in git_folders for name in ("config", "config.worktree")]
    files += [Path(home, name) for home in sorted(homes - {""}) for name in (".gitconfig", ".config/git/config")]
    if env.get("XDG_CONFIG_HOME"):
        files.append(Path(env["XDG_CONFIG_HOME"], "git", "config"))
    return [file.read_bytes() if file.is_file() else None for file in files]


def _files(folder: Path) -> list[tuple[object, ...]] | None:
    """Every file git may read in *folder*, with what changes when it is written; None when there are too many."""
    seen: list[tuple[object, ...]] = []
    pending = [str(folder)]
    while pending:
        current = pending.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                if current == str(folder) and entry.name in _UNREAD:
                    continue
                if entry.is_dir():
                    pending.append(entry.path)
                    seen.append((entry.path,))
                else:
                    facts = os.stat(entry.path)
                    seen.append((entry.path, facts.st_ino, facts.st_mode, facts.st_size, facts.st_mtime_ns))
                if len(seen) > _MOST_FILES:
                    return None
    return sorted(seen, key=repr)


def _state(cwd: str, env: Mapping[str, str]) -> str | None:
    """Everything a kept answer asked in *cwd* depends on, or None when that cannot be told."""
    if any(name.upper().startswith("GIT_") for name in env):
        return None  # these can point git at another repository or configuration
    try:
        entry = Path(cwd, ".git")
        own = entry
        if entry.is_file():  # a linked worktree or a submodule
            own = Path(cwd, entry.read_text(encoding="utf-8").removeprefix("gitdir:").strip())
        pointer = own / "commondir"
        shared = own / pointer.read_text(encoding="utf-8").strip() if pointer.is_file() else own
        folders = sorted({own.resolve(strict=True), shared.resolve(strict=True)})
        configuration = _configuration(folders, env)
        if any(b"include" in (text or b"").lower() for text in configuration):
            return None  # it reads files not looked at here
        if any((folder / "objects" / "info" / "alternates").exists() for folder in folders):
            return None  # it reads another repository's objects
        files = [_files(folder) for folder in folders]
    except (OSError, UnicodeError):
        return None
    return None if None in files else repr((os.path.realpath(cwd), own, folders, configuration, files))


def _run(args: Any, *rest: Any, **options: Any) -> subprocess.CompletedProcess[Any]:
    if (rest or not isinstance(args, (list, tuple)) or not args
            or os.path.basename(str(args[0])).lower() not in ("git", "git.exe") or not _captured(options)):
        return _native_run(args, *rest, **options)
    words = [str(word) for word in args]
    cwd = os.path.abspath(options.get("cwd") or os.getcwd())
    asked_in = _asked_in(words, cwd)
    given = options.get("env")
    env = os.environ if given is None else given
    state = None if asked_in is None else _state(asked_in, env)
    if state is None:
        return _native_run(args, **options)
    form = tuple(sorted((name, repr(value)) for name, value in options.items()
                        if name not in ("check", "cwd", "env", "timeout")))
    key = (tuple(words), cwd, state, tuple(sorted(env.items())), form)
    if key not in _answers:
        done = _native_run(args, **options)
        if done.returncode != 0:
            return done
        _answers[key] = done
    return _answers[key]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol() -> Iterator[None]:
    _answers.clear()
    yield
    _answers.clear()


subprocess.run = _run
