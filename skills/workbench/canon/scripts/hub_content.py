"""Validate one round of canon hub content against its schema, and install it into a hub folder."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from canon_workspace import HUB_DIR, WorkspaceError, normalize_slug

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / "hub-content.schema.json"
FILE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".pdf")
PAGE_SUFFIXES = (".html", ".htm")
ROUNDS_FILENAME = "rounds.json"
CONTENT_FILENAME = "content.js"
KEYWORDS = frozenset(
    {"$schema", "title", "type", "additionalProperties", "required", "properties", "minLength", "enum", "$ref", "minimum",
     "minItems", "items", "pattern", "format", "$defs"}
)
STAGE_KEYS = ("surfaces", "brief", "references", "roughs", "designs", "draft", "change")
CHANGE_KINDS = ("Amendment", "Override", "Canon finding")
LEDE_LIMIT = 240
ART_LIMIT = 3
ART_NAME_LIMIT = 28
PART_LIMIT = 80
TYPE_NAMES = {"object": "an object", "array": "a list", "string": "a string", "integer": "a whole number", "boolean": "true or false"}

Path_ = tuple[Any, ...]


class ContentError(WorkspaceError):
    """A refused content file, naming each JSON path and its repair."""


@dataclass(frozen=True)
class Plan:
    folder: Path
    slug: str
    product: str
    n: int
    entry: dict[str, Any]
    copies: tuple[tuple[Path, str, bool], ...]
    rounds: tuple[dict[str, Any], ...]
    action: str


def _name(keys: Path_) -> str:
    text = "$"
    for key in keys:
        text += f"[{key}]" if isinstance(key, int) else f".{key}"
    return text


def _kind_ok(value: Any, kind: str) -> bool:
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    raise ContentError(f"schema uses the type {kind!r}, which hub content validation does not implement")


def _guard(schema: Any) -> None:
    """Refuse a schema keyword this validator does not enforce, so none is skipped silently."""
    if not isinstance(schema, dict):
        return
    for keyword, value in schema.items():
        if keyword not in KEYWORDS:
            raise ContentError(f"schema uses the keyword {keyword!r}, which hub content validation does not implement")
        if keyword in ("properties", "$defs") and isinstance(value, dict):
            for sub in value.values():
                _guard(sub)
        elif keyword == "items":
            _guard(value)


def _walk(value: Any, schema: dict[str, Any], root: dict[str, Any], keys: Path_, problems: list[str], found: list[tuple[Path_, str, str]]) -> None:
    if "$ref" in schema:
        target: Any = root
        for part in str(schema["$ref"]).removeprefix("#/").split("/"):
            target = target[part]
        schema = target
    where = _name(keys)
    kind = schema.get("type")
    if kind is not None and not _kind_ok(value, kind):
        problems.append(f"{where}: must be {TYPE_NAMES[kind]}; write it as {TYPE_NAMES[kind]}")
        return
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{where}: must be one of {', '.join(schema['enum'])}; use one of them")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            problems.append(f"{where}: must not be empty; give it text")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            problems.append(f"{where}: must match {schema['pattern']}; correct it")
        if "format" in schema:
            found.append((keys, schema["format"], value))
    if isinstance(value, int) and not isinstance(value, bool) and "minimum" in schema and value < schema["minimum"]:
        problems.append(f"{where}: must be at least {schema['minimum']}; raise it")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                problems.append(f"{where}: lacks the key {key}; add it")
        for key, item in value.items():
            if key in properties:
                _walk(item, properties[key], root, (*keys, key), problems, found)
            elif schema.get("additionalProperties") is False:
                problems.append(f"{_name((*keys, key))}: unknown key; remove it")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            problems.append(f"{where}: must hold at least {schema['minItems']} item; add one")
        if "items" in schema:
            for index, item in enumerate(value):
                _walk(item, schema["items"], root, (*keys, index), problems, found)


def _duplicates(round_: dict[str, Any], problems: list[str]) -> None:
    def twice(label: str, path: str, values: list[Any], scope: str = "round") -> None:
        seen: set[Any] = set()
        for index, value in enumerate(values):
            if value in seen:
                problems.append(f"round.{path}[{index}]: {label} {value!r} is used twice in this {scope}; make each different")
            seen.add(value)

    twice("heading", "brief", [item["heading"] for item in round_.get("brief", []) if isinstance(item, dict) and "heading" in item])
    twice("name", "references", [item["name"] for item in round_.get("references", []) if isinstance(item, dict) and "name" in item])
    twice("name", "roughs", [item["name"] for item in round_.get("roughs", []) if isinstance(item, dict) and "name" in item])
    designs = [item for item in round_.get("designs", []) if isinstance(item, dict) and "name" in item and "version" in item]
    twice("name and version", "designs", [(item["name"], item["version"]) for item in designs])

    def renders(path: str, values: Any) -> None:
        if isinstance(values, list):
            twice("render id", path, [item["id"] for item in values if isinstance(item, dict) and "id" in item], "list")

    for design_index, design in enumerate(round_.get("designs", [])):
        if isinstance(design, dict):
            renders(f"designs[{design_index}].pages", design.get("pages"))
    draft = round_.get("draft")
    if isinstance(draft, dict):
        renders("draft.renders", draft.get("renders"))
        replaces = draft.get("replaces")
        if isinstance(replaces, dict):
            renders("draft.replaces.renders", replaces.get("renders"))
    change = round_.get("change")
    if isinstance(change, dict):
        for side in ("before", "after"):
            renders(f"change.{side}", change.get(side))
        art = change.get("art")
        if isinstance(art, list):
            twice("file", "change.art", [item["file"] for item in art if isinstance(item, dict) and "file" in item], "list")
    chosen = [item for item in designs if item.get("chosen") is True]
    if len(chosen) > 1:
        problems.append("round.designs: more than one design is chosen; mark at most one chosen")
    for item in chosen:
        if item.get("not_chosen") is True or item.get("not_ready"):
            problems.append(f"round.designs: {item['name']} is chosen and also not chosen or not ready; keep only one")


def _width(text: str) -> int:
    """Count a text's characters, each East Asian wide or full-width one twice."""
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def _cells(text: str) -> int:
    """Count a text's cells: a character below U+0530 or in U+1E00-U+1EFF or U+2000-U+206F counts 1, every other 2."""
    return sum(1 if ord(char) < 0x0530 or 0x1E00 <= ord(char) <= 0x1EFF or 0x2000 <= ord(char) <= 0x206F else 2 for char in text)


def _kinds(round_: dict[str, Any], problems: list[str]) -> None:
    kind = round_.get("kind")
    held = [key for key in STAGE_KEYS if key in round_]
    allowed: tuple[str, ...]
    if kind in CHANGE_KINDS:
        allowed = ("change",)
    elif kind == "Canon":
        allowed = ("draft",)
    else:
        allowed = tuple(key for key in STAGE_KEYS if key != "change" and (key != "surfaces" or kind == "Adoption"))
    for key in held:
        if key not in allowed:
            only = "only " + " ".join(allowed) if kind in CHANGE_KINDS or kind == "Canon" else "no " + key
            problems.append(f"round.{key}: a round of kind {kind} holds {only}; remove {key}")
    change = round_.get("change")
    if isinstance(change, dict) and "as_built" in change and kind != "Override":
        problems.append("round.change.as_built: only an Override round's before can be the surface as built; remove as_built")
    if isinstance(change, dict):
        count = _width(change.get("reason", "")) + sum(_width(text) + 3 for text in change.get("reactions", []))
        if count > LEDE_LIMIT:
            problems.append(
                f"round.change.reason: the reason and reactions run to {count} characters, past the {LEDE_LIMIT} a change round's lede holds; "
                "shorten them and give the full reason in chat"
            )
        art = change.get("art", [])
        if len(art) > ART_LIMIT:
            problems.append(
                f"round.change.art: a change round names at most {ART_LIMIT} art files, so its rule stays in view; "
                f"split the change into rounds of at most {ART_LIMIT} art files each"
            )
        for index, item in enumerate(art):
            if _cells(item["file"]) > ART_NAME_LIMIT:
                problems.append(
                    f"round.change.art[{index}].file: {item['file']} runs to {_cells(item['file'])} characters, past the {ART_NAME_LIMIT} one line of the art list holds, "
                    "each character outside Latin, Greek, Cyrillic, and general punctuation counting 2; "
                    "save the art file under a shorter name"
                )
        part = change.get("part", "")
        if _cells(part) > PART_LIMIT:
            problems.append(
                f"round.change.part: {_cells(part)} characters, past the {PART_LIMIT} the Now reads heading holds, "
                "each character outside Latin, Greek, Cyrillic, and general punctuation counting 2; name the part more briefly"
            )
    if kind in CHANGE_KINDS and "change" not in round_:
        problems.append(f"round.change: a round of kind {kind} holds its change; add it")
    if kind == "Canon" and "draft" not in round_:
        problems.append("round.draft: a round of kind Canon holds its draft; add it")


def _accept(rounds: list[dict[str, Any]], n: int) -> str:
    """Return write or same for round n against the installed rounds, or refuse as Decision 2 says."""
    if not rounds:
        if n != 1:
            raise ContentError(f"$.round.n: no round is installed, so this is round 1; set n to 1, not {n}")
        return "write"
    newest = rounds[-1]
    last = int(newest["n"])
    if n == last and newest["status"] == "open":
        return "write"
    if n == last + 1:
        if newest["status"] == "open":
            raise ContentError(f"$.round.n: round {last} is still open; install round {last} again marked approved or declined")
        return "write"
    if n <= last and any(int(item["n"]) == n for item in rounds):
        return "same"
    raise ContentError(f"$.round.n: round {n} cannot follow round {last}; install round {last + 1}")


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", name)


def _same_tree(source: Path, target: Path) -> bool:
    if source.is_file():
        return target.is_file() and source.read_bytes() == target.read_bytes()
    if not (source.is_dir() and target.is_dir()):
        return False
    left = {item.name for item in source.iterdir() if not item.is_symlink()}
    right = {item.name for item in target.iterdir()}
    return left == right and all(_same_tree(source / name, target / name) for name in left)


def plan(repo_root: Path, slug: str, content: Path) -> Plan:
    """Validate content and decide what installing it would do, writing nothing."""
    root = repo_root.resolve()
    if not root.is_dir():
        raise WorkspaceError(f"repo-root is not an existing directory: {repo_root}")
    normalized = normalize_slug(slug, f"the slug of the {HUB_DIR}/<slug>/ folder")
    content_file = content.resolve()
    try:
        data = json.loads(content_file.read_bytes().decode("utf-8").removeprefix("\ufeff"))
    except OSError as exc:
        raise ContentError(f"content: cannot read {content}: {exc.strerror or exc}; pass an existing JSON file") from None
    except (UnicodeDecodeError, ValueError) as exc:
        raise ContentError(f"content: {content} is not UTF-8 JSON ({exc}); write it as JSON") from None
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    _guard(schema)
    problems: list[str] = []
    found: list[tuple[Path_, str, str]] = []
    _walk(data, schema, schema, (), problems, found)
    if problems:
        raise ContentError("content refused: " + " | ".join(problems))
    round_ = data["round"]
    _kinds(round_, problems)
    _duplicates(round_, problems)
    canon_root = (root / HUB_DIR).resolve()
    resolved: list[Path] = []
    for keys, kind, value in found:
        original = Path(value) if Path(value).is_absolute() else content_file.parent / value
        original = original.resolve()
        resolved.append(original)
        suffixes = FILE_SUFFIXES if kind == "hub-file" else PAGE_SUFFIXES
        if not original.is_file():
            problems.append(f"{_name(keys)}: {original} does not exist; build or check it again first")
        elif original.suffix.lower() not in suffixes:
            problems.append(f"{_name(keys)}: {original.name} must end {', '.join(suffixes)}; use a file of that kind")
        elif original.is_relative_to(canon_root):
            problems.append(f"{_name(keys)}: {original} is inside {HUB_DIR}/; keep originals outside it")
        elif kind == "hub-page" and (canon_root.is_relative_to(original.parent) or content_file.is_relative_to(original.parent)):
            problems.append(f"{_name(keys)}: the folder of {original.name} holds {HUB_DIR}/ or the content file; keep the page in a folder of its own")
    folder = root / HUB_DIR / normalized
    rounds: list[dict[str, Any]] = []
    product = data["product"]
    installed = folder / ROUNDS_FILENAME
    if installed.is_file():
        try:
            kept = json.loads(installed.read_text(encoding="utf-8"))
            rounds = list(kept["rounds"])
        except (OSError, ValueError, KeyError, TypeError):
            raise ContentError(f"{installed} cannot be read; use a new slug, or delete {folder}") from None
    if problems:
        raise ContentError("content refused: " + " | ".join(problems))
    n = int(round_["n"])
    action = _accept(rounds, n)
    whole = copy.deepcopy(data)
    entry = whole["round"]
    assigned: dict[str, str] = {}
    copies: list[tuple[Path, str, bool]] = []
    for (keys, kind, _value), original in zip(found, resolved):
        mapped = assigned.get(os.path.normcase(str(original)))
        if mapped is None:
            k = len(assigned) + 1
            if kind == "hub-file":
                mapped = f"round-{n}/{k}-{_safe(original.name)}"
                copies.append((original, mapped, False))
            else:
                mapped = f"round-{n}/{k}/{original.name}"
                copies.append((original.parent, f"round-{n}/{k}", True))
            assigned[os.path.normcase(str(original))] = mapped
        target: Any = whole
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = mapped
    if action == "same":
        old = next(item for item in rounds if int(item["n"]) == n)
        if old != entry or not all(_same_tree(source, folder / dest) for source, dest, _dir in copies):
            raise ContentError(f"$.round.n: round {n} is closed and never changes; install round {int(rounds[-1]['n']) + 1} for new content")
    return Plan(folder, normalized, product, n, entry, tuple(copies), tuple(rounds), action)


def _ignore_links(directory: str, names: list[str]) -> list[str]:
    return [name for name in names if os.path.islink(os.path.join(directory, name))]


def _write(path: Path, text: str) -> None:
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as temp:
        temp.write(text.encode("utf-8"))
    os.replace(temp.name, path)


def install(made: Plan) -> None:
    """Copy the round's originals into the hub, then write rounds.json and content.js."""
    if made.action == "same":
        return
    folder = made.folder
    stage = Path(tempfile.mkdtemp(dir=folder, prefix=".round-"))
    try:
        for source, dest, is_dir in made.copies:
            target = stage / dest.split("/", 1)[1]
            if is_dir:
                shutil.copytree(source, target, ignore=_ignore_links)
            else:
                shutil.copyfile(source, target)
        final = folder / f"round-{made.n}"
        if final.exists():
            shutil.rmtree(final)
        os.replace(stage, final)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    rounds = [item for item in made.rounds if int(item["n"]) != made.n] + [made.entry]
    rounds.sort(key=lambda item: int(item["n"]))
    _write(folder / ROUNDS_FILENAME, json.dumps({"product": made.product, "rounds": rounds}, ensure_ascii=True, indent=1) + "\n")
    script = "window.CANON_HUB = " + json.dumps({"slug": made.slug, "product": made.product, "rounds": rounds}, ensure_ascii=True) + ";"
    _write(folder / CONTENT_FILENAME, script)
