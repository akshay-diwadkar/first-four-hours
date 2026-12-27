"""Reuse, within one test, a git answer that cannot have changed since that test first asked.

Launching git sets most of the suite's cost, and a busy machine stretches each launch. Two kinds of
answer are kept: a read of objects named only by full hashes, and where a repository's own folders are
while its ``.git`` entry is the same one. Every other command runs each time, as does any that failed:
branches, HEAD, the index, the working tree, remotes, and configuration are always read afresh.
"""
from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

_HASHED = re.compile(r"[0-9a-f]{40}(?:\^\{\w+\}|:.*)?")
_OBJECT_READS = frozenset({"cat-file", "show", "ls-tree", "merge-base", "diff"})
_OBJECT_TYPES = frozenset({"blob", "tree", "commit"})
_PLACES = frozenset({"--show-toplevel", "--git-common-dir", "--is-inside-work-tree", "--git-path", "info/exclude"})
_native_run = subprocess.run
_answers: dict[object, subprocess.CompletedProcess[Any]] = {}


def _depends_on(words: list[str], cwd: str) -> tuple[object, ...] | None:
    """What this command's answer depends on besides its text, or None when it may change."""
    rest = words[1:]
    while rest and rest[0] in ("-C", "-c"):
        if rest[0] == "-C":
            cwd = os.path.join(cwd, rest[1])
        rest = rest[2:]
    while rest and rest[0].startswith("--"):
        rest = rest[1:]
    if not rest:
        return None
    command, arguments = rest[0], rest[1:]
    if command in _OBJECT_READS and "--cached" not in arguments:
        named = arguments[:arguments.index("--")] if "--" in arguments else arguments
        revisions = [revision for name in named if not name.startswith("-") and name not in _OBJECT_TYPES
                     for revision in re.split(r"\.{2,3}", name)]
        # With one revision, diff compares the working tree.
        enough = len(revisions) >= (2 if command in ("diff", "merge-base") else 1)
        return ("objects",) if enough and all(map(_HASHED.fullmatch, revisions)) else None
    if command == "rev-parse" and arguments and set(arguments) <= _PLACES:
        try:
            entry = os.lstat(Path(cwd) / ".git")
        except OSError:
            return None
        return "places", entry.st_ino, entry.st_mode, entry.st_ctime_ns
    return None


def _run(args: Any, *rest: Any, **options: Any) -> subprocess.CompletedProcess[Any]:
    if (rest or isinstance(args, (str, bytes, os.PathLike)) or not args
            or os.path.basename(str(args[0])).lower() not in ("git", "git.exe")
            or any(options.get(name) is not None for name in ("input", "stdin", "shell"))):
        return _native_run(args, *rest, **options)
    words = [str(word) for word in args]
    cwd = os.path.abspath(options.get("cwd") or os.getcwd())
    depends_on = _depends_on(words, cwd)
    if depends_on is None:
        return _native_run(args, **options)
    given = options.get("env")
    env = os.environ if given is None else given
    settings = tuple(sorted((name, value) for name, value in env.items()
                            if name.upper().startswith("GIT_") or name.upper() == "PATH"))
    form = tuple(sorted((name, repr(value)) for name, value in options.items()
                        if name not in ("check", "cwd", "env", "timeout")))
    key = (tuple(words), cwd, depends_on, settings, form)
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
