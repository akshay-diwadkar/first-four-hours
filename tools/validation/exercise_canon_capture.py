#!/usr/bin/env python3
"""Drive canon's capture command in a headless Chrome or Edge on throwaway pages and check what it writes."""

from __future__ import annotations


# Public command execution starts in a contained worker before project imports.
import sys as _sys
import time as _time

_VALIDATION_START = _time.monotonic()
from pathlib import Path as _Path
from validation_budget import bounded_main as _bounded_main

if __name__ == "__main__":
    raise SystemExit(_bounded_main(_Path(__file__), _sys.argv[1:], _Path(__file__).resolve().parents[2], started_at=_VALIDATION_START))

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CLI = "skills/workbench/canon/scripts/cli.py"
FONT_CANDIDATES = (
    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf",
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/TTF/DejaVuSans.ttf"),
)
SCENARIOS = 9

PAGE_A = """<!doctype html>
<html><head><meta charset="utf-8"><title>a</title>
<style>
@font-face{font-family:"Exercise Face";src:url("face.ttf")}
@page{size:640px 400px;margin:0}
html,body{margin:0}
body{display:flow-root;box-sizing:border-box;height:1200px;background:#fff;font:24px "Exercise Face"}
p{margin:24px 40px}
#red{position:absolute;left:40px;top:300px;width:40px;height:40px;background:#ff0000;animation:slide 400ms ease-out 100ms both}
@keyframes slide{from{transform:translateX(0)}to{transform:translateX(200px)}}
#blue{position:absolute;left:40px;top:420px;width:40px;height:40px;background:#0000ff;transition:opacity 300ms cubic-bezier(0.2,0,0,1) 50ms}
html[data-capture-state=alt] #blue{opacity:0}
</style></head>
<body><p>Capture exercise</p><div id="red"></div><div id="blue"></div></body></html>
"""
PAGE_B = """<!doctype html>
<html><head><meta charset="utf-8"><title>b</title></head>
<body><p style="font-family:'No Such Exercise Family',serif">Fallback \u2192 face</p></body></html>
"""
PAGE_C = """<!doctype html>
<html><head><meta charset="utf-8"><title>c</title>
<style>.x::before{content:"Fallback";font-family:"No Such Exercise Family",serif}</style></head>
<body><div class="x"></div></body></html>
"""
NF = 'font-family:"No Such Exercise Family",serif'
FACE = '@font-face{font-family:"Exercise Face";src:url("face.ttf")}'
TEXT_BODY = 'html,body{margin:0}body{display:flow-root;box-sizing:border-box;background:#fff;font:24px "Exercise Face"}p{margin:24px 40px}'


def text_page(title: str, css: str) -> str:
    return (f'<!doctype html>\n<html><head><meta charset="utf-8"><title>{title}</title>\n<style>\n{FACE}\n{TEXT_BODY}\n{css}\n'
            f"</style></head>\n<body><p>Capture exercise</p></body></html>\n")


def box_page(title: str, box: str, css: str) -> str:
    return (f'<!doctype html>\n<html><head><meta charset="utf-8"><title>{title}</title>\n<style>\n{FACE}\n'
            f'html,body{{margin:0}}body{{background:#fff;font:24px "Exercise Face"}}\n#box{{position:absolute;{box}}}\n{css}\n'
            f'</style></head>\n<body><div id="box"></div></body></html>\n')


PAGE_P = text_page("p", f"@media print{{p{{{NF}}}}}")
PAGE_M = text_page("m", f"@media print and (min-width:700px){{p{{{NF}}}}}")
PAGE_Q = text_page("q", f"@media screen{{p{{{NF}}}}}")
PAGE_D = text_page("d", f"html[data-capture-state=bad] p{{{NF}}}")
PAGE_T = text_page("t", "body{height:17000px}")
PAGE_L = text_page("l", "body{height:16384px}")
PAGE_W = box_page("w", "left:0;top:40px;width:3000px;height:40px;background:#ff0000;animation:grow 400ms linear both",
                  "@keyframes grow{from{opacity:0}to{opacity:1}}")
PAGE_N = box_page("n", "left:40px;top:40px;width:40px;height:40px;background:#ff0000;animation:late 400ms linear -100ms both",
                  "@keyframes late{from{transform:translateX(0)}to{transform:translateX(100px)}}")
PAGE_S = box_page("s", "left:40px;top:40px;width:40px;height:40px;background:#ff0000;animation:blink 60ms ease-out",
                  "@keyframes blink{from{opacity:0}to{opacity:1}}")
PAGE_F = box_page("f", "left:40px;top:calc(100vh - 20px);width:40px;height:40px;background:#ff0000", "body{height:3000px}")
PAGE_H = text_page("h", "").replace("</body>", "<script>while(true){}</script></body>")
PAGE_K = text_page("k", "@page{size:640px 400px;margin:48px;@bottom-right{content:counter(page)}}")
PAGE_O = (
    '<!doctype html>\n<html><head><meta charset="utf-8"><title>o</title>\n<style>\n'
    f"{FACE}\n"
    "html,body{margin:0}body{background:#fff}\n"
    "@media print{body{background:#fff}}\n"
    "body *{display:none !important;font-family:serif !important}\n"
    "@page{size:640px 400px;margin:48px;"
    '@top-left{content:"Margin";font-family:"Exercise Face"}'
    '@top-right{content:"Bold";font-family:"Exercise Face";font-weight:bold}}\n'
    "</style></head>\n<body></body></html>\n"
)


def range_page(title: str, unicode_range: str, text: str) -> str:
    return (
        f'<!doctype html>\n<html><head><meta charset="utf-8"><title>{title}</title>\n<style>\n'
        f'@font-face{{font-family:"Exercise Range";src:url("face.ttf");unicode-range:{unicode_range}}}\n'
        "html,body{margin:0}body{background:#fff}\n"
        "@page{size:640px 400px;margin:48px;"
        f'@top-left{{content:"{text}";font-family:"Exercise Range"}}}}\n'
        "</style></head>\n<body></body></html>\n"
    )


DEFECT_CSS = (f'{FACE}\nhtml,body{{margin:0}}body{{display:flow-root;background:#fff;color:#000;font:16px "Exercise Face"}}\n'
              "p{margin:8px 40px}")


def defect_page(title: str, css: str, body: str) -> str:
    return (f'<!doctype html>\n<html><head><meta charset="utf-8"><title>{title}</title>\n<style>\n{DEFECT_CSS}\n{css}\n'
            f"</style></head>\n<body>\n{body}\n</body></html>\n")


FIXED_BAR = "#bar{position:fixed;left:0;bottom:0;width:640px;height:40px;background:#222;color:#fff}"
# Everything a page may do on purpose: none of it is a defect.
PAGE_CLEAN = defect_page("clean", f"""@page{{size:640px 400px;margin:0}}
body{{padding-bottom:48px}}
{FIXED_BAR}
#drawer{{position:fixed;top:0;right:0;width:200px;height:400px;background:#ddd;transform:translateX(100%)}}
#menu,#scrim{{display:none}}
html[data-capture-state=menu] #scrim{{display:block;position:fixed;inset:0;background:rgba(0,0,0,0.5);z-index:2}}
html[data-capture-state=menu] #menu{{display:block;position:absolute;left:40px;top:60px;width:240px;background:#fff;z-index:3}}
@media print{{#bar,#drawer,.screen{{display:none}}}}""", """<button disabled style="margin:8px 40px;color:#ccc;font:inherit">Faint and disabled</button>
<div style="margin:8px 40px;font-size:48px;line-height:0.8;overflow:hidden">HEADLINE</div>
<p style="color:#767676">Grey text at sixteen pixels</p>
<p style="color:#949494;font-size:24px">Grey text at twenty-four pixels</p>
<p style="color:#fff;background:linear-gradient(#000,#333)">White text on a dark gradient</p>
<span style="position:absolute;width:1px;height:1px;overflow:hidden;white-space:nowrap">Read aloud only</span>
<span style="position:absolute;left:-9999px">Off the left edge</span>
<p style="visibility:hidden">Invisible text</p>
<p style="opacity:0">Clear text</p>
<div style="position:relative;height:24px;overflow:hidden"><div style="position:absolute;right:-40px;width:80px;height:24px;background:#c00"></div></div>
<div class="screen" style="height:40px;margin:8px 40px;line-height:20px;overflow-y:auto"><div>One</div><div>Two</div><div>Three</div><div>Four</div></div>
<div class="screen" style="margin:0 40px;line-height:40px">A line that scrolls<br>A line that scrolls<br>A line that scrolls<br>A line
that scrolls<br>A line that scrolls<br>A line that scrolls<br>A line that scrolls<br>A line that scrolls</div>
<ul style="margin:16px 40px;padding:0;width:360px;list-style:none;line-height:17px;transform:rotate(-0.6deg)">
<li>Appendix of typography, glyphs and punctuation</li>
<li>Layout grids, page margins and baseline spacing</li>
<li>Working with colour: pigments, inks and proofs</li>
<li>Glossary of printing terms, bindery by binding</li></ul>
<h2 style="margin:24px 40px;font:48px/40px 'Exercise Face'"><span style="display:block">minimum y</span><span style="display:block">l moon</span></h2>
<svg width="300" height="48" style="display:block;margin:8px 40px"><text x="0" y="24">Visible label</text>
<g style="display:none"><text x="0" y="24">Readout of Monday</text></g><g style="display:none"><text x="0" y="24">Readout of Tuesday</text></g></svg>
<div id="bar">A labelled bottom bar</div>
<div id="drawer">A closed drawer</div>
<div id="scrim"></div>
<div id="menu">A menu item<br>Another menu item</div>""")
PAGE_SHORT = defect_page("short", FIXED_BAR, '<p id="line" style="margin-top:365px">A line the bar covers</p>\n'
                         '<div id="bar" style="text-align:right">Bar</div>')
# One fault to an element, kept apart so that none causes another.
PAGE_BAD = defect_page("bad", """@page{size:640px 400px;margin:0 48px}
.print{display:none}
@media print{.screen{display:none}.print{display:block}}
body{padding-bottom:40px}
#menu{display:none}
html[data-capture-state=open] #menu{display:block;position:absolute;left:450px;top:300px;width:60px;height:20px;
line-height:20px;overflow:hidden;white-space:nowrap}
#gen::before{content:"Generated words";color:#ccc}""", """<div id="wide" class="screen" style="width:900px;height:16px;background:#ccc"></div>
<div id="rail" class="screen" style="width:200px;margin:8px 40px;overflow-x:auto"><div style="width:500px;height:16px;background:#ddd"></div></div>
<div id="print-wide" class="print" style="width:600px;height:16px;background:#ccc"></div>
<div id="two" style="height:20px;margin:8px 40px;line-height:20px;overflow:hidden">The first line<br>The second line</div>
<div id="scroller" class="list" style="height:40px;margin:8px 40px;line-height:20px;overflow-y:auto">One<br>Two<br>Three<br>Four</div>
<p><input id="field" value="A value much wider than its narrow box" style="width:80px;font:inherit"></p>
<div style="position:relative"><p id="under">Text under an opaque badge</p>
<div id="badge" style="position:absolute;left:80px;top:0;width:40px;height:20px;background:#036"></div></div>
<div style="position:relative;height:32px"><div id="first" style="position:absolute;left:40px;top:4px">Positioned first words</div>
<div id="second" style="position:absolute;left:52px;top:10px">Positioned second words</div></div>
<div style="position:relative;width:360px;height:32px;margin:8px 40px;transform:rotate(-0.6deg)"><div id="turned" style="position:absolute;left:0;top:4px">Turned first words</div>
<div id="crossing" style="position:absolute;left:12px;top:10px">Turned second words</div></div>
<p id="faint" style="color:#aaaaaa">Faint grey text</p>
<p><span id="split" style="display:inline-block;white-space:nowrap;color:#fff;background:linear-gradient(90deg,#000 75%,#fff 75%)">White words
that run onto a pale ground</span></p>
<svg width="200" height="24" style="display:block;margin:0 40px"><text id="mark" x="0" y="18" fill="#cccccc">Drawn words</text></svg>
<p id="gen"></p>
<div id="host" style="margin:8px 40px"></div>
<p><span class="cell" id="cell1" style="color:#aaaaaa">Cell one</span> <span class="cell" id="cell2" style="color:#aaaaaa">Cell two</span>
<span class="cell" id="cell3" style="color:#aaaaaa">Cell three</span></p>
<div id="menu" class="menu">A menu label that is cut</div>
<script>document.getElementById("host").attachShadow({mode:"open"}).innerHTML='<span id="inner" style="color:#cccccc">Shadow words</span>';</script>""")


PAGE_U = range_page("u", "U+391-3A9", r"\391\392")
PAGE_V = range_page("v", "U+A9, U+2022", r"\A9")
PAGE_X = range_page("x", "U+391-3A9, U+4E00-9FFF", r"\391\4E2D")


class ExerciseError(Exception):
    """A check failure."""


def find_font(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise ExerciseError(f"no font file at {explicit}; pass --font <path>")
        return path
    for candidate in FONT_CANDIDATES:
        if candidate.is_file():
            return candidate
    raise ExerciseError("no font file found; pass --font <path>")


def run_capture(spec: Path, out: Path, browser: str | None) -> tuple[int, dict[str, Any]]:
    command = [sys.executable, CLI, "--repo-root", str(ROOT), "--input", f"spec={spec}", "--input", f"out={out}"]
    if browser:
        command += ["--input", f"browser={browser}"]
    command += ["--format", "json", "capture"]
    process = subprocess.run(command, cwd=ROOT, capture_output=True, check=False)
    text = process.stdout.decode("utf-8")
    try:
        envelope: dict[str, Any] = json.loads(text)
    except ValueError as exc:
        raise ExerciseError(f"the capture envelope is not JSON ({exc}): {text[:300]!r} {process.stderr.decode('utf-8', 'replace')[:300]!r}") from exc
    return process.returncode, envelope


def problem_lines(envelope: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for diagnostic in envelope.get("diagnostics", []):
        lines.extend(str(diagnostic.get("message", "")).splitlines())
    return lines


def require(holds: bool, what: str) -> None:
    if not holds:
        raise ExerciseError(what)


def write_pages(temp: Path, font: Path) -> Path:
    pages = temp / "pages"
    pages.mkdir()
    shutil.copyfile(font, pages / "face.ttf")
    for name, text in (("a", PAGE_A), ("b", PAGE_B), ("c", PAGE_C), ("p", PAGE_P), ("m", PAGE_M), ("q", PAGE_Q), ("d", PAGE_D),
                       ("t", PAGE_T), ("l", PAGE_L), ("w", PAGE_W), ("n", PAGE_N), ("s", PAGE_S), ("h", PAGE_H),
                       ("k", PAGE_K), ("o", PAGE_O), ("u", PAGE_U), ("v", PAGE_V), ("x", PAGE_X), ("f", PAGE_F),
                       ("clean", PAGE_CLEAN), ("short", PAGE_SHORT), ("bad", PAGE_BAD)):
        (pages / f"{name}.html").write_text(text, encoding="utf-8", newline="\n")
    return pages


def entry_a(motions: list[dict[str, str]]) -> dict[str, Any]:
    return {"id": "a", "page": "pages/a.html", "width": 640, "height": 400, "states": ["alt"], "motions": motions, "pdf": True}


def entry_of(ident: str, width: int = 640, **extra: Any) -> dict[str, Any]:
    return {"id": ident, "page": f"pages/{ident}.html", "width": width, "height": 400, **extra}


MOTIONS_A = [{"name": "slide", "animation": "slide"}, {"name": "fade", "animation": "opacity", "state": "alt"}]


def write_spec(temp: Path, name: str, pages: list[dict[str, Any]]) -> Path:
    path = temp / f"spec-{name}.json"
    path.write_text(json.dumps({"pages": pages}), encoding="utf-8", newline="\n")
    return path


def decode_png(data: bytes) -> tuple[int, int, int, list[bytearray]]:
    """Return width, height, channels, and the unfiltered rows of an 8-bit PNG of colour type 2 or 6."""
    require(data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG")
    position = 8
    header: tuple[int, ...] = ()
    pieces: list[bytes] = []
    while position < len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        body = data[position + 8:position + 8 + length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            pieces.append(body)
        position += 12 + length
    width, height, depth, colour, _, _, interlace = header
    require(depth == 8 and colour in (2, 6) and interlace == 0, f"unsupported PNG (depth {depth}, colour {colour}, interlace {interlace})")
    channels = 3 if colour == 2 else 4
    stride = width * channels
    raw = zlib.decompress(b"".join(pieces))
    rows: list[bytearray] = []
    previous = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind_byte = raw[start]
        line = bytearray(raw[start + 1:start + 1 + stride])
        for x in range(stride):
            left = line[x - channels] if x >= channels else 0
            up = previous[x]
            corner = previous[x - channels] if x >= channels else 0
            if kind_byte == 1:
                line[x] = (line[x] + left) & 255
            elif kind_byte == 2:
                line[x] = (line[x] + up) & 255
            elif kind_byte == 3:
                line[x] = (line[x] + (left + up) // 2) & 255
            elif kind_byte == 4:
                estimate = left + up - corner
                near_left, near_up, near_corner = abs(estimate - left), abs(estimate - up), abs(estimate - corner)
                if near_left <= near_up and near_left <= near_corner:
                    predictor = left
                elif near_up <= near_corner:
                    predictor = up
                else:
                    predictor = corner
                line[x] = (line[x] + predictor) & 255
            elif kind_byte != 0:
                raise ExerciseError(f"unknown PNG filter {kind_byte}")
        rows.append(line)
        previous = line
    return width, height, channels, rows


def ease_out(progress: float) -> float:
    """CSS ease-out, cubic-bezier(0, 0, 0.58, 1), solved for the progress along x."""
    if progress <= 0:
        return 0.0
    if progress >= 1:
        return 1.0
    low, high = 0.0, 1.0
    for _ in range(60):
        middle = (low + high) / 2
        x = 3 * (1 - middle) * middle ** 2 * 0.58 + middle ** 3
        if x < progress:
            low = middle
        else:
            high = middle
    s = (low + high) / 2
    return 3 * (1 - s) * s ** 2 + s ** 3


def red_runs(row: bytearray, channels: int) -> list[int]:
    """Start columns of the runs of pure red in one row."""
    starts: list[int] = []
    inside = False
    for x in range(len(row) // channels):
        r, g, b = row[x * channels], row[x * channels + 1], row[x * channels + 2]
        red = r > 200 and g < 60 and b < 60
        if red and not inside:
            starts.append(x)
        inside = red
    return starts


def has_dark(row: bytearray, channels: int, first: int, last: int) -> bool:
    return any(max(row[x * channels:x * channels + 3]) < 100 for x in range(first, last))


def is_blue(r: int, g: int, b: int) -> bool:
    return b > 200 and r < 60 and g < 60


def is_red(r: int, g: int, b: int) -> bool:
    return r > 200 and g < 60 and b < 60


def span_has(rows: list[bytearray], channels: int, first: int, last: int, test: Any) -> bool:
    return any(test(row[x * channels], row[x * channels + 1], row[x * channels + 2]) for row in rows for x in range(first, last))


def pixel(rows: list[bytearray], channels: int, x: int, y: int) -> tuple[int, int, int]:
    return rows[y][x * channels], rows[y][x * channels + 1], rows[y][x * channels + 2]


def check_frames(path: Path, colour: Any, expect_first: bool, expect_last: bool, what: str) -> None:
    """Frame i of a strip spans x from 16 + i * 104 for 88 px; test the first and the last frame for a colour."""
    _, _, channels, rows = decode_png(path.read_bytes())
    for index, expected in ((0, expect_first), (5, expect_last)):
        first = 16 + index * 104
        found = span_has(rows, channels, first, first + 88, colour)
        require(found == expected, f"{what} frame {index} {'lacks' if expected else 'holds'} the colour it should {'hold' if expected else 'lack'}")


def numbers_of(text: str) -> list[float]:
    return [float(item) for item in re.findall(r"-?\d+(?:\.\d+)?", text)]


def check_strip(path: Path, times: list[int]) -> None:
    width, height, channels, rows = decode_png(path.read_bytes())
    frame_width = 288
    best = max(range(height), key=lambda y: len(red_runs(rows[y], channels)))
    starts = red_runs(rows[best], channels)
    require(len(starts) == len(times), f"the slide strip's best row has {len(starts)} red runs, not {len(times)}")
    for index, moment in enumerate(times):
        travelled = 0.0 if moment <= 100 else 200 * ease_out((moment - 100) / 400)
        expected = 16 + index * 304 + 24 + travelled
        require(abs(starts[index] - expected) <= 2, f"slide frame {index} ({moment} ms) starts at {starts[index]}, not {expected:.1f}")
    red_rows = [y for y in range(height) if red_runs(rows[y], channels)]
    require(any(has_dark(rows[y], channels, 0, width) for y in range(red_rows[0])), "the strip has no header ink above the frames")
    for index in range(len(times)):
        first = 16 + index * 304
        require(any(has_dark(rows[y], channels, first, first + frame_width) for y in range(red_rows[-1] + 1, height)),
                f"slide frame {index} has no label ink below it")


def scenario_a(temp: Path, browser: str | None) -> str:
    spec = write_spec(temp, "a", [entry_a(MOTIONS_A)])
    out = temp / "out-a"
    code, envelope = run_capture(spec, out, browser)
    require(code == 0 and envelope.get("status") == "complete", f"A: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    report = envelope["result"]
    require(isinstance(report, dict) and str(report.get("out")) == str(out.resolve()), f"A: the report's out is {report.get('out')!r}")
    captures = report["captures"]
    order = [(item["id"], item["kind"], item.get("state") or item.get("motion")) for item in captures]
    require(order == [("a", "look", None), ("a", "state", "alt"), ("a", "motion", "slide"), ("a", "motion", "fade"), ("a", "pdf", None)],
            f"A: the captures come in the order {order}")
    listing = sorted(path.name for path in out.iterdir())
    require(listing == sorted(["a.png", "a--alt.png", "a--slide.png", "a--fade.png", "a.pdf"]), f"A: out holds {listing}")
    for item in captures:
        require(Path(item["file"]).parent == out.resolve() and Path(item["file"]).is_file(), f"A: {item['file']} is not a file in out")
        head = Path(item["file"]).read_bytes()[:8]
        wanted = b"%PDF-" if item["kind"] == "pdf" else b"\x89PNG\r\n\x1a\n"
        require(head.startswith(wanted), f"A: {item['file']} starts {head!r}")
    ihdr = (out / "a.png").read_bytes()[16:24]
    require(struct.unpack(">II", ihdr) == (640, 1200), f"A: a.png is {struct.unpack('>II', ihdr)}")
    boxes = re.findall(rb"/MediaBox\s*\[([^\]]*)\]", (out / "a.pdf").read_bytes())
    require(bool(boxes) and numbers_of(boxes[0].decode("ascii")) == [0, 0, 480, 300], f"A: the PDF's first MediaBox is {boxes[:1]}")
    slide, fade = captures[2], captures[3]
    require(slide["frames_ms"] == [0, 100, 200, 300, 400, 500] and slide["duration_ms"] == 400 and slide["delay_ms"] == 100
            and slide["easing"] == "ease-out", f"A: slide reports {slide}")
    require(fade["frames_ms"] == [0, 70, 140, 210, 280, 350] and fade["duration_ms"] == 300 and fade["delay_ms"] == 50
            and numbers_of(fade["easing"]) == [0.2, 0, 0, 1], f"A: fade reports {fade}")
    check_strip(out / "a--slide.png", [0, 100, 200, 300, 400, 500])
    _, _, channels, rows = decode_png((out / "a.png").read_bytes())
    require(is_blue(*pixel(rows, channels, 60, 440)), f"A: a.png at (60, 440) is {pixel(rows, channels, 60, 440)}, not pure blue")
    _, _, channels, rows = decode_png((out / "a--alt.png").read_bytes())
    require(min(pixel(rows, channels, 60, 440)) > 200, f"A: a--alt.png at (60, 440) is {pixel(rows, channels, 60, 440)}, not light")
    check_frames(out / "a--fade.png", is_blue, True, False, "A: the fade strip's")
    require(report.get("defects") == [], f"A: the report's defects are {report.get('defects')!r}")
    return str(report["browser"])


def one_line(lines: list[str], prefix: str, *contains: str) -> None:
    matching = [line for line in lines if line.startswith(prefix)]
    require(len(matching) == 1 and all(text in matching[0] for text in contains), f"B: the lines starting {prefix!r} are {matching}")


def scenario_b(temp: Path, browser: str | None) -> None:
    pages = [
        {"id": "a", "page": "pages/a.html", "width": 640, "height": 400},
        {"id": "b", "page": "pages/b.html", "width": 640, "height": 400},
        {"id": "c", "page": "pages/c.html", "width": 640, "height": 400},
        entry_of("p", pdf=True),
        entry_of("m", pdf=True),
        entry_of("k", pdf=True),
        entry_of("x", pdf=True),
        entry_of("q"),
        entry_of("d", states=["bad"]),
        entry_of("t"),
        entry_of("w", 3200, motions=[{"name": "grow", "animation": "grow"}]),
    ]
    out = temp / "out-b"
    code, envelope = run_capture(write_spec(temp, "b", pages), out, browser)
    lines = problem_lines(envelope)
    require(code == 3 and envelope.get("status") == "blocked", f"B: exit {code}, status {envelope.get('status')!r}")
    b_lines = [line for line in lines if line.startswith("b: ")]
    require(len(b_lines) == 1 and "Fallback \u2192 face" in b_lines[0] and "fallback face" in b_lines[0], f"B: b's lines are {b_lines}")
    require(len([line for line in lines if line.startswith("c: ")]) == 1, f"B: c's lines are {lines}")
    require(not [line for line in lines if line.startswith("a:")], f"B: a has a line in {lines}")
    for prefix in ("p in print: ", "m in print: ", "q: ", "d in state bad: "):
        one_line(lines, prefix, "fallback face")
    one_line(lines, "k in print: ", "matches no font file the page loads")
    one_line(lines, "x in print: ", "matches no font file the page loads")
    one_line(lines, "w: w--grow.png would be ", "past the browser's 16384 px capture limit")
    require("t: t.png would be 640x17000 px, past the browser's 16384 px capture limit" in lines, f"B: t's line is not in {lines}")
    require(not [line for line in lines if line.startswith("d: ")], f"B: d has a plain line in {lines}")
    left = sorted(path.name for path in temp.iterdir() if path.name == out.name or ".capture-" in path.name)
    require(not left, f"B: the parent still holds {left}")


def scenario_c(temp: Path, browser: str | None) -> None:
    out = temp / "out-c"
    out.mkdir()
    code, envelope = run_capture(write_spec(temp, "c", [entry_a([])]), out, browser)
    require(code == 3 and envelope.get("status") == "blocked", f"C: exit {code}, status {envelope.get('status')!r}")
    require(any("already exists" in line for line in problem_lines(envelope)), f"C: lines are {problem_lines(envelope)}")
    require(out.is_dir() and not any(out.iterdir()), "C: out is not still empty")


def scenario_d(temp: Path, browser: str | None) -> None:
    out = temp / "out-d"
    motions = [*MOTIONS_A, {"name": "ghost", "animation": "ghost"}]
    pages = [entry_a(motions), entry_of("n", motions=[{"name": "late", "animation": "late"}])]
    code, envelope = run_capture(write_spec(temp, "d", pages), out, browser)
    require(code == 3 and envelope.get("status") == "blocked", f"D: exit {code}, status {envelope.get('status')!r}")
    wanted = "a: motion ghost matches no running animation named ghost"
    require(wanted in problem_lines(envelope), f"D: lines are {problem_lines(envelope)}")
    negative = "n: motion late has a negative delay of -100 ms, which a verdict's motion timing cannot carry"
    require(negative in problem_lines(envelope), f"D: lines are {problem_lines(envelope)}")
    require(not out.exists(), "D: out exists")


def scenario_e(temp: Path, browser: str | None) -> None:
    out = ROOT / ".scratch" / f"canon-capture-exercise-{os.getpid()}"
    if out.exists():
        shutil.rmtree(out)
    code, envelope = run_capture(write_spec(temp, "e", [entry_a([])]), out, browser)
    try:
        require(code == 3 and envelope.get("status") == "blocked", f"E: exit {code}, status {envelope.get('status')!r}")
        require(any("inside the repository" in line for line in problem_lines(envelope)), f"E: lines are {problem_lines(envelope)}")
        require(not out.exists(), "E: out exists")
    finally:
        if out.exists():
            shutil.rmtree(out, ignore_errors=True)


def scenario_f(temp: Path, browser: str | None) -> None:
    out = temp / "out-f"
    pages = [entry_of("s", motions=[{"name": "blink", "animation": "blink"}]), entry_of("l"), entry_of("o", pdf=True), entry_of("u", pdf=True), entry_of("v", pdf=True)]
    code, envelope = run_capture(write_spec(temp, "f", pages), out, browser)
    require(code == 0 and envelope.get("status") == "complete", f"F: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    blink: dict[str, Any] = next((item for item in envelope["result"]["captures"] if item.get("motion") == "blink"), {})
    require(blink.get("frames_ms") == [0, 12, 24, 36, 48, 60] and blink.get("duration_ms") == 60 and blink.get("delay_ms") == 0
            and blink.get("easing") == "ease-out", f"F: blink reports {blink}")
    check_frames(out / "s--blink.png", is_red, False, True, "F: the blink strip's")
    ihdr = struct.unpack(">II", (out / "l.png").read_bytes()[16:24])
    require(ihdr == (640, 16384), f"F: l.png is {ihdr}")
    pdfs = [item for item in envelope["result"]["captures"] if item["kind"] == "pdf"]
    require([item["id"] for item in pdfs] == ["o", "u", "v"] and all((out / f"{name}.pdf").is_file() for name in "ouv"), f"F: the pdf captures are {pdfs}")


def scenario_g(temp: Path, browser: str | None) -> None:
    def stray() -> set[str]:
        return {path.name for path in Path(tempfile.gettempdir()).iterdir()
                if path.name.startswith("canon-capture-") and not path.name.startswith("canon-capture-exercise-")}

    before = stray()
    out = temp / "out-g"
    code, envelope = run_capture(write_spec(temp, "g", [entry_of("h")]), out, browser)
    left = sorted(stray() - before)
    for name in left:
        shutil.rmtree(Path(tempfile.gettempdir()) / name, ignore_errors=True)
    require(code == 3 and envelope.get("status") == "blocked", f"G: exit {code}, status {envelope.get('status')!r}")
    require(any("did not finish loading within 20 s" in line for line in problem_lines(envelope)), f"G: lines are {problem_lines(envelope)}")
    require(not left, f"G: the capture left {left} in the temporary folder")


def scenario_h(temp: Path, browser: str | None) -> None:
    pages = [
        entry_of("f", fold="yes"),
        {"id": "r", "page": "pages/a.html", "width": 640, "height": 400, "states": ["fold"]},
        {"id": "g", "page": "pages/a.html", "width": 640, "height": 400, "motions": [{"name": "fold", "animation": "x"}]},
    ]
    out = temp / "out-h-refused"
    code, envelope = run_capture(write_spec(temp, "h-refused", pages), out, browser)
    lines = problem_lines(envelope)
    require(code == 3 and envelope.get("status") == "blocked", f"H: exit {code}, status {envelope.get('status')!r}")
    require(len(lines) == 3, f"H: the problem lines are {lines}")
    for wanted in ("(f).fold must be true or false", "(r) name 'fold' is kept for the first screen",
                   "(g) name 'fold' is kept for the first screen"):
        require(sum(wanted in line for line in lines) == 1, f"H: no single line holds {wanted!r} in {lines}")
    require(not out.exists(), "H: out exists after a refused spec")
    out = temp / "out-h"
    code, envelope = run_capture(write_spec(temp, "h", [entry_of("f", fold=True)]), out, browser)
    require(code == 0 and envelope.get("status") == "complete", f"H: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    order = [(item["id"], item["kind"]) for item in envelope["result"]["captures"]]
    require(order == [("f", "look"), ("f", "fold")], f"H: the captures come in the order {order}")
    listing = sorted(path.name for path in out.iterdir())
    require(listing == ["f--fold.png", "f.png"], f"H: out holds {listing}")
    require(struct.unpack(">II", (out / "f.png").read_bytes()[16:24]) == (640, 3000), "H: f.png is not 640x3000")
    require(struct.unpack(">II", (out / "f--fold.png").read_bytes()[16:24]) == (640, 400), "H: f--fold.png is not 640x400")
    _, _, channels, rows = decode_png((out / "f--fold.png").read_bytes())
    require(is_red(*pixel(rows, channels, 60, 390)), f"H: f--fold.png at (60, 390) is {pixel(rows, channels, 60, 390)}, not pure red")
    require(min(pixel(rows, channels, 60, 370)) > 200, f"H: f--fold.png at (60, 370) is {pixel(rows, channels, 60, 370)}, not light")


def scenario_i(temp: Path, browser: str | None) -> None:
    pages = [entry_of("clean", states=["menu"], pdf=True), entry_of("short"), entry_of("bad", states=["open"], pdf=True)]
    out = temp / "out-i"
    code, envelope = run_capture(write_spec(temp, "i", pages), out, browser)
    require(code == 0 and envelope.get("status") == "complete", f"I: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    defects: list[dict[str, Any]] = envelope["result"]["defects"]
    keys = {"id", "context", "kind", "element", "text", "count", "detail"}
    require(all(set(item) == keys and item["id"] in ("clean", "short", "bad") for item in defects), f"I: the entries are {defects}")
    of_clean = [item for item in defects if item["id"] == "clean"]
    require(not of_clean, f"I: the clean page has {of_clean}")
    short = [(item["kind"], item["element"], item["context"]) for item in defects if item["id"] == "short"]
    require(short == [("overlapped", "#line", "640x400")], f"I: the short page has {short}")
    faults = [("overlapped", "#under"), ("overlapped", "#first"), ("overlapped", "#turned"), ("contrast", "#faint"),
              ("contrast", "#split"), ("contrast", "#mark"), ("contrast", "#gen::before"), ("contrast", "#host >>> #inner"),
              ("contrast", "#cell1"), ("clipped", "#two"), ("clipped", "#field")]
    screen = [*faults, ("overflow", "#wide"), ("overflow", "#rail")]
    wanted = [(kind, element, context) for context, found in (
        ("640x400", screen), ("640x400 in state open", [*screen, ("clipped", "#menu")]),
        ("640x400 in print", [*faults, ("overflow", "#print-wide"), ("clipped", "#scroller")])) for kind, element in found]
    bad = [item for item in defects if item["id"] == "bad"]
    got = [(item["kind"], item["element"], item["context"]) for item in bad]
    require(sorted(got) == sorted(wanted), f"I: missing {sorted(set(wanted) - set(got))}, extra {sorted(set(got) - set(wanted))}, in {bad}")
    for item in bad:
        element, detail = item["element"], item["detail"]
        require(item["count"] == (3 if element == "#cell1" else 1), f"I: the count of {element} is {item}")
        require(element != "#under" or "#badge" in detail, f"I: the covered text's detail is {item}")
        require(element != "#faint" or detail == "2.3:1, needs 4.5:1", f"I: the faint text's detail is {item}")
    listing = sorted(path.name for path in out.iterdir())
    require(listing == sorted(["clean.png", "clean--menu.png", "clean.pdf", "short.png", "bad.png", "bad--open.png", "bad.pdf"]),
            f"I: out holds {listing}")
    look_width, look_height, channels, look = decode_png((out / "bad.png").read_bytes())
    width, height, _, opened = decode_png((out / "bad--open.png").read_bytes())
    require((width, height) == (look_width, look_height), f"I: bad--open.png is {width}x{height}, the look {look_width}x{look_height}")
    left, right = 450 * channels, 510 * channels
    changed = [y for y in range(height) if (look[y] != opened[y] if not 300 <= y < 320
                                            else look[y][:left] != opened[y][:left] or look[y][right:] != opened[y][right:])]
    require(not changed, f"I: bad--open.png differs from the look outside the menu in rows {changed[:5]}")
    require(any(has_dark(opened[y], channels, 450, 510) for y in range(300, 320)), "I: the menu shows no dark ink")


def exercise(browser: str | None, font: str | None) -> str:
    face = find_font(font)
    with tempfile.TemporaryDirectory(prefix="canon-capture-exercise-", ignore_cleanup_errors=True) as temporary:
        temp = Path(temporary).resolve()
        write_pages(temp, face)
        product = scenario_a(temp, browser)
        scenario_b(temp, browser)
        scenario_c(temp, browser)
        scenario_d(temp, browser)
        scenario_e(temp, browser)
        scenario_f(temp, browser)
        scenario_g(temp, browser)
        scenario_h(temp, browser)
        scenario_i(temp, browser)
    return product


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", help="path to a Chrome, Edge, or other Chromium-based browser")
    parser.add_argument("--font", help="path to a font file for the throwaway pages")
    arguments = parser.parse_args(sys.argv[1:])
    try:
        product = exercise(arguments.browser, arguments.font)
    except Exception as exc:
        print(f"Canon capture exercise failed: {exc}", file=sys.stderr)
        return 1
    print(f"Canon capture exercise passed in {product}: {SCENARIOS} scenarios.")
    return 0
