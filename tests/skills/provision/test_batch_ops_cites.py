from __future__ import annotations

import asyncio
import importlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

import pytest

from tools.validation.git_test_support import seed_git

ASSETS = Path(__file__).resolve().parents[3] / "skills" / "workbench" / "provision" / "assets" / "batch-ops"


def test_cites_reads_what_a_document_names_and_lists_what_is_gone(tmp_path, monkeypatch):
    monkeypatch.delenv("BATCH_OPS_ARTIFACT_DIR", raising=False)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    monkeypatch.syspath_prepend(str(ASSETS))
    reader = importlib.import_module("batch_ops.reader")
    specs_mod = importlib.import_module("batch_ops.specs")
    budget_mod = importlib.import_module("batch_ops.budget")
    read_batch, parse_read_spec = reader.read_batch, specs_mod.parse_read_spec
    Budget, BudgetTracker = budget_mod.Budget, budget_mod.BudgetTracker
    alias_store = importlib.import_module("batch_ops.artifacts").ArtifactStore(tmp_path / "alias_store")

    def read_many(specs, budget=None, *, root):
        return asyncio.run(read_batch([parse_read_spec(spec) for spec in specs], root=root,
                                      tracker=BudgetTracker(budget or Budget()), artifacts=alias_store))

    # PATH@cites reads every file and line range a document names, and lists what no longer resolves.
    # An absolute path that holds a space stays one name, unless a word of it names a file.
    cite_repo = tmp_path / "cite_repo"
    numbered = lambda count: "".join(f"row {n}\n" for n in range(1, count + 1))
    (tmp_path / "outside_cite.txt").write_text("SECRET_OUTSIDE\n", encoding="utf-8")
    brief = (
        "# Brief\n\n"
        "**src/alpha_unique.txt** and `src/alpha_unique.txt`, also alpha_unique.txt.\n"
        "See [beside](beside.md#anchor), `has space.txt` and `src/$id.tsx:2`.\n"
        "Range `src/ranged.txt:2-3` then src/ranged.txt:5.\n"
        "<!-- abc1234:src/hashed.txt#L2-L3 and tests/test_x.py::test_a -->\n"
        "Small src/small.txt, also src/small.txt:2. Large src/large.txt and src/large.txt:3.\n"
        "Gone: src/gone.txt, src/nowhere.qqq, absent.zzq, dup.txt.\n"
        "Lines: src/past.txt:20-30, src/part.txt:4-9, src/rev.txt:4-2.\n"
        "Outside: `../../outside_cite.txt` and `../../no_outside.txt`, //host/share/x.txt\n"
        "Not files: https://example.com/file.txt src/*.txt src/<name>.txt src/ and/or os.environ\n"
    )
    seed_git(cite_repo, {
        "docs/brief.md": brief,
        "docs/beside.md": "# Head\nbody\n",
        "docs/has space.txt": "spaced\n",
        "src/alpha_unique.txt": "alpha\n",
        "src/$id.tsx": numbered(3),
        "src/ranged.txt": numbered(10),
        "src/hashed.txt": numbered(5),
        "src/small.txt": numbered(3),
        "src/large.txt": "".join(f"part {k}:\n" + "    filler text to take up room in the part\n" * 20
                                 for k in range(1, 15)),
        "src/gone.txt": "gone\n", "src/data.zzq": "z\n", "a/dup.txt": "a\n", "b/dup.txt": "b\n",
        "src/past.txt": numbered(5), "src/part.txt": numbered(5), "src/rev.txt": numbered(5),
        "tests/test_x.py": "def test_a():\n    pass\n",
        "thirty.md": "".join(f"many/n{n:02d}.txt\n" for n in range(1, 34)),
        "nothing.md": "Plain words, and/or os.environ.\n",
        **{f"many/n{n:02d}.txt": f"n{n}\n" for n in range(1, 34)},
    })
    (cite_repo / "src" / "gone.txt").unlink()
    home_cites = cite_repo.resolve()
    item, *cited = read_many(["docs/brief.md@cites"], root=home_cites)
    assert (item.kind, item.status) == ("cites", "ok"), item.message
    assert [(r.path, r.range) for r in cited] == [
        ("src/alpha_unique.txt", None), ("docs/beside.md", None), ("docs/has space.txt", None),
        ("src/$id.tsx", (2, 2)), ("src/ranged.txt", (2, 5)), ("src/hashed.txt", (2, 3)), ("tests/test_x.py", None),
        ("src/small.txt", None), ("src/large.txt", None), ("src/large.txt", (3, 3)), ("src/part.txt", (4, 5)),
    ]
    assert cited[4].body == "2: row 2\n3: row 3\n5: row 5"
    assert cited[8].meta.get("outline_first") and cited[9].body == "3:     filler text to take up room in the part"
    past = "lines past the end (the file has 5 line(s))"
    rows_before_outside = [
        "src/gone.txt - not found", "src/nowhere.qqq - not found", "absent.zzq - not found",
        "dup.txt - 2 listed files end with it", f"src/past.txt:20-30 - {past}", f"src/part.txt:4-9 - {past}",
        "src/rev.txt:4-2 - not a line range",
    ]
    assert item.body.split("\n") == rows_before_outside + [
        "../../outside_cite.txt - outside cwd", "../../no_outside.txt - outside cwd", "//host/share/x.txt - outside cwd"]
    assert item.message == "12 file(s) cited; 10 follow; 10 unresolved"
    assert not any("SECRET_OUTSIDE" in (r.body or "") for r in (item, *cited))

    hosts_reached: list = []
    real_realpath, real_stat = os.path.realpath, os.stat
    (tmp_path / "far away").mkdir()
    far = tmp_path / "far away" / "cited.txt"
    far.write_text("FAR_AWAY\n", encoding="utf-8")
    through = (home_cites / "src old" / "a.txt").as_posix() + ":3"
    (cite_repo / "docs" / "spaced.md").write_text(
        f"`{far.as_posix()}`\n`{through}`\n`/usr/bin/tool src/small.txt`\n"
        "`/usr/bin/tool.exe src/gone.txt` and `/command src/gone.txt`\n`//host/share dir/x.txt`\n", encoding="utf-8")

    def is_host(path):
        return isinstance(path, (str, os.PathLike)) and re.match(r"[\\/]{2}host", os.fsdecode(path))

    def watched_realpath(path, *args, **kwargs):
        if is_host(path):
            hosts_reached.append(path)
            return os.fsdecode(path)
        return real_realpath(path, *args, **kwargs)

    def watched_stat(path, *args, **kwargs):
        if is_host(path):
            hosts_reached.append(path)
            raise FileNotFoundError(path)
        return real_stat(path, *args, **kwargs)

    # Without allow_outside, nothing under tmp_path but outside cite_repo is asked whether it is a file or folder.
    asked_outside: list = []
    around, inside = (os.path.normcase(str(folder)) + os.sep for folder in (tmp_path.resolve(), home_cites))

    def watched(real):
        def asked(path):
            if isinstance(path, (str, os.PathLike)):
                text = os.path.normcase(os.path.normpath(os.fsdecode(path))) + os.sep
                if text != around and text.startswith(around) and not text.startswith(inside):
                    asked_outside.append(path)
            return real(path)
        return asked

    with monkeypatch.context() as m:
        m.setattr(os.path, "realpath", watched_realpath)
        m.setattr(os, "stat", watched_stat)
        inside_only = read_many(["docs/brief.md@cites"], root=home_cites)[0]
        object_form = read_many([{"path": "docs/brief.md", "mode": "cites"}], root=home_cites)[0]
        allowed_request = parse_read_spec("docs/brief.md@cites")
        allowed_request.allow_outside = True
        allowed_item, *allowed = asyncio.run(read_batch(
            [allowed_request], root=home_cites, tracker=BudgetTracker(Budget()), artifacts=alias_store))
        with monkeypatch.context() as watching:
            for name in ("isfile", "isdir"):
                watching.setattr(os.path, name, watched(getattr(os.path, name)))
            spaced, *spaced_reads = read_many(["docs/spaced.md@cites"], root=home_cites)
        allowed_request = parse_read_spec("docs/spaced.md@cites")
        allowed_request.allow_outside = True
        spaced_far, *far_reads = asyncio.run(read_batch(
            [allowed_request], root=home_cites, tracker=BudgetTracker(Budget()), artifacts=alias_store))
    assert not hosts_reached and inside_only.body == item.body == object_form.body
    assert not asked_outside, asked_outside
    missing_through, host_row = f"{reader._clip(through)} - not found", "//host/share dir/x.txt - outside cwd"
    assert spaced.body.split("\n") == [
        f"{reader._clip(far.as_posix())} - outside cwd", missing_through,
        "/usr/bin/tool.exe - outside cwd", "src/gone.txt - not found", host_row]
    assert [(r.path, r.range) for r in spaced_reads] == [("src/small.txt", None)]
    assert spaced_far.body.split("\n") == [
        missing_through, "/usr/bin/tool.exe - not found", "src/gone.txt - not found", host_row]
    assert [r.path.split("/")[-2:] for r in far_reads] == [["far away", "cited.txt"], ["src", "small.txt"]]
    assert far_reads[0].body == "1: FAR_AWAY"
    assert allowed_item.body.split("\n") == rows_before_outside + [
        "../../no_outside.txt - not found", "//host/share/x.txt - outside cwd"]
    assert [r.body for r in allowed if r.path.endswith("outside_cite.txt")] == ["1: SECRET_OUTSIDE"]

    first_page, *page_reads = read_many(["thirty.md@cites"], root=home_cites)
    assert len(page_reads) == 32 and first_page.meta["continuation"] == "thirty.md@cites:33"
    _, last_read = read_many([first_page.meta["continuation"]], root=home_cites)
    assert last_read.path == "many/n33.txt" and "n33" in last_read.body
    empty, folder, lost = read_many(["nothing.md@cites", "src@cites", "brief.md@cites"], root=home_cites)
    assert (empty.status, folder.status, lost.status) == ("no_match", "error", "missing")
    assert lost.meta["continuation"] == "docs/brief.md@cites"
    (beyond,) = read_many([str(tmp_path / "outside_cite.txt") + "@cites"], root=home_cites)
    assert beyond.status == "error" and "escapes" in beyond.message
    late, _ = reader._cites_item(parse_read_spec("docs/brief.md@cites"), home_cites, 0.0)
    assert late.status == "error" and "deadline" in late.message
    for refused_spec in ("a.md@cites:0", {"each": "x", "read": "@cites"}, {"compare": ["a.md@cites", "a.md"]}):
        with pytest.raises(specs_mod.SpecError):
            parse_read_spec(refused_spec)
    plain_dir = tmp_path / "plain_cites"
    (plain_dir / "sub").mkdir(parents=True)
    (plain_dir / "sub" / "short.txt").write_text("s\n", encoding="utf-8")
    (plain_dir / "doc.md").write_text("See short.txt\n", encoding="utf-8")
    with monkeypatch.context() as m:
        m.setattr(reader, "SUGGEST_SCAN_LIMIT", 1)
        (uncounted,) = read_many(["doc.md@cites"], root=plain_dir.resolve())
    assert uncounted.body == "short.txt - not looked up"

    # A name that touches other text is read, a name joined into a longer one never is, and a JSON document's
    # strings are read as it holds them.
    def cites(name, document, budget=None):
        (cite_repo / name).write_text(document, encoding="utf-8")
        item, *reads = read_many([f"{name}@cites"], budget, root=home_cites)
        return item, reads

    def shown(reads):
        return [(r.path, None if r.range is None else [int(row.split(":")[0]) for row in r.body.split("\n")])
                for r in reads]

    def missing(*names):
        return "\n".join(f"{name} - not found" for name in names)

    item, reads = cites("ticket.json", json.dumps({
        "path": "docs/has space.txt",
        "body": "- src/small.txt\n- src/$id.tsx:2\n- src/gone.txt\nThen src/ranged.txt:1, 3-4\nSee docs/beside.md",
    }))
    assert shown(reads) == [
        ("docs/has space.txt", None), ("src/small.txt", None), ("src/$id.tsx", [2]), ("src/ranged.txt", [1, 3, 4]),
        ("docs/beside.md", None)]
    assert item.body == missing("src/gone.txt")
    item, reads = cites(
        "touching.md",
        "alpha_unique.txt's see\u2014hashed.txt **src/ranged.txt**:5 |src/part.txt|src/nowhere.qqq| "
        "HEAD:src/past.txt src/rev.txt-style @docs/beside.md tests/test_x.py\\nsrc/small.txt\n")
    assert shown(reads) == [
        ("src/alpha_unique.txt", None), ("src/hashed.txt", None), ("src/ranged.txt", [5]), ("src/part.txt", None),
        ("src/past.txt", None), ("src/rev.txt", None), ("docs/beside.md", None), ("tests/test_x.py", None),
        ("src/small.txt", None)]
    assert item.body == missing("src/nowhere.qqq", "src/rev.txt-style", "@docs/beside.md")
    longer = ["_small.txt", "src/small.txt.bak", "docs/gone/beside.md", "docs/@small.txt", "tools\\nsmall.txt"]
    item, reads = cites(
        "longer.md", " ".join([*longer, "src/*.txt", "*/small.txt", "https://example.com/?f=src/large.txt"]) + "\n")
    assert not reads and item.body == missing(*longer), item.body
    item, reads = cites("two.md", "|src/gone.txt|src/nowhere.qqq|\n")
    assert not reads and item.body == missing("src/gone.txt", "src/nowhere.qqq")
    item, reads = cites(
        "tails.md",
        "`tests/test_x.py::test_a src/hashed.txt::test_b`\n`docs/has space.txt:1: a | b`\n"
        '"src/ranged.txt:10: the caller in src/part.txt changes too"\n'
        "src/small.txt::a,src/past.txt:2|src/rev.txt:3\n")
    assert shown(reads) == [
        ("tests/test_x.py", None), ("src/hashed.txt", None), ("docs/has space.txt", [1]), ("src/ranged.txt", [10]),
        ("src/part.txt", None), ("src/small.txt", None), ("src/past.txt", [2]), ("src/rev.txt", [3])]
    assert not item.body, item.body
    item, reads = cites(
        "lists.md", "src/ranged.txt:1, 3-4 and (src/hashed.txt:1,\n3). |src/part.txt:1, 3|\n")
    assert shown(reads) == [("src/ranged.txt", [1, 3, 4]), ("src/hashed.txt", [1, 3]), ("src/part.txt", [1, 3])]
    assert not item.body, item.body
    # A name after a line list and a comma is not taken for a line, whatever digit it starts with.
    for name, body in (("src/2.txt", "two\n"), ("src/001_init.txt", "init\n"), ("www.conf", "conf\n")):
        (cite_repo / name).write_text(body, encoding="utf-8")
    item, reads = cites(
        "after_lists.md",
        "docs/beside.md:1, 2.txt\nsrc/ranged.txt:4, 001_init.txt\nsrc/part.txt:2, 9-gone.txt\n"
        "src/past.txt:3, 3.5 MB\nsrc/rev.txt:1, 2|\nsrc/hashed.txt:1, 3-4\\n-\n"
        "src/small.txt:2/3\nexample.com:8080/path\nedit www.conf first\n")
    assert shown(reads) == [
        ("docs/beside.md", [1]), ("src/2.txt", None), ("src/ranged.txt", [4]), ("src/001_init.txt", None),
        ("src/part.txt", [2]), ("src/past.txt", [3]), ("src/rev.txt", [1, 2]), ("src/hashed.txt", [1, 3, 4]),
        ("src/small.txt", [2]), ("www.conf", None)]
    assert item.body == missing("9-gone.txt"), item.body
    # In a code span too, a name after a line list is read as a name; a path inside a URL is none.
    item, reads = cites("listed_name.md", "`src/ranged.txt:4, 001_init.txt`\n")
    assert shown(reads) == [("src/ranged.txt", [4]), ("src/001_init.txt", None)] and not item.body, item.body
    item, reads = cites("url_path.md", "x=https://example.com/a=/src/small.txt\n")
    assert not reads and not item.body, (item.body, reads)
    # A long name resolves as a short one does, and nothing outside cwd is asked about however long it is.
    pad, deep = "./" * 600, "x/" * 600
    leaving = [f"../{pad}outside_cite.txt", f"../{pad}no_outside.txt", f"../{deep}a.txt"]
    item, reads = cites("long_names.md", "\n".join([f"src/{pad}small.txt", *leaving, f"{deep}a.txt"]) + "\n")
    assert shown(reads) == [("src/small.txt", None)], item.body
    assert item.body.split("\n") == [f"{reader._clip(name)} - outside cwd" for name in leaving] + [
        f"{reader._clip(deep + 'a.txt')} - not found"]
    item, reads = cites("command.md", "`/usr/bin/tool --in=src/small.txt`\n")
    assert shown(reads) == [("src/small.txt", None)] and not item.body, item.body
    # A line range is read in each of its forms; one that is not understood names the whole file.
    item, reads = cites("forms.md", "\n\n".join([
        "src/ranged.txt#L3-5", "[x](src/hashed.txt#L2\u2013L4)", "src/small.txt:1-L2", "src/part.txt#L2,L4",
        "src/past.txt:2:5-4:3", "src/rev.txt:2..4", "docs/beside.md:1-2nd", "src/large.txt:12-based"]) + "\n")
    assert shown(reads) == [
        ("src/ranged.txt", [3, 4, 5]), ("src/hashed.txt", [2, 3, 4]), ("src/small.txt", [1, 2]),
        ("src/part.txt", [2, 4]), ("src/past.txt", [2, 3, 4]), ("src/rev.txt", [2, 3, 4]), ("docs/beside.md", None),
        ("src/large.txt", [12])]
    assert not item.body, item.body
    # A number after white space may be a count: it is read when the file has it, and listed only when a mark holds
    # the citation and nothing else.
    (cite_repo / "src" / "3+4.txt").write_text("sum\n", encoding="utf-8")
    item, reads = cites("measures.md", "\n\n".join([
        "src/small.txt:2, 75 ms per call", "src/part.txt:3, 90% of it", "src/past.txt:3, 4,000 rows",
        "- src/rev.txt:2,\n7. next item", "src/hashed.txt:1, 3 for the rule", "src/$id.tsx:1 - 2 rows",
        "src/ranged.txt:4, 75.", "| docs/beside.md:1, 9 | ms |\nsrc/alpha_unique.txt", "src/large.txt:1,", "3 more",
        "tests/test_x.py:1, 3+4.txt", "url=https://example.com/blob/src/gone.txt"]) + "\n")
    assert not item.body, item.body
    assert shown(reads) == [
        ("src/small.txt", [2]), ("src/part.txt", [3]), ("src/past.txt", [3, 4]), ("src/rev.txt", [2]),
        ("src/hashed.txt", [1, 3]), ("src/$id.tsx", [1, 2]), ("src/ranged.txt", [4]), ("docs/beside.md", [1]),
        ("src/alpha_unique.txt", None), ("src/large.txt", [1]), ("tests/test_x.py", [1]), ("src/3+4.txt", None)]
    item, reads = cites("marked.md", "\n\n".join([
        "`src/ranged.txt:4, 75`", "[x](docs/beside.md:1, 9)", '"src/part.txt:2 - 77"', "`src/small.txt:1, 90%`"]) + "\n")
    assert item.body.split("\n") == [
        "src/ranged.txt:4, 75 - lines past the end (the file has 10 line(s))",
        "docs/beside.md:1, 9 - lines past the end (the file has 2 line(s))",
        "src/part.txt:2 - 77 - lines past the end (the file has 5 line(s))"]
    assert shown(reads) == [
        ("src/ranged.txt", [4]), ("docs/beside.md", [1]), ("src/part.txt", [2, 3, 4, 5]), ("src/small.txt", [1])]
    # A pair of _ or ~ runs around words is no part of a name; a name as written wins, and a lone run stays.
    (cite_repo / "src" / "_init.txt").write_text("init\n", encoding="utf-8")
    item, reads = cites("emphasis.md", "\n\n".join([
        "_See src/small.txt_", "__src/ranged.txt:2, 4__", "_src/part.txt and src/gone.txt._",
        "~~src/past.txt~~:3 and ~~src/nowhere.qqq~~", "_init.txt and docs/beside.md_", "_small.txt"]) + "\n")
    assert item.body == missing("src/gone.txt", "src/nowhere.qqq", "_small.txt")
    assert shown(reads) == [
        ("src/small.txt", None), ("src/ranged.txt", [2, 4]), ("src/part.txt", None), ("src/past.txt", [3]),
        ("src/_init.txt", None), ("docs/beside.md", None)]
    # A name keeps its own _ when no run can be told to close a pair, though the name without it exists.
    item, reads = cites("own_underscore.md", "\n\n".join([
        "Edit _small.txt:2 and keep every test_ name.", "See _ranged.txt's head; names end in rows_*.",
        "_src/past.txt is the entry point_", "_hashed.txt is old.", "This too._", "_rev.txt and `a._`",
        "_src/part.txt is the old (one)_", f"_{home_cites / 'docs' / 'beside.md'} is the entry point_"]) + "\n")
    assert item.body == missing("_small.txt:2", "_ranged.txt", "_src/past.txt", "_hashed.txt", "_rev.txt"), item.body
    assert shown(reads) == [("src/part.txt", None), ("docs/beside.md", None)]
    # An unmarked absolute path goes on through the spaces of the folders it names, in cwd or above it.
    for folder in ("src", "old notes", "docs"):
        (tmp_path / "my home" / "repo" / folder).mkdir(parents=True)
    spaced_repo = (tmp_path / "my home" / "repo").resolve()
    for name, body in (("src/a.txt", numbered(6)), ("old notes/b.txt", "b\n"), ("old notes/c.txt", numbered(3)),
                       ("docs/has space.txt", "spaced\n"), ("../other.txt", "other\n")):
        (spaced_repo / name).write_text(body, encoding="utf-8")
    gone, other = spaced_repo / "old notes" / "gone.txt", spaced_repo.parent / "other.txt"
    doubled = f"{spaced_repo.parent.parent}{os.sep * 2}{Path('my home', 'repo', 'old notes', 'c.txt')}"
    (spaced_repo / "doc.md").write_text(
        f"{spaced_repo / 'src' / 'a.txt'}:3, 5 and\n\n--in={spaced_repo / 'old notes' / 'b.txt'}\n\n"
        f"({spaced_repo / 'docs' / 'has space.txt'}).\n\n`tool {spaced_repo / 'old notes' / 'c.txt'}:2`\n\n"
        f"{gone}\n\n{other}\n\n{doubled}:3\n", encoding="utf-8")
    item, *reads = read_many(["doc.md@cites"], root=spaced_repo)
    assert item.body.split("\n") == [
        f"{reader._clip(str(gone))} - not found", f"{reader._clip(str(other))} - outside cwd"]
    assert shown(reads) == [
        ("src/a.txt", [3, 5]), ("old notes/b.txt", None), ("docs/has space.txt", None),
        ("old notes/c.txt", [2, 3])]
    # An absolute path with a space ends before a ; that a second name follows.
    (spaced_repo / "joined.md").write_text(f"`{spaced_repo / 'old notes' / 'c.txt'};src/a.txt`\n", encoding="utf-8")
    item, *reads = read_many(["joined.md@cites"], root=spaced_repo)
    assert shown(reads) == [("old notes/c.txt", None), ("src/a.txt", None)] and not item.body, item.body
    # JSON with escapes that stands beside other text is read as it holds its strings.
    item, reads = cites("beside_json.md", "".join((
        json.dumps({"body": "```\nsrc/small.txt\nsrc/ranged.txt\n```\nSee\ndocs/beside.md"}), "\n",
        json.dumps({"body": "src/gone.txt\nsrc/part.txt:2"}), "\n\n",
        "A sentence.\n\n```json\n", json.dumps({"body": "first\nsrc/past.txt"}, indent=2), "\n```\n\n",
        json.dumps("src/hashed.txt\nsrc/large.txt"), "\n\n", '"src\\rev.txt"\n')))
    assert shown(reads) == [
        ("src/small.txt", None), ("src/ranged.txt", None), ("docs/beside.md", None), ("src/part.txt", [2]),
        ("src/past.txt", None), ("src/hashed.txt", None), ("src/large.txt", None), ("src/rev.txt", None)]
    assert item.body == missing("src/gone.txt"), item.body
    # A quoted string that may be a path or JSON gets a row as written only when an escape cut or made a name in a
    # row of its decoded text, or that text names nothing and the string ends in a suffix. The files it names are
    # read, and make no row.
    (cite_repo / "lib").mkdir()
    (cite_repo / "lib" / "otes.md").write_text("otes\n", encoding="utf-8")
    item, reads = cites("quoted.md", "\n\n".join([
        r'"src\new.txt"', r'`"src\tools\rows.txt:4"`', r'"old notes\new.txt"', r'"src\new.txt\readme"',
        r'"\temp\notes.txt"', r'"..\new.txt"', r'"src/3\u002b4.txt"', r'"See\ndocs/beside.md"',
        r'"Steps:\nsrc/gone.txt"', r'"We changed src/small.txt\nand docs/beside.md"',
        r'`"Changed src/part.txt\nChanged src/gone.py\n"`', r'"docs\notes.md"', r'"src\n.txt"']) + "\n")
    assert item.body.split("\n") == [
        *missing(r"src\new.txt", r"src\tools\rows.txt:4", r"old notes\new.txt", r"src\new.txt\readme").split("\n"),
        r"\temp\notes.txt - outside cwd", r"..\new.txt - outside cwd",
        *missing("src/gone.txt", "src/gone.py", r"src\n.txt").split("\n")]
    assert shown(reads) == [
        ("src/3+4.txt", None), ("docs/beside.md", None), ("src/small.txt", None), ("src/part.txt", None),
        ("lib/otes.md", None)]
    item, reads = cites("found.md", "\n\n".join([
        r'"Update docs\n\notes.md lists them"', r'"See src\\small.txt for details"',
        r'"See [x](src/3%2B4.txt)\nnow"', r'"Uses src/part.txt in\nos.environ"']) + "\n")
    assert shown(reads) == [
        ("lib/otes.md", None), ("src/small.txt", None), ("src/3+4.txt", None), ("src/part.txt", None)], item.body
    assert not item.body, item.body
    item, reads = cites(
        "sentence.md", r'"Fix parser\n\nTouches src/part.txt and src/gone.py, see docs/beside.md"' + "\n")
    assert shown(reads) == [("src/part.txt", None), ("docs/beside.md", None)], item.body
    assert item.body == missing("src/gone.py"), item.body
    item, reads = cites("only_path.md", r'"src\rev.txt"' + "\n")
    assert shown(reads) == [("src/rev.txt", None)] and not item.body, item.body
    item, reads = cites("only_gone.md", r'"src\new.txt"' + "\n")
    assert not reads and item.body == missing(r"src\new.txt"), item.body

    # The scan's cost follows the document's size, in time and in memory. Each limit is in seconds of this thread's
    # processor time, not of the clock on the wall, which a busy machine stretches several times over. It is at least
    # twice what a slow laptop needs, and small for a cheap document, whose scan could grow far slower under 5.
    scan_clock = type("Clock", (), {"monotonic": staticmethod(time.thread_time)})()
    for limit, heavy in (
        (1, "".join(f"[link](a{' ' * 30000}b)\n" for _ in range(5))),
        (5, "a".join("`" * run for run in range(1, 1061))),
        (1.5, "(" * 20000),
        (5, "src/small.txt::" * 1000),
        (5, "_a " * 10000 + "b__ " * 10000),
        (5, f"{cite_repo}/x " * 1500),
        (2.5, '[{"a\\n": ' * 2000),
        (1, "/" * 100000),
        (3, '"' + "a\\n" * 10000 + '"'),
    ):
        (cite_repo / "heavy.md").write_text(f"docs/beside.md\n{heavy}\n", encoding="utf-8")
        with monkeypatch.context() as m:
            m.setattr(reader, "time", scan_clock)
            item, planned = reader._cites_item(
                parse_read_spec("heavy.md@cites"), home_cites, scan_clock.monotonic() + limit)
        assert item.status == "ok" and planned[0].path == "docs/beside.md", item.message
    (cite_repo / "image.md").write_text(
        f"docs/beside.md ![inline](data:image/png;base64,{'A' * (1 << 20)})\n", encoding="utf-8")
    tracemalloc.start()
    try:
        item, _ = reader._cites_item(parse_read_spec("image.md@cites"), home_cites, time.monotonic() + 30)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert item.status == "ok" and peak < 50 << 20, (item.message, peak)

    # A listed path that now runs through a link out of the root is not a file to read, to count the lines of, or
    # to take a suffix from.
    jump_repo, far_jump = tmp_path / "jump_repo", tmp_path / "far_jump"
    seed_git(jump_repo, {"jump/inner.zzl": "in\n", "doc.md": "inner.zzl:99 absent.zzl\n"})
    far_jump.mkdir()
    (far_jump / "inner.zzl").write_text("row\n" * 7, encoding="utf-8")
    shutil.rmtree(jump_repo / "jump")
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(far_jump), str(jump_repo / "jump"))
    else:
        (jump_repo / "jump").symlink_to(far_jump, target_is_directory=True)
    item, *reads = read_many(["doc.md@cites"], root=jump_repo.resolve())
    assert not reads and item.body == "inner.zzl:99 - outside cwd", (item.body, reads)
    (jump_repo / "long.md").write_text(f"jump/{deep}a.txt\n", encoding="utf-8")
    item, *reads = read_many(["long.md@cites"], root=jump_repo.resolve())
    assert not reads and item.body == f"{reader._clip(f'jump/{deep}a.txt')} - outside cwd", (item.body, reads)
