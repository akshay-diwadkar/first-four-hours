#!/usr/bin/env python3
"""Drive canon's shipped hub in a headless Chrome or Edge with real mouse and key input on throwaway content."""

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
import base64
import json
import math
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from collections.abc import Callable
from typing import Any

from exercise_canon_capture import decode_png
from exercise_paper_runtime import ExerciseError, Session, find_browser

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skills" / "workbench" / "canon" / "scripts" / "cli.py"
SAMPLE = ROOT / "tests" / "skills" / "canon" / "hub-sample"
CHECKS = ("installed", "mark-drawn", "mark-version", "design-keys", "notready-note", "screen-keys", "design-thesis", "brief-notes", "section-notes", "mark-remove", "screen-panel", "clear-undo", "switch-strip", "full-size", "selection", "change-labels", "change-fold", "change-wrap", "change-focus")
PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
NOT_READY = "It failed its check, so you can't choose it yet. Here is what's wrong, and what you can do with it."
WAVE = {"file": "wave.svg", "status": "new"}
TOKEN = "promisebesideplanspricingproductviewfullwidthheadingfacecopy"
LONG: dict[str, Any] = {
    "art": [WAVE, {"file": "mark.svg", "status": "changed"}, {"file": "hero-scene-for-pricing-1.svg", "status": "new"}],
    "part": "Structure and layout, the reading order of the first screen and each block of it",
    "now": ("A centred promise, then the product view below it, the promise set in the heading face with one line of support beneath it, "
            "and the product view framed at the full width of the page under both on every page of the site, so visitors read the promise first and the console after it."),
    "would": ("A centred promise, then the product view below it, the promise set in the heading face with one line of support beneath it, "
              "and the product view framed at the full width of the page under both, on every page of the site but pricing. "
              "On the pricing page the plans sit beside the promise, and the product view follows below them, held in one file called " + TOKEN +
              " so that nothing about the order is left to chance. Rejected: a split hero with the promise beside the product view on every page, "
              "and a promise that moves from page to page. Reason: the product view needs the full width to show the console at a size that can be read, "
              "and a promise in the same place on every page tells a visitor where they are before what is in front of them; on pricing the plans are what "
              "a visitor came to compare, so they sit where the eye lands first. This holds on every page."),
    "reason": ("You kept asking for the promise to sit nearer the top of the page, and the old rule left it far beneath the fold on a short laptop, "
               "so a first visit began with the picture and not with the offer made."),
    "reactions": ["Make the offer the first thing we see"],
}
def _render(ident: str) -> dict[str, Any]:
    return {"id": ident, "width": 1440, "height": 900, "look": str(SAMPLE / "shots" / "screen.svg")}


HOVER = {"name": "hover", "file": str(SAMPLE / "shots" / "screen.svg")}
CAPTURE = "desktop" + "widepricingpagecapture" * 12
CHANGES: tuple[tuple[str, str, dict[str, Any]], ...] = (
    ("amendment", "Amendment", {"art": [WAVE, {"file": "mark.svg", "status": "changed"}]}),
    ("long", "Amendment", LONG),
    ("override", "Override", {}),
    ("asbuilt", "Override", {"as_built": True, "art": [{"file": "wave.svg", "status": "changed"}]}),
    ("wide", "Amendment", {
        "art": [{"file": "価格ページの見出しの画像.svg", "status": "new"}, {"file": "\u0d2e" * 12 + ".svg", "status": "new"},
                {"file": "새로운가격페이지그림파일.svg", "status": "new"}],
        "part": ("最初の画面の構成と読む順序" * 4)[:40],
        "now": "約束を中央に置き、その下に製品の画面を全幅で見せる。" * 12,
        "would": "約束を中央に置き、その下に製品の画面を全幅で見せる。" * 16,
        "reason": "日本語の名前でも規則が読めるように。",
    }),
    ("token", "Amendment", {
        "reason": "Visitors paste the pricing link into chat.",
        "reactions": ["See https://example.com/" + "pricingplansbesidethepromise" * 5],
        "part": "Pricingpageorder" * 5,
        "art": [WAVE],
        "before": [{**_render(CAPTURE), "states": [{"name": "pricingplanshoverstate" * 12, "file": str(SAMPLE / "shots" / "screen.svg")}]}],
        "after": [_render(CAPTURE)],
    }),
    ("tall", "Amendment", {"after": [{**_render("after-desktop"), "height": 3600, "look": str(SAMPLE / "shots" / "long.svg")}]}),
)
TALL = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1440 1600" width="1440" height="1600"><rect width="1440" height="1600" fill="#efe9dc"/>'
        '<rect x="80" y="60" width="1280" height="120" fill="#5b7f95"/><rect x="80" y="1420" width="1280" height="120" fill="#a8603f"/></svg>')
KEY = "'canon-hub:' + location.pathname + ':round-1'"
FOLD = ("(() => { const p = document.querySelector('.pair'); if (!p) return null; const frames = [...document.querySelectorAll('.pair .frame')].map(f => f.getBoundingClientRect());"
        " return {bottom: p.closest('.stage-view').getBoundingClientRect().bottom + document.querySelector('#main').scrollTop, inner: innerHeight,"
        " frames: frames.map(r => [Math.round(r.width), Math.round(r.height)])}; })()")


CARDS = ("(() => [...document.querySelectorAll('.cards3 .card>p')].map(p => { const k = p.parentElement, a = k.querySelector('.art-files'), r = k.getBoundingClientRect(), c = getComputedStyle(k, '::after');"
         " return {title: k.querySelector('h3').textContent, scrollHeight: p.scrollHeight, clientHeight: p.clientHeight, scrollTop: p.scrollTop, scrollWidth: p.scrollWidth,"
         " clientWidth: p.clientWidth, more: p.classList.contains('more'), tabindex: p.getAttribute('tabindex'), height: r.height, bottom: r.bottom,"
         " cue: c.content, art: a ? a.getBoundingClientRect().bottom : null, pbottom: p.getBoundingClientRect().bottom,"
         " cuetop: c.content === 'none' ? null : r.bottom - parseFloat(getComputedStyle(k).borderBottomWidth) - parseFloat(c.bottom) - parseFloat(c.height)}; }))()")
RULE = "document.querySelectorAll('.cards3 .card>p')[1]"
LOADED = "document.fonts.status === 'loaded' && document.querySelectorAll('.cards3 .card').length === 3"
WRAP = ("(() => { const v = document.querySelector('.view'), edge = v.getBoundingClientRect().right - parseFloat(getComputedStyle(v).paddingRight), m = document.querySelector('#main');"
        " const sets = {lede: ['.view-h .lede', 1, 1], h3: ['.cards3 h3', 3, 3], strip: ['.toolbar .segw', 1, 1e9], cap: ['.pair figcaption', 2, 2], foot: ['.viewer-foot span', 2, 2]};"
        " const bad = []; for (const [k, [sel, lo, hi]] of Object.entries(sets)) { const es = [...document.querySelectorAll(sel)];"
        " if (es.length < lo || es.length > hi) bad.push(k + ' count ' + es.length);"
        " es.forEach(e => { if (e.scrollWidth > e.clientWidth + 1 || e.getBoundingClientRect().right > edge + 0.5) bad.push(k + ' ' + e.textContent.trim().slice(0, 30)); }); }"
        " const c = [...document.querySelectorAll('.cards3 .card')].pop().getBoundingClientRect();"
        " const lines = [...document.querySelectorAll('.toolbar .seg button')].filter(b => { const g = document.createRange(); g.selectNodeContents(b); return new Set([...g.getClientRects()].map(r => Math.round(r.top))).size > 1; }).length;"
        " return {bad, lines, main: [m.scrollWidth, m.clientWidth], doc: [document.documentElement.scrollWidth, innerWidth], card: [c.right, c.bottom], inner: [innerWidth, innerHeight]}; })()")
SIDE = ("(() => { const s = document.querySelector('#side'), o = document.querySelector('.overlay'), n = s.querySelector('[data-note]');"
        " return {overflow: getComputedStyle(s).overflowY, bottom: s.getBoundingClientRect().bottom, inner: innerHeight, page: o.scrollHeight - o.clientHeight,"
        " scrollHeight: s.scrollHeight, clientHeight: s.clientHeight, top: s.scrollTop, more: s.classList.contains('more'), cue: getComputedStyle(s, '::after').content,"
        " note: n ? n.getBoundingClientRect().bottom : null}; })()")
READER = ("(() => { const s = document.querySelector('.side.reader'), n = document.querySelector('main.readonly .ro-note'); if (!s || !n) return null;"
          " const q = n.getBoundingClientRect(); return {top: s.getBoundingClientRect().top, max: parseFloat(getComputedStyle(s).maxHeight), inner: innerHeight, note: [q.height, q.bottom]}; })()")
STRIP_W = "[...document.querySelectorAll('.segw')].find(e => e.querySelector('[data-cdev]'))"
STRIP = ("(() => { const w = " + STRIP_W + ", s = w.querySelector(':scope > .seg'), bs = [...s.querySelectorAll('[data-cdev]')], m = document.querySelector('#main');"
         " const r = w.querySelector(':scope > .segarr.r'), l = w.querySelector(':scope > .segarr.l'), rr = r.getBoundingClientRect(), hit = document.elementFromPoint(rr.left + rr.width / 2, rr.top + rr.height / 2);"
         " const lines = bs.map(b => { const g = document.createRange(); g.selectNodeContents(b); return new Set([...g.getClientRects()].map(q => Math.round(q.top))).size; });"
         " return {overflow: getComputedStyle(s).overflowX, scrollWidth: s.scrollWidth, clientWidth: s.clientWidth, nowrap: bs.every(b => getComputedStyle(b).whiteSpace === 'nowrap'), lines,"
         " right: w.getBoundingClientRect().right, edge: (w.closest('.stage-view') || document.querySelector('.stage-view')).getBoundingClientRect().right, main: [m.scrollWidth, m.clientWidth],"
         " cl: w.classList.contains('cl'), cr: w.classList.contains('cr'), arrow: getComputedStyle(r).display, hit: !!hit && r.contains(hit), back: getComputedStyle(l).display, left: s.scrollLeft}; })()")
LAST = ("(() => { const w = " + STRIP_W + ", s = w.querySelector(':scope > .seg'), b = [...s.querySelectorAll('[data-cdev]')].pop(), q = b.getBoundingClientRect(), t = s.getBoundingClientRect();"
        " const meets = [...document.querySelectorAll('.segarr')].filter(a => getComputedStyle(a).display !== 'none').map(a => a.getBoundingClientRect())"
        ".filter(a => a.left < q.right && q.left < a.right && a.top < q.bottom && q.top < a.bottom).length;"
        " return {on: b.classList.contains('on'), inside: q.left >= t.left - 0.5 && q.right <= t.right + 0.5 && q.top >= t.top - 0.5 && q.bottom <= t.bottom + 0.5, meets, cr: w.classList.contains('cr')}; })()")
SETTLED = "document.getAnimations().every(a => a.playState === 'finished')"
# True once, for 10 animation frames in a row, nothing has scrolled and the first screen's side panel cue fits its scroll position, as cueSide tests it.
STILL = ("new Promise(done => { let last, frames = 0, over = false; const end = setTimeout(() => { over = true; done(false); }, 5000);"
         " const tick = () => { if (over) return; const now = [...document.querySelectorAll('*')].map(e => e.scrollLeft + ',' + e.scrollTop).join(';');"
         " const s = document.querySelector('.overlay #side'), cued = !s || s.classList.contains('more') === (s.scrollHeight - s.clientHeight - s.scrollTop > 1);"
         " frames = cued && now === last ? frames + 1 : 0; last = now;"
         " if (frames < 10) { requestAnimationFrame(tick); return; } clearTimeout(end); done(true); }; requestAnimationFrame(tick); })")
# Holds each scroll event of the side panel back from the hub for 500 ms, to widen the race --repeat runs.
LATE = "(() => { const s = document.querySelector('.overlay #side'), heard = s.onscroll; s.onscroll = e => setTimeout(() => heard.call(s, e), 500); })()"
ROW = ("(() => { const t = document.querySelector('#main .toolbar'), k = t.querySelector('[data-mark]'), m = document.querySelector('#main'), ws = [...t.querySelectorAll(':scope > .segw')], tr = t.getBoundingClientRect();"
       " const kids = [...t.children].filter(e => getComputedStyle(e).display !== 'none'), seg = w => w.querySelector(':scope > .seg');"
       " return {label: k ? k.textContent.trim() : null, height: tr.height, tallest: Math.max(...kids.map(e => e.getBoundingClientRect().height)), mark: k ? k.getBoundingClientRect().right : null, right: tr.right,"
       " scroll: [t.scrollWidth, t.clientWidth], main: [m.scrollWidth, m.clientWidth], cr: ws[0].classList.contains('cr'), first: ws[0].getBoundingClientRect().width,"
       " others: ws.slice(1).map(w => [seg(w).scrollWidth, seg(w).clientWidth])}; })()")
CAP = ("(() => { const f = document.querySelector('.focus.read .viewer-foot'), c = f.querySelector('.cap'), u = c.querySelector('.cut'), z = f.querySelector('.zoom'), p = c.firstElementChild, l = c.lastElementChild;"
       " const tops = new Set(), it = document.createTreeWalker(c, NodeFilter.SHOW_TEXT); for (let n = it.nextNode(); n; n = it.nextNode()) { const g = document.createRange(); g.selectNodeContents(n);"
       " [...g.getClientRects()].forEach(q => tops.add(Math.round(q.top))); }"
       " return {tops: tops.size, foot: [f.scrollWidth, f.clientWidth], cut: [u.scrollWidth, u.clientWidth], name: u.textContent, prefix: [p.scrollWidth, p.clientWidth], tail: l.textContent,"
       " tailRight: l.getBoundingClientRect().right, capRight: c.getBoundingClientRect().right, zoom: z.getBoundingClientRect().right, footRight: f.getBoundingClientRect().right}; })()")
BARS = ("(() => { const q = e => { const r = e.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, height: r.height}; };"
        " const bars = [...document.querySelectorAll('.focus.read .stage-view > .toolbar')].map(t => ({rect: q(t), kids: [...t.querySelectorAll(':scope > .segw')].map(w =>"
        " ({kind: ['cdev', 'cst', 'cmp'].filter(k => w.querySelector('[data-' + k + ']')).join('+'), rect: q(w)}))}));"
        " const b = document.querySelector('[data-cmp=replaces]'); return {bars, rep: b ? q(b) : null}; })()")
LONG_FROM = "Your final choice \u00b7 " + "x" * 70 + "\u00a0\u00b7\u00a0"
EDGE = ("(() => { const t = document.querySelector('.focus.read .stage-view > .toolbar'), w = t.querySelector(':scope > .segw');"
        " return {states: !!t.querySelector('[data-cst]'), gap: t.getBoundingClientRect().right - w.getBoundingClientRect().right}; })()")
FULL = ("(() => { const d = document.querySelector('.lightbox'); if (!d) return null; const imgs = [...d.querySelectorAll('img')];"
        " if (!imgs.length || !imgs.every(i => i.complete && i.naturalWidth)) return null;"
        " return {boxes: imgs.map(i => { const r = i.getBoundingClientRect(); return {left: r.left, top: r.top, right: d.clientWidth - r.right, bottom: innerHeight - r.bottom,"
        " width: r.width, height: r.height, column: i.parentElement.getBoundingClientRect().width, natural: [i.naturalWidth, i.naturalHeight]}; }),"
        " room: d.clientWidth - 60, scroll: d.scrollHeight - d.clientHeight, sideways: d.scrollWidth - d.clientWidth, at: d.scrollTop, focused: document.activeElement === d}; })()")
END = "(() => { const d = document.querySelector('.lightbox'); return !!d && d.scrollTop > 0 && d.scrollTop >= d.scrollHeight - d.clientHeight - 1; })()"
HOME = "(() => { const d = document.querySelector('.lightbox'); return !!d && d.scrollTop === 0; })()"
BEHIND = "(() => { const m = document.querySelector('#main'); return [m.innerHTML, m.scrollTop, document.documentElement.scrollTop]; })()"
ZOOMED = "!document.querySelector('.lightbox') && document.activeElement.matches('[data-zoom]')"
# An opened first screen's heading, its live page's title, and the count beside its arrows.
OPENED = ("(() => { const o = document.querySelector('.overlay'); if (!o) return null;"
          " return [o.querySelector('#side h2')?.textContent, o.querySelector('.frame iframe')?.title, o.querySelector('.stage-view > .kicker')?.textContent.trim()]; })()")
# Full size's scrollbar: its width, and a point in it below the thumb of a page at its top.
BAR = ("(() => { const d = document.querySelector('.lightbox'), w = d.offsetWidth - d.clientWidth;"
       " return {width: w, x: d.clientWidth + w / 2, y: d.clientHeight - 2 * w}; })()")
SCROLLED = "(() => { const d = document.querySelector('.lightbox'); return !d || d.scrollTop > 0; })()"
# A click at the scrollbar, for browsers that send one there, and whether Full size is still open after it.
BAR_CLICK = ("(() => { const d = document.querySelector('.lightbox'); if (!d) return false;"
             " d.dispatchEvent(new MouseEvent('click', {bubbles: true, clientX: d.clientWidth})); return d.isConnected; })()")
# Across the empty margin left of Full size's picture, across the picture, and down to the middle of the window.
AIM = "(() => { const r = document.querySelector('.lightbox img').getBoundingClientRect(); return [r.left / 2, r.left + r.width / 2, innerHeight / 2]; })()"
TRAY_LINE = ("(() => { const t = document.querySelector('#tray-text'); t.focus(); t.select(); t.scrollTop = 0;"
             " const s = getComputedStyle(t), r = t.getBoundingClientRect(), c = document.createElement('canvas').getContext('2d'); c.font = s.font;"
             " return {x: r.left + parseFloat(s.borderLeftWidth) + parseFloat(s.paddingLeft), y: r.top + parseFloat(s.borderTopWidth) + parseFloat(s.paddingTop),"
             " width: Math.min(c.measureText(t.value.split('\\n')[0]).width, t.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight)), height: parseFloat(s.lineHeight)}; })()")
LEDE_LINE = ("(() => { document.activeElement.blur(); document.querySelector('#main').scrollTo({top: 0, behavior: 'instant'});"
             " const p = document.querySelector('#main .view-h .lede'), g = document.createRange(); g.selectNodeContents(p.firstChild);"
             " getSelection().removeAllRanges(); getSelection().addRange(g); const r = g.getClientRects()[0]; return {x: r.left, y: r.top, width: r.width, height: r.height}; })()")
FOCUS = ("(() => { const p = " + "document.querySelectorAll('.cards3 .card>p')[1]" + ", b = p.getBoundingClientRect(), g = document.createRange(); g.selectNodeContents(p); p.scrollTop = 0;"
         " const t = [...g.getClientRects()].filter(r => r.width > 0), o = getComputedStyle(p);"
         " return {opacity: parseFloat(getComputedStyle(document.querySelector('.view')).opacity), active: document.activeElement === p, visible: p.matches(':focus-visible'), style: o.outlineStyle, shadow: o.boxShadow,"
         " top: t.length ? Math.min(...t.map(r => r.top)) - b.top : null, border: parseFloat(o.borderTopWidth),"
         " bottom: b.bottom - (b.top + p.clientTop + p.clientHeight), bar: parseFloat(o.borderRightWidth),"
         " left: t.length ? Math.min(...t.map(r => r.left)) - b.left : null,"
         " right: t.length ? b.left + p.clientLeft + p.clientWidth - Math.max(...t.map(r => r.right)) : null}; })()")
GEOMETRY = ("(() => { const p = " + RULE + "; p.scrollTop = 0; const b = p.getBoundingClientRect(), o = getComputedStyle(p), x = window.scrollX, y = window.scrollY, w = n => parseFloat(o[n]),"
            " bar = p.offsetWidth - p.clientWidth - w('borderLeftWidth') - w('borderRightWidth'),"
            " c = {left: b.left + w('borderLeftWidth'), top: b.top + w('borderTopWidth'), right: b.right - w('borderRightWidth') - bar, bottom: b.bottom - w('borderBottomWidth')};"
            " const g = document.createRange(); g.selectNodeContents(p);"
            " const page = r => ({left: r.left + x, top: r.top + y, right: r.right + x, bottom: r.bottom + y});"
            " const text = [...g.getClientRects()].filter(r => r.width > 0).map(r => ({left: Math.max(r.left, c.left), top: Math.max(r.top, c.top),"
            " right: Math.min(r.right, c.right), bottom: Math.min(r.bottom, c.bottom)})).filter(r => r.right > r.left && r.bottom > r.top);"
            " return {box: page(b), client: page(c), bar: bar,"
            " radii: {topLeft: w('borderTopLeftRadius'), topRight: w('borderTopRightRadius'), bottomRight: w('borderBottomRightRadius'), bottomLeft: w('borderBottomLeftRadius')},"
            " text: text.map(page), active: document.activeElement === p}; })()")
RING_GROW = 8
RING_CLEAR = 6
RING_THRESHOLD = 8
RING_INSETS = {
    "inset": "inset 0 0 0 1px var(--accent),inset 0 0 0 4px color-mix(in srgb,var(--accent) 20%,transparent)",
}
RING_STRIPES = {
    "left": "left top/1px 100%",
    "bottom": "left bottom/100% 1px",
    "corner": "left bottom/10px 2px",
}
RING_GAP = ".cards3 .card>p:focus-visible{outline:1px solid var(--accent) !important;outline-offset:-4px !important}"
RING_CONTROLS = ("inset", "top", "bottom", "left", "right", "gap", "corner")
SECOND = "(() => { const p = document.querySelectorAll('.cards3 .card>p')[1]; return !p.classList.contains('more') && getComputedStyle(p.parentElement, '::after').content === 'none'; })()"


def _content(pdf: Path, tall: Path) -> dict[str, Any]:
    screen, long = {"thesis": "A page."}, {"thesis": "A page whose idea takes many lines to say. " * 30}
    renders = [{**_render(f"s{n}-app-{d}"), **({"states": [HOVER]} if (n, d) == (1, "desktop") else {})} for n in range(1, 7) for d in ("desktop", "laptop")]
    renders[2] = {**renders[2], "height": 1600, "look": str(tall)}
    return {
        "product": "Exercise",
        "round": {
            "n": 1, "kind": "Direction", "date": "2026-12-30", "status": "open",
            "brief": [{"heading": "Product", "text": ["A product."]}, {"heading": "Limits", "text": ["None."]}],
            "references": [{"name": name, "maker": "Maker", "medium": "Website", "url": "https://example.com/", "screens": [str(SAMPLE / "shots" / shot)]}
                           for name, shot in (("Long", "long.svg"), ("Short", "screen.svg"))],
            "draft": {"from": "Console", "text": "# Canon: Exercise\n\n## Character\n\n- Calm.\n\n## System\n\n- Quiet.\n", "renders": renders + [_render("s7-a-page-whose-name-runs-past-the-caption-at-both")],
                      "replaces": {"name": "Ledger", "date": "2026-12-12", "renders": [{**_render("old-desktop"), "states": [HOVER]}]}},
            "roughs": [
                {"name": "One", "page": str(SAMPLE / "roughs" / "one" / "index.html"), **long},
                {"name": "Two", "page": str(SAMPLE / "roughs" / "two" / "index.html"), **screen},
                {"name": "Three", "page": str(SAMPLE / "roughs" / "one" / "index.html"), **screen},
                {"name": "Four", "page": str(SAMPLE / "roughs" / "two" / "index.html"), **screen},
            ],
            "designs": [
                {"name": "Console", "thesis": "An earlier console.", "version": 1, "pages": [_render("s1-app-desktop")]},
                {"name": "Console", "thesis": "A console.", "version": 2, "pages": [{**_render("s1-app-desktop"), "pdf": str(pdf)}, _render("s1-app-laptop")]},
                {"name": "Rival", "thesis": "A rival.", "version": 1, "pages": [_render("s2-app-desktop")],
                 "not_ready": [{"what": "It fails.", "where": "The top bar.", "fix": "Mend it."}]},
            ],
        },
    }


def _change(kind: str, **extra: Any) -> dict[str, Any]:
    change = {"part": "Nav", "reason": "Clearer.", "would": "A clearer nav.", "before": [_render("before-desktop")], "after": [_render("after-desktop")], **extra}
    return {"product": "Exercise", "round": {"n": 2, "kind": kind, "date": "2026-12-30", "status": "open", "change": change}}


def _canon_round() -> dict[str, Any]:
    draft = {"from": "Console", "text": "Draft.", "renders": [_render("s1-app-desktop")]}
    return {"product": "Exercise", "round": {"n": 1, "kind": "Canon", "date": "2026-12-29", "status": "approved", "draft": draft}}


def _install(project: Path, folder: Path, slug: str, data: dict[str, Any]) -> None:
    content = folder / f"{slug}-{data['round']['n']}.json"
    content.write_text(json.dumps(data), encoding="utf-8")
    _hub(project, slug, "--input", f"content={content}")


def _hub(project: Path, slug: str, *extra: str) -> dict[str, Any]:
    command = [sys.executable, str(CLI), "--repo-root", str(project), "--input", f"slug={slug}", *extra, "--format", "json", "hub"]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=120)
    try:
        envelope: dict[str, Any] = json.loads(done.stdout)
    except ValueError as exc:
        raise ExerciseError(f"installed: hub printed no JSON: {done.stdout!r} {done.stderr!r}") from exc
    if envelope.get("status") != "complete":
        raise ExerciseError(f"installed: hub status {envelope.get('status')!r}: {envelope.get('diagnostics')}")
    return envelope


def _key(session: Session, key: str, code: str, virtual: int, text: str | None = None, modifiers: int = 0) -> None:
    base: dict[str, Any] = {"key": key, "code": code, "windowsVirtualKeyCode": virtual, "modifiers": modifiers}
    session.call("Input.dispatchKeyEvent", {"type": "keyDown", **base, **({"text": text} if text else {})})
    session.call("Input.dispatchKeyEvent", {"type": "keyUp", **base})


def _digit(session: Session, digit: str) -> None:
    _key(session, digit, f"Digit{digit}", ord(digit), digit)


def _letter(session: Session, letter: str) -> None:
    _key(session, letter, f"Key{letter.upper()}", ord(letter.upper()), letter)


def _escape(session: Session) -> None:
    _key(session, "Escape", "Escape", 27)


def _mouse(session: Session, kind: str, x: float, y: float, buttons: int = 0, clicks: int = 0) -> None:
    params: dict[str, Any] = {"type": kind, "x": x, "y": y}
    if kind != "mouseMoved" or buttons:
        params["button"] = "left"
    params["buttons"] = buttons
    if clicks:
        params["clickCount"] = clicks
    session.call("Input.dispatchMouseEvent", params)


def _click(session: Session, selector: str) -> None:
    if session.evaluate(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); if (!e) return false; e.click(); return true; }})()") is not True:
        raise ExerciseError(f"setup: nothing to click at {selector}")


def _count(session: Session, selector: str) -> int:
    return int(session.evaluate(f"document.querySelectorAll({json.dumps(selector)}).length"))


def _focused(session: Session, selector: str) -> str:
    """Report whether the focused element matches selector, and what its value reads."""
    seen = session.evaluate("(() => { const e = document.activeElement; return e ? e.tagName + ':' + (e.getAttribute('class') || '') + ':' + (e.value === undefined ? '' : e.value) : ''; })()")
    holds = session.evaluate(f"!!document.activeElement && document.activeElement.matches({json.dumps(selector)})") is True
    return ("yes " if holds else "no ") + str(seen)


def _texts(session: Session, selector: str) -> list[str]:
    value = session.evaluate(f"[...document.querySelectorAll({json.dumps(selector)})].map(e => e.textContent.trim())")
    return [str(item) for item in value] if isinstance(value, list) else []


def _pdf_links(session: Session) -> list[list[str]]:
    value = session.evaluate("[...document.querySelectorAll('.toolbar a')].filter(a => a.textContent.trim() === 'PDF \\u2197').map(a => [a.getAttribute('target') || '', a.getAttribute('href') || ''])")
    return [[str(part) for part in item] for item in value] if isinstance(value, list) else []


def _arts(session: Session) -> list[list[str]]:
    value = session.evaluate("[...document.querySelectorAll('.card.new .art-files li')].map(li => [li.querySelector('code').textContent, li.querySelector('span').textContent])")
    return [[str(part) for part in item] for item in value] if isinstance(value, list) else []


def _bars_hold(seen: Any) -> bool:
    """Report whether the Draft canon's controls read as two rows: device and state switches apart on row 1, the compare switch alone on row 2."""
    if not isinstance(seen, dict) or len(seen["bars"]) != 2 or seen["rep"] is None:
        return False
    one, two = seen["bars"]
    if [k["kind"] for k in one["kids"]] != ["cdev", "cst"] or [k["kind"] for k in two["kids"]] != ["cmp"]:
        return False
    dev, state = one["kids"]
    compare = two["kids"][0]
    return (one["rect"]["height"] <= max(k["rect"]["height"] for k in one["kids"]) + 1
            and abs(dev["rect"]["left"] - one["rect"]["left"]) <= 0.5 and abs(state["rect"]["right"] - one["rect"]["right"]) <= 0.5
            and abs(compare["rect"]["left"] - two["rect"]["left"]) <= 0.5 and abs(two["rect"]["left"] - one["rect"]["left"]) <= 0.5
            and abs(two["rect"]["top"] - one["rect"]["bottom"] - 12) <= 0.5)


def _expect(check: str, holds: bool, saw: Any) -> None:
    if not holds:
        raise ExerciseError(f"{check}: saw {saw}")


def _rows(session: Session) -> tuple[int, str, int]:
    value = session.evaluate("[document.querySelectorAll('.markrow').length, (document.querySelector('.markrow b') || {textContent: ''}).textContent,"
                             " document.querySelectorAll('#shot .markbox').length]")
    return int(value[0]), str(value[1]), int(value[2])


SHOT = "(() => { const i = document.querySelector('#shotimg'); return !!i && i.complete && i.naturalWidth > 0; })()"


def _stored(session: Session) -> dict[str, Any]:
    value = session.evaluate(f"JSON.parse(localStorage.getItem({KEY}) || '{{}}')")
    return value if isinstance(value, dict) else {}


def _type(session: Session, text: str) -> None:
    session.call("Input.insertText", {"text": text})


def _pressed(session: Session, selector: str) -> str:
    return str(session.evaluate(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); return e ? e.getAttribute('aria-pressed') : 'missing'; }})()"))


def _value(session: Session, selector: str) -> str:
    return str(session.evaluate(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); return e ? e.value : null; }})()"))


def _style(session: Session, selector: str, name: str) -> str:
    return str(session.evaluate(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); return e ? getComputedStyle(e)[{json.dumps(name)}] : 'missing'; }})()"))


def _classes(session: Session, selector: str) -> list[str]:
    value = session.evaluate(f"[...(document.querySelector({json.dumps(selector)}) || {{classList: []}}).classList]")
    return [str(item) for item in value] if isinstance(value, list) else []


def _drag(session: Session, start_at: tuple[float, float], stop_at: tuple[float, float], release: bool = True) -> tuple[float, float]:
    """Drag across the screenshot with real mouse input, and return where the mouse stops."""
    box = session.evaluate("(() => { const r = document.querySelector('#shot').getBoundingClientRect(); return {x: r.left, y: r.top, w: r.width, h: r.height}; })()")
    if not isinstance(box, dict) or box["w"] < 100 or box["x"] < 0 or box["y"] < 0 or box["x"] + box["w"] > 1440 or box["y"] + box["h"] > 900:
        raise ExerciseError(f"mark-drawn: #shot is not wholly in view: {box}")
    start = (box["x"] + box["w"] * start_at[0], box["y"] + box["h"] * start_at[1])
    stop = (box["x"] + box["w"] * stop_at[0], box["y"] + box["h"] * stop_at[1])
    _mouse(session, "mouseMoved", *start)
    _mouse(session, "mousePressed", *start, buttons=1, clicks=1)
    for step in range(1, 7):
        share = step / 6
        _mouse(session, "mouseMoved", start[0] + (stop[0] - start[0]) * share, start[1] + (stop[1] - start[1]) * share, buttons=1)
    if release:
        _mouse(session, "mouseReleased", *stop, buttons=0, clicks=1)
        session.pump(0.3)
    return stop


def _cards(session: Session, slug: str, width: int, height: int) -> list[dict[str, Any]]:
    cards = session.evaluate(CARDS)
    seen = f"{slug} at {width}x{height}: {cards}"
    holds = isinstance(cards, list) and len(cards) == 2
    if holds:
        for card in cards:
            more = card["scrollHeight"] - card["clientHeight"] - card["scrollTop"] > 1
            cued = "Scroll for more" in card["cue"] if card["more"] else card["cue"] == "none"
            holds = holds and card["more"] == more and (card["tabindex"] == "0") == card["more"] and card["scrollWidth"] <= card["clientWidth"] + 1 and cued
            if slug == "amendment":
                holds = holds and not card["more"]
            else:
                holds = holds and card["height"] <= (260 if height == 900 else 220) + 0.5
            if card["more"]:
                holds = holds and card["cuetop"] is not None and card["pbottom"] <= card["cuetop"] + 0.5 and (card["art"] is None or card["art"] <= card["cuetop"] + 0.5)
        if slug in ("long", "wide"):
            now, would = cards
            holds = holds and would["more"] and would["clientHeight"] >= 40 and would["art"] is not None and would["art"] <= would["bottom"] - 1
            holds = holds and (now["more"] == (height == 768) if slug == "long" else now["more"] and now["clientHeight"] >= 40)
    _expect("change-fold", holds, seen)
    return cards


def _fonts(session: Session, changes: dict[str, Path]) -> None:
    """Hold document.fonts.ready, shrink the Would read rule's text, then release it: the cue must refresh."""
    session.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    hold = ("(() => { let go; const held = new Promise(done => { go = done; }); window.__fontsGo = () => go();"
            " Object.defineProperty(document.fonts, 'ready', {get: () => held, configurable: true}); })()")
    added = session.call("Page.addScriptToEvaluateOnNewDocument", {"source": hold})
    try:
        session.navigate(changes["long"].as_uri())
        try:
            session.wait_until(f"{RULE}.classList.contains('more')", 5)
            session.evaluate(f"(() => {{ {RULE}.style.fontSize = '1px'; window.__fontsGo(); }})()")
            session.wait_until(f"(() => {{ const p = {RULE}; return !p.classList.contains('more') && !p.hasAttribute('tabindex')"
                               " && getComputedStyle(p.parentElement, '::after').content === 'none'; })()", 5)
        except ExerciseError:
            _expect("change-fold", False, f"long at 1440x900 after the fonts resolve over shrunk text: {session.evaluate(CARDS)}")
    finally:
        session.call("Page.removeScriptToEvaluateOnNewDocument", {"identifier": added["identifier"]})


def _wrap(session: Session, changes: dict[str, Path]) -> None:
    """Unbroken words in the change round's text must wrap inside the view."""
    for width, height in ((1440, 900), (1366, 768)):
        session.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        session.navigate(changes["token"].as_uri())
        try:
            session.wait_until(LOADED, 5)
        except ExerciseError:
            _expect("change-wrap", False, f"token at {width}x{height} never loaded its fonts and cards")
        session.evaluate("document.querySelectorAll('.pair figcaption span').forEach(s => s.append('x'.repeat(300)))")
        seen = session.evaluate(WRAP)
        holds = (isinstance(seen, dict) and not seen["bad"] and seen["lines"] == 0 and seen["main"][0] <= seen["main"][1] and seen["doc"][0] <= seen["doc"][1]
                 and seen["card"][0] <= seen["inner"][0] and seen["card"][1] <= seen["inner"][1])
        _expect("change-wrap", holds, f"token at {width}x{height}: {seen}")
        session.evaluate("(() => { const s = document.createElement('style'); s.id = 'nowrap';"
                         " s.textContent = '.pair figcaption, .pair figcaption span, .viewer-foot span { overflow-wrap: normal }'; document.head.append(s); })()")
        unwrapped = session.evaluate(WRAP)
        session.evaluate("document.getElementById('nowrap').remove()")
        silent = [key for key in ("cap ", "foot ") if not (isinstance(unwrapped, dict) and any(item.startswith(key) for item in unwrapped["bad"]))]
        _expect("change-wrap", not silent, f"token at {width}x{height} with wrapping off left {silent} unreported: {unwrapped}")
        for style in (".toolbar .seg button{white-space:normal;flex:0 1 auto;min-width:0}", ".toolbar .segw{max-width:none;flex:none}"):
            session.evaluate(f"(() => {{ const s = document.createElement('style'); s.id = 'broken'; s.textContent = {json.dumps(style)}; document.head.append(s); }})()")
            broken = session.evaluate(WRAP)
            session.evaluate("document.getElementById('broken').remove()")
            caught = isinstance(broken, dict) and (broken["lines"] > 0 if "white-space" in style else any(item.startswith("strip ") for item in broken["bad"]))
            _expect("change-wrap", caught, f"token at {width}x{height} under {style} went unreported: {broken}")


def _snap(value: float) -> int:
    """Round to the nearest whole pixel, halves up, as Chrome snaps the box it paints and clips."""
    return math.floor(value + 0.5)


def _relief(along: float, radius: float) -> float:
    """How much nearer than the clearance a ring pixel may sit where a rounded corner bends away: the curve's depth at its position along the side, plus 1px."""
    if radius <= 0 or along >= radius:
        return 0.0
    along = max(along, 0.0)
    return radius - math.sqrt(radius * radius - (radius - along) ** 2) + 1


def _ring_paint(focused: list[bytearray], unfocused: list[bytearray], channels: int, left: int, top: int,
                text: list[dict[str, float]], box: dict[str, float], radii: dict[str, float]) -> tuple[int, int, int, tuple[float, float] | None]:
    """Return the ring pixels (focused differs from unfocused), those within the 6px clearance of visible text, those inside it, and the first of the second.

    Text rects and the border box are rounded to whole pixels. Beside or above and below a rect the clearance drops by the corner relief when the pixel lies
    within the radius of the rule's corner at that end of its side."""
    edge = {key: _snap(value) for key, value in box.items()}
    rects = [{key: _snap(value) for key, value in rect.items()} for rect in text]
    ring = violating = inside = 0
    first: tuple[float, float] | None = None
    for j, (one, other) in enumerate(zip(focused, unfocused)):
        if one == other:
            continue
        for i in range(len(one) // channels):
            k = i * channels
            if max(abs(one[k] - other[k]), abs(one[k + 1] - other[k + 1]), abs(one[k + 2] - other[k + 2])) <= RING_THRESHOLD:
                continue
            ring += 1
            x, y = left + i + 0.5, top + j + 0.5
            near = within = False
            for r in rects:
                dx = max(r["left"] - x, x - r["right"], 0.0)
                dy = max(r["top"] - y, y - r["bottom"], 0.0)
                if dx == 0 and dy == 0:
                    within = near = True
                elif dx == 0:
                    corner = ("top" if y < r["top"] else "bottom") + ("Left" if x - edge["left"] <= edge["right"] - x else "Right")
                    near = near or dy < RING_CLEAR - _relief(min(x - edge["left"], edge["right"] - x), radii[corner])
                elif dy == 0:
                    corner = ("top" if y - edge["top"] <= edge["bottom"] - y else "bottom") + ("Left" if x < r["left"] else "Right")
                    near = near or dx < RING_CLEAR - _relief(min(y - edge["top"], edge["bottom"] - y), radii[corner])
            inside += within
            if near:
                violating += 1
                if first is None:
                    first = (x, y)
    return ring, violating, inside, first


def _ring_css(control: str, first: dict[str, Any]) -> str:
    """The style that paints one control: a shadow, an outline, or a 1px stripe 5 to 6px from the text on one side."""
    if control == "gap":
        return RING_GAP
    if control == "inset":
        return ".cards3 .card>p:focus-visible{box-shadow:" + RING_INSETS[control] + " !important}"
    position = RING_STRIPES.get(control)
    if control == "top":
        position = f"left 0 top {_snap(min(r['top'] for r in first['text'])) - RING_CLEAR - _snap(first['box']['top'])}px/100% 1px"
    if control == "right":
        position = f"left {_snap(max(r['right'] for r in first['text'])) + RING_CLEAR - 1 - _snap(first['box']['left'])}px top 0/1px 100%"
    return ".cards3 .card>p:focus-visible{background:linear-gradient(var(--accent),var(--accent)) " + str(position) + " no-repeat border-box border-box !important}"


def _ring_shots(session: Session, context: str, first: dict[str, Any], controls: tuple[str, ...]) -> None:
    """Shoot the rule with its shipped ring, with each control painted, and unfocused; the shipped ring must hold the clearance and every control must break it."""
    box = first["box"]
    grid = {"x": math.floor(box["left"] - RING_GROW), "y": math.floor(box["top"] - RING_GROW)}
    clip = {**grid, "width": math.ceil(box["right"] + RING_GROW) - grid["x"], "height": math.ceil(box["bottom"] + RING_GROW) - grid["y"], "scale": 1}

    def shoot(shot: str, focused: bool) -> tuple[int, list[bytearray]]:
        seen_now = session.evaluate(GEOMETRY)
        _expect("change-focus", isinstance(seen_now, dict) and seen_now["box"] == box and (seen_now["active"] is True or not focused),
                f"{context}, {shot} shot: the rule's border box or focus moved: {seen_now} against {box}")
        picture = decode_png(base64.b64decode(session.call("Page.captureScreenshot", {"format": "png", "clip": clip})["data"]))
        _expect("change-focus", picture[0] == clip["width"] and picture[1] == clip["height"], f"{context}, {shot} shot: a {picture[0]}x{picture[1]} picture for the clip {clip}")
        return picture[2], picture[3]

    taken = {"shipped": shoot("shipped", True)}
    for control in controls:
        session.evaluate("(() => { const s = document.createElement('style'); s.id = 'ring-control'; s.textContent = " + json.dumps(_ring_css(control, first)) + "; document.head.append(s); })()")
        session.wait_until(SETTLED, 5)
        taken[control] = shoot(control, True)
        session.evaluate("document.getElementById('ring-control').remove()")
        session.wait_until(SETTLED, 5)
    session.evaluate("document.activeElement.blur()")
    session.wait_until(SETTLED, 5)
    channels, bare = shoot("unfocused", False)
    for shot, (_, rows) in taken.items():
        ring, violating, inside, where = _ring_paint(rows, bare, channels, clip["x"], clip["y"], first["text"], box, first["radii"])
        saw = f"{context}, {shot} shot: {ring} ring pixels, {violating} within {RING_CLEAR}px of the text, the first at {where}"
        if shot == "shipped":
            _expect("change-focus", ring > 0 and violating == 0, saw)
        else:
            _expect("change-focus", violating > 0, f"{saw}: the control went unreported")
        if shot == "gap":
            _expect("change-focus", inside == 0, f"{saw}: {inside} ring pixels inside the text")


def _focus(session: Session, changes: dict[str, Path], shots: Path | None) -> None:
    """A keyboard-focused Would read rule keeps its text 6px inside its focus ring and its scrollbar, on all four sides.

    The clearance is measured where the ring paints, by diffing screenshots of the rule focused and unfocused, against text rects and a border box rounded
    to whole pixels, with relief only where the rule's measured rounded corners bring the ring closer. Stripe controls on each side, a corner control,
    and a placement on half pixels prove the measurement."""
    for width, height, name in ((1440, 900, "desktop"), (1366, 768, "laptop")):
        session.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        session.navigate(changes["long"].as_uri())
        try:
            session.wait_until(f"document.fonts.status === 'loaded' && {RULE}.getAttribute('tabindex') === '0' && {SETTLED}", 5)
        except ExerciseError:
            _expect("change-focus", False, f"long at {width}x{height}: the Would read rule never became focusable, or the view's animations never finished")
        _key(session, "Tab", "Tab", 9)
        session.evaluate(f"{RULE}.focus()")
        try:
            session.wait_until(SETTLED, 5)
        except ExerciseError:
            _expect("change-focus", False, f"long at {width}x{height}: an animation was still running after the rule took focus")
        seen = session.evaluate(FOCUS)
        holds = (isinstance(seen, dict) and seen["opacity"] == 1 and seen["active"] is True and seen["visible"] is True and seen["style"] == "none"
                 and "0px 0px 0px 1px" in seen["shadow"] and "0px 0px 0px 4px" in seen["shadow"]
                 and all(seen[key] is not None and seen[key] >= 5.5 for key in ("top", "bottom", "left", "right", "bar", "border")))
        _expect("change-focus", holds, f"long at {width}x{height}: {seen}")
        if shots is not None:
            (shots / f"rule-focus-{name}.png").write_bytes(base64.b64decode(session.call("Page.captureScreenshot", {"format": "png"})["data"]))
        context = f"long at {width}x{height}"
        first = session.evaluate(GEOMETRY)
        _expect("change-focus", isinstance(first, dict) and bool(first["text"]), f"{context}: the rule showed no visible text: {first}")
        _ring_shots(session, context, first, RING_CONTROLS)
        if width == 1440:
            box = first["box"]
            shift = f".cards3 .card>p{{position:relative;left:{(0.5 - box['left']) % 1}px;top:{(0.5 - box['bottom']) % 1}px}}"
            session.evaluate("(() => { const s = document.createElement('style'); s.id = 'ring-shift'; s.textContent = " + json.dumps(shift) + "; document.head.append(s); })()")
            session.evaluate(f"{RULE}.focus()")
            try:
                session.wait_until(SETTLED, 5)
            except ExerciseError:
                _expect("change-focus", False, f"{context}, half-pixel placement: an animation was still running after the rule took focus")
            placed = session.evaluate(GEOMETRY)
            _expect("change-focus", isinstance(placed, dict) and placed["active"] is True and bool(placed["text"])
                    and all(abs(placed["box"][edge] % 1 - 0.5) < 1e-3 for edge in ("left", "bottom")),
                    f"{context}, half-pixel placement: the border box did not land on half pixels at its left and bottom: {placed} after {shift}")
            _ring_shots(session, f"{context}, half-pixel placement", placed, ("left", "bottom"))
            session.evaluate("document.getElementById('ring-shift').remove()")
            session.wait_until(SETTLED, 5)


def _size(session: Session, width: int, height: int) -> None:
    session.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
    session.pump(0.5)


def _still(session: Session) -> None:
    """Wait for the page to come to rest."""
    if session.evaluate(STILL) is not True:
        raise ExerciseError("setup: the page did not come to rest within 5 s")


def _tap(session: Session, selector: str, pause: float = 0) -> None:
    """Scroll selector into view, wait for the page to rest, and click it with the real mouse; across a pause, its place must hold."""
    element = f"document.querySelector({json.dumps(selector)})"
    place = f"(() => {{ const r = {element}.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()"
    session.evaluate(f"{element}.scrollIntoView({{block: 'nearest', behavior: 'instant'}})")
    _still(session)
    x, y = session.evaluate(place)
    if pause:
        session.pump(pause)
        now = session.evaluate(place)
        _expect("full-size", math.dist((x, y), now) <= 0.5, f"{selector} moved from {[x, y]} to {now} before the click")
    _mouse(session, "mouseMoved", x, y)
    _mouse(session, "mousePressed", x, y, buttons=1, clicks=1)
    _mouse(session, "mouseReleased", x, y, clicks=1)


def _shown(session: Session) -> Any:
    """Read Full size once its pictures have loaded and its fade has ended, or None."""
    try:
        session.wait_until(f"{FULL} !== null && {SETTLED}", 5)
    except ExerciseError:
        return None
    return session.evaluate(FULL)


def _reaches(session: Session, there: str) -> Any:
    """Read Full size once it has scrolled to there, or as it is when it never does."""
    try:
        session.wait_until(there, 5)
    except ExerciseError:
        pass
    return _shown(session)


def _clear(*gaps: float) -> bool:
    return all(gap >= 29.5 for gap in gaps)


def _shape(box: dict[str, Any]) -> bool:
    return bool(abs(box["height"] - box["width"] * box["natural"][1] / box["natural"][0]) <= 1)


def _whole(seen: Any) -> bool:
    """Report whether one picture is shown whole: centred, 30px clear, undistorted, with nothing to scroll."""
    if not isinstance(seen, dict) or len(seen["boxes"]) != 1:
        return False
    box = seen["boxes"][0]
    return (seen["scroll"] <= 0 and seen["sideways"] <= 0 and _clear(box["left"], box["top"], box["right"], box["bottom"])
            and abs(box["left"] - box["right"]) <= 1 and abs(box["top"] - box["bottom"]) <= 1 and _shape(box))


def _long(seen: Any) -> bool:
    """Report whether one picture keeps its width, 30px clear at its sides, and scrolls."""
    if not isinstance(seen, dict) or len(seen["boxes"]) != 1:
        return False
    box = seen["boxes"][0]
    return (seen["scroll"] > 0 and seen["sideways"] <= 0 and abs(box["width"] - min(box["natural"][0], seen["room"])) <= 0.5
            and _clear(box["left"], box["right"]) and _shape(box))


def _at_top(seen: Any) -> bool:
    return _long(seen) and seen["at"] == 0 and abs(seen["boxes"][0]["top"] - 30) <= 0.5


def _at_end(seen: Any) -> bool:
    return _long(seen) and abs(seen["boxes"][0]["bottom"] - 30) <= 0.5


def _tall_reopened(session: Session, pause: float = 0) -> Any:
    """Open the 1440x1600 page at 1440x900, resize, close with Esc, and reopen it; return the page behind as it was at the first opening."""
    _size(session, 1440, 900)
    _click(session, '[data-cdev="2"]')
    _tap(session, "[data-zoom]")
    opened = session.evaluate(BEHIND)
    seen = _shown(session)
    _expect("full-size", _whole(seen) and abs(seen["boxes"][0]["width"] / 1440 - 0.525) <= 0.005, f"a 1440x1600 page at 1440x900: {seen}")
    _size(session, 1366, 768)
    seen = _shown(session)
    _expect("full-size", _at_top(seen), f"a 1440x1600 page resized to 1366x768: {seen}")
    _escape(session)
    _tap(session, "[data-zoom]", pause)
    seen = _shown(session)
    _expect("full-size", _at_top(seen), f"a 1440x1600 page opened at 1366x768: {seen}")
    return opened


def _note_keys(session: Session, pause: float = 0) -> None:
    """N reaches an opened first screen's note, Esc leaves it, and P changes nothing."""
    _letter(session, "n")
    saw = _focused(session, "#side [data-note]")
    _expect("screen-keys", saw.startswith("yes ") and saw.endswith(":"), f"after key n on a first screen, focus is {saw}")
    _escape(session)
    _still(session)
    page = "document.querySelector('#main').innerHTML + document.querySelector('#layer').innerHTML"
    still = (session.evaluate(page), _stored(session))
    if pause:
        session.pump(pause)
    _letter(session, "p")
    _expect("screen-keys", (session.evaluate(page), _stored(session)) == still, f"key p changed the page or the stored state, now {_stored(session)}")


def _screen_steps(session: Session) -> None:
    """An opened first screen's buttons and arrow keys step along the wall, wrapping at both ends, with its place on the wall beside them."""
    names = _texts(session, ".wall .rough-name")
    total = len(names)

    def shows(place: int, after: str) -> None:
        got = session.evaluate(OPENED)
        wanted = [names[place], names[place], f"{place + 1} of {total}"]
        _expect("screen-keys", got == wanted, f"after {after}, the heading, live page title, and count read {got}, not {wanted}")

    def open_card(place: int) -> None:
        _tap(session, f".wall .rough:nth-child({place + 1}) [data-open]")
        shows(place, f"opening card {place + 1} of the wall")

    for place in range(total):
        open_card(place)
        _escape(session)
    place = 0
    open_card(place)
    for control, way, press in (
        ("the right button", 1, lambda: _tap(session, '[data-rstep="1"]')),
        ("the right arrow key", 1, lambda: _key(session, "ArrowRight", "ArrowRight", 39)),
        ("the left button", -1, lambda: _tap(session, '[data-rstep="-1"]')),
        ("the left arrow key", -1, lambda: _key(session, "ArrowLeft", "ArrowLeft", 37)),
    ):
        for step in range(1, total + 1):
            press()
            _still(session)
            place = (place + way) % total
            shows(place, f"{control}, step {step}")
    _escape(session)


def _full_size_clicks(session: Session) -> None:
    """A real click closes Full size from its margin or its picture, and neither a press nor a click on its scrollbar does."""
    def click_at(x: float, y: float) -> None:
        _mouse(session, "mouseMoved", x, y)
        _mouse(session, "mousePressed", x, y, buttons=1, clicks=1)
        _mouse(session, "mouseReleased", x, y, clicks=1)

    def reopened() -> Any:
        _tap(session, "[data-zoom]")
        return _shown(session)

    _click(session, '[data-cdev="2"]')
    _size(session, 1366, 768)
    seen = reopened()
    _expect("full-size", isinstance(seen, dict) and seen["at"] == 0, f"before the scrollbar press, Full size read {seen}")
    bar = session.evaluate(BAR)
    if bar["width"] > 0:
        click_at(bar["x"], bar["y"])
        seen = _reaches(session, SCROLLED)
        _expect("full-size", isinstance(seen, dict) and seen["at"] > 0, f"after a real press on the scrollbar, Full size read {seen}")
    else:
        print("The scrollbar press was left out: Full size's scrollbar takes no width here.", file=sys.stderr)
    still_open = session.evaluate(BAR_CLICK)
    _expect("full-size", still_open is True, f"after a click dispatched at the scrollbar, Full size still open read {still_open}")

    for number, case in enumerate(("the margin left of the picture", "the picture")):
        if number:
            seen = reopened()
            _expect("full-size", isinstance(seen, dict), f"before a click on {case}, Full size read {seen}")
        _still(session)
        *across, down = session.evaluate(AIM)
        click_at(across[number], down)
        left = session.evaluate(ZOOMED)
        _expect("full-size", left is True, f"after a click on {case}, closed with focus on Full size read {left}")
    _size(session, 1440, 900)


def _full_size(session: Session, hub: Path, changes: dict[str, Path]) -> None:
    """Full size shows a picture whole and centred, or at its width and scrolling to both ends, 30px clear, and only Esc is the hub's."""
    sizes = ((1440, 900), (1366, 768))
    _size(session, 1440, 900)
    session.navigate(hub.as_uri())
    _click(session, '#rail [data-go="canon"]')
    _tap(session, "[data-zoom]")
    for width, height in sizes:
        _size(session, width, height)
        seen = _shown(session)
        _expect("full-size", _whole(seen), f"a 1440x900 page at {width}x{height}: {seen}")
    _escape(session)

    opened = _tall_reopened(session)
    behind = session.evaluate(BEHIND)
    _key(session, "End", "End", 35)
    seen = _reaches(session, END)
    _expect("full-size", _at_end(seen), f"after End: {seen}")
    _key(session, "Home", "Home", 36)
    seen = _reaches(session, HOME)
    _expect("full-size", _at_top(seen), f"after Home: {seen}")
    session.call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": 683, "y": 384, "deltaX": 0, "deltaY": 4000})
    seen = _reaches(session, END)
    _expect("full-size", _at_end(seen), f"after the wheel: {seen}")
    _expect("full-size", session.evaluate(BEHIND) == behind, "End, Home, or the wheel moved or changed the page behind Full size")
    _size(session, 1440, 900)
    seen = _shown(session)
    _expect("full-size", _whole(seen), f"a 1440x1600 page back at 1440x900: {seen}")
    for name, modifiers in (("Tab", 0), ("Shift+Tab", 8)):
        _key(session, "Tab", "Tab", 9, modifiers=modifiers)
        seen = _shown(session)
        _expect("full-size", isinstance(seen, dict) and seen["focused"] is True, f"after {name}: {seen}")
    _escape(session)
    left = (session.evaluate(ZOOMED), session.evaluate(BEHIND)[0] == opened[0])
    _expect("full-size", left == (True, True), f"after Esc: closed with focus on Full size, stage as it was read {left}")
    _full_size_clicks(session)

    # References' own keys stay quiet while its Full size is open.
    _click(session, '#rail [data-go="references"]')
    _tap(session, "[data-zoom]")
    seen = _shown(session)
    _expect("full-size", _at_top(seen), f"a long reference at 1440x900: {seen}")
    behind = session.evaluate(BEHIND)
    _key(session, "ArrowDown", "ArrowDown", 40)
    seen = _reaches(session, "document.querySelector('.lightbox').scrollTop > 0")
    _expect("full-size", isinstance(seen, dict) and seen["at"] > 0, f"after ArrowDown on a long reference: {seen}")
    _key(session, "ArrowRight", "ArrowRight", 39)
    session.pump(0.3)
    got = session.evaluate("[!!document.querySelector('.lightbox'), document.querySelector('.thumb.on').dataset.ref]")
    _expect("full-size", got == [True, "0"] and session.evaluate(BEHIND) == behind, f"after ArrowRight the view is open and the reference selected read {got}")
    _escape(session)

    for slug, scrolls in (("tall", True), ("amendment", False)):
        for width, height in sizes:
            _size(session, width, height)
            session.navigate(changes[slug].as_uri())
            _tap(session, "[data-zoom]")
            seen = _shown(session)
            holds = isinstance(seen, dict) and len(seen["boxes"]) == 2
            if holds:
                before, after = seen["boxes"]
                holds = (abs(before["top"] - after["top"]) <= 0.5 and _clear(before["left"], before["top"], after["right"], after["top"])
                         and seen["sideways"] <= 0 and _shape(before) and _shape(after))
                if scrolls:
                    holds = holds and seen["scroll"] > 0 and seen["at"] == 0 and all(abs(box["width"] - box["column"]) <= 0.5 for box in (before, after))
                else:
                    holds = holds and seen["scroll"] <= 0 and _clear(before["bottom"], after["bottom"])
            _expect("full-size", holds, f"the {slug} pair at {width}x{height}: {seen}")
            if scrolls:
                _key(session, "End", "End", 35)
                seen = _reaches(session, END)
                _expect("full-size", isinstance(seen, dict) and abs(seen["boxes"][1]["bottom"] - 30) <= 0.5, f"the {slug} pair's end at {width}x{height}: {seen}")
            _escape(session)


def _luminance(colour: tuple[int, ...]) -> float:
    red, green, blue = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (part / 255 for part in colour))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _selection(session: Session, hub: Path) -> None:
    """Selected text takes an opaque ground of the theme's --text, read from painted pixels, in a text field and in prose."""
    _size(session, 1440, 900)
    session.navigate(hub.as_uri())
    _click(session, '#rail [data-go="canon"]')
    for theme in ("dark", "light"):
        if session.evaluate("document.documentElement.dataset.theme") != theme:
            _click(session, "#theme-btn")
        for focused in (True, False):
            session.call("Emulation.setFocusEmulationEnabled", {"enabled": focused})
            for name, line in (("the tray preview", TRAY_LINE), ("a stage's lede", LEDE_LINE)):
                if line == TRAY_LINE and session.evaluate("document.querySelector('#tray-preview').hidden") is True:
                    _click(session, "#tray-toggle")
                session.wait_until(SETTLED, 5)  # the tray slides in and the theme fades
                clip = session.evaluate(line)
                session.pump(0.6)
                shot = session.call("Page.captureScreenshot", {"format": "png", "clip": {**clip, "scale": 1}})
                width, _, channels, rows = decode_png(base64.b64decode(shot["data"]))
                colours = Counter(tuple(row[x:x + 3]) for row in rows for x in range(0, width * channels, channels))
                ground = colours.most_common(1)[0][0]
                text = str(session.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--text').trim()"))
                wanted = tuple(bytes.fromhex(text.lstrip("#")))
                levels = [_luminance(colour) for colour in colours]
                base = _luminance(ground)
                contrast = max((max(level, base) + 0.05) / (min(level, base) + 0.05) for level in levels)
                _expect("selection", all(abs(a - b) <= 3 for a, b in zip(ground, wanted)) and contrast >= 4.5,
                        f"{name} selected on the {theme} theme, focus {'emulated' if focused else 'not emulated'}: ground {ground} for --text {text}, contrast {contrast:.2f}")
    session.call("Emulation.setFocusEmulationEnabled", {"enabled": False})
    session.evaluate("getSelection().removeAllRanges()")
    _click(session, "#theme-btn")
    _click(session, "#tray-toggle")


def _drive(session: Session, hub: Path, ran: list[str], changes: dict[str, Path], revise: Callable[..., None], shots: Path | None) -> None:
    session.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    session.navigate(hub.as_uri())
    seed = {"i": 1, "d": "Console", "v": 1, "rid": "s1-app-desktop", "st": "look", "iw": 1440, "ih": 900, "x": 100, "y": 100, "w": 300, "h": 200, "note": "seed"}
    session.evaluate(f"localStorage.setItem({KEY}, JSON.stringify({{marks: [{json.dumps(seed)}]}}))")
    session.reload()
    session.evaluate("(() => { window.__drags = [];"
                     " document.addEventListener('dragstart', e => { const rec = {inShot: e.target instanceof Element && !!e.target.closest('#shot'), prevented: false};"
                     " window.__drags.push(rec); setTimeout(() => { rec.prevented = e.defaultPrevented; }, 0); }, true); })()")
    _click(session, '#rail [data-go="designs"]')
    session.wait_until("(() => { const i = document.querySelector('#shotimg'); return !!i && i.complete && i.naturalWidth > 0; })()", 10)

    # mark-drawn: a real drag on the screenshot makes a mark on version 2.
    _click(session, "[data-mark]")
    for squeeze in ("580px", "490px"):
        session.evaluate(f"(() => {{ document.querySelector('#main .toolbar').style.maxWidth = '{squeeze}'; window.dispatchEvent(new Event('resize')); }})()")
        session.pump(0.3)
        row = session.evaluate(ROW)
        holds = (isinstance(row, dict) and row["label"] == "Drawing\u2026 drag on the page" and row["height"] <= row["tallest"] + 1 and row["mark"] <= row["right"] + 0.5
                 and row["scroll"][0] <= row["scroll"][1] + 1 and row["main"][0] <= row["main"][1] and row["cr"] is True and len(row["others"]) == 1)
        if holds and squeeze == "580px":
            holds = row["others"][0][0] <= row["others"][0][1] + 1
        elif holds:
            holds = abs(row["first"] - 140) <= 0.5 and row["others"][0][0] > row["others"][0][1] + 1
        _expect("mark-drawn", holds, f"the Designs row squeezed to {squeeze} reads {row}")
    session.evaluate("(() => { document.querySelector('#main .toolbar').style.maxWidth = ''; window.dispatchEvent(new Event('resize')); })()")
    session.pump(0.3)
    _drag(session, (0.2, 0.2), (0.7, 0.7))
    drags = session.evaluate("window.__drags")
    rows, number, boxes = _rows(session)
    label = str(session.evaluate("(document.querySelector('[data-mark]') || {textContent: ''}).textContent.trim()"))
    stored = session.evaluate(f"JSON.parse(localStorage.getItem({KEY})).marks")
    _expect("mark-drawn", isinstance(drags, list) and len(drags) >= 1 and all(d["inShot"] and d["prevented"] for d in drags), f"dragstart events {drags}")
    _expect("mark-drawn", (rows, number, boxes) == (1, "1", 1), f"{rows} mark rows, number {number!r}, {boxes} boxes on the shot")
    _expect("mark-drawn", label == "Mark a part", f"the mark button reads {label!r}")
    _expect("mark-drawn", isinstance(stored, list) and len(stored) == 2 and stored[0]["note"] == "seed" and stored[0]["v"] == 1 and stored[1]["v"] == 2,
            f"stored marks {stored}")
    ran.append("mark-drawn")

    # mark-version: each version lists only its own marks.
    _click(session, '[data-ver="1"]')
    rows, number, boxes = _rows(session)
    first = session.evaluate("(document.querySelector('.markrow textarea') || {value: null}).value")
    _expect("mark-version", (rows, boxes, first) == (1, 1, "seed"), f"version 1 shows {rows} rows, {boxes} boxes, first note {first!r}")
    _click(session, '[data-ver="2"]')
    rows, number, boxes = _rows(session)
    second = session.evaluate("(document.querySelector('.markrow textarea') || {value: null}).value")
    _expect("mark-version", (rows, number, boxes, second) == (1, "1", 1, ""), f"version 2 shows {rows} rows, number {number!r}, {boxes} boxes, first note {second!r}")
    ran.append("mark-version")

    # design-keys: 1 to 4 react and N writes a note on a design.
    _escape(session)
    _digit(session, "2")
    pressed = session.evaluate("(document.querySelector('#side [data-r=\"like\"]') || {getAttribute: () => null}).getAttribute('aria-pressed')")
    _expect("design-keys", pressed == "true", f"Like aria-pressed {pressed!r} after key 2")
    _letter(session, "n")
    saw = _focused(session, "#side [data-note]")
    _expect("design-keys", saw.startswith("yes ") and saw.endswith(":"), f"after key n, focus is {saw}")
    _escape(session)
    ran.append("design-keys")

    # notready-note: N on a design that is not ready reaches its own note.
    _click(session, '[data-dsel="Rival"]')
    _letter(session, "n")
    saw = _focused(session, "#side [data-nrnote]")
    _expect("notready-note", saw.startswith("yes ") and saw.endswith(":"), f"after key n on Rival, focus is {saw}")
    _escape(session)
    ran.append("notready-note")

    # screen-keys: 1 to 4 and N on an opened first screen, nothing to pick, its live page on top, a wall that shows the newest first, and arrows that step along it.
    _click(session, '#rail [data-go="roughs"]')
    _click(session, '[data-open="0"]')
    _digit(session, "3")
    pressed = _pressed(session, '#side [data-r="mixed"]')
    _expect("screen-keys", pressed == "true", f"Mixed aria-pressed {pressed!r} after key 3")
    _note_keys(session)
    _expect("screen-keys", _count(session, "[data-pick], [data-cr], [data-co]") == 0, f"{_count(session, '[data-pick], [data-cr], [data-co]')} picking controls or character questions remain")
    live = session.evaluate("(() => { const f = document.querySelector('.overlay .frame'), r = f.getBoundingClientRect(); return document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) === f.querySelector('iframe'); })()")
    _expect("screen-keys", live is True, "the centre of the opened first screen is not its live page")
    _escape(session)
    names, ideas = _texts(session, ".wall .rough-name"), _texts(session, ".wall .rough-idea")
    _expect("screen-keys", names == ["Four", "Three", "Two", "One"], f"the wall shows {names}")
    _expect("screen-keys", len(ideas) == 4 and ideas[:3] == ["A page."] * 3 and ideas[3].startswith("A page whose idea"), f"the wall's theses read {ideas}")
    _screen_steps(session)
    got: Any = (_texts(session, ".view-h .counter"), _texts(session, '#rail [data-go="roughs"] .stage-badge'))
    _expect("screen-keys", got == (["1 of 4 reacted"], ["1 / 4"]), f"the counter and badge read {got}")
    ran.append("screen-keys")

    # design-thesis: a full build's lede is its thesis, and its page on view offers a PDF only when it has one.
    _click(session, '#rail [data-go="designs"]')
    _click(session, '[data-dsel="Console"]')
    _click(session, '[data-ver="2"]')
    lede, links = _texts(session, ".view-h .lede"), _pdf_links(session)
    _expect("design-thesis", lede == ["A console."], f"version 2 lede {lede}")
    _expect("design-thesis", len(links) == 1 and links[0][0] == "_blank" and links[0][1].endswith(".pdf"), f"first page PDF links {links}")
    _click(session, '[data-dpage="1"]')
    links = _pdf_links(session)
    _expect("design-thesis", links == [], f"second page PDF links {links}")
    _click(session, '[data-ver="1"]')
    lede = _texts(session, ".view-h .lede")
    _expect("design-thesis", lede == ["An earlier console."], f"version 1 lede {lede}")
    _click(session, '[data-dsel="Rival"]')
    lede = _texts(session, ".view-h .lede")
    _expect("design-thesis", lede == [NOT_READY], f"Rival lede {lede}")
    ran.append("design-thesis")

    # brief-notes: Correct and Add switch one note and keep its words, Cancel and Esc close an empty one, spaces say nothing, and an earlier hub's notes load.
    _click(session, '#rail [data-go="brief"]')
    session.evaluate(f"(() => {{ const k = {KEY}; const s = JSON.parse(localStorage.getItem(k) || '{{}}'); s.brief = {{Product: 'Correct: Old words', Limits: 'Add: '}}; s.view = 'brief'; localStorage.setItem(k, JSON.stringify(s)); }})()")
    session.reload()
    card, bt = '[data-b="0"] ', '[data-bt="0"]'
    got = (_value(session, bt), _pressed(session, card + '[data-bn="Correct"]'), _count(session, '[data-bt="1"]'))
    _expect("brief-notes", got == ("Old words", "true", 0), f"notes an earlier hub saved load as {got}")
    _click(session, '[data-bx="0"]')
    _click(session, card + '[data-bn="Correct"]')
    got = (_focused(session, bt), _pressed(session, card + '[data-bn="Correct"]'), _pressed(session, card + '[data-bn="Add"]'), '- Product:' in _value(session, "#tray-text"))
    _expect("brief-notes", got[0].startswith("yes ") and got[0].endswith(":") and got[1:] == ("true", "false", False), f"Correct opened {got}")
    _mouse(session, "mouseMoved", 5, 5)
    session.pump(0.5)
    shown = _style(session, card + ".card-act", "opacity")
    _expect("brief-notes", shown == "1", f"an open note's Correct and Add compute opacity {shown!r} with the mouse away")
    _type(session, "Fix the tagline.")
    _click(session, card + '[data-bn="Add"]')
    got = (_pressed(session, card + '[data-bn="Add"]'), _pressed(session, card + '[data-bn="Correct"]'), _value(session, bt), '- Product: "Add: Fix the tagline."' in _value(session, "#tray-text"))
    _expect("brief-notes", got == ("true", "false", "Fix the tagline.", True), f"Add after Correct gave {got}")
    _click(session, '[data-bx="0"]')
    got = (_count(session, "[data-bt]"), _pressed(session, card + '[data-bn="Correct"]'), _pressed(session, card + '[data-bn="Add"]'), _focused(session, card + '[data-bn="Add"]').split(" ")[0], '- Product:' in _value(session, "#tray-text"))
    _expect("brief-notes", got == (0, "false", "false", "yes", False), f"Cancel left {got}")
    _click(session, card + '[data-bn="Add"]')
    _escape(session)
    got = (_count(session, "[data-bt]"), _focused(session, card + '[data-bn="Add"]').split(" ")[0])
    _expect("brief-notes", got == (0, "yes"), f"Esc on an empty note left {got}")
    _click(session, card + '[data-bn="Correct"]')
    _type(session, "   ")
    got = ("has" in _classes(session, card.strip()), '- Product:' in _value(session, "#tray-text"), _texts(session, '#rail [data-go="brief"] .stage-badge'))
    _expect("brief-notes", got == (False, False, [""]), f"a note of spaces left card has, tray line, rail badge {got}")
    session.reload()
    _expect("brief-notes", _count(session, "[data-bt]") == 0, f"a note of spaces came back as {_count(session, '[data-bt]')} notes after a reload")
    _click(session, card + '[data-bn="Correct"]')
    _type(session, "Keep this.")
    _click(session, card + '[data-bn="Correct"]')
    got = (_count(session, "[data-bt]"), _focused(session, bt))
    _expect("brief-notes", got[0] == 1 and got[1].startswith("yes ") and got[1].endswith(":Keep this."), f"Correct again on a note with words gave {got}")
    session.reload()
    got = (_value(session, bt), _pressed(session, card + '[data-bn="Correct"]'))
    _expect("brief-notes", got == ("Keep this.", "true"), f"after a reload the note reads {got}")
    ran.append("brief-notes")

    # section-notes: a draft canon section's Note opens, closes while empty, cancels, and a reload never brings back an empty one.
    _click(session, '#rail [data-go="canon"]')
    note, ct = '[data-cn="0"]', '[data-ct="0"]'
    _click(session, note)
    got = (_focused(session, ct), _pressed(session, note))
    _expect("section-notes", got[0].startswith("yes ") and got[1] == "true", f"Note opened {got}")
    _click(session, note)
    got = (_count(session, "[data-ct]"), _pressed(session, note))
    _expect("section-notes", got == (0, "false"), f"Note again on an empty note left {got}")
    _click(session, note)
    _escape(session)
    _expect("section-notes", _count(session, "[data-ct]") == 0, f"Esc left {_count(session, '[data-ct]')} section notes open")
    _click(session, note)
    _type(session, "Plainer.")
    _click(session, '[data-cx="0"]')
    got = (_count(session, "[data-ct]"), _focused(session, note).split(" ")[0], "Draft canon:" in _value(session, "#tray-text"))
    _expect("section-notes", got == (0, "yes", False), f"Cancel left {got}")
    _click(session, note)
    session.reload()
    _expect("section-notes", _count(session, "[data-ct]") == 0, f"an empty note came back after a reload: {_count(session, '[data-ct]')}")
    _click(session, note)
    _type(session, "  ")
    session.reload()
    _expect("section-notes", _count(session, "[data-ct]") == 0, f"a note of spaces came back after a reload: {_count(session, '[data-ct]')}")
    _click(session, note)
    _type(session, "Say it plainly.")
    session.reload()
    got = (_value(session, ct), '- Character: "Say it plainly."' in _value(session, "#tray-text"))
    _expect("section-notes", got == ("Say it plainly.", True), f"a saved section note reads {got}")
    ran.append("section-notes")

    # mark-remove: each mark has a remove control that renumbers the rest, and Esc leaves Mark a part.
    _click(session, '#rail [data-go="designs"]')
    _click(session, '[data-dsel="Console"]')
    _click(session, '[data-ver="2"]')
    session.wait_until(SHOT, 10)
    _click(session, "[data-mark]")
    _drag(session, (0.1, 0.55), (0.4, 0.85))
    rows, number, boxes = _rows(session)
    numbers = _texts(session, ".markrow b")
    before = [m for m in _stored(session).get("marks", []) if m["v"] == 2]
    _expect("mark-remove", (rows, boxes, numbers, len(before)) == (2, 2, ["1", "2"], 2), f"a second box gave {rows} rows numbered {numbers}, {boxes} boxes, {len(before)} stored")
    _click(session, "[data-mx]")
    rows, number, boxes = _rows(session)
    stored = _stored(session).get("marks")
    _expect("mark-remove", (rows, number, boxes) == (1, "1", 1), f"removing the first mark left {rows} rows, number {number!r}, {boxes} boxes")
    _expect("mark-remove", stored == [seed, {**before[1], "i": 1}], f"stored marks {stored}")
    got = _focused(session, "[data-mx]")
    _expect("mark-remove", got.startswith("yes "), f"after removing, focus is {got}")
    _click(session, "[data-mark]")
    stop = _drag(session, (0.1, 0.1), (0.3, 0.3), release=False)
    drawn = _count(session, "#shot .markbox")
    _expect("mark-remove", drawn == 2, f"a half-drawn box left {drawn} boxes on the shot")
    _escape(session)
    label = str(session.evaluate("(document.querySelector('[data-mark]') || {textContent: ''}).textContent.trim()"))
    rows, number, boxes = _rows(session)
    _expect("mark-remove", label == "Mark a part" and boxes == 1, f"after Esc the mark button reads {label!r} with {boxes} boxes")
    _mouse(session, "mouseReleased", *stop, buttons=0, clicks=1)
    session.pump(0.3)
    rows, number, boxes = _rows(session)
    kept = [m for m in _stored(session).get("marks", []) if m["v"] == 2]
    _expect("mark-remove", (rows, boxes, len(kept)) == (1, 1, 1), f"after the release there are {rows} rows, {boxes} boxes, {len(kept)} stored version-2 marks")
    ran.append("mark-remove")

    # screen-panel: a first screen's panel holds its reactions in the first screen, and a long one scrolls inside itself.
    _click(session, '#rail [data-go="roughs"]')
    session.call("Emulation.setDeviceMetricsOverride", {"width": 1366, "height": 768, "deviceScaleFactor": 1, "mobile": False})
    _click(session, '[data-open="1"]')
    session.pump(0.6)
    bottoms = session.evaluate("[...document.querySelectorAll('#side [data-r], #side [data-note]')].map(e => Math.round(e.getBoundingClientRect().bottom))")
    _expect("screen-panel", isinstance(bottoms, list) and len(bottoms) == 5 and max(bottoms) <= 768, f"at 1366x768 a short panel's reactions and note end at {bottoms}, past the fold at 768")
    _escape(session)
    _click(session, '[data-open="0"]')
    session.pump(0.6)
    side = session.evaluate(SIDE)
    holds = (isinstance(side, dict) and side["overflow"] == "auto" and side["bottom"] <= side["inner"] and side["page"] <= 1
             and side["scrollHeight"] > side["clientHeight"] and side["more"] is True and "Scroll for more" in side["cue"])
    _expect("screen-panel", holds, f"at 1366x768 a long panel is not capped and cued: {side}")
    session.evaluate("document.querySelector('#side').scrollTop = 120")
    session.pump(0.2)
    _click(session, '#side [data-r="like"]')
    session.pump(0.3)
    top, liked = session.evaluate("document.querySelector('#side').scrollTop"), _pressed(session, '#side [data-r="like"]')
    _expect("screen-panel", abs(float(top) - 120) <= 1 and liked == "true", f"a reaction at 1366x768 moved the panel to {top}, Like pressed {liked!r}")
    _click(session, '#side [data-r="mixed"]')
    session.evaluate("(() => { const s = document.querySelector('#side'); s.scrollTop = s.scrollHeight; })()")
    session.pump(0.3)
    side = session.evaluate(SIDE)
    holds = isinstance(side, dict) and side["more"] is False and side["note"] is not None and side["note"] <= side["bottom"]
    _expect("screen-panel", holds, f"at the end of a long panel the cue or its note reads {side}")
    session.evaluate("document.querySelector('#side').scrollTop = 120")
    _escape(session)
    _click(session, '[data-open="0"]')
    session.pump(0.3)
    top = session.evaluate("document.querySelector('#side').scrollTop")
    _expect("screen-panel", float(top) == 0, f"a reopened panel starts scrolled to {top}")
    session.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    session.pump(0.3)
    side = session.evaluate(SIDE)
    _expect("screen-panel", isinstance(side, dict) and side["bottom"] <= side["inner"] and side["page"] <= 1, f"at 1440x900 a long panel reads {side}")
    _escape(session)
    ran.append("screen-panel")

    # clear-undo: Clear all leaves Undo until the next reaction or a reload, and Undo restores everything.
    _click(session, '#rail [data-go="designs"]')
    session.wait_until(SHOT, 10)
    text, count = _value(session, "#tray-text"), _texts(session, "#tray-n")
    _expect("clear-undo", text != "", "the tray held no text before Clear all")
    _click(session, "#tray-toggle")
    _click(session, "#tray-clear")
    shown = session.evaluate("(() => ({preview: document.querySelector('#tray-preview').hidden, toggle: document.querySelector('#tray-toggle').disabled, shot: !!document.querySelector('#shot')}))()")
    classes = _classes(session, "#tray")
    got = ("show" in classes, "cleared" in classes, "open" in classes, _texts(session, "#tray-n"), _style(session, "#tray-copy", "display"), _style(session, "#tray-undo", "display") != "none", shown, _value(session, "#tray-text"))
    _expect("clear-undo", got == (True, True, False, ["Cleared"], "none", True, {"preview": True, "toggle": True, "shot": True}, ""), f"after Clear all the tray reads {got}")
    _click(session, "#tray-undo")
    _expect("clear-undo", (_value(session, "#tray-text"), _texts(session, "#tray-n")) == (text, count), f"Undo restored {_value(session, '#tray-text')!r}, {_texts(session, '#tray-n')}")
    session.reload()
    _expect("clear-undo", (_value(session, "#tray-text"), _texts(session, "#tray-n")) == (text, count), f"after a reload Undo's restore reads {_value(session, '#tray-text')!r}, {_texts(session, '#tray-n')}")
    session.wait_until(SHOT, 10)
    _click(session, "#tray-toggle")
    _click(session, "#tray-clear")
    _click(session, '#side [data-r="love"]')
    got = ("cleared" in _classes(session, "#tray"), _texts(session, "#tray-n"))
    _expect("clear-undo", got == (False, ["1 reaction ready"]), f"a reaction after Clear all gave {got}")
    _click(session, "#tray-toggle")
    _click(session, "#tray-clear")
    session.reload()
    _expect("clear-undo", "show" not in _classes(session, "#tray"), f"after a reload the tray reads {_classes(session, '#tray')}")
    session.wait_until(SHOT, 10)
    _click(session, '#side [data-r="love"]')
    text = _value(session, "#tray-text")
    marks_before = _stored(session).get("marks")
    _click(session, "#tray-toggle")
    _click(session, "#tray-clear")
    _click(session, "[data-mark]")
    _drag(session, (0.2, 0.2), (0.6, 0.6))
    marks = _stored(session).get("marks")
    classes = _classes(session, "#tray")
    held = ("show" in classes, "cleared" in classes, _texts(session, "#tray-n"))
    _expect("clear-undo", held == (True, True, ["Cleared"]) and isinstance(marks, list) and len(marks) == 1 and marks[0]["v"] == 2, f"after a box, the tray reads {held} and the stored marks {marks}")
    _click(session, '#rail [data-go="brief"]')
    _click(session, '[data-b="0"] [data-bn="Correct"]')
    classes = _classes(session, "#tray")
    held = ("show" in classes, "cleared" in classes, _texts(session, "#tray-n"))
    _expect("clear-undo", held == (True, True, ["Cleared"]), f"after a note is opened, the tray reads {held}")
    _click(session, "#tray-undo")
    classes = _classes(session, "#tray")
    _expect("clear-undo", _value(session, "#tray-text") == text and "cleared" not in classes and _stored(session).get("marks") == marks_before, f"Undo restored {_value(session, '#tray-text')!r} with the tray {classes} and the stored marks {_stored(session).get('marks')}")
    ran.append("clear-undo")

    # switch-strip: a page switch too long for its space keeps one row of one-line labels and scrolls sideways inside its track.
    _click(session, '#rail [data-go="canon"]')
    for width, height in ((1440, 900), (1366, 768)):
        session.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        session.pump(0.6)
        before = session.evaluate(BARS)
        _click(session, '[data-cmp="replaces"]')
        session.pump(0.6)
        after = session.evaluate(BARS)
        _click(session, '[data-cmp="draft"]')
        session.pump(0.3)
        _expect("switch-strip", _bars_hold(before) and _bars_hold(after), f"the Draft canon's controls at {width}x{height} read {before} and, with Canon it replaces pressed, {after}")
        steady = (isinstance(before, dict) and isinstance(after, dict) and before["rep"] is not None and after["rep"] is not None and len(before["bars"]) == 2 and len(after["bars"]) == 2
                  and abs(before["rep"]["left"] - after["rep"]["left"]) <= 0.5 and abs(before["rep"]["top"] - after["rep"]["top"]) <= 0.5
                  and all(len(bar["kids"]) > 1 for bar in (before["bars"][0], after["bars"][0]))
                  and abs(before["bars"][0]["kids"][1]["rect"]["left"] - after["bars"][0]["kids"][1]["rect"]["left"]) <= 0.5
                  and abs(before["bars"][0]["kids"][1]["rect"]["top"] - after["bars"][0]["kids"][1]["rect"]["top"]) <= 0.5)
        _expect("switch-strip", steady, f"pressing Canon it replaces at {width}x{height} moved the compare or state switch: {before} then {after}")
        seen = session.evaluate(STRIP)
        holds = (isinstance(seen, dict) and seen["overflow"] == "auto" and seen["scrollWidth"] > seen["clientWidth"] and seen["nowrap"] is True
                 and all(count == 1 for count in seen["lines"]) and seen["right"] <= seen["edge"] + 0.5 and seen["main"][0] <= seen["main"][1]
                 and seen["cr"] is True and seen["cl"] is False and seen["arrow"] == "grid" and seen["hit"] is True and seen["back"] == "none")
        _expect("switch-strip", holds, f"the page switch at {width}x{height} reads {seen}")
        _click(session, ".segw:has([data-cdev]) > .segarr.r")
        session.pump(0.8)
        seen = session.evaluate(STRIP)
        _expect("switch-strip", isinstance(seen, dict) and seen["left"] > 0 and seen["cl"] is True, f"the page switch's right arrow at {width}x{height} left {seen}")
        _click(session, ".segw:has([data-cdev]) [data-cdev]:last-child")
        session.pump(0.3)
        last = session.evaluate(LAST)
        holds = isinstance(last, dict) and last["on"] is True and last["inside"] is True and last["meets"] == 0 and last["cr"] is False
        _expect("switch-strip", holds, f"the last page picked at {width}x{height} reads {last}")
        edge = session.evaluate(EDGE)
        _expect("switch-strip", isinstance(edge, dict) and edge["states"] is False and abs(edge["gap"]) <= 0.5,
                f"with no state switch at {width}x{height}, the page switch and its row's right edge read {edge}")
        cap = session.evaluate(CAP)
        holds = (isinstance(cap, dict) and cap["tops"] == 1 and cap["foot"][0] <= cap["foot"][1] + 1 and cap["cut"][0] > cap["cut"][1]
                 and cap["name"] == "S7 a page whose name runs past the caption at both" and cap["prefix"][0] <= cap["prefix"][1]
                 and cap["tail"].endswith("look") and cap["tailRight"] <= cap["capRight"] + 0.5 and cap["zoom"] <= cap["footRight"] + 0.5)
        _expect("switch-strip", holds, f"the long page's caption at {width}x{height} reads {cap}")
        session.evaluate(f"document.querySelector('.focus.read .viewer-foot .cap').firstElementChild.textContent = {json.dumps(LONG_FROM)}")
        session.pump(0.2)
        cap = session.evaluate(CAP)
        holds = (isinstance(cap, dict) and cap["tops"] == 1 and cap["foot"][0] <= cap["foot"][1] + 1 and cap["prefix"][0] > cap["prefix"][1] and cap["cut"][1] <= 1
                 and cap["tail"].endswith("look") and cap["tailRight"] <= cap["capRight"] + 0.5 and cap["zoom"] <= cap["footRight"] + 0.5)
        _expect("switch-strip", holds, f"a long design name's caption at {width}x{height} reads {cap}")
        _click(session, ".segw:has([data-cdev]) [data-cdev]:first-child")
    session.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    session.pump(0.3)
    ran.append("switch-strip")

    # full-size: margins, whole or scrolling, the keys, and the way back.
    _full_size(session, hub, changes)
    ran.append("full-size")

    # selection: selected text reads in both themes.
    _selection(session, hub)
    ran.append("selection")

    # change-labels: a change round labels its before and after by kind, and lists the art it names.
    wanted = {
        "amendment": (["as the canon reads now", "with this change"], [["wave.svg", "New"], ["mark.svg", "Changed"]]),
        "override": (["as the canon asks, with the finding fixed", "what the change allows"], []),
        "asbuilt": (["as built \u00b7 the canon settles no fix", "what the change allows"], [["wave.svg", "Changed"]]),
    }
    for slug, (captions, art) in wanted.items():
        session.navigate(changes[slug].as_uri())
        seen = (_texts(session, ".pair figcaption span"), _arts(session))
        _expect("change-labels", seen == (captions, art), f"{slug} shows captions and art {seen}")
    session.navigate(changes["amendment"].as_uri())
    _click(session, '[data-dec="approve"]')
    pressed = session.evaluate("document.querySelector('[data-dec=\"approve\"]').classList.contains('primary')")
    _expect("change-labels", pressed is True, f"Approve pressed {pressed!r} after a click")
    revise("amendment", "Amendment", art=[WAVE])
    session.reload()
    pressed = session.evaluate("document.querySelector('[data-dec=\"approve\"]').classList.contains('primary')")
    art = _arts(session)
    _expect("change-labels", pressed is False and art == [["wave.svg", "New"]], f"after the art list changed: Approve pressed {pressed!r}, art {art}")
    session.navigate(changes["asbuilt"].as_uri())
    _click(session, '[data-dec="approve"]')
    pressed = session.evaluate("document.querySelector('[data-dec=\"approve\"]').classList.contains('primary')")
    _expect("change-labels", pressed is True, f"asbuilt: Approve pressed {pressed!r} after a click")
    revise("asbuilt", "Override", art=[{"file": "wave.svg", "status": "changed"}])
    session.reload()
    pressed = session.evaluate("document.querySelector('[data-dec=\"approve\"]').classList.contains('primary')")
    captions = _texts(session, ".pair figcaption span")
    _expect("change-labels", pressed is False and captions == ["as the canon asks, with the finding fixed", "what the change allows"],
            f"after as_built went: Approve pressed {pressed!r}, captions {captions}")
    ran.append("change-labels")

    # change-fold: the change round's pair fits its first screen at load and after a resize, keeping the frames' aspect ratio, and an earlier round's Draft canon side panel ends above the bottom edge.
    for slug in ("amendment", "long", "wide"):
        for width, height in ((1440, 900), (1366, 768)):
            session.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
            if width == 1440:
                session.navigate(changes[slug].as_uri())
            tall = f"h >= {140 if height == 900 else 100}" if slug == "long" else "h > 0"
            fit = (f"(() => {{ const s = {FOLD}; return !!s && s.frames.length === 2 && s.inner === {height} && s.bottom <= s.inner - 11.5"
                   f" && ({height} === 900 || s.bottom >= s.inner - 16)"
                   f" && s.frames.every(([w, h]) => {tall} && Math.abs(w / h / (1440 / 900) - 1) <= 0.01); }})()")
            try:
                session.wait_until(fit, 5)
            except ExerciseError:
                _expect("change-fold", False, f"{slug} at {width}x{height}: {session.evaluate(FOLD)}")
            _cards(session, slug, width, height)
    session.evaluate("(() => { const p = document.querySelectorAll('.cards3 .card>p')[1]; p.scrollTop = p.scrollHeight; })()")
    try:
        session.wait_until(SECOND, 5)
    except ExerciseError:
        _expect("change-fold", False, f"long at 1366x768 after scrolling to the end: {session.evaluate(CARDS)}")
    _fonts(session, changes)
    session.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    session.navigate(changes["amendment"].as_uri())
    _click(session, '#rail [data-round="1"]')
    for width, height in ((1440, 900), (1366, 768)):
        session.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        reader = (f"(() => {{ const s = {READER}; return !!s && s.inner === {height} && s.top + s.max <= s.inner && s.note[0] > 0 && s.note[1] <= s.top; }})()")
        try:
            session.wait_until(reader, 5)
        except ExerciseError:
            _expect("change-fold", False, f"an earlier round's side panel at {width}x{height}: {session.evaluate(READER)}")
    ran.append("change-fold")
    _wrap(session, changes)
    ran.append("change-wrap")
    _focus(session, changes, shots)
    ran.append("change-focus")


def _installed(temp: Path) -> tuple[Path, Path]:
    """Install the exercise hub into a new project under temp, and return the project and the hub's page."""
    project = temp / "project"
    project.mkdir()
    content = temp / "content.json"
    pdf = temp / "console.pdf"
    pdf.write_bytes(PDF)
    tall = temp / "tall.svg"
    tall.write_text(TALL, encoding="utf-8")
    content.write_text(json.dumps(_content(pdf, tall)), encoding="utf-8")
    _hub(project, "exercise")
    made = _hub(project, "exercise", "--input", f"content={content}")
    hub = project.resolve() / ".first-four-hours" / "canon" / "exercise" / "index.html"
    if not hub.is_file():
        raise ExerciseError(f"installed: no hub at {hub}: {made.get('result')}")
    return project, hub


def _fresh(session: Session, stage: str) -> None:
    """Reload the hub at 1440x900 with nothing stored, and open a stage by page script."""
    _size(session, 1440, 900)
    session.evaluate("localStorage.clear()")
    session.reload()
    _click(session, f'#rail [data-go="{stage}"]')


def repeat(browser: str, rounds: int) -> int:
    """Run the two steps that once raced the page's own scrolling, with each race widened, and stop at the first failure."""
    with tempfile.TemporaryDirectory(prefix="canon-hub-", ignore_cleanup_errors=True) as temporary:
        temp = Path(temporary)
        hub = _installed(temp)[1]
        downloads = temp / "downloads"
        downloads.mkdir()
        session = Session(browser, temp / "profile", downloads)
        try:
            session.connect()
            session.navigate(hub.as_uri())
            for number in range(1, rounds + 1):
                try:
                    _fresh(session, "canon")
                    _tall_reopened(session, pause=0.5)
                    _fresh(session, "roughs")
                    _click(session, '[data-open="0"]')
                    session.evaluate(LATE)
                    _note_keys(session, pause=0.8)
                except Exception as exc:
                    raise ExerciseError(f"round {number}: {exc}") from exc
        finally:
            session.close()
    return rounds


def exercise(browser: str, shots: Path | None = None) -> int:
    ran: list[str] = []
    if shots is not None:
        shots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="canon-hub-", ignore_cleanup_errors=True) as temporary:
        temp = Path(temporary)
        project, hub = _installed(temp)
        changes: dict[str, Path] = {}
        for slug, kind, extra in CHANGES:
            _hub(project, slug)
            _install(project, temp, slug, _canon_round())
            _install(project, temp, slug, _change(kind, **extra))
            changes[slug] = project.resolve() / ".first-four-hours" / "canon" / slug / "index.html"

        def revise(slug: str, kind: str, **fields: Any) -> None:
            _install(project, temp, slug, _change(kind, **fields))

        ran.append("installed")
        downloads = temp / "downloads"
        downloads.mkdir()
        session = Session(browser, temp / "profile", downloads)
        try:
            session.connect()
            _drive(session, hub, ran, changes, revise, shots)
        finally:
            session.close()
    if tuple(ran) != CHECKS:
        raise ExerciseError(f"checks ran {ran}, not {list(CHECKS)}")
    return len(ran)


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be 1 or more, not {value}")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", help="path to a Chrome, Edge, or other Chromium-based browser")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--shots", type=Path, help="folder to write the rule-focus screenshots into, created when absent")
    only.add_argument("--repeat", type=_positive, metavar="N", help="run only the two steps that race the page's scrolling, N rounds, with each race widened")
    arguments = parser.parse_args(sys.argv[1:])
    try:
        browser = find_browser(arguments.browser)
        passed = f"{exercise(browser, arguments.shots)} checks" if arguments.repeat is None else f"{repeat(browser, arguments.repeat)} rounds"
    except Exception as exc:
        print(f"Canon hub exercise failed: {exc}", file=sys.stderr)
        return 1
    print(f"Canon hub exercise passed: {passed}.")
    return 0
