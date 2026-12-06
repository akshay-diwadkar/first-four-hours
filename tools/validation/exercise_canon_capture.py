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
SCENARIOS = 5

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
    for name, text in (("a", PAGE_A), ("b", PAGE_B), ("c", PAGE_C)):
        (pages / f"{name}.html").write_text(text, encoding="utf-8", newline="\n")
    return pages


def entry_a(motions: list[dict[str, str]]) -> dict[str, Any]:
    return {"id": "a", "page": "pages/a.html", "width": 640, "height": 400, "states": ["alt"], "motions": motions, "pdf": True}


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
    return str(report["browser"])


def scenario_b(temp: Path, browser: str | None) -> None:
    pages = [
        {"id": "a", "page": "pages/a.html", "width": 640, "height": 400},
        {"id": "b", "page": "pages/b.html", "width": 640, "height": 400},
        {"id": "c", "page": "pages/c.html", "width": 640, "height": 400},
    ]
    out = temp / "out-b"
    code, envelope = run_capture(write_spec(temp, "b", pages), out, browser)
    lines = problem_lines(envelope)
    require(code == 3 and envelope.get("status") == "blocked", f"B: exit {code}, status {envelope.get('status')!r}")
    b_lines = [line for line in lines if line.startswith("b: ")]
    require(len(b_lines) == 1 and "Fallback \u2192 face" in b_lines[0] and "fallback face" in b_lines[0], f"B: b's lines are {b_lines}")
    require(len([line for line in lines if line.startswith("c: ")]) == 1, f"B: c's lines are {lines}")
    require(not [line for line in lines if line.startswith("a:")], f"B: a has a line in {lines}")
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
    code, envelope = run_capture(write_spec(temp, "d", [entry_a(motions)]), out, browser)
    require(code == 3 and envelope.get("status") == "blocked", f"D: exit {code}, status {envelope.get('status')!r}")
    wanted = "a: motion ghost matches no running animation named ghost"
    require(wanted in problem_lines(envelope), f"D: lines are {problem_lines(envelope)}")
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
