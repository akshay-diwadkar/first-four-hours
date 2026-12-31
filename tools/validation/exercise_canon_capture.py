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
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
# Its script takes names that capture's own scripts use.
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
svg{position:absolute;left:40px;top:1000px}
text{font-size:8px;transform:rotate(5deg)}
input{position:absolute;left:40px;top:1100px;width:200px;height:40px;border:1px solid #000;background:#fff;font:24px "Exercise Face"}
input::placeholder{color:#000}
</style></head>
<body><p>Capture exercise</p><div id="red"></div><div id="blue"></div>
<svg viewBox="0 0 100 20" width="300" height="60"><text x="5" y="13">Turned</text></svg><input placeholder="Name">
<script>
const Map = 0, Set = 0, Math = 0, Object = 0, Array = 0, Promise = 0, CSSStyleSheet = 0, Blob = 0, Uint8Array = 0,
  createImageBitmap = 0, getComputedStyle = 0, requestAnimationFrame = 0, HTMLSlotElement = 0;
</script></body></html>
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
# Sound twins of what the next page does wrong: scaled, turned, shaped, zoomed, typed, filled, outlined and parked content.
PAGE_SOUND = defect_page("sound", """#grown{width:200px;height:24px;margin:8px 40px 24px;overflow:hidden;white-space:nowrap;
transform:scale(1.5);transform-origin:left top}
#leaning{width:300px;margin:16px 40px;overflow:hidden;transform:rotate(-3deg)}
#slant{height:90px;padding-top:42px;box-sizing:border-box;clip-path:polygon(0 0,100% 0,100% calc(100% - 40px),0 calc(100% - 20px))}
#framed{clip-path:inset(0 calc(50% - 150px));text-align:center}
#field{width:190px;font:18px "Exercise Face"}
#field::placeholder{font-size:12px}
#send{width:160px;padding:0;border:1px solid #333;font:16px "Exercise Face";letter-spacing:-1px}
#grad::after{content:"Gradient words";background:linear-gradient(90deg,#000,#333);-webkit-background-clip:text;color:transparent}
#drawer{position:fixed;top:0;right:0;width:200px;height:400px;background:#ddd;transform:translateX(100%)}
#sheet{position:fixed;left:0;bottom:0;width:640px;height:80px;background:#ddd;transform:translateY(100%)}
.window{position:absolute;left:330px;width:300px;overflow:hidden}
.track{display:flex}
.track>div{flex:0 0 300px}""", """<div id="grown">Scaled words that still fit</div>
<div id="leaning"><div>A short first line</div><div>and a second one</div></div>
<section id="slant"><div style="margin:0 40px">Above the slanted edge</div></section>
<div id="framed">Centred words</div>
<div style="zoom:1.5;margin:8px 40px"><div style="font-size:32px;line-height:0.8;overflow:hidden">HEADLINE</div>
<div style="color:#949494">Grey words under zoom</div></div>
<p><input id="field" placeholder="Search the archive by name"> <input id="send" type="submit" value="Send the monthly report"></p>
<p id="grad"></p>
<p style="color:#fff;-webkit-text-stroke:2px #111">White words with a dark edge</p>
<div id="drawer">A closed drawer</div>
<div id="sheet">A closed bottom sheet</div>
<span style="position:absolute;left:-9999px">Off the left edge</span>
<div style="text-indent:-9999px;height:20px">An indented label</div>
<div style="width:250px;margin-left:-250px">A collapsed sidebar</div>
<div class="window" style="top:8px"><div class="track" style="transform:translateX(0)"><div>Slide one</div><div>Slide two</div>
<div>Slide three</div></div></div>
<div class="window" style="top:40px"><div class="track" style="transform:translateX(-100%)"><div>Slide one</div><div>Slide two</div>
<div>Slide three</div></div></div>
<div style="margin:8px 0;padding:8px 40px;background:#fff;color:#222;filter:invert(1)">Dark words in an inverted wrapper</div>""")
PAGE_LOST = defect_page("lost", """body{height:1000px}
.row{position:absolute;left:40px;width:560px}
#closed{position:fixed;left:0;bottom:0;width:640px;height:80px;color:#111;transform:translateY(100%)}
.bar{position:fixed;height:24px;background:#222;color:#fff;white-space:nowrap}
.bar span,.bar a{display:inline-block}
#spaced{width:150px;font:16px "Exercise Face"}
#spaced::placeholder{letter-spacing:6px}
#gradp::after{content:"Pale gradient words";background:linear-gradient(90deg,#ccc,#ddd);-webkit-background-clip:text;
color:transparent}""", """<div class="bar" style="left:0;top:0;width:640px"><span style="width:660px">A visible entry</span><a id="link1">First</a>
<a id="link2" style="transform:translateY(-1px)">Second</a></div>
<div class="bar" style="left:50%;top:24px;width:800px;transform:translateX(-50%)"><a id="first-link" style="width:72px">Start</a><span
style="padding-left:16px">A middle entry</span></div>
<div class="row" style="top:70px"><div style="width:400px;height:60px;overflow:hidden;transform:scale(.5);transform-origin:left top">
<div id="halved" style="font-size:32px;white-space:nowrap">A long title that its small frame cuts off</div></div></div>
<div class="row" style="top:120px"><div style="width:200px;height:20px;overflow:hidden;transform:rotate(8deg);white-space:nowrap">
<div id="tilted">A turned line that runs past its box</div></div></div>
<section style="position:absolute;left:0;top:180px;width:640px;height:200px;
clip-path:polygon(0 0,100% 0,100% calc(100% - 150px),0 calc(100% - 150px))"><div id="below" style="margin-left:40px;padding-top:90px">A line
below the shape</div></section>
<div id="closed"><div style="padding:8px 40px">A dark line of the closed sheet, as long as any line<br>Another dark line of the sheet,
as long as the first one</div></div>
<div class="row" id="under-sheet" style="top:408px;color:#ccc">Pale words over it</div>
<div class="row" style="top:460px"><div style="zoom:1.5"><div id="zoomed" style="height:14px;font-size:32px;overflow:hidden">HEADLINE</div>
</div></div>
<div class="row" style="top:500px"><div style="width:160px;height:24px;overflow:hidden;white-space:nowrap"><span id="hollow"
style="color:transparent;-webkit-text-stroke:1px #111">A hollow title cut by its box</span></div></div>
<div class="row" style="top:540px;left:0;width:640px;height:24px"><div style="position:absolute;inset:0;overflow:hidden;display:flex">
<div style="flex:0 0 320px">Column one</div><div style="flex:0 0 320px">Column two</div><div id="third" style="flex:0 0 320px">Column
three</div></div></div>
<div class="row" style="top:580px"><input id="spaced" placeholder="Search by name"></div>
<div class="row" style="top:620px"><div style="position:absolute;color:transparent">Clear words under the pale ones</div>
<div id="over-clear" style="position:absolute;color:#ccc">Pale words over clear ones</div></div>
<div class="row" style="top:660px"><span id="outline" style="color:transparent;-webkit-text-stroke:1px #eee">A pale outline only</span></div>
<div class="row" style="top:700px"><div style="margin-left:60px;height:24px;filter:opacity(.25)">
<div id="filtered" style="position:absolute;left:0;top:0">Words faded by a filter</div></div></div>
<div class="row" style="top:740px"><div id="masked" class="under-mask" style="mask-image:linear-gradient(rgba(0,0,0,.2),rgba(0,0,0,.2))">Words under a
mask</div></div>
<div class="row" style="top:780px;background:#fff;filter:invert(1)"><div id="inverted" style="color:#ddd">Pale once inverted</div></div>
<div class="row" style="top:820px"><div id="gradp"></div></div>
<div style="position:fixed;left:40px;top:340px;width:0;height:0"><span id="zero" style="white-space:nowrap;color:#ccc">Pale words from
a box of no size</span></div>
<div class="row" style="top:900px;left:0;width:300px;overflow:hidden"><div style="display:flex;transform:translateX(-100%)">
<div style="flex:0 0 300px">First slide</div><div id="second" style="flex:0 0 300px;color:#ccc">Second slide words</div></div></div>""")
SLIDES = "<div>Slide one</div><div>Slide two</div><div>Slide three</div>"
GROUP = "<div>" + "<div>Item</div>" * 5 + "</div>"
# A row that has finished rising, whose last card the page's edge cuts: its label shows and its number is lost.
CARD_CSS = """@keyframes rise{from{transform:translateY(20px)}to{transform:translateY(0)}}
.cards{display:flex;gap:10px;line-height:20px;white-space:nowrap;animation:rise 400ms linear both}
.cards>div{display:flex;flex:0 0 240px;justify-content:space-between;background:#222;color:#fff}"""
CARDS = """<div class="cards"><div><span>Alpha</span><span>10</span></div><div><span>Beta</span><span>20</span></div>
<div id="last-card" class="h"><span>Gamma</span><span id="sum" class="i">30</span></div></div>"""
WORDS = '<div class="words"><div>One</div><div>Two</div><div>Three</div></div>'
# Slides and ticker groups wait in moved rows and labels are indented away; what else lies past an edge is lost.
PAGE_ROWS = defect_page("rows", CARD_CSS + """
body{overflow-x:hidden;padding-top:20px;line-height:20px}
.track>.words{display:flex;flex:0 0 480px}
.words>div{flex:0 0 160px}
.r{position:relative;height:20px;white-space:nowrap}
.track{display:flex}
.track>div{flex:0 0 640px}
.six>div{flex:0 0 200px;box-sizing:border-box}
.ticker>div{display:flex;flex:0 0 800px}
.ticker>div>div{flex:0 0 160px}
.bar{left:0;width:640px;height:20px;background:#eee;white-space:nowrap;transform:translateZ(0)}
.bar span,.bar a{display:inline-block}
.label{display:block;width:120px;height:20px;margin:0 0 0 40px;padding:0;border:0;overflow:hidden;font:inherit}""", f"""<div class="bar" style="position:fixed;top:0"><span style="width:660px">Home</span><a id="fixed-link" class="a">Last</a></div>
<div class="r"><div class="track" style="transform:translateX(0)">{SLIDES}</div></div>
<div class="r"><div class="track" style="transform:translateX(-100%)">{SLIDES}</div></div>
<div class="r"><div class="track six" style="translate:-170px"><div>One</div><div>Two</div><div>Three</div><div>Four</div>
<div style="padding-left:60px">Five</div><div>Six</div></div></div>
<div class="r"><div class="track" style="position:absolute;left:0;top:0;width:640px;transform:translateX(0)">{SLIDES}</div></div>
<div class="r"><div class="track ticker" style="transform:translateX(0)">{GROUP}{GROUP}</div></div>
<div class="label" style="text-indent:-9999px">A first label</div>
<div class="label" style="text-indent:-999px;white-space:nowrap">Menu <span>and more</span></div>
<div class="label" style="text-indent:100%;white-space:nowrap">A third label</div>
<div class="label"><div style="text-indent:-9999px">A fourth label</div></div>
<button class="label" style="text-indent:-9999px;white-space:nowrap">A button label</button>
<input class="label" type="submit" value="Send it" style="text-indent:100%">
<div class="bar" style="position:sticky;top:20px"><span style="width:660px">Docs</span><a id="sticky-link" class="b">End</a></div>
<div class="r"><div class="track"><div>First</div><div id="plain" class="c">Second</div></div></div>
<section style="height:20px;transform:translateY(0)"><div style="display:flex;width:900px"><div style="flex:0 0 640px">Column
one</div><div id="column" class="d" style="flex:0 0 640px">Column two</div></div></section>
<div class="r"><div class="track six" style="transform:translateX(-20px)"><div id="cut" class="e">Cut words</div></div></div>
<div id="ended" class="label f" style="text-indent:20px;white-space:nowrap">A line whose last words are lost</div>
<div class="r"><div id="veiled" class="g" style="position:absolute;left:40px;top:0;mask-image:linear-gradient(transparent,transparent)">Veiled
words</div><div style="position:absolute;left:40px;top:0;font-size:20px">Plain words printed over them</div></div>
{CARDS}
<div style="display:flex;transform:translateX(0)"><div style="flex:0 0 100px">Side</div>
<div style="display:grid;flex:0 0 900px;grid-template-columns:450px 450px"><div>Left</div>
<div id="second-column" class="j" style="padding-left:100px">Right</div></div></div>
<section style="transform:translateY(0)"><div>A title</div>
<div id="aside" class="k" style="width:620px;margin-left:200px;text-align:right">Far words</div></section>
<div class="r"><div class="track" style="transform:translateX(0)">{WORDS}{WORDS}{WORDS}</div></div>""")
# In print only: a fixed dark ground behind two sections and a fixed band over the foot of each page.
PAGE_GROUND = defect_page("ground", CARD_CSS + """
@page{size:640px 400px;margin:0}
@media screen{.print{display:none}}
#dusk{position:fixed;inset:0;z-index:-1;background:#222}
#foot{position:fixed;left:0;right:0;bottom:0;height:40px;background:#036}
section p{color:#fff}""", f"""<div class="print"><div id="dusk"></div>
<section><p id="dark1" class="a" style="color:#111">Dark words on the first page</p><p>White words on the first page</p>
{CARDS}</section>
<section style="break-before:page"><p id="dark2" class="b" style="color:#111">Dark words on the second page</p>
<p>White words on the second page</p>
<div id="veiled" class="c" style="position:absolute;left:40px;margin-top:290px;mask-image:linear-gradient(transparent,transparent)">Veiled
words</div></section>
<div id="foot"></div></div>""")


def print_page(title: str, css: str, body: str) -> str:
    """A page that shows its content in print only, on a plain first page, a `broad` named page, and ordinary ones."""
    return defect_page(title, f"""{css}
@page :first{{margin:0}}
@page broad{{size:A5 landscape;margin:0 20px}}
@media screen{{.print{{display:none}}}}
.broad{{page:broad}}
.lines{{line-height:21px}}""", f'<div class="print">\n{body}\n</div>')


def text_lines(count: int) -> str:
    return "".join(f"<div>Line {number} of the text</div>" for number in range(1, count + 1))


def long_text(count: int) -> str:
    return "<br>".join(f"Line {number} of one long text" for number in range(1, count + 1))


def named_lines(part: str, count: int, tag: str = "div") -> str:
    """Lines that are each an element with an id and a class of its own, so that no two entries group."""
    cell = ("<tr>", "</tr>") if tag == "td" else ("", "")
    return "".join(f'{cell[0]}<{tag} id="{part}{number}" class="{part}{number}">Line {number} of the text</{tag}>{cell[1]}'
                   for number in range(1, count + 1))


def slip(part: str, height: int, count: int, room: int, *bars: str) -> str:
    """A list that fills its frame and scrolls, under boxes as wide as it."""
    spacer = f'<div style="height:{room}px"></div>' if room else ""
    boxes = "".join(f'<div class="bar" style="{bar}"></div>' for bar in bars)
    return f'<div class="frame" style="height:{height}px"><div class="list">{named_lines(part, count)}{spacer}</div>{boxes}</div>'


def boxed(style: str) -> str:
    return f'<div class="bar" style="{style}"></div>'


def listed(rows: str, boxes: str, style: str = "", ident: str = "") -> str:
    """A frame whose list of 20 px rows scrolls, under boxes of any place and size."""
    named = f' id="{ident}"' if ident else ""
    return f'<div class="frame" style="height:160px"><div class="list"{named} style="{style}">{rows}</div>{boxes}</div>'


def stuck(style: str, inner: str = "") -> str:
    """A box that sticks in its list."""
    return f'<div style="position:sticky;{style}">{inner}</div>'


def footing(part: str, bar: str) -> str:
    """Twelve rows, 40 px of room, and a bar that sticks at the foot of their list."""
    return named_lines(part, 12) + '<div style="height:40px"></div>' + bar


PAINT = "background:#222"
FOOT_STUCK = stuck(f"bottom:0;height:20px;{PAINT}")
HEAD_STUCK = stuck(f"top:0;height:20px;{PAINT}")
WRAPPED_STUCK = stuck(f"top:0;height:40px;{PAINT}")


def placed_lines(part: str) -> str:
    """Lines named as `named_lines` names them, each positioned where its row would lie."""
    lines = "".join(f'<div id="{part}{number}" class="{part}{number}" style="position:absolute;top:{20 * number - 20}px">'
                    f"Line {number} of the text</div>" for number in range(1, 13))
    return f'<div style="position:relative;height:240px">{lines}</div>'


PAGE_LEAF = print_page("leaf", """@page{size:640px 400px;margin:48px}
#foot{position:fixed;left:0;right:0;bottom:0;height:30px;line-height:30px;background:#222;color:#fff}
table{width:400px;border-collapse:collapse}
td{padding:0;height:24px}
tfoot td{height:40px}""", f"""<div id="foot">A footer label</div>
<div style="width:640px;height:200px;break-after:page;background:#eee">A cover</div>
<div class="lines">{text_lines(13)}</div>
<div class="broad"><div style="width:740px;background:#ddd">A block on a broad page</div></div>
<table><tbody>{"".join(f"<tr><td>Row {number}</td></tr>" for number in range(1, 31))}</tbody>
<tfoot><tr><td>The foot of the table</td></tr></tfoot></table>""")
PAGE_SHEET = print_page("sheet", """@page{margin:48px}
@page{size:640px 400px}
#band{position:fixed;left:0;right:0;bottom:0;height:30px;background:#222}
#tab{position:fixed;left:470px;top:calc(100% + 4px);width:70px;height:20px;background:#222}
.leaf{break-after:page}""", f"""<div id="band"></div><div id="tab"></div>
<div id="cover" style="width:700px;height:200px;break-after:page;background:#eee"></div>
<div class="leaf"><div id="six" style="width:600px;height:20px;background:#ccc"></div></div>
<div class="broad"><div id="wider" style="width:780px;height:20px;background:#ccc"></div></div>
<div class="lines leaf">{text_lines(13)}<div id="last">The last line of the section</div></div>
<div class="lines leaf" id="long">{long_text(30)}</div>
<div class="lines"><div id="opening" style="padding-left:460px">Opening</div>{text_lines(3)}</div>""")


SLIPS_CSS = """body{line-height:20px}
.frame{position:relative;width:300px;height:60px;margin:8px 40px;overflow:hidden}
.column{position:absolute;left:0;top:0}
.list{height:100%;overflow-y:auto}
.aside>div{position:sticky;left:0}
.bar{position:absolute;left:0;right:0;bottom:0;height:20px;background:#222}"""
PAGE_SLIPS = defect_page("slips", SLIPS_CSS, """<div class="frame"><div class="column"><div>One</div><div>Two</div><div>Three</div><div id="fourth" class="a">Four</div></div></div>
<div class="frame"><div style="transform:translateY(0)"><div>One</div><div>Two</div><div>Three</div><div>Four</div></div></div>
<div class="frame"><div style="position:absolute;top:100%">A caption waiting below its frame</div></div>
<div class="frame"><div class="list"><div>One</div><div>Two</div><div>Three</div><div>Four</div><div style="height:20px"></div></div>
<div class="bar"></div></div>
<div class="frame"><div class="list"><div>One</div><div>Two</div><div id="third" class="b">Three</div><div style="height:10px"></div></div>
<div class="bar"></div></div>
<svg width="300" height="200" style="display:block;margin:0 40px" fill="#888">
<text id="small" class="c" x="30" y="190" font-size="12" transform="rotate(-90 30 190)">Turned label</text>
<text id="middle" class="d" x="80" y="190" font-size="22" transform="rotate(-90 80 190)">Turned label</text></svg>
<svg width="100" height="200" viewBox="0 0 50 100" style="display:block;margin:0 40px" fill="#888">
<text x="20" y="90" font-size="12" transform="rotate(-90 20 90)">Doubled</text></svg>"""
                         # A stray box, a tall card and a box as far from the edge as it is high, then a composer and stacked bars.
                         + slip("t", 160, 12, 0, "top:60px;bottom:auto") + slip("u", 200, 14, 0, "top:60px;bottom:auto;height:80px")
                         + slip("v", 160, 12, 60, "bottom:20px") + slip("w", 156, 12, 60, "bottom:16px")
                         + slip("x", 180, 12, 80, "height:40px", "bottom:40px;height:40px")
                         # A stray box over rows that move with their list, or beside it, is no nearer an edge for them.
                         + listed(placed_lines("y"), boxed("top:60px;bottom:auto"))
                         + listed(f'<div class="aside">{named_lines("z", 12)}</div>', boxed("top:60px;bottom:auto"))
                         + listed(named_lines("m", 12), "".join(boxed(f"right:auto;width:100px;top:{20 * number}px;bottom:auto")
                                                                for number in range(8)) + boxed("top:60px;bottom:auto"),
                                  "margin-left:120px")
                         # A bar that rests at the foot of its list holds the box above it there.
                         + listed(named_lines("o", 12) + '<div style="height:20px"></div>'
                                  '<div style="position:sticky;bottom:0;height:20px;background:#222"></div>', boxed("bottom:20px"))
                         # A bar holds with no height or no paint of its own, where what moves with it paints.
                         + listed(footing("e", stuck("bottom:0;height:0", boxed(PAINT))), boxed("bottom:20px"))
                         + listed(footing("f", stuck("bottom:0;height:20px", f'<div style="position:absolute;inset:0;{PAINT}"></div>')),
                                  boxed("bottom:20px"))
                         # A heading its wrapper takes away, and one that holds: no scroll shows the rows under either.
                         + listed(f"<header>{WRAPPED_STUCK}</header>" + named_lines("g", 12), boxed("top:40px;bottom:auto;height:40px"))
                         + listed(WRAPPED_STUCK + named_lines("h", 12), boxed("top:40px;bottom:auto;height:40px"))
                         # A sum that rests at its natural place leaves the edge as soon as the list scrolls.
                         + listed(f"<section>{named_lines('i', 7)}{FOOT_STUCK}</section>" + named_lines("ix", 12), boxed("bottom:20px"))
                         + listed(footing("j", stuck("bottom:0;height:20px", f'<div style="height:20px;{PAINT}"></div>')),
                                  boxed("bottom:20px"))
                         # A heading at its natural place leaves the head as the list scrolls back; one scrolled past it stays.
                         + listed(f"<section>{named_lines('k', 3)}</section><section>{HEAD_STUCK}{named_lines('l', 12)}</section>",
                                  boxed("top:20px;bottom:auto"), ident="headed")
                         + listed(HEAD_STUCK + '<div style="height:60px"></div>' + named_lines("n", 12),
                                  boxed("top:20px;bottom:auto"), ident="topped")
                         + '<script>for (const id of ["headed", "topped"]) document.getElementById(id).scrollTop = 60;</script>'
                         # Bars that an outer box scrolls, with the list, stand by each other.
                         + '<div class="frame" style="height:160px;overflow-y:auto"><div class="list">' + named_lines("q", 12)
                         + '<div style="height:60px"></div></div>' + boxed("top:140px;bottom:auto") + boxed("top:120px;bottom:auto")
                         + '<div style="height:200px"></div></div>'
                         # A bar rests inside its list's padding.
                         + listed(footing("r", FOOT_STUCK), boxed("bottom:30px"), "box-sizing:border-box;padding:10px")
                         # A box without paint or words fills no gap.
                         + listed(named_lines("s", 12), boxed("height:80px;background:none") + boxed("top:60px;bottom:auto"))
                         # Hundreds of boxes, one below the other, under a docked bar.
                         + listed(named_lines("p", 12) + '<div style="height:60px"></div>',
                                  boxed("") + "".join(boxed(f"top:{160 + 20 * number}px;bottom:auto") for number in range(700))))
def mained(rows: str, boxes: str, after: str = "") -> str:
    """A frame whose list fills a box that scrolls it, under boxes outside both."""
    return (f'<div class="frame" style="height:160px"><div style="position:relative;height:160px;overflow-y:auto">'
            f'<div class="list">{rows}</div>{after}<div style="height:200px"></div></div>{boxes}</div>')


def scroll_box(height: int, boxes: str) -> str:
    """An unpainted box at the foot of its frame that scrolls boxes of its own."""
    return (f'<div style="position:absolute;left:0;right:0;bottom:0;height:{height}px;overflow-y:auto">{boxes}'
            '<div style="height:200px"></div></div>')


# A sticky bar rests where its list scrolled would have it, however its offsets are declared; only the covered line's list,
# and a box that does not scroll that list, ask for it to be held.
PINNED_STUCK = f'<div style="position:sticky;height:20px;{PAINT};bottom:0!important;transition:bottom 1s!important"></div>'
PAGE_PINNED = defect_page("pinned", SLIPS_CSS + """
@layer kept{.layered{position:sticky!important;bottom:0!important}#tailed::after{bottom:0!important}}
.layered{height:20px;background:#222}
.layered[style],:root:has(> head > style ~ style) .layered{background:none}
#tailed::after{content:"";display:block;position:sticky;height:20px;background:#222}""",
                          listed(footing("a", PINNED_STUCK), boxed("bottom:20px"))
                          + listed(footing("b", '<div class="layered"></div>'), boxed("bottom:20px"))
                          + listed(footing("c", ""), boxed("bottom:20px"), ident="tailed")
                          + listed(f"<section>{named_lines('d', 7)}{PINNED_STUCK}</section>" + named_lines("dx", 12),
                                   boxed("bottom:20px"))
                          + mained(footing("e", FOOT_STUCK), boxed("bottom:20px"))
                          + mained(named_lines("f", 12) + '<div style="height:60px"></div>', boxed("bottom:20px"),
                                   boxed("top:140px;bottom:auto"))
                          + mained(footing("g", FOOT_STUCK), boxed("top:60px;bottom:auto"))
                          + mained(f"<section>{named_lines('h', 7)}{FOOT_STUCK}</section>" + named_lines("hx", 12),
                                   boxed("bottom:20px"))
                          + mained(named_lines("i", 12) + '<div style="height:60px"></div>', boxed("bottom:20px"),
                                   stuck("bottom:0;height:20px", f'<div style="height:20px;{PAINT}"></div>'))
                          # The box that moves the covering box asks for nothing; one that scrolls by itself does.
                          + listed(named_lines("j", 12) + '<div style="height:60px"></div>',
                                   scroll_box(80, boxed("top:60px;bottom:auto") + boxed("top:40px;bottom:auto")))
                          + listed(named_lines("k", 12) + '<div style="height:40px"></div>',
                                   boxed("bottom:20px") + scroll_box(20, boxed("top:0;bottom:auto"))))
PAGE_APP = defect_page("app", """body{line-height:20px}
.list{height:100vh;box-sizing:border-box;padding-bottom:40px;overflow-y:auto}
#bar{position:fixed;left:0;bottom:0;width:640px;height:40px;background:#222}
#card{position:fixed;left:0;top:200px;width:640px;height:20px;background:#222}""", '<div class="list">'
                       + "".join(f'<div id="row{number}" class="row{number}">Line {number} of the list</div>' for number in range(1, 31))
                       + '<div id="bar"></div></div><div id="card"></div>')


def paper_page(title: str, css: str, body: str) -> str:
    """A page of 20 px lines on 640x400 sheets that shows its content in print only."""
    return defect_page(title, f"""body{{line-height:20px}}
@page{{size:640px 400px;margin:0}}
@media screen{{.print{{display:none}}}}
table{{width:300px;border-collapse:collapse}}
td,th{{padding:0;height:20px}}
{css}""", f'<div class="print">\n{body}\n</div>')


def table_of(head: int, rows: str, foot: int = 0) -> str:
    parts = f'<thead><tr><th style="height:{head}px"></th></tr></thead>' if head else ""
    parts += f"<tbody>{rows}</tbody>"
    parts += f'<tfoot><tr><td style="height:{foot}px"></td></tr></tfoot>' if foot else ""
    return f"<table>{parts}</table>"


def titled(height: int, down: int) -> str:
    return f'<div style="height:{height}px;box-sizing:border-box;padding-top:{down}px">The words of a title</div>'


def part_of(body: str) -> str:
    return f'<section style="break-before:page">{body}</section>'


def spaced(height: int, body: str) -> str:
    return f'<div style="height:{height}px"></div>{body}'


def worded(words: str, height: int, align: str, tag: str) -> str:
    """A head or foot row with words at the top or bottom of its one cell."""
    return (f'<tr><{tag} style="height:{height}px;vertical-align:{align}">'
            f'<div id="{words}" class="{words}">Column words</div></{tag}></tr>')


def headed(words: str, height: int, align: str, rows: str) -> str:
    return f"<table><thead>{worded(words, height, align, 'th')}</thead><tbody>{rows}</tbody></table>"


def footed(words: str, align: str, rows: str) -> str:
    return f"<table><tbody>{rows}</tbody><tfoot>{worded(words, 44, align, 'td')}</tfoot></table>"


def sections(part: str, head: int) -> str:
    """One cell of three sections of three lines, the second and third each on a new page, under an empty head."""
    lines = [f'<div id="{part}{number}" class="{part}{number}">Line {number} of the text</div>' for number in range(1, 10)]
    turned = '<div style="break-before:page">'
    return table_of(head, f'<tr><td>{"".join(lines[:3])}{turned}{"".join(lines[3:6])}</div>'
                          f'{turned}{"".join(lines[6:])}</div></td></tr>')


TOP_BAR = "#head{position:fixed;left:0;right:0;top:0;height:40px;background:#222}"
PAGE_RUNS = paper_page("runs", TOP_BAR, '<div id="head"></div>' + titled(110, 60) + named_lines("a", 40)
                       + part_of(titled(60, 40) + named_lines("b", 14) + '<svg width="300" height="200" style="display:block">'
                                 '<rect width="300" height="200" fill="#ddd"/></svg><div>A caption</div>')
                       + part_of('<div style="padding-top:50px;-webkit-box-decoration-break:clone;box-decoration-break:clone">'
                                 + named_lines("c", 30) + "</div>")
                       + part_of(table_of(50, named_lines("row", 20, "td")) + named_lines("d", 30))
                       + part_of(table_of(101, named_lines("e", 20, "td")))
                       + part_of(titled(60, 40) + named_lines("f", 15)
                                 + '<h3 id="heading" class="h" style="font-size:16px;font-weight:400;margin:0;break-after:avoid">A heading</h3>'
                                 '<p style="margin:0"><span id="span1" class="g">The first line</span><br><span>The second line</span>'
                                 '<br><span>The third line</span></p>')
                       + part_of(spaced(61, named_lines("j", 40)))
                       + part_of(sections("k", 50))
                       + part_of(spaced(40, sections("n", 20)))
                       + part_of(spaced(60, headed("words1", 44, "top", named_lines("o", 20, "td"))))
                       + part_of(spaced(60, headed("words2", 64, "bottom", named_lines("p", 20, "td")))))
PAGE_WRAP = paper_page("wrap", "@page{size:640px 400px;margin:48px}\n@page :first{margin:0}\n" + TOP_BAR,
                       '<div id="head"></div>' + titled(100, 60) + '<div id="long" class="a" style="white-space:pre-line">'
                       + "\n".join(f"Line {number} of one long text" for number in range(1, 26)) + "</div>")
PAGE_FEET = paper_page("feet", """#foot{position:fixed;left:0;right:0;bottom:0;height:40px;background:#036;color:#fff}
#foot div{position:absolute;left:40px;top:10px}""", '<div id="foot"><div>A footer label</div></div>'
                       + table_of(0, '<tr><td style="height:22px">The first row</td></tr>' + named_lines("row", 40, "td"), foot=44)
                       + part_of(footed("foot1", "bottom", named_lines("q", 20, "td")))
                       + part_of(footed("foot2", "top", named_lines("r", 20, "td")))
                       + part_of(footed("foot3", "top", f'<tr><td>{named_lines("s", 25)}</td></tr>')))
PAGE_BEHIND = paper_page("behind", "#back{position:fixed;left:0;top:0;width:640px;height:40px;background:#222;z-index:-1}",
                         '<div id="back"></div>' + table_of(44, named_lines("row", 40, "td")))
PAGE_BAND = paper_page("band", "@page{size:640px 400px;margin:48px}\n@page :first{margin:0}", '<div style="height:100vh;background:#eee">'
                       '</div><div id="pale1" class="a" style="color:#ccc">A first pale line</div>'
                       '<div id="pale2" class="b" style="margin-top:100px;color:#ccc">A second pale line</div>')
# A page that ends part of a px below a whole one.
PAGE_SNUG = paper_page("snug", "@page{size:640px 400.3px;margin:0}\n" + TOP_BAR,
                       '<div id="head"></div>' + spaced(61, named_lines("a", 25)))
# A head first printed on page one, judged on the pages of the later area.
PAGE_LATER = paper_page("later", "@page{size:640px 400px;margin:48px}\n@page :first{margin:0}\n" + TOP_BAR,
                        '<div id="head"></div>' + spaced(60, headed("words1", 44, "top", named_lines("row", 40, "td"))))
# A header set in the page margin, which prints at the foot of the page before.
RISE_BAR = "#rise{position:fixed;left:0;right:0;top:-40px;height:60px;background:#222}"
PAGE_RISE = paper_page("rise", "@page{size:640px 400px;margin:50px 0}\n" + RISE_BAR,
                       '<div id="rise"></div>' + named_lines("a", 5) + part_of(named_lines("b", 45)))
# A list taller than the screen: a fixed bar stands at the foot of what the screen shows of it.
PAGE_DEEP = defect_page("deep", """body{line-height:20px}
.list{height:500px;overflow-y:auto}
#bar{position:fixed;left:0;bottom:0;width:640px;height:120px;background:#222}""", '<div class="list">' + named_lines("a", 30)
                        + '<div style="height:200px"></div></div><div id="bar"></div>')
# Lines of `normal` height that add room below their glyphs.
PAGE_GAP = paper_page("gap", TOP_BAR + '\n@font-face{font-family:"Exercise Gap";src:url("face.ttf");ascent-override:80%;'
                      'descent-override:20%;line-gap-override:25%}\n.gap{font-family:"Exercise Gap";line-height:normal}',
                      '<div id="head"></div>' + spaced(61, '<div class="gap">' + "<br>".join(
                          f'<span id="a{number}" class="a{number}">Line {number} of the text</span>' for number in range(1, 26))
                          + "</div>"))


def ending_page(title: str, css: str, body: str) -> str:
    """Sheets with room for twenty lines, under a header set in the page margin."""
    return paper_page(title, "@page{size:640px 500px;margin:50px 0}\n" + RISE_BAR + "\n" + css, '<div id="rise"></div>' + body)


def margined(count: int, margin: int) -> str:
    """Named lines, the last of them with a bottom margin."""
    return (named_lines("a", count - 1)
            + f'<div id="a{count}" class="a{count}" style="margin-bottom:{margin}px">Line {count} of the text</div>')


# What ends a document prints a further page only where Chrome gives it room.
PAGE_MARGIN = ending_page("margin", "", margined(40, 40))
PAGE_PADDED = ending_page("padded", "", f'<div style="padding-bottom:40px">{named_lines("a", 40)}</div>')
PAGE_EMPTIED = ending_page("emptied", "", margined(40, 40) + "<div></div>")
PAGE_ENDS = ending_page("ends", "body{margin-bottom:8px}\nsection{break-after:page}",
                        f"<section>{named_lines('a', 20)}</section><section>{named_lines('b', 20)}</section>")
PAGE_LEAST = ending_page("least", "@media print{body{min-height:100vh}}", margined(20, 100))


# Margins that a layer or a `style` attribute holds important end a document no differently.
PAGE_IMPOSED = ending_page("imposed", """@layer kept{.outer{margin-bottom:40px!important}.inner::after{margin-bottom:40px!important}}
.inner::after{content:"";display:block}""", f'<div class="outer"><div class="inner" style="margin-bottom:40px!important">'
                           f'{named_lines("a", 40)}</div></div>')


def undeclared(page: str) -> str:
    """The page without its doctype."""
    return page.replace("<!doctype html>\n", "", 1)


SCROLLING_BODY = "html,body{overflow:hidden}html{margin-top:44px}body{margin-bottom:40px}"
PAGE_QUIRKY = undeclared(ending_page("quirky", SCROLLING_BODY, margined(18, 200)))
PAGE_ROOTED = undeclared(ending_page("rooted", SCROLLING_BODY.replace("44px", "40px"), named_lines("a", 18)))


def grouped(head: str, style: str, rows: str) -> str:
    """A table with words in a head that has a style of its own."""
    return f'<table><thead style="{style}">{worded(head, 44, "top", "th")}</thead><tbody>{rows}</tbody></table>'


def tall_rows(part: str) -> str:
    """An empty 200 px row, an empty one on a new page, and five lines."""
    return ('<tr><td style="height:200px"></td></tr><tr style="break-before:page"><td style="height:60px"></td></tr>'
            + named_lines(part, 5, "td"))


# Heads and feet that print once: by their display, or by letting a break inside them.
PAGE_PARTS = paper_page("parts", TOP_BAR + "\n#foot{position:fixed;left:0;right:0;bottom:0;height:30px;background:#222}",
                        '<div id="head"></div><div id="foot"></div>'
                        + spaced(60, "<table><tbody>" + named_lines("a", 14, "td")
                                 + '<tr style="break-before:page"><td style="height:60px"></td></tr>' + named_lines("b", 4, "td")
                                 + '</tbody><tfoot style="display:table-row-group">' + worded("sum", 40, "bottom", "td")
                                 + "</tfoot></table>")
                        + part_of(spaced(60, grouped("top1", "break-inside:auto", tall_rows("c"))))
                        + part_of(spaced(60, grouped("top2", "display:table-row-group", tall_rows("d")))))
# A head that prints once keeps no room clear on the pages the table runs on to.
PAGE_GROUPED = paper_page("grouped", TOP_BAR, '<div id="head"></div>' + spaced(
    60, '<table><thead style="display:table-row-group"><tr><th style="height:44px"></th></tr></thead><tbody>'
    + named_lines("a", 30, "td") + "</tbody></table>"))


# Bars at the foot of the screen that no scroll position takes a page's last lines out from under.
FOOT_BAR = "position:fixed;left:0;bottom:0;width:640px;height:40px"
# A fixed ground under the whole page, which hides nothing.
UNDER_PAGE = '<div style="position:fixed;inset:0;z-index:-1;background:#eef"></div>'
PAGE_TAIL = defect_page("tail", f"""body{{padding-top:20px;line-height:20px}}
.frame{{position:fixed;inset:6px;border:2px solid #222}}
.bar{{{FOOT_BAR};background:#222}}
#sheet{{display:none;height:200px}}
html[data-capture-state=open] #sheet{{display:block}}""", f'{UNDER_PAGE}<div style="margin-left:40px">{named_lines("a", 30)}</div>'
                        '<div class="frame"></div><div class="bar" style="bottom:40px;background:rgba(34,34,34,.995)"></div>'
                        '<div class="bar"><div style="position:absolute;left:0;bottom:0;width:640px;height:400px;background:#222;'
                        'visibility:hidden"></div></div><div id="sheet" class="bar"></div>')
# A ground under the page, a list with a bar of its own, a texture over the whole screen, a small box over one line, a bar
# that blurs what it lets through, and a toolbar that sticks under that bar.
PAGE_FROST = defect_page("frost", SLIPS_CSS + f"""
body{{line-height:20px;text-align:right}}
.frame{{margin-top:0;margin-bottom:0}}
.tool{{position:sticky;bottom:0;background:#ddd}}
body::before{{content:"";position:fixed;inset:0;background:rgba(0,0,0,.02);z-index:2}}
.box{{position:fixed;right:0;bottom:200px;width:8px;height:20px;background:#222}}
#bar{{{FOOT_BAR};background:rgba(255,255,255,.8);backdrop-filter:blur(8px)}}""",
                         UNDER_PAGE + listed(named_lines("b", 12) + '<div style="height:40px"></div>', boxed(""))
                         + named_lines("a", 60) + '<div id="tool" class="tool">Tool words</div>'
                         '<div class="box"></div><div id="bar"></div>')
PAGE_RAIL = defect_page("rail", f"""body{{line-height:20px}}
section{{height:700px;margin-left:120px}}
.room{{height:680px}}
.held{{position:sticky;bottom:0}}
#mid{{margin-left:20px}}
#under{{position:fixed;left:120px;bottom:10px}}
#rail{{position:fixed;left:0;top:0;bottom:0;width:100px;background:#222}}
#bar{{{FOOT_BAR};background:#222}}""", '<section><div class="room"></div><div id="early" class="held early">An early tool</div></section>'
                        '<div id="mid" class="mid">Middle words</div>'
                        '<section><div class="room"></div><div id="tool" class="held tool">A late tool</div></section>'
                        '<div id="under" class="under">Words under the bar</div><div id="rail"></div><div id="bar"></div>')
# A page that cannot scroll, though it has more below, around a list that does.
PAGE_LOCKED = defect_page("locked", f"""html{{overflow:hidden}}
body{{line-height:20px}}
.list{{height:100vh;box-sizing:border-box;padding-bottom:40px;overflow-y:auto}}
#low{{position:absolute;left:320px;top:370px}}
#far{{position:absolute;top:800px;width:1px;height:1px}}
#bar{{{FOOT_BAR};background:#222}}""", f'<div class="list">{named_lines("a", 30)}</div>'
                          '<div id="low">Low words</div><div id="far"></div><div id="bar"></div>')
# A head and a foot that are pseudo-elements of one element.
PAGE_CREST = paper_page("crest", """#crest::before,#crest::after{content:"";position:fixed;left:0;width:640px;height:40px;background:#222}
#crest::before{top:0}
#crest::after{bottom:0}""", named_lines("a", 40) + '<div id="crest"></div>')
# A texture, a tint, and an empty canvas over a bar that all but hides, and a picture over one line: none of the faint ones
# is what hides a row.
PAGE_GRAIN = defect_page("grain", f"""body{{position:relative;line-height:20px}}
#photo{{position:absolute;left:0;top:360px;width:640px;height:20px;background:linear-gradient(#222,#333)}}
#wash{{position:absolute;inset:0;background:linear-gradient(transparent,rgba(120,90,255,.04))}}
#bar{{{FOOT_BAR};background:rgba(34,34,34,.995);z-index:1}}
body::after{{content:"";position:fixed;inset:0;background:radial-gradient(transparent,rgba(0,0,0,.08));z-index:2}}
#dust{{position:fixed;left:0;top:0;width:640px;height:400px;z-index:3}}""", named_lines("a", 40)
                         + '<div id="photo"></div><div id="wash"></div><div id="bar"></div><canvas id="dust"></canvas>')
# A wash over the whole screen, as the next two pages have it.
VEIL_OVER = 'body::before{content:"";position:fixed;inset:0;background:rgba(0,0,0,.02);z-index:2}'
# Fixed bars in a zoomed page, one of them zoomed again.
PAGE_ZOOMED = defect_page("zoomed", f"""html{{zoom:1.25}}
body{{padding-top:40px;line-height:20px}}
{VEIL_OVER}
{TOP_BAR}
#bar{{{FOOT_BAR};width:100%;background:#222;zoom:1.2}}""", named_lines("a", 40) + '<div id="head"></div><div id="bar"></div>')
# Boxes that blur what lies behind them: over a line, under one that holds its badge by the blur, and over the page's end.
PAGE_GLASS = defect_page("glass", f"""body{{line-height:20px}}
#veil{{position:absolute;inset:0;backdrop-filter:blur(4px)}}
#card{{height:20px;background:rgba(200,220,255,.5);backdrop-filter:blur(4px)}}
#badge{{position:absolute;right:8px;top:0}}
#bar{{{FOOT_BAR}}}
#bar::before{{content:"";position:absolute;inset:0;background:rgba(255,255,255,.9);backdrop-filter:blur(8px)}}""",
                         named_lines("a", 30) + '<div style="position:relative"><div id="low" class="low">Low words</div>'
                         '<div id="veil"></div></div><div id="card"><div id="label" class="label">Label words</div>'
                         '<div id="badge" class="badge">Badge words</div></div><div id="bar"></div>')
# A list's own box at its foot, which scrolling the list clears, over a row that a fixed bar there never leaves.
PAGE_FOOT = defect_page("foot", """body{line-height:20px}
.frame{position:relative;height:400px}
.list{height:400px;overflow-y:auto}
.box{position:absolute;left:0;right:0;bottom:0;height:20px;background:#222;z-index:1}
#nav{position:fixed;left:0;bottom:0;width:640px;height:60px;background:#222;z-index:2}""",
                        f'<div class="frame"><div class="list">{named_lines("r", 22)}</div><div class="box"></div></div>'
                        '<div id="nav"></div>')
# A tall screen with thousands of texts under a fixed layer.
PAGE_DENSE = defect_page("dense", f"""body{{line-height:20px}}
{VEIL_OVER}
.cell{{display:inline-block;width:70px}}
#bar{{{FOOT_BAR};background:#222}}""", ("<div>" + " ".join(['<span class="cell">word</span>'] * 4) + "</div>") * 700
                         + named_lines("a", 2) + '<div id="bar"></div>')


PAGE_U = range_page("u", "U+391-3A9", r"\391\392")
PAGE_V = range_page("v", "U+A9, U+2022", r"\A9")
PAGE_X = range_page("x", "U+391-3A9, U+4E00-9FFF", r"\391\4E2D")


# Canvas art, and canvases a capture must refuse. None of these pages holds text but "same", so no other check stops them.
ART_HELPERS = """const at = (id) => document.getElementById(id);
const halves = (canvas) => {
  const g = canvas.getContext('2d');
  g.fillStyle = '#ff0000'; g.fillRect(0, 0, canvas.width / 2, canvas.height);
  g.fillStyle = '#0000ff'; g.fillRect(canvas.width / 2, 0, canvas.width / 2, canvas.height);
};
const first = (key, draw) => { if (!localStorage.getItem(key)) { localStorage.setItem(key, '1'); draw(); } };
"""
# A canvas drawn once, 6 s after a moment of the page's own, and only while the window is wider than 1 px; the page says
# it is waiting until it has tried.
LATE_DRAW = """window.waiting = false;
const drawLater = (id) => {
  window.waiting = true;
  setTimeout(() => { if (innerWidth > 1) halves(at(id)); window.waiting = false; }, 6000);
};
"""
# Clips a canvas can name: a circle, a `use` with a clip of its own, and a `use` of the page's own rectangle. The letter
# is kept apart, since its text sets in a fallback face, which a page that is captured may not use.
LETTER = ('<svg width="0" height="0" style="position:absolute"><clipPath id="letter">'
          '<text x="40" y="36" font-size="40">M</text></clipPath></svg>')
CLIPS = ('<svg width="0" height="0" style="position:absolute"><defs><rect id="slab" width="120" height="40"></rect></defs>'
         '<clipPath id="disc"><circle cx="60" cy="20" r="18"></circle></clipPath>'
         '<clipPath id="slice"><use href="#slab" clip-path="url(#disc)"></use></clipPath>'
         '<clipPath id="tint"><use><set attributeName="href" to="#sw%C3%A5tch%"></set></use><use href="#badge"></use>'
         '</clipPath></svg>')
# A picture in one blue.
BLUE_PICTURE = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='20' height='40'%3E"
                "%3Crect width='20' height='40' fill='%230000ff'/%3E%3C/svg%3E")


def art_page(title: str, css: str, body: str, script: str = "") -> str:
    return (f'<!doctype html>\n<html><head><meta charset="utf-8"><title>{title}</title>\n<style>\n'
            f"html,body{{margin:0}}body{{background:#fff}}canvas{{display:block}}\n{css}\n</style></head>\n"
            f"<body>\n{body}\n<script>\n{ART_HELPERS}{script}\n</script>\n</body></html>\n")


def canvas(ident: str, width: int = 120, height: int = 40, style: str = "") -> str:
    return f'<canvas id="{ident}" width="{width}" height="{height}" style="{style}"></canvas>'


def framed(ground: str = "") -> str:
    """Three canvases that a check of each alone can lose: one in a `foreignObject` of an `svg` on `ground`, one fixed
    inside a box with a `filter`, and one that `SLOT_AWAY` clips away through a slot."""
    return (f'<svg width="120" height="40" style="position:absolute;left:440px;top:100px;{ground}">'
            f'<foreignObject width="120" height="40">{canvas("framed")}</foreignObject></svg>'
            '<div style="position:absolute;left:440px;top:180px;width:120px;height:40px;filter:brightness(1)">'
            f'{canvas("sunk", style="position:fixed;left:0;top:0")}</div>'
            f'<div id="slotted" style="position:absolute;left:440px;top:260px">{canvas("clipped")}</div>')


SLOT_AWAY = ("at('slotted').attachShadow({ mode: 'open' }).innerHTML = "
             "'<div style=\"width:0;height:0;overflow:hidden\"><slot></slot></div>';")


def clipped_by(ident: str, clip: str) -> str:
    return canvas(ident, style=f"clip-path:url(#{clip})")


def wrapped(ident: str) -> str:
    return f'<div style="clip-path:url(#disc)">{canvas(ident)}</div>'


# Never drawn, each behind a clip, `shut` slotted into a closed shadow root that clips it; and `tinted`, flat red, its
# clip a rectangle and an image that also show on the page over parts of it.
CLIPPED_EMPTY = (LETTER + clipped_by("cut", "disc") + clipped_by("lettered", "letter") + clipped_by("nested", "slice")
                 + wrapped("wrapped") + f'<div id="shutter">{canvas("shut")}</div>'
                 + f'<div style="position:relative">{clipped_by("tinted", "tint")}<svg width="80" height="40" '
                   'style="position:absolute;left:40px;top:0"><rect id="swåtch%" width="80" height="40" fill="#0000ff" '
                   f'visibility="visible"></rect><image id="badge" href="{BLUE_PICTURE}" width="20" height="40" '
                   'visibility="visible"></image></svg></div>')
SHUT = ("at('shutter').attachShadow({ mode: 'closed' }).innerHTML = '<svg width=\"0\" height=\"0\" style=\"position:absolute\">'\n"
        "  + '<clipPath id=\"shade\"><circle cx=\"60\" cy=\"20\" r=\"18\"></circle></clipPath></svg>'\n"
        "  + '<div style=\"clip-path:url(#shade)\"><slot></slot></div>';\n"
        "const red = at('tinted').getContext('2d');\nred.fillStyle = '#ff0000'; red.fillRect(0, 0, 120, 40);")


# Never drawn: `inset` in a `foreignObject` that holds the clip it uses, `apart` using that clip from outside it,
# `borrowed` using a clip whose `use` draws a circle held there, and `lender`, a closed root holding a canvas clipped by
# a shape its `use` borrows from that root.
ENCLOSED_EMPTY = ('<svg width="120" height="40"><foreignObject width="120" height="40">'
                  '<svg width="0" height="0" style="position:absolute">'
                  '<clipPath id="held"><circle cx="60" cy="20" r="18"></circle></clipPath>'
                  '<defs><circle id="round" cx="60" cy="20" r="18"></circle></defs></svg>'
                  + clipped_by("inset", "held") + '</foreignObject></svg>' + clipped_by("apart", "held")
                  + '<svg width="0" height="0" style="position:absolute"><clipPath id="loan"><use href="#round"></use>'
                    '</clipPath></svg>' + clipped_by("borrowed", "loan"))
LENDER = """at('lender').attachShadow({ mode: 'closed' }).innerHTML = `<svg width="0" height="0" style="position:absolute">
  <defs><circle id="coin" cx="60" cy="20" r="18"></circle></defs><clipPath id="loaned"><use href="#coin"></use></clipPath></svg>
  <canvas width="120" height="40" style="display:block;clip-path:url(#loaned)"></canvas>`;"""


PAGE_EMPTY = art_page(
    "empty", """body{height:900px}
#never{background:linear-gradient(90deg,#ff0000,#0000ff)}
#flat{position:absolute;left:300.5px;top:60.3px;border:6px solid #aa00aa;border-radius:18px;transform:rotate(7deg)}
#off{display:none}
#under{position:relative;margin-top:400px}
#box{position:absolute;left:0;top:0;width:120px;height:40px;background:#333333}""",
    canvas("never") + canvas("painted") + canvas("flat") + canvas("off") + canvas("module") + canvas("resize")
    + f'<div id="under">{canvas("covered")}<div id="box"></div></div><div id="closed"></div>'
    + framed("background:linear-gradient(90deg,#ff0000 50%,#0000ff 50%)")
    + CLIPS + CLIPPED_EMPTY + f'<div id="split"></div><div id="mist"><div>{canvas("faint")}</div></div>'
    + ENCLOSED_EMPTY + '<div id="lender"></div><script type="module" src="art.js"></script>',
    """halves(at('painted'));
const gl = at('flat').getContext('webgl');
gl.clearColor(0, 0.5, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT);
halves(at('resize'));
let redraw;
addEventListener('resize', () => {
  const r = at('resize');
  r.getContext('2d').clearRect(0, 0, r.width, r.height);
  clearTimeout(redraw);
  redraw = setTimeout(() => halves(r), 3000);
});
halves(at('covered'));
const inner = document.createElement('canvas');
inner.width = 120; inner.height = 40; inner.style.display = 'block';
let host = at('closed');
for (const mode of ['closed', 'closed']) host = host.attachShadow({ mode }).appendChild(document.createElement('div'));
host.attachShadow({ mode: 'open' }).append(inner);
at('split').attachShadow({ mode: 'open' }).innerHTML = '<canvas id="pane" width="120" height="40"></canvas>';
halves(at('faint'));
at('mist').attachShadow({ mode: 'closed' }).innerHTML = '<div style="filter:opacity(0)"><slot></slot></div>';
""" + SLOT_AWAY + "\n" + SHUT + "\n" + LENDER)
MODULE_ART = """const g = document.getElementById('module').getContext('2d');
g.fillRect(0, 0, 20, 20);
"""
PAGE_OPENED = art_page("opened", "#c{display:none}\nhtml[data-capture-state=open] #c{display:block}", canvas("c"))
PAGE_PRINTED = art_page(
    "printed", "@page{size:800px 400px;margin:0}\n#c{display:none}\n"
    "@media print and (min-width:700px){#c{display:block;margin-top:600px}}", canvas("c"))
PAGE_ONCE = art_page("once", "#c{margin-top:396px}", canvas("c"), "first('once', () => halves(at('c')));")
PAGE_LEAVES = art_page("leaves", "#c{animation:out 400ms linear both}\n@keyframes out{from{opacity:1}to{opacity:0}}",
                       canvas("c"))
PAGE_ARRIVES = art_page("arrives", "#c{animation:in 400ms linear both}\n@keyframes in{from{opacity:0}to{opacity:1}}",
                        canvas("c"), "first('arrives', () => halves(at('c')));")
# Canvases in sections the browser skips under `content-visibility: auto`: `near` renders at the top and is skipped in the
# scroll frames that put it off screen, `drawn` and `undrawn` are 3000 px down, and an iframe holds one more that is never
# drawn and never checked.
SKIPPED_DOC = ('<style>body{margin:0}section{content-visibility:auto;contain-intrinsic-size:auto 200px;margin-top:3000px}'
               '</style><section><canvas width=120 height=40></canvas></section>')
PAGE_SKIPPED = art_page(
    "skipped", ".far{content-visibility:auto;contain-intrinsic-size:auto 200px;margin-top:3000px}\n"
    "#close{content-visibility:auto;contain-intrinsic-size:auto 200px}\n"
    "#box{position:absolute;left:0;top:1200px;width:120px;height:40px;background:#00aa00;animation:slide linear both;"
    "animation-timeline:view()}\n@keyframes slide{from{transform:translateX(0)}to{transform:translateX(200px)}}",
    f'<section id="close">{canvas("near")}</section>\n'
    f'<iframe width="120" height="40" style="display:block;border:0" srcdoc="{SKIPPED_DOC}"></iframe>\n'
    f'<section class="far">{canvas("drawn")}</section>\n<section class="far">{canvas("undrawn")}</section>\n'
    '<div id="box"></div>', "halves(at('near'));\nhalves(at('drawn'));")
# A state puts 3000 px above a section, which skips its canvas.
PAGE_PUSHED = art_page(
    "pushed", "#gap{height:0}\nhtml[data-capture-state=open] #gap{height:3000px}\n"
    "#s{content-visibility:auto;contain-intrinsic-size:auto 200px}",
    f'<div id="gap"></div>\n<section id="s">{canvas("c")}</section>', "halves(at('c'));")
PAGE_SLOW = art_page("slow", "#c{margin:40px}", canvas("c", 80), """const g = at('c').getContext('2d');
setTimeout(() => { g.fillStyle = '#ff0000'; g.fillRect(0, 0, 40, 40); }, 1500);
setTimeout(() => { g.fillStyle = '#0000ff'; g.fillRect(40, 0, 40, 40); }, 1800);""")
PAGE_MOVING = art_page("moving", "", canvas("spin") + canvas("thin"), """const gl = at('spin').getContext('webgl');
let step = 0;
const draw = () => {
  step = (step + 3) % 100;
  gl.disable(gl.SCISSOR_TEST); gl.clearColor(1, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT);
  gl.enable(gl.SCISSOR_TEST); gl.scissor(step, 0, 20, 40); gl.clearColor(0, 0, 1, 1); gl.clear(gl.COLOR_BUFFER_BIT);
  requestAnimationFrame(draw);
};
draw();
const g = at('thin').getContext('2d');
g.beginPath(); g.moveTo(10, 20.5); g.lineTo(110, 20.5); g.stroke();""")
PAGE_SIGNATURE = art_page("signature", "", canvas("signature"))
PAGE_SAME = art_page(
    "same", f"""{FACE}
*{{transition:all 5s}}
body{{height:900px;background:#eeeeee;font:24px "Exercise Face"}}p{{margin:0;padding:24px 40px}}
#wrap{{margin:0 40px;width:140px;transition:all 400ms linear}}
html[data-capture-state=open] #wrap{{filter:brightness(0.5)}}
#two{{padding:4px;border:3px solid #00aa00;border-radius:12px;background:#ffff00;box-shadow:4px 4px 6px #000000;outline:2px solid #00aaaa}}
#gl{{margin:24px 40px;filter:drop-shadow(3px 3px 2px #000000)}}""",
    f'<p>Capture exercise</p><div id="wrap">{canvas("two", 100)}</div>{canvas("gl", 100)}',
    """halves(at('two'));
const gl = at('gl').getContext('webgl');
gl.clearColor(1, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT);
gl.enable(gl.SCISSOR_TEST); gl.scissor(50, 0, 50, 40); gl.clearColor(0, 0, 1, 1); gl.clear(gl.COLOR_BUFFER_BIT);""")

# Canvases of which an image shows only a plain or covered part, or none of what a cover hides for good.
PAGE_EDGES = art_page(
    "edges", """body{height:1000px}canvas{position:absolute}
#clear{left:0;top:390px}#top{left:150px;top:390px}#barred{left:300px;top:380px}#wide{left:50px;top:100px}
#bar{position:fixed;left:300px;bottom:0;width:120px;height:30px;background:#222222}
#veil{display:none;position:absolute;left:0;top:0;width:640px;height:1000px;background:#333333}
html[data-capture-state=veiled] #veil{display:block}
#box{position:absolute;left:0;top:100px;width:40px;height:40px;background:#00aa00;animation:move 400ms linear both}
@keyframes move{from{transform:translateY(0)}to{transform:translateY(40px)}}""",
    canvas("clear") + canvas("top") + canvas("barred") + canvas("wide", 200)
    + '<div id="box"></div><div id="bar"></div><div id="veil"></div>',
    """const below = (id, from) => {
  const g = at(id).getContext('2d');
  g.fillStyle = '#ff0000'; g.fillRect(from, 20, 60, 20);
  g.fillStyle = '#0000ff'; g.fillRect(from + 60, 20, 60, 20);
};
for (const id of ['top', 'barred']) {
  const g = at(id).getContext('2d');
  g.fillStyle = '#ff0000'; g.fillRect(0, 0, 120, 20);
}
below('clear', 0); below('top', 0); below('barred', 0); below('wide', 80);""")
PAGE_LIFTED = art_page(
    "lifted", """#veil{display:none;position:absolute;left:0;top:0;width:640px;height:400px;background:#333333}
html[data-capture-state=open] #veil{display:block}""", canvas("c") + '<div id="veil"></div>', """halves(at('c'));
new MutationObserver(() => setTimeout(() => at('veil').remove(), 1500))
  .observe(document.documentElement, { attributeFilter: ['data-capture-state'] });""")
PAGE_FRAMED = art_page("framed", "body{height:400px}", framed(),
                       "for (const id of ['framed', 'sunk', 'clipped']) halves(at(id));\n" + SLOT_AWAY)
# A canvas that clears itself when the page's width changes, and one only print shows that also needs a width to redraw.
PAGE_FOLLOWS = art_page(
    "follows", "@page{size:800px 400px;margin:0}\n#p{display:none}\n@media print and (min-width:700px){#p{display:block}}",
    canvas("g") + canvas("p", 100), """const gl = at('g').getContext('webgl');
const paint = () => {
  gl.disable(gl.SCISSOR_TEST); gl.clearColor(1, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT);
  gl.enable(gl.SCISSOR_TEST); gl.scissor(60, 0, 60, 40); gl.clearColor(0, 0, 1, 1); gl.clear(gl.COLOR_BUFFER_BIT);
};
paint();
halves(at('p'));
let width = innerWidth;
addEventListener('resize', () => {
  if (innerWidth === width) return;
  width = innerWidth;
  gl.disable(gl.SCISSOR_TEST); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
  at('p').getContext('2d').clearRect(0, 0, 100, 40);
  setTimeout(paint, 200);
  setTimeout(() => { if (at('p').offsetWidth) halves(at('p')); }, 200);
});""")
# Print shows a canvas taller than one picture may be between two others; its second colour lies past that height.
PAGE_LONG = art_page(
    "long", "#tall{display:none}\n@media print{#tall{display:block}}",
    canvas("a") + canvas("tall", 120, 17000) + canvas("b", 100), """halves(at('a'));
halves(at('b'));
const g = at('tall').getContext('2d');
g.fillStyle = '#ff0000'; g.fillRect(0, 0, 120, 17000);
g.fillStyle = '#0000ff'; g.fillRect(0, 16500, 120, 500);""")

# Canvases that hold two colours behind clips, some drawn late: three clips of `empty`; one a `use` draws by the page's
# own file name, beside one that names no address, on a page whose script has a `URL` and more of its own; and two that closed
# shadow roots clip. `spare`'s closed root holds a canvas never drawn, which `blank` names by its host.
CODED = ('<svg width="0" height="0" style="position:absolute"><clipPath id="code"><use href="clipped.html#slab"></use>'
         '<use href="http://#slab"></use></clipPath></svg>')
CLOSED_CLIPS = """const URL = 'not the browser one', Map = 0;
class Set {}
var SVGElement = 0;
function SVGUseElement() {}
const shade = '<svg width="0" height="0" style="position:absolute"><clipPath id="shade">'
  + '<circle cx="60" cy="20" r="18"></circle></clipPath></svg>';
halves(at('coded'));
halves(at('housed'));
const house = at('house').attachShadow({ mode: 'closed' });
house.innerHTML = shade + '<div style="clip-path:url(#shade)"><slot></slot></div>';
const vault = at('vault').attachShadow({ mode: 'closed' });
vault.innerHTML = shade + '<canvas width="120" height="40" style="display:block;clip-path:url(#shade)"></canvas>';
setTimeout(() => halves(vault.querySelector('canvas')), 1500);
const spare = at('spare').attachShadow({ mode: 'closed' });
spare.innerHTML = '<canvas width="120" height="40" style="display:block"></canvas>';
"""
PAGE_CLIPPED = art_page(
    "clipped", "", CLIPS + CODED + clipped_by("cut", "disc") + clipped_by("nested", "slice") + wrapped("wrapped")
    + clipped_by("coded", "code") + f'<div id="house">{canvas("housed")}</div>'
    + '<div id="vault"></div><div id="spare"></div>',
    "setTimeout(() => halves(at('cut')), 1500);\nhalves(at('nested'));\nhalves(at('wrapped'));\n" + CLOSED_CLIPS)

# Pages that draw late and once. A motion of another element runs beside the first one's canvas, inside its strip.
PAGE_MISSED = art_page(
    "missed", "#box{position:absolute;left:0;top:44px;width:20px;height:20px;background:#00aa00;"
    "animation:move 400ms linear both}\n@keyframes move{from{transform:translateX(0)}to{transform:translateX(200px)}}",
    canvas("c") + '<div id="box"></div>', LATE_DRAW + "drawLater('c');")
PAGE_MISPRINTED = art_page(
    "misprinted", "@page{size:800px 400px;margin:0}\n#c{display:none}\n@media print and (min-width:700px){#c{display:block}}",
    canvas("c"), LATE_DRAW + """let wide = false;
const widened = () => { if (!wide && innerWidth >= 700) { wide = true; drawLater('c'); } };
addEventListener('resize', widened);
widened();""")
PAGE_MISPLAYED = art_page(
    "misplayed", "#c{display:none}\nhtml[data-capture-state=two] #c{display:block}", canvas("c"), LATE_DRAW + """let one = false;
new MutationObserver(() => {
  const state = document.documentElement.dataset.captureState;
  if (state === 'one') one = true;
  if (state === 'two' && one) drawLater('c');
}).observe(document.documentElement, { attributeFilter: ['data-capture-state'] });""")
# Cleared for good by a resize the jolter marks.
PAGE_WIPED = art_page("wiped", "", canvas("c"), """halves(at('c'));
addEventListener('resize', () => { if (window.jolt) at('c').getContext('2d').clearRect(0, 0, 120, 40); });""")

# Canvases an opaque box covers.
PAGE_VEILED = art_page(
    "veiled", """.seat{position:relative;width:120px;height:40px}
.veil{position:absolute;left:0;top:0;width:120px;height:40px;background:#333333}
#a{clip-path:inset(100%)}
html[data-capture-state=open] #a{clip-path:none}
#b{display:none}
@media print{#b{display:block}}""",
    "".join(f'<div class="seat">{canvas(ident)}<div class="veil"></div></div>' for ident in ("a", "b")),
    "halves(at('a'));\nhalves(at('b'));")


def swept_page(title: str, width: int, keyframes: str) -> str:
    """A canvas only a motion's state shows: the state's own image comes after state `shut`, which keeps it away, and the
    motion's load sets state `open` alone. A box that the motion moves lies over it."""
    return art_page(
        title, f"""#c,#veil{{display:none}}
html[data-capture-state=open] body:not(.shut) #c{{display:block}}
html[data-capture-state=open] body:not(.shut) #veil{{display:block;animation:sweep 400ms linear both}}
#veil{{position:absolute;left:0;top:0;width:{width}px;height:40px;background:#333333}}
@keyframes sweep{{{keyframes}}}""", canvas("c") + '<div id="veil"></div>', """halves(at('c'));
new MutationObserver(() => {
  if (document.documentElement.dataset.captureState === 'shut') document.body.classList.add('shut');
}).observe(document.documentElement, { attributeFilter: ['data-capture-state'] });""")


PAGE_SWEPT = swept_page("swept", 200, "from{transform:translateX(-40px)}to{transform:translateX(0)}")
PAGE_PEEPED = swept_page("peeped", 120, "0%{transform:translateX(0)}50%{transform:translateX(300px)}100%{transform:translateX(0)}")
PAGE_LATE_OPENED = art_page(
    "opened-later", """#c,#veil{display:none}
html[data-capture-state=open] :is(#c,#veil){display:block}
#veil{position:absolute;left:0;top:0;width:120px;height:40px;background:#333333}
@media print{#c{display:block}}""", canvas("c") + '<div id="veil"></div>', "halves(at('c'));")
# A state puts an element before two canvases without ids, which changes both their paths, and covers the second.
PAGE_RENAMED = art_page(
    "renamed", """#row{display:flex;gap:20px}
#veil{display:none;position:absolute;left:140px;top:0;width:120px;height:40px;background:#333333}
html[data-capture-state=open] #veil{display:block}""",
    '<div id="row"><canvas width="120" height="40"></canvas><canvas width="120" height="40"></canvas></div><div id="veil"></div>',
    """for (const one of document.querySelectorAll('canvas')) halves(one);
new MutationObserver(() => {
  const added = document.createElement('b');
  added.hidden = true;
  at('row').prepend(added);
}).observe(document.documentElement, { attributeFilter: ['data-capture-state'] });""")


# Pages whose motions follow the scroll, on a page 3000 px tall unless their own style says otherwise.
def scroll_page(title: str, css: str, body: str, script: str = "") -> str:
    return art_page(title, "body{height:3000px}\n@keyframes slide{from{transform:translateX(0)}to{transform:translateX(200px)}}\n"
                    ".box{position:absolute;left:0;width:80px;height:80px;background:#ff0000}\n" + css, body, script)


VIEW = "animation:slide linear both;animation-timeline:view()"  # the timeline after the shorthand, which would reset it
BOX = '<div id="box" class="box"></div>'
FILLED = ("@keyframes fill{from{transform:scaleX(0)}to{transform:scaleX(1)}}\n"
          "#bar{position:fixed;left:0;top:0;width:100%;height:10px;background:#ff0000;transform-origin:left;"
          "animation:fill linear both;animation-timeline:scroll()}")
BAR = '<div id="bar"></div>'
# Smooth, snapping scrolls, with a snap area at 900 px, past the middle of the box's range.
PAGE_GLIDE = scroll_page(
    "glide", f"""html{{scroll-behavior:smooth;scroll-snap-type:y mandatory}}
#box{{top:1200px;{VIEW};animation-range:entry 0% cover 40%}}
.snap{{position:absolute;left:400px;width:1px;height:1px;scroll-snap-align:start}}""",
    BOX + "".join(f'<div class="snap" style="top:{top}px"></div>' for top in (0, 900, 2600)))
PAGE_REACH = scroll_page("reach", f"#box{{top:20px;height:50px;{VIEW}}}", BOX)
PAGE_TIMELINES = scroll_page(
    "timelines", f"""body{{height:1400px}}
{FILLED}
#port{{position:absolute;left:0;top:1000px;width:300px;height:200px;overflow:auto}}
#inner{{margin-top:200px;width:40px;height:40px;background:#0000ff;{VIEW}}}""",
    BAR + '<div id="port"><div id="inner"></div><div style="height:600px"></div></div>')
PAGE_SEVERAL = scroll_page("several", f".box{{{VIEW}}}",
                           '<div class="box" style="top:600px"></div><div class="box" style="top:1400px"></div>')
PAGE_FADED = scroll_page(
    "faded", f"""{FACE}
body{{height:1400px}}
@keyframes pulse{{0%,100%{{opacity:0}}40%,60%{{opacity:1}}}}
#fade{{position:absolute;left:40px;top:1000px;margin:0;font:40px/48px "Exercise Face";color:#000;
animation:pulse linear both;animation-timeline:view()}}
#timed{{top:40px;animation:slide 400ms linear both}}""",
    '<div id="timed" class="box"></div><p id="fade">Fading words</p>')
PAGE_REVEAL = scroll_page(
    "reveal", f"""body{{height:1400px}}
{FILLED}
#shy{{position:absolute;left:40px;top:700px;width:80px;height:80px;background:#0000ff;opacity:0;transition:opacity 300ms}}
#shy.seen{{opacity:1}}""",
    BAR + '<div id="shy"></div>',
    "new IntersectionObserver((seen) => { for (const one of seen) if (one.isIntersecting) one.target.classList.add('seen'); })"
    ".observe(at('shy'));")


def scrolled_canvas(title: str, cleared: str) -> str:
    """A canvas on screen only in the middle of the box's range, cleared by the page's first scroll."""
    return scroll_page(
        title, f"#box{{top:1000px;{VIEW}}}\n#c{{position:absolute;left:300px;top:1020px}}", BOX + canvas("c"),
        "halves(at('c'));\naddEventListener('scroll', () => { at('c').getContext('2d').clearRect(0, 0, 120, 40); "
        f"{cleared}}}, {{ once: true }});")


PAGE_REDRAWN = scrolled_canvas("redrawn", "setTimeout(() => halves(at('c')), 3000); ")
PAGE_CLEARED = scrolled_canvas("cleared", "")
# Each of these is refused in its motion.
PAGE_DELAYED = scroll_page("delayed", "#box{top:1200px;animation:slide 1s linear 1s both;animation-timeline:view()}", BOX)
PAGE_MIXED = scroll_page("mixed", f"#box{{top:1200px;{VIEW}}}\n#timed{{top:40px;animation:slide 1s linear both}}",
                         BOX + '<div id="timed" class="box"></div>')
PAGE_ENDLESS = scroll_page("endless", "#box{top:1200px;animation:slide linear infinite;animation-timeline:view()}", BOX)
PAGE_STILL = scroll_page("still", f"body{{height:auto}}\n#box{{top:20px;{VIEW}}}", BOX)
PAGE_TINY = scroll_page("tiny", f"#box{{top:600px;{VIEW};animation-range:cover 0px cover 4px}}", BOX)
PAGE_BACK = scroll_page("back", f"#box{{top:1200px;{VIEW}}}", BOX,
                        "addEventListener('scroll', () => scrollTo({ top: 0, behavior: 'instant' }));")
PAGE_LISTENED = scroll_page(
    "listened", "#box{top:200px}", BOX,
    "addEventListener('scroll', () => { at('box').style.transform = `translateX(${scrollY / 10}px)`; });")
# Each of these shows in its motion, though the element's own box holds none of it, or a box that does not really clip
# it would hide it.
PAGE_STROKED = scroll_page(
    "stroked", "@keyframes draw{from{stroke-dashoffset:1000}to{stroke-dashoffset:0}}\n"
    "svg{display:block;margin:900px 0 0 100px}\n#line line{stroke:#ff0000;stroke-width:8;stroke-dasharray:1000}\n"
    "#line{animation:draw linear both;animation-timeline:view()}",
    '<div style="display:contents;overflow:hidden"><svg width="100" height="1000"><g id="line">'
    '<line x1="50" y1="0" x2="50" y2="1000"/></g></svg></div>')
PAGE_HEADED = scroll_page("headed", FILLED + "\nheader{height:60px;overflow:hidden;container-type:inline-size}",
                          "<header>" + BAR + "</header>")
PAGE_ESCAPED = scroll_page("escaped", "#hold{height:0;overflow:clip}\n"
                           "#box{top:200px;animation:slide linear both;animation-timeline:scroll()}",
                           '<div id="hold">' + BOX + "</div>")
# These are refused in their motions: the first two by a clip that hides the element, the others by a view timeline
# inset, whether it is written on the timeline or comes from the scroller's scroll-padding.
PAGE_HIDDEN = scroll_page("hidden", f"#wrap{{position:absolute;left:0;top:1200px;width:80px;height:0;overflow:clip}}\n"
                          f"#box{{top:0;{VIEW}}}", '<div id="wrap">' + BOX + "</div>")
PAGE_TRAPPED = scroll_page(
    "trapped", "#trap{position:absolute;left:0;top:0;width:640px;height:0;overflow:clip;transform:translateX(0)}\n"
    "#box{position:fixed;top:0;animation:slide linear both;animation-timeline:scroll()}", '<div id="trap">' + BOX + "</div>")
PAGE_INSET = scroll_page("inset", "#box{top:1200px;animation:slide linear both;animation-timeline:view(block 40% 40%)}", BOX)
# Named `cushioned`, as the page `padded` is the paper page of scenario I.
PAGE_CUSHIONED = scroll_page(
    "cushioned", "#port{position:absolute;left:0;top:0;width:300px;height:200px;overflow:auto;scroll-padding:50px}\n"
    "#inner{margin-top:200px;width:40px;height:40px;background:#ff0000;animation:slide linear both;"
    "animation-timeline:view()}", '<div id="port"><div id="inner"></div><div style="height:600px"></div></div>')
# Only the inline svg's own 100 px viewport hides the line, which lies below it.
PAGE_SPILLED = scroll_page(
    "spilled", "#line{stroke:#ff0000;stroke-width:8;animation:slide linear both;animation-timeline:scroll()}",
    '<svg width="100" height="100"><line id="line" x1="50" y1="200" x2="50" y2="900"/></svg>')
# A clip that is the element's containing block through `rotate`, above a positioned span, or by paint containment, hides
# it in the first three. In `slipped` the span is static and in `floated` the box is fixed, so each escapes the clip.
SCROLLED = "animation:slide linear both;animation-timeline:scroll()"
PAGE_ROTATED = scroll_page(
    "rotated", f"#turn{{position:absolute;left:0;top:0;width:640px;height:0;overflow:clip;rotate:0deg}}\n"
    f"#box{{position:fixed;top:0;{SCROLLED}}}", '<div id="turn">' + BOX + "</div>")
PAGE_SPANNED = scroll_page("spanned", f"#clip{{height:0;overflow:clip}}\n#hold{{position:relative}}\n#box{{top:0;{SCROLLED}}}",
                           '<div id="clip"><span id="hold">' + BOX + "</span></div>")
PAGE_SEALED = scroll_page("sealed", f"#seal{{height:0;contain:paint}}\n#box{{top:0;{SCROLLED}}}",
                          '<div id="seal">' + BOX + "</div>")
PAGE_SLIPPED = scroll_page("slipped", f"#clip{{height:0;overflow:clip}}\n#box{{top:0;{SCROLLED}}}",
                           '<div id="clip"><span id="hold">' + BOX + "</span></div>")
PAGE_FLOATED = scroll_page("floated", f"#clip{{height:0;overflow:clip}}\n#hold{{position:relative}}\n"
                           f"#box{{position:fixed;top:0;{SCROLLED}}}", '<div id="clip"><span id="hold">' + BOX + "</span></div>")
# A filter or backdrop filter on the span, or a will-change naming one, makes it the containing block of a fixed or absolute
# box, so the clip hides it in the first four. A transform does not on an inline box, so the box in `twisted` escapes.
HELD = '<div id="clip"><span id="hold">' + BOX + "</span></div>"
PAGE_BLURRED = scroll_page("blurred", f"#clip{{height:0;overflow:clip}}\n#hold{{filter:blur(0px)}}\n"
                           f"#box{{position:fixed;top:0;{SCROLLED}}}", HELD)
PAGE_SMOKED = scroll_page("smoked", f"#clip{{height:0;overflow:clip}}\n#hold{{backdrop-filter:blur(1px)}}\n#box{{top:0;{SCROLLED}}}", HELD)
PAGE_PRIMED = scroll_page("primed", f"#clip{{height:0;overflow:clip}}\n#hold{{will-change:filter}}\n"
                          f"#box{{position:fixed;top:0;{SCROLLED}}}", HELD)
PAGE_MISTED = scroll_page("misted", f"#clip{{height:0;overflow:clip}}\n#hold{{will-change:backdrop-filter}}\n#box{{top:0;{SCROLLED}}}", HELD)
# A will-change naming position makes a static span the containing block of an absolute box, as position: relative does.
PAGE_POISED = scroll_page("poised", f"#clip{{height:0;overflow:clip}}\n#hold{{will-change:position}}\n#box{{top:0;{SCROLLED}}}", HELD)
PAGE_TWISTED = scroll_page("twisted", f"#clip{{height:0;overflow:clip}}\n#hold{{transform:translateX(0)}}\n"
                           f"#box{{position:fixed;top:0;{SCROLLED}}}", HELD)
# Red blocks, blue and on a page half the size for someone who prefers reduced motion: by the style sheet, and by a
# script that asks once, at load.
PAGE_CALM = art_page(
    "calm", """@page{size:640px 400px;margin:0}
#a,#b{position:absolute;top:0;width:100px;height:100px;background:#ff0000}
#b{left:200px}
@media (prefers-reduced-motion: reduce){@page{size:320px 200px;margin:0}#a{background:#0000ff}}""",
    '<div id="a"></div><div id="b"></div>',
    "if (matchMedia('(prefers-reduced-motion: reduce)').matches) at('b').style.background = '#0000ff';")


# Runs the shipped `capture.py` with only its connection's `call` wrapped, so that around some pictures the page is
# really laid out at 1x1 and back, as a picture itself can lay it out. The first argument says when: `jolted` before some
# pictures beyond the viewport; `held` before every picture taken while the page says it is waiting, until it has tried;
# `wiped` and `stuck` before a picture of the whole look, the first one and the first of every load, with the resize
# marked for the page. `moved` instead has the page move itself to `framed.html` as capture loads it: before capture's
# first script on the first load, the look's, and before its second on the next, the first screen's.
# The second names the images that must each have met it, told apart by what capture asks for.
JOLTER = r'''import importlib.util
import re
import sys
import time

mode, needed = sys.argv.pop(1), sys.argv.pop(1).split(",")
spec = importlib.util.spec_from_file_location("capture", sys.argv.pop(1))
capture = importlib.util.module_from_spec(spec)
sys.modules["capture"] = capture
spec.loader.exec_module(capture)
call = capture.Connection.call
FRAMES = "new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))"
seen = {"size": None, "changed": 0.0, "jolted": 0.0, "whole": False, "media": "", "last": "", "form": False,
        "motion": False, "state": "", "done": False, "loads": 0, "scripts": 0, "met": set()}


def run(page, expression):
    params = {"expression": expression, "returnByValue": True, "awaitPromise": True}
    return call(page, "Runtime.evaluate", params).get("result", {}).get("value")


def resize(page, size):
    call(page, "Emulation.setDeviceMetricsOverride", size)
    run(page, FRAMES)


def small(page):
    resize(page, {**seen["size"], "width": 1, "height": 1})


def image(params):
    if seen["form"]:
        return "in print"
    if seen["media"] == "print":
        return "in the print check"
    if not params["captureBeyondViewport"]:
        return "in the first screen"
    if seen["motion"]:
        return "in motion"
    return f"in state {seen['state']}" if seen["state"] else "in the look"


def before(page, params):
    clip, beyond = params["clip"], params["captureBeyondViewport"]
    whole = (clip["x"], clip["y"], clip["width"], clip["height"]) == (0, 0, 640, 400)
    if mode == "jolted" and beyond:
        now = time.monotonic()
        first = whole and not seen["whole"]
        if first or now - seen["changed"] < 4 and now - seen["jolted"] >= 0.5:
            seen["whole"] = seen["whole"] or first
            seen["jolted"] = now
            small(page)
            resize(page, seen["size"])
            seen["met"].add(image(params))
    elif mode == "held" and run(page, "!!window.waiting"):
        small(page)
        until = time.monotonic() + 15
        while run(page, "!!window.waiting") and time.monotonic() < until:
            time.sleep(0.1)
        resize(page, seen["size"])
        seen["met"].add(image(params))
    elif mode in ("wiped", "stuck") and beyond and whole and not seen["done"] and image(params) == "in the look":
        run(page, "window.jolt = true")
        small(page)
        resize(page, seen["size"])
        run(page, "window.jolt = false")
        seen["done"] = True
        seen["met"].add(image(params))


def there(page):
    try:
        return run(page, "location.pathname.endsWith('/framed.html') && document.readyState === 'complete'")
    except capture.ProtocolReply:  # between the two documents
        return False


def move(page):
    run(page, "location.replace('framed.html')")
    until = time.monotonic() + 15
    while not there(page) and time.monotonic() < until:
        time.sleep(0.05)
    seen["met"].add(["in the look", "in the first screen"][seen["loads"] - 1])


def jolting(page, method, params=None, timeout=30):
    if method == "Page.captureScreenshot":
        before(page, params)
    elif method == "Page.navigate":
        seen.update(loads=seen["loads"] + 1, scripts=0)
    elif method == "Runtime.evaluate":
        seen["scripts"] += 1
        if mode == "moved" and seen["scripts"] == seen["loads"] <= 2:
            move(page)
    result = call(page, method, params, timeout)
    if method == "Runtime.evaluate":
        state = re.search(r'__ffhCapture\.setState\("([^"]*)"\)', params["expression"])
        if state:
            seen["state"] = state.group(1)
    elif method == "Animation.setPlaybackRate":
        seen["motion"] = not params["playbackRate"]
    elif method in ("Page.printToPDF", "Page.navigate", "Emulation.setDeviceMetricsOverride", "Emulation.setEmulatedMedia"):
        if method == "Page.navigate":
            seen.update(changed=time.monotonic(), form=False, state="")
            if mode == "stuck":
                seen["done"] = False
        elif method == "Emulation.setDeviceMetricsOverride":
            seen.update(changed=time.monotonic(), size=params)
        elif method == "Emulation.setEmulatedMedia":
            # The judged print form is the print media set right after a print.
            seen.update(changed=time.monotonic(), media=params["media"],
                        form=params["media"] == "print" and seen["last"] == "Page.printToPDF")
        seen["last"] = method
    return result


capture.Connection.call = jolting
code = capture.main()
if set(needed) - seen["met"]:
    print(f"disturbed only {sorted(seen['met'])}, not all of {needed}")
    code = 3
raise SystemExit(code)
'''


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
                       ("clean", PAGE_CLEAN), ("short", PAGE_SHORT), ("bad", PAGE_BAD), ("sound", PAGE_SOUND), ("lost", PAGE_LOST),
                       ("leaf", PAGE_LEAF), ("sheet", PAGE_SHEET), ("rows", PAGE_ROWS), ("ground", PAGE_GROUND),
                       ("slips", PAGE_SLIPS), ("app", PAGE_APP), ("runs", PAGE_RUNS), ("wrap", PAGE_WRAP), ("feet", PAGE_FEET),
                       ("behind", PAGE_BEHIND), ("band", PAGE_BAND), ("snug", PAGE_SNUG),
                       ("later", PAGE_LATER), ("rise", PAGE_RISE), ("deep", PAGE_DEEP), ("gap", PAGE_GAP), ("margin", PAGE_MARGIN),
                       ("padded", PAGE_PADDED), ("emptied", PAGE_EMPTIED), ("ends", PAGE_ENDS), ("least", PAGE_LEAST),
                       ("parts", PAGE_PARTS), ("grouped", PAGE_GROUPED), ("pinned", PAGE_PINNED), ("imposed", PAGE_IMPOSED),
                       ("quirky", PAGE_QUIRKY), ("rooted", PAGE_ROOTED), ("tail", PAGE_TAIL), ("frost", PAGE_FROST),
                       ("rail", PAGE_RAIL), ("locked", PAGE_LOCKED), ("crest", PAGE_CREST), ("grain", PAGE_GRAIN),
                       ("zoomed", PAGE_ZOOMED), ("glass", PAGE_GLASS), ("foot", PAGE_FOOT), ("dense", PAGE_DENSE),
                       ("empty", PAGE_EMPTY), ("opened", PAGE_OPENED), ("printed", PAGE_PRINTED), ("once", PAGE_ONCE),
                       ("leaves", PAGE_LEAVES), ("arrives", PAGE_ARRIVES), ("slow", PAGE_SLOW), ("moving", PAGE_MOVING),
                       ("signature", PAGE_SIGNATURE), ("same", PAGE_SAME), ("edges", PAGE_EDGES), ("lifted", PAGE_LIFTED),
                       ("framed", PAGE_FRAMED), ("follows", PAGE_FOLLOWS), ("long", PAGE_LONG), ("clipped", PAGE_CLIPPED),
                       ("missed", PAGE_MISSED), ("misprinted", PAGE_MISPRINTED), ("misplayed", PAGE_MISPLAYED),
                       ("wiped", PAGE_WIPED), ("veiled", PAGE_VEILED), ("swept", PAGE_SWEPT), ("peeped", PAGE_PEEPED),
                       ("opened-later", PAGE_LATE_OPENED), ("renamed", PAGE_RENAMED), ("moved", art_page("moved", "", "")),
                       ("glide", PAGE_GLIDE), ("reach", PAGE_REACH), ("timelines", PAGE_TIMELINES), ("several", PAGE_SEVERAL),
                       ("faded", PAGE_FADED), ("reveal", PAGE_REVEAL), ("redrawn", PAGE_REDRAWN), ("cleared", PAGE_CLEARED),
                       ("delayed", PAGE_DELAYED), ("mixed", PAGE_MIXED), ("endless", PAGE_ENDLESS), ("still", PAGE_STILL),
                       ("tiny", PAGE_TINY), ("back", PAGE_BACK), ("listened", PAGE_LISTENED), ("calm", PAGE_CALM),
                       ("stroked", PAGE_STROKED), ("headed", PAGE_HEADED), ("escaped", PAGE_ESCAPED), ("hidden", PAGE_HIDDEN),
                       ("trapped", PAGE_TRAPPED), ("inset", PAGE_INSET), ("cushioned", PAGE_CUSHIONED),
                        ("spilled", PAGE_SPILLED), ("rotated", PAGE_ROTATED), ("spanned", PAGE_SPANNED),
                        ("sealed", PAGE_SEALED), ("slipped", PAGE_SLIPPED), ("floated", PAGE_FLOATED),
                        ("blurred", PAGE_BLURRED), ("smoked", PAGE_SMOKED), ("primed", PAGE_PRIMED), ("misted", PAGE_MISTED),
                        ("twisted", PAGE_TWISTED), ("poised", PAGE_POISED),
                         ("skipped", PAGE_SKIPPED), ("pushed", PAGE_PUSHED)):
        (pages / f"{name}.html").write_text(text, encoding="utf-8", newline="\n")
    (pages / "art.js").write_text(MODULE_ART, encoding="utf-8", newline="\n")
    return pages


def entry_a(motions: list[dict[str, str]]) -> dict[str, Any]:
    return {"id": "a", "page": "pages/a.html", "width": 640, "height": 400, "states": ["alt"], "motions": motions, "pdf": True}


def entry_of(ident: str, width: int = 640, **extra: Any) -> dict[str, Any]:
    return {"id": ident, "page": f"pages/{ident}.html", "width": width, "height": 400, **extra}


MOTIONS_A = [{"name": "slide", "animation": "slide"}, {"name": "fade", "animation": "opacity", "state": "alt"}]

SLOW_IMAGES = {"/held.svg": 2, "/never.svg": 15}  # seconds each file takes to arrive
BLUE_IMAGE = b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#0000ff"/></svg>'


class SlowImage(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        time.sleep(SLOW_IMAGES.get(self.path, 0))
        try:
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(BLUE_IMAGE)))
            self.end_headers()
            self.wfile.write(BLUE_IMAGE)
        except OSError:  # the browser gave up on a file that came too late
            pass

    def log_message(self, format: str, *args: Any) -> None:
        pass


def start_image_server() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowImage)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def write_image_page(temp: Path, server: ThreadingHTTPServer, name: str, image: str) -> str:
    """Write page `name`, whose state `open` adds one image, 200x100 at its top left, served slowly; return the image's URL."""
    url = f"http://127.0.0.1:{server.server_address[1]}/{image}.svg"
    page = ('<!doctype html>\n<html><head><meta charset="utf-8"><title>image</title>\n<style>html,body{margin:0}</style></head>\n'
            '<body>\n<script>\n'
            'let added = false;\n'
            'new MutationObserver(() => {\n'
            '  if (added || document.documentElement.getAttribute("data-capture-state") !== "open") { return; }\n'
            '  added = true;\n'
            '  const image = document.createElement("img");\n'
            '  image.alt = "";\n'
            '  image.style.cssText = "position:absolute;left:0;top:0;width:200px;height:100px";\n'
            f'  image.src = "{url}";\n'
            '  document.body.appendChild(image);\n'
            '}).observe(document.documentElement, { attributes: true, attributeFilter: ["data-capture-state"] });\n'
            '</script>\n</body></html>\n')
    (temp / "pages" / f"{name}.html").write_text(page, encoding="utf-8", newline="\n")
    return url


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


def scenario_a(temp: Path, browser: str | None) -> None:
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
    server = start_image_server()
    try:
        stuck = write_image_page(temp, server, "stuck", "never")
        pages = [entry_a(motions), entry_of("n", motions=[{"name": "late", "animation": "late"}]), entry_of("stuck", states=["open"])]
        code, envelope = run_capture(write_spec(temp, "d", pages), out, browser)
    finally:
        server.shutdown()
    require(code == 3 and envelope.get("status") == "blocked", f"D: exit {code}, status {envelope.get('status')!r}")
    wanted_stuck = f"stuck in state open: image {stuck} did not load within 10 s"
    require(wanted_stuck in problem_lines(envelope), f"D: lines are {problem_lines(envelope)}")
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
    pages = [entry_of("s", motions=[{"name": "blink", "animation": "blink"}]), entry_of("l"), entry_of("o", pdf=True), entry_of("u", pdf=True), entry_of("v", pdf=True),
             entry_of("held", states=["open"])]
    server = start_image_server()
    try:
        write_image_page(temp, server, "held", "held")
        code, envelope = run_capture(write_spec(temp, "f", pages), out, browser)
    finally:
        server.shutdown()
    require(code == 0 and envelope.get("status") == "complete", f"F: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    _, _, channels, rows = decode_png((out / "held--open.png").read_bytes())
    require(is_blue(*pixel(rows, channels, 100, 50)), f"F: held--open.png at (100, 50) is {pixel(rows, channels, 100, 50)}, not pure blue")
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


def expected(context: str, **faults: str) -> list[tuple[str, str, str]]:
    """(kind, element, context) for each element id, or id::pseudo, named under its kind."""
    return [(kind, f"#{name}", context) for kind, names in faults.items() for name in names.split()]


PAPER = ("runs", "wrap", "feet", "behind", "band", "snug", "later", "rise", "gap", "margin", "padded", "emptied", "ends",
         "least", "parts", "grouped", "imposed", "quirky", "rooted", "crest")


def scenario_i(temp: Path, browser: str | None) -> None:
    pages = [entry_of("clean", states=["menu"], pdf=True), entry_of("short"), entry_of("bad", states=["open"], pdf=True),
             entry_of("sound"), entry_of("lost"), entry_of("leaf", pdf=True), entry_of("sheet", pdf=True), entry_of("rows"),
             entry_of("ground", pdf=True), entry_of("slips"), entry_of("app"), entry_of("deep"),
             entry_of("pinned", states=["again"]), entry_of("tail", states=["open"]), entry_of("frost"), entry_of("rail"),
             entry_of("locked"), entry_of("grain", blank=["#dust"]), entry_of("zoomed"), entry_of("glass"), entry_of("foot")]
    paper = [entry_of(ident, pdf=True) for ident in PAPER]
    dense = [entry_of("dense", height=7000)]
    out, paper_out, dense_out = temp / "out-i", temp / "out-i-paper", temp / "out-i-dense"
    specs = [(write_spec(temp, "i", pages), out), (write_spec(temp, "i-paper", paper), paper_out),
             (write_spec(temp, "i-dense", dense), dense_out)]
    # Three captures side by side, which keeps the exercise well inside its deadline.
    with ThreadPoolExecutor(max_workers=len(specs)) as pool:
        runs = list(pool.map(lambda run: run_capture(run[0], run[1], browser), specs))
    defects: list[dict[str, Any]] = []
    for code, envelope in runs:
        require(code == 0 and envelope.get("status") == "complete",
                f"I: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
        defects += envelope["result"]["defects"]
    keys = {"id", "context", "kind", "element", "text", "count", "detail"}
    idents = tuple(item["id"] for item in [*pages, *paper, *dense])
    require(all(set(item) == keys and item["id"] in idents for item in defects), f"I: the entries are {defects}")
    mismatches: list[str] = []
    for ident, exact in (
        ("clean", []), ("short", [("overlapped", "#line", "640x400")]), ("sound", []),
        ("lost", expected("640x400", clipped="halved tilted below zoomed hollow third spaced", overflow="link1 link2 first-link",
                          contrast="under-sheet over-clear outline filtered masked inverted gradp::after zero second")),
        ("leaf", []), ("sheet", expected("640x400 in print", overflow="cover six wider", overlapped="last long opening")),
        ("rows", expected("640x400", overflow="fixed-link sticky-link plain column cut sum second-column aside",
                          clipped="ended", contrast="veiled")),
        ("ground", expected("640x400 in print", overflow="last-card", contrast="dark1 dark2 veiled")),
        ("slips", expected("640x400", clipped="fourth", overlapped="third t4 u4 u5 u6 u7 v7 y4 z4 m4 g1 g2 h1 h2 i7 l1 s4",
                           contrast="small middle")),
        ("app", expected("640x400", overlapped="row11")), ("deep", []),
        ("pinned", expected("640x400", overlapped="d7 g4 h7 k7") + expected("640x400 in state again", overlapped="d7 g4 h7 k7")),
        ("runs", expected("640x400 in print",
                          overlapped="a15 a16 a35 a36 d15 d16 e15 e16 heading span1 j17 j18 j37 j38 n4 n7 words1")),
        ("wrap", expected("640x400 in print", overlapped="long")), ("feet", expected("640x400 in print", overlapped="foot1 foot3")),
        ("behind", []), ("band", expected("640x400 in print", contrast="pale1 pale2")),
        ("snug", expected("640x400 in print", overlapped="a18 a19")),
        ("later", expected("640x400 in print", overlapped="words1")),
        ("rise", expected("640x400 in print", overlapped="a1 b1 b14 b15 b16 b29 b30 b31")),
        ("gap", expected("640x400 in print", overlapped="a17 a18")),
        ("margin", expected("640x400 in print", overlapped="a1 a19 a20 a21")),
        ("padded", expected("640x400 in print", overlapped="a1 a19 a20 a21 a39 a40")),
        ("emptied", expected("640x400 in print", overlapped="a1 a19 a20 a21 a39 a40")),
        ("ends", expected("640x400 in print", overlapped="a1 a19 a20 b1")),
        ("least", expected("640x400 in print", overlapped="a1")), ("parts", []),
        ("grouped", expected("640x400 in print", overlapped="a15 a16")),
        ("imposed", expected("640x400 in print", overlapped="a1 a19 a20 a21")),
        ("quirky", expected("640x400 in print", overlapped="a17 a18")), ("rooted", []),
        ("tail", expected("640x400", overlapped="a27 a28 a29 a30")
         + expected("640x400 in state open", overlapped="a27 a28 a29 a30")),
        ("frost", expected("640x400", contrast="a60 tool")), ("rail", expected("640x400", overlapped="mid tool under")),
        ("locked", expected("640x400", overlapped="low")),
        ("crest", expected("640x400 in print", overlapped="a1 a2 a19 a20 a21 a22 a39 a40")),
        ("grain", expected("640x400", overlapped="a19 a39 a40")), ("zoomed", expected("640x400", overlapped="a38 a39 a40")),
        ("glass", expected("640x400", contrast="low label badge")), ("foot", expected("640x400", overlapped="r20")),
        ("dense", expected("640x7000", overlapped="a1 a2"))):
        found = [(item["kind"], item["element"], item["context"]) for item in defects if item["id"] == ident]
        if sorted(found) != sorted(exact):
            mismatches.append(f"{ident}: missing {sorted(set(exact) - set(found))}, extra "
                              f"{[item for item in defects if item['id'] == ident and (item['kind'], item['element'], item['context']) not in exact]}")
    faults = [("overlapped", "#under"), ("overlapped", "#first"), ("overlapped", "#turned"), ("contrast", "#faint"),
              ("contrast", "#split"), ("contrast", "#mark"), ("contrast", "#gen::before"), ("contrast", "#host >>> #inner"),
              ("contrast", "#cell1"), ("clipped", "#two"), ("clipped", "#field")]
    screen = [*faults, ("overflow", "#wide"), ("overflow", "#rail")]
    wanted = [(kind, element, context) for context, found in (
        ("640x400", screen), ("640x400 in state open", [*screen, ("clipped", "#menu")]),
        ("640x400 in print", [*faults, ("overflow", "#print-wide"), ("clipped", "#scroller")])) for kind, element in found]
    bad = [item for item in defects if item["id"] == "bad"]
    got = [(item["kind"], item["element"], item["context"]) for item in bad]
    if sorted(got) != sorted(wanted):
        mismatches.append(f"bad: missing {sorted(set(wanted) - set(got))}, extra {sorted(set(got) - set(wanted))}, in {bad}")
    require(not mismatches, "I: " + "; ".join(mismatches))
    for item in defects:
        if item["id"] == "grain":
            under = "#photo" if item["element"] == "#a19" else "#bar"
            require(item["detail"] == f"under {under}", f"I: the covered text's detail is {item}")
    for item in bad:
        element, detail = item["element"], item["detail"]
        require(item["count"] == (3 if element == "#cell1" else 1), f"I: the count of {element} is {item}")
        require(element != "#under" or "#badge" in detail, f"I: the covered text's detail is {item}")
        require(element != "#faint" or detail == "2.3:1, needs 4.5:1", f"I: the faint text's detail is {item}")
    listing = sorted(path.name for path in out.iterdir())
    require(listing == sorted(["clean.png", "clean--menu.png", "clean.pdf", "short.png", "bad.png", "bad--open.png", "bad.pdf",
                               "sound.png", "lost.png", "leaf.png", "leaf.pdf", "sheet.png", "sheet.pdf", "rows.png", "ground.png",
                               "ground.pdf", "slips.png", "app.png", "deep.png", "pinned.png", "pinned--again.png",
                               "tail.png", "tail--open.png", "frost.png", "rail.png", "locked.png", "grain.png", "zoomed.png",
                               "glass.png", "foot.png"]),
            f"I: out holds {listing}")
    listing = sorted(path.name for path in dense_out.iterdir())
    require(listing == ["dense.png"], f"I: out holds {listing}")
    listing = sorted(path.name for path in paper_out.iterdir())
    require(listing == sorted(f"{ident}.{kind}" for ident in PAPER for kind in ("png", "pdf")), f"I: out holds {listing}")
    look_width, look_height, channels, look = decode_png((out / "bad.png").read_bytes())
    width, height, _, opened = decode_png((out / "bad--open.png").read_bytes())
    require((width, height) == (look_width, look_height), f"I: bad--open.png is {width}x{height}, the look {look_width}x{look_height}")
    left, right = 450 * channels, 510 * channels
    changed = [y for y in range(height) if (look[y] != opened[y] if not 300 <= y < 320
                                            else look[y][:left] != opened[y][:left] or look[y][right:] != opened[y][right:])]
    require(not changed, f"I: bad--open.png differs from the look outside the menu in rows {changed[:5]}")
    require(any(has_dark(opened[y], channels, 450, 510) for y in range(300, 320)), "I: the menu shows no dark ink")


def pdf_pictures(data: bytes) -> list[tuple[int, int, set[bytes]]]:
    """The width, height, and colours of each picture a PDF holds as it holds a canvas: Flate-compressed, three bytes a
    pixel, of the bitmap's size. One stored another way is skipped."""
    found: list[tuple[int, int, set[bytes]]] = []
    for match in re.finditer(rb"\bobj\s*<<((?:(?!endobj).)*?)>>\s*stream\r?\n", data, re.S):
        head = match.group(1)
        sizes = [re.search(rb"/" + key + rb"\s+(\d+)\b(?!\s+\d+\s+R)", head) for key in (b"Width", b"Height", b"Length")]
        width, height, length = (int(size.group(1)) if size else 0 for size in sizes)
        if not re.search(rb"/Subtype\s*/Image", head) or not re.search(rb"/Filter\s*/FlateDecode", head) or not length:
            continue
        pixels = zlib.decompress(data[match.end():match.end() + length])
        if len(pixels) == 3 * width * height:
            found.append((width, height, {pixels[at:at + 3] for at in range(0, len(pixels), 3)}))
    return found


def check_pdf_canvas(path: Path, width: int, height: int) -> None:
    pictures = [colours for across, down, colours in pdf_pictures(path.read_bytes()) if (across, down) == (width, height)]
    require(any(any(is_red(*colour) for colour in colours) and any(is_blue(*colour) for colour in colours) for colours in pictures),
            f"{path.name} holds no {width}x{height} picture with red and blue")


def holds_halves(rows: list[bytearray], channels: int, left: int, top: int, width: int, height: int) -> tuple[bool, bool]:
    """Whether the box of a PNG holds red and whether it holds blue."""
    part = rows[top:top + height]
    return span_has(part, channels, left, left + width, is_red), span_has(part, channels, left, left + width, is_blue)


def scenario_j(temp: Path, browser: str | None) -> None:
    refused = (
        (entry_of("empty"), "", "#never, #flat, #module, #resize, #covered, #closed, #framed, #sunk, "
                                "#cut, #lettered, #nested, #wrapped, #shut, #tinted, #split >>> #pane, #faint, "
                                "#inset, #apart, #borrowed, #lender"),
        (entry_of("opened", states=["open"]), " in state open", "#c"),
        (entry_of("printed", pdf=True), " in print", "#c"),
        (entry_of("once", fold=True), " in the first screen", "#c"),
        (entry_of("leaves", motions=[{"name": "out", "animation": "out"}]), " in motion out", "#c"),
        (entry_of("arrives", motions=[{"name": "in", "animation": "in"}]), " in motion in", "#c"),
        (entry_of("skipped"), "", "#drawn, #undrawn"),
        (entry_of("pushed", states=["open"]), " in state open", "#c"),
    )
    dimmed = [{"name": "dim", "animation": "filter", "state": "open"}]
    same = {"page": "pages/same.html", "width": 640, "height": 400, "states": ["open"], "motions": dimmed, "fold": True,
            "pdf": True}
    captured = [entry_of("slow", fold=True), entry_of("moving"), entry_of("signature", blank=["#signature"]),
                {"id": "judged", **same}, {"id": "named", **same, "blank": ["#two", "#gl"]},
                {**entry_of("skipped", blank=["#drawn", "#undrawn"], motions=[{"name": "slide", "animation": "slide"}]),
                 "id": "spared"}]
    edged = [entry_of("edges", fold=True, states=["veiled"], motions=[{"name": "slide", "animation": "move"}]),
             entry_of("lifted", states=["open"]), entry_of("framed"), entry_of("follows", pdf=True),
             {**entry_of("follows", pdf=True, blank=["#g", "#p"]), "id": "unjudged"}, entry_of("long", pdf=True),
             entry_of("clipped", blank=["#spare"])]
    pages = [[entry] for entry, _, _ in refused] + [edged, captured, [entry_of("signature", blank="#signature")]]
    specs = [(write_spec(temp, f"j-{number}", entries), temp / f"out-j-{number}") for number, entries in enumerate(pages)]
    # One capture for each refused entry, side by side, since each waits out the whole time a canvas has.
    with ThreadPoolExecutor(max_workers=8) as pool:
        runs = list(pool.map(lambda run: run_capture(run[0], run[1], browser), specs))
    for (entry, where, names), (code, envelope), (_, out) in zip(refused, runs, specs):
        lines = problem_lines(envelope)
        require(code == 3 and envelope.get("status") == "blocked", f"J: {entry['id']}: exit {code}, lines {lines}")
        skips = "is in a content-visibility: auto section that the browser skips off screen"
        wanted = f"{entry['id']}{where}: canvas {names} " + (skips if entry["id"] in ("skipped", "pushed")
                                                           else "shows nothing, shows one flat colour, or is covered, 10 s after")
        require(len(lines) == 1 and lines[0].startswith(wanted), f"J: {entry['id']}'s lines are {lines}")
        require(not out.exists(), f"J: {out} exists")
    (code, envelope), (_, out) = runs[-1], specs[-1]
    lines = problem_lines(envelope)
    require(code == 3 and len(lines) == 1 and "(signature).blank must be a list of canvas names" in lines[0],
            f"J: a blank that is a string: exit {code}, lines {lines}")
    require(not out.exists(), "J: out exists after a refused spec")
    (code, envelope), (_, out) = runs[-2], specs[-2]
    require(code == 0 and envelope.get("status") == "complete", f"J: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    require(envelope["result"]["defects"] == [], f"J: the defects are {envelope['result']['defects']}")
    for name in ("slow.png", "slow--fold.png"):
        _, _, channels, rows = decode_png((out / name).read_bytes())
        halves = pixel(rows, channels, 60, 60), pixel(rows, channels, 100, 60)
        require(is_red(*halves[0]) and is_blue(*halves[1]), f"J: {name} holds {halves}, not red and blue")
    for name in (".png", "--fold.png", "--open.png", "--dim.png"):
        judged, named = decode_png((out / f"judged{name}").read_bytes()), decode_png((out / f"named{name}").read_bytes())
        require(judged == named, f"J: judged{name} differs from the image of the page whose canvases are not checked")
    _, width, channels, rows = decode_png((out / "judged.png").read_bytes())
    reds = [y for y, row in enumerate(rows) if span_has([row], channels, 0, 640, is_red)]
    blues = [y for y, row in enumerate(rows) if span_has([row], channels, 0, 640, is_blue)]
    for found, colour in ((reds, "red"), (blues, "blue")):
        require(bool(found) and found[-1] - found[0] > 60, f"J: judged.png lacks {colour} in one of its canvases: rows {found}")
    for name in ("judged", "named"):
        check_pdf_canvas(out / f"{name}.pdf", 100, 40)
    _, _, channels, rows = decode_png((out / "spared.png").read_bytes())
    require(holds_halves(rows, channels, 0, 0, 120, 40) == (True, True), "J: spared.png lacks red or blue in its top canvas")

    (code, envelope), (_, out) = runs[-3], specs[-3]
    require(code == 0 and envelope.get("status") == "complete", f"J: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    require(envelope["result"]["defects"] == [], f"J: the defects are {envelope['result']['defects']}")
    boxes = {"edges.png": [(0, 390, 120, 40), (150, 390, 120, 40), (300, 380, 120, 40), (50, 100, 200, 40)],
             "lifted--open.png": [(0, 0, 120, 40)], "framed.png": [(440, 100, 120, 40), (440, 180, 120, 40)],
             "follows.png": [(0, 0, 120, 40)], "clipped.png": [(0, top, 120, 40) for top in range(0, 240, 40)]}
    for name, places in boxes.items():
        _, _, channels, rows = decode_png((out / name).read_bytes())
        for place in places:
            require(holds_halves(rows, channels, *place) == (True, True), f"J: {name} lacks red or blue in {place}")
    _, _, channels, rows = decode_png((out / "framed.png").read_bytes())
    require(holds_halves(rows, channels, 440, 260, 120, 40) == (False, False), "J: framed.png shows the canvas clipped away")
    for name, width in ((name, width) for name in ("follows", "unjudged", "long") for width in (120, 100)):
        check_pdf_canvas(out / f"{name}.pdf", width, 40)


def scenario_k(temp: Path, browser: str | None) -> None:
    jolter = temp / "jolter.py"
    jolter.write_text(JOLTER, encoding="utf-8", newline="\n")
    moved = [{"name": "move", "animation": "move"}]
    # Each with the images the jolter must have disturbed, in a process of its own; the longest captures first.
    jolts = (
        ("held", "in the look,in the first screen,in motion", entry_of("missed", fold=True, motions=moved)),
        ("stuck", "in the look", {**entry_of("wiped"), "id": "stuck"}),
        ("jolted", "in the look,in print", {**entry_of("follows", pdf=True), "id": "jolted"}),
        ("wiped", "in the look", entry_of("wiped")),
        ("held", "in print", entry_of("misprinted", pdf=True)),
        ("held", "in state two", entry_of("misplayed", states=["one", "two"])),
        ("moved", "in the look,in the first screen", entry_of("moved", fold=True)),
    )
    swept: dict[str, Any] = {"states": ["shut", "open"], "motions": [{"name": "sweep", "animation": "sweep", "state": "open"}]}
    refused = (
        (entry_of("veiled", states=["open"], pdf=True), "#a in state open, #b in print"),
        (entry_of("swept", **swept), "#c in motion sweep"),
    )
    captured = [entry_of("peeped", **swept), entry_of("opened-later", states=["open"], pdf=True),
                entry_of("renamed", states=["open"])]
    pages = [[entry] for entry, _ in refused] + [captured]
    specs = [(write_spec(temp, f"k-{number}", entries), temp / f"out-k-{number}") for number, entries in enumerate(pages)]
    outs = {entry["id"]: temp / f"out-k-{entry['id']}" for _, _, entry in jolts}

    def disturbed(mode: str, images: str, entry: dict[str, Any]) -> subprocess.CompletedProcess[bytes]:
        ident = entry["id"]
        command = [sys.executable, str(jolter), mode, images, str((ROOT / CLI).with_name("capture.py")), "--repo-root",
                   str(ROOT), "--spec", str(write_spec(temp, f"k-{ident}", [entry])), "--out", str(outs[ident])]
        if browser:
            command += ["--browser", browser]
        return subprocess.run(command, cwd=ROOT, capture_output=True, check=False)

    with ThreadPoolExecutor(max_workers=8) as pool:
        processes = [pool.submit(disturbed, *jolt) for jolt in jolts]
        runs = list(pool.map(lambda run: run_capture(run[0], run[1], browser), specs))
    for (_, _, entry), pending in zip(jolts, processes):
        ident, process = entry["id"], pending.result()
        said = process.stdout.decode("utf-8", "replace")
        if ident == "stuck":
            line = ("stuck: canvas #c is cleared when the browser resizes the page for a picture; draw it again on resize, "
                    "or capture the page again")
            require(process.returncode == 1 and said.splitlines() == [line], f"K: stuck: exit {process.returncode}, {said[-600:]!r}")
            require(not outs[ident].exists(), f"K: {outs[ident]} exists")
        else:
            require(process.returncode == 0, f"K: {ident}: exit {process.returncode}, {said[-600:]!r} "
                                             f"{process.stderr.decode('utf-8', 'replace')[-600:]!r}")
    for ident, name in (("jolted", "jolted.png"), ("wiped", "wiped.png"), ("missed", "missed.png"),
                        ("missed", "missed--fold.png"), ("misplayed", "misplayed--two.png")):
        _, _, channels, rows = decode_png((outs[ident] / name).read_bytes())
        require(holds_halves(rows, channels, 0, 0, 120, 40) == (True, True), f"K: {name} lacks red or blue in its canvas")
    for name in ("moved.png", "moved--fold.png"):
        _, _, channels, rows = decode_png((outs["moved"] / name).read_bytes())
        for top in (100, 180):
            require(holds_halves(rows, channels, 440, top, 120, 40) == (True, True), f"K: {name} lacks red or blue at {top}")
    width, height, channels, rows = decode_png((outs["missed"] / "missed--move.png").read_bytes())
    require(holds_halves(rows, channels, 0, 0, width, height) == (True, True), "K: missed--move.png lacks red or blue")
    for width in (120, 100):
        check_pdf_canvas(outs["jolted"] / "jolted.pdf", width, 40)
    check_pdf_canvas(outs["misprinted"] / "misprinted.pdf", 120, 40)
    for (entry, names), (code, envelope), (_, out) in zip(refused, runs, specs):
        lines = problem_lines(envelope)
        wanted = (f"{entry['id']}: canvas {names} is covered in every image that should show it; uncover it, or, only if it "
                  'is meant to be hidden, name it in the entry\'s "blank"')
        require(code == 3 and envelope.get("status") == "blocked" and lines == [wanted],
                f"K: {entry['id']}: exit {code}, lines {lines}")
        require(not out.exists(), f"K: {out} exists")
    (code, envelope), (_, out) = runs[-1], specs[-1]
    require(code == 0 and envelope.get("status") == "complete",
            f"K: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    require(envelope["result"]["defects"] == [], f"K: the defects are {envelope['result']['defects']}")
    width, height, channels, rows = decode_png((out / "peeped--sweep.png").read_bytes())
    require(holds_halves(rows, channels, 0, 0, width, height) == (True, True), "K: peeped--sweep.png lacks red or blue")
    check_pdf_canvas(out / "opened-later.pdf", 120, 40)


def scroll_motion(name: str, animation: str = "slide") -> dict[str, Any]:
    return {"motions": [{"name": name, "animation": animation}]}


def in_frame(index: int, left: int, top: int) -> tuple[int, int]:
    """Where a point of the viewport lies in frame `index` of a scroll strip of 640 px frames in one row."""
    return 16 + index * 656 + left, 56 + top


def scenario_l(temp: Path, browser: str | None) -> None:
    glide = entry_of("glide", **scroll_motion("glide"))
    timelines = [{"name": "bar", "animation": "fill"}, {"name": "inner", "animation": "slide"}]
    captured = [glide, entry_of("reach", **scroll_motion("reach")), entry_of("timelines", motions=timelines),
                entry_of("several", **scroll_motion("several")), entry_of("faded"),
                entry_of("reveal", **scroll_motion("bar", "fill")), entry_of("redrawn", **scroll_motion("box"))]
    refused = (
        ("delayed", "has a delay or end delay, which a scroll range cannot carry; state it in animation-range"),
        ("mixed", "matches both timed and scroll-driven animations"),
        ("endless", "has a scroll range of no length"),
        ("still", "has a timeline with nothing to scroll"),
        ("tiny", "can scroll through too little of its range for six distinct positions"),
        ("back", "asked for 800 px of scroll and its timeline does not stand there"),
        ("listened", "matches no running animation named slide"),
    )
    calm = {"page": "pages/calm.html", "width": 640, "height": 400, "states": ["s"], "fold": True, "pdf": True}
    specs = [(write_spec(temp, f"l-{name}", pages), temp / f"out-l-{name}") for name, pages in (
        ("captured", captured),
        ("cleared", [entry_of("cleared", **scroll_motion("box"))]),
        ("wide", [{**glide, "width": 3200}]),
        ("refused", [entry_of(ident, **scroll_motion("slide")) for ident, _ in refused]),
        ("calm", [{**calm, "id": "calm", "reduced_motion": True}, {**calm, "id": "lively"}]),
        ("odd", [entry_of("calm", reduced_motion="yes")]),
        ("shown", [entry_of("stroked", **scroll_motion("line", "draw")), entry_of("headed", **scroll_motion("bar", "fill")),
                   entry_of("escaped", **scroll_motion("slide")), entry_of("slipped", **scroll_motion("slide")),
                   entry_of("floated", **scroll_motion("slide")), entry_of("twisted", **scroll_motion("slide"))]),
        ("barred", [entry_of(ident, **scroll_motion("slide")) for ident in (
            "hidden", "trapped", "inset", "cushioned", "spilled", "rotated", "spanned", "sealed", "blurred", "smoked",
            "primed", "misted", "poised")]),
    )]
    # Side by side: a canvas cleared for good is waited for at each of its positions, twice.
    with ThreadPoolExecutor(max_workers=len(specs)) as pool:
        runs = list(pool.map(lambda run: run_capture(run[0], run[1], browser), specs))
    for at, (spec, _) in zip((0, 2, 4), (specs[0], specs[2], specs[4])):
        code, envelope = runs[at]
        require(code == 0 and envelope.get("status") == "complete",
                f"L: {spec.name}: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    captures = runs[0][1]["result"]["captures"]
    motions = {(item["id"], item["motion"]): item for item in captures if item["kind"] == "motion"}
    keys = {"id", "kind", "file", "motion", "frames_px", "scroll_range", "easing"}
    require(len(motions) == 7 and all(set(item) == keys for item in motions.values()), f"L: the motions are {motions}")
    for name, positions, written in (
        (("glide", "glide"), [800, 838, 877, 915, 954, 992], "entry 0% cover 40%"),
        (("reach", "reach"), [0, 14, 28, 42, 56, 70], "cover 0% cover 100%"),
        (("timelines", "bar"), [0, 200, 400, 600, 800, 1000], "0% 100%"),
        (("timelines", "inner"), [0, 48, 96, 144, 192, 240], "cover 0% cover 100%"),
        (("several", "several"), [200, 296, 392, 488, 584, 680], "cover 0% cover 100%"),
        (("reveal", "bar"), [0, 200, 400, 600, 800, 1000], "0% 100%"),
        (("redrawn", "box"), [600, 696, 792, 888, 984, 1080], "cover 0% cover 100%"),
    ):
        item = motions[name]
        require((item["frames_px"], item["scroll_range"], item["easing"]) == (positions, written, "linear"),
                f"L: {name} reports {item}")
    out = specs[0][1]
    _, _, channels, rows = decode_png((out / "glide--glide.png").read_bytes())
    for index, position in enumerate(motions[("glide", "glide")]["frames_px"]):
        left, top = in_frame(index, 0, 0)
        reds = [y for y in range(top, top + 400) if span_has([rows[y]], channels, left, left + 640, is_red)]
        if 1200 - position >= 400:
            require(not reds, f"L: the glide frame at {position} px shows the box, which is below the viewport")
            continue
        require(bool(reds), f"L: the glide frame at {position} px lacks the box")
        first = next(x for x in range(left, left + 640) if is_red(*pixel(rows, channels, x, reds[0])))
        travelled = 200 * (position - 800) / 192
        require(abs(reds[0] - top - (1200 - position)) <= 2 and abs(first - left - travelled) <= 2,
                f"L: at {position} px the box stands at ({first - left}, {reds[0] - top}), not ({travelled:.1f}, {1200 - position})")
    _, _, channels, rows = decode_png((out / "timelines--bar.png").read_bytes())
    empty, full = pixel(rows, channels, *in_frame(0, 5, 5)), pixel(rows, channels, *in_frame(5, 600, 5))
    require(not is_red(*empty) and is_red(*full), f"L: the bar is {empty} at first and {full} at last")
    _, _, channels, rows = decode_png((out / "timelines--inner.png").read_bytes())
    for index in range(1, 5):
        left, top = in_frame(index, 0, 100)
        require(span_has(rows[top:top + 200], channels, left, left + 300, is_blue), f"L: nested frame {index} lacks its box")
    _, _, channels, rows = decode_png((out / "faded.png").read_bytes())
    require(any(has_dark(rows[y], channels, 40, 340) for y in range(1000, 1048)), "L: the look lacks the fading words")
    require(is_red(*pixel(rows, channels, 240, 80)) and not is_red(*pixel(rows, channels, 40, 80)),
            "L: the look's timed box is not at its end")
    _, _, channels, rows = decode_png((out / "reveal--bar.png").read_bytes())
    shy = pixel(rows, channels, *in_frame(2, 80, 340))
    require(is_blue(*shy), f"L: the revealed box is {shy} at 400 px, not opaque blue")
    _, _, channels, rows = decode_png((out / "redrawn--box.png").read_bytes())
    for index, position in enumerate((696, 792, 888, 984), start=1):
        left, top = in_frame(index, 300, 1020 - position)
        require(holds_halves(rows, channels, left, top, 120, 40) == (True, True), f"L: the canvas is not painted at {position} px")
    (code, envelope), (_, out) = runs[1], specs[1]
    lines = problem_lines(envelope)
    wanted = "cleared in motion box: canvas #c shows nothing, shows one flat colour, or is covered, 10 s after"
    require(code == 3 and len(lines) == 1 and lines[0].startswith(wanted), f"L: cleared: exit {code}, lines {lines}")
    require(not out.exists(), f"L: {out} exists")
    wide = next(item for item in runs[2][1]["result"]["captures"] if item["kind"] == "motion")
    width, height = struct.unpack(">II", Path(wide["file"]).read_bytes()[16:24])
    require(len(wide["frames_px"]) == 6 and width == 5 * 3200 + 6 * 16 and width <= 16384 and height > 2 * 400,
            f"L: the wide strip is {width}x{height} for {wide['frames_px']}")
    (code, envelope), (_, out) = runs[3], specs[3]
    lines = problem_lines(envelope)
    wanted_lines = [f"{ident}: motion slide {said}" for ident, said in refused]
    require(code == 3 and len(lines) == len(wanted_lines) and all(line.startswith(want) for line, want in zip(lines, wanted_lines)),
            f"L: refusals: exit {code}, lines {lines}")
    require(not out.exists(), f"L: {out} exists")
    (code, envelope), (_, out) = runs[4], specs[4]
    captures = envelope["result"]["captures"]
    require([item["id"] for item in captures] == ["calm"] * 4 + ["lively"] * 4
            and all(item.get("reduced_motion") is True if item["id"] == "calm" else "reduced_motion" not in item for item in captures),
            f"L: the captures are {captures}")
    for ident, colour, box in (("calm", is_blue, [0, 0, 240, 150]), ("lively", is_red, [0, 0, 480, 300])):
        for suffix in (".png", "--fold.png", "--s.png"):
            _, _, channels, rows = decode_png((out / f"{ident}{suffix}").read_bytes())
            found = pixel(rows, channels, 50, 50), pixel(rows, channels, 250, 50)
            require(all(colour(*one) for one in found), f"L: {ident}{suffix} holds {found}")
        boxes = re.findall(rb"/MediaBox\s*\[([^\]]*)\]", (out / f"{ident}.pdf").read_bytes())
        require(bool(boxes) and numbers_of(boxes[0].decode("ascii")) == box, f"L: {ident}.pdf's first MediaBox is {boxes[:1]}")
    (code, envelope), (_, out) = runs[5], specs[5]
    lines = problem_lines(envelope)
    require(code == 3 and len(lines) == 1 and "(calm).reduced_motion must be true or false" in lines[0],
            f"L: a reduced_motion that is a string: exit {code}, lines {lines}")
    require(not out.exists(), "L: out exists after a refused spec")
    (code, envelope), (spec, out) = runs[6], specs[6]
    require(code == 0 and envelope.get("status") == "complete",
            f"L: {spec.name}: exit {code}, status {envelope.get('status')!r}: {problem_lines(envelope)}")
    shown = {item["id"]: item for item in envelope["result"]["captures"] if item["kind"] == "motion"}
    for ident in ("headed", "escaped", "slipped", "floated", "twisted"):
        require((shown[ident]["frames_px"], shown[ident]["scroll_range"]) == ([0, 520, 1040, 1560, 2080, 2600], "0% 100%"),
                f"L: {ident} reports {shown[ident]}")
    drawn = shown["stroked"]["frames_px"]
    require(len(drawn) == 6 and all(later > earlier for earlier, later in zip(drawn, drawn[1:]))
            and shown["stroked"]["scroll_range"] == "cover 0% cover 100%", f"L: stroked reports {shown['stroked']}")
    for page, strip in (("stroked", "line"), ("headed", "bar"), ("escaped", "slide"), ("slipped", "slide"),
                         ("floated", "slide"), ("twisted", "slide")):
        width, _, channels, rows = decode_png((out / f"{page}--{strip}.png").read_bytes())
        require(span_has(rows, channels, 0, width, is_red), f"L: {page}--{strip}.png holds no red")
    (code, envelope), (_, out) = runs[7], specs[7]
    lines = problem_lines(envelope)
    shows_no_part = "shows no part of a matched element in any frame"
    wanted_lines = [f"{ident}: motion slide {said}" for ident, said in (
        ("hidden", shows_no_part), ("trapped", shows_no_part), ("inset", "has a view timeline inset of "),
        ("cushioned", "has a view timeline inset of "), ("spilled", shows_no_part), ("rotated", shows_no_part),
        ("spanned", shows_no_part), ("sealed", shows_no_part),
        ("blurred", shows_no_part), ("smoked", shows_no_part), ("primed", shows_no_part), ("misted", shows_no_part),
        ("poised", shows_no_part))]
    require(code == 3 and len(lines) == len(wanted_lines) and all(line.startswith(want) for line, want in zip(lines, wanted_lines)),
            f"L: barred: exit {code}, lines {lines}")
    require(not out.exists(), f"L: {out} exists")


SCENARIOS = {"a": scenario_a, "b": scenario_b, "c": scenario_c, "d": scenario_d, "e": scenario_e, "f": scenario_f,
             "g": scenario_g, "h": scenario_h, "i": scenario_i, "j": scenario_j, "k": scenario_k, "l": scenario_l}


def exercise(browser: str | None, font: str | None, letters: list[str]) -> None:
    face = find_font(font)
    with tempfile.TemporaryDirectory(prefix="canon-capture-exercise-", ignore_cleanup_errors=True) as temporary:
        temp = Path(temporary).resolve()
        write_pages(temp, face)
        for letter in letters:
            SCENARIOS[letter](temp, browser)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", help="path to a Chrome, Edge, or other Chromium-based browser")
    parser.add_argument("--font", help="path to a font file for the throwaway pages")
    parser.add_argument("--only", required=True, help=f"the scenarios to run, by their letters from {''.join(SCENARIOS)}")
    arguments = parser.parse_args(sys.argv[1:])
    letters = sorted(set(arguments.only))
    if not letters or any(letter not in SCENARIOS for letter in letters):
        parser.error(f"--only takes letters from {''.join(SCENARIOS)}, not {arguments.only!r}")
    try:
        exercise(arguments.browser, arguments.font, letters)
    except Exception as exc:
        print(f"Canon capture exercise failed: {exc}", file=sys.stderr)
        return 1
    print(f"Canon capture exercise passed: scenarios {''.join(letters)}.")
    return 0
