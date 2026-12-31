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
import subprocess
import sys
import tempfile
from pathlib import Path
from collections.abc import Callable
from typing import Any

from exercise_paper_runtime import ExerciseError, Session, find_browser

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skills" / "workbench" / "canon" / "scripts" / "cli.py"
SAMPLE = ROOT / "tests" / "skills" / "canon" / "hub-sample"
CHECKS = ("installed", "mark-drawn", "mark-version", "design-keys", "notready-note", "rough-keys", "design-thesis", "change-labels", "change-fold", "change-wrap", "change-focus")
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
)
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
        " const sets = {lede: ['.view-h .lede', 1, 1], h3: ['.cards3 h3', 3, 3], seg: ['.toolbar .seg button', 2, 1e9], cap: ['.pair figcaption', 2, 2], foot: ['.viewer-foot span', 2, 2]};"
        " const bad = []; for (const [k, [sel, lo, hi]] of Object.entries(sets)) { const es = [...document.querySelectorAll(sel)];"
        " if (es.length < lo || es.length > hi) bad.push(k + ' count ' + es.length);"
        " es.forEach(e => { if (e.scrollWidth > e.clientWidth + 1 || e.getBoundingClientRect().right > edge + 0.5) bad.push(k + ' ' + e.textContent.trim().slice(0, 30)); }); }"
        " const c = [...document.querySelectorAll('.cards3 .card')].pop().getBoundingClientRect();"
        " return {bad, main: [m.scrollWidth, m.clientWidth], doc: [document.documentElement.scrollWidth, innerWidth], card: [c.right, c.bottom], inner: [innerWidth, innerHeight]}; })()")
SETTLED = "document.getAnimations().every(a => a.playState === 'finished')"
FOCUS = ("(() => { const p = " + "document.querySelectorAll('.cards3 .card>p')[1]" + ", b = p.getBoundingClientRect(), g = document.createRange(); g.selectNodeContents(p); p.scrollTop = 0;"
         " const t = [...g.getClientRects()].filter(r => r.width > 0), o = getComputedStyle(p);"
         " return {opacity: parseFloat(getComputedStyle(document.querySelector('.view')).opacity), active: document.activeElement === p, visible: p.matches(':focus-visible'), style: o.outlineStyle, shadow: o.boxShadow,"
         " top: t.length ? Math.min(...t.map(r => r.top)) - b.top : null, border: parseFloat(o.borderTopWidth),"
         " bottom: b.bottom - (b.top + p.clientTop + p.clientHeight), bar: parseFloat(o.borderRightWidth),"
         " left: t.length ? Math.min(...t.map(r => r.left)) - b.left : null,"
         " right: t.length ? b.left + p.clientLeft + p.clientWidth - Math.max(...t.map(r => r.right)) : null}; })()")
SECOND = "(() => { const p = document.querySelectorAll('.cards3 .card>p')[1]; return !p.classList.contains('more') && getComputedStyle(p.parentElement, '::after').content === 'none'; })()"


def _content(pdf: Path) -> dict[str, Any]:
    rough = {"character": "Calm.", "thesis": "A page."}
    return {
        "product": "Exercise",
        "round": {
            "n": 1, "kind": "Direction", "date": "2026-12-30", "status": "open",
            "roughs": [
                {"name": "One", "page": str(SAMPLE / "roughs" / "one" / "index.html"), **rough},
                {"name": "Two", "page": str(SAMPLE / "roughs" / "two" / "index.html"), **rough},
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


def _key(session: Session, key: str, code: str, virtual: int, text: str | None = None) -> None:
    base: dict[str, Any] = {"key": key, "code": code, "windowsVirtualKeyCode": virtual}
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


def _expect(check: str, holds: bool, saw: Any) -> None:
    if not holds:
        raise ExerciseError(f"{check}: saw {saw}")


def _rows(session: Session) -> tuple[int, str, int]:
    value = session.evaluate("[document.querySelectorAll('.markrow').length, (document.querySelector('.markrow b') || {textContent: ''}).textContent,"
                             " document.querySelectorAll('#shot .markbox').length]")
    return int(value[0]), str(value[1]), int(value[2])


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
        holds = (isinstance(seen, dict) and not seen["bad"] and seen["main"][0] <= seen["main"][1] and seen["doc"][0] <= seen["doc"][1]
                 and seen["card"][0] <= seen["inner"][0] and seen["card"][1] <= seen["inner"][1])
        _expect("change-wrap", holds, f"token at {width}x{height}: {seen}")
        session.evaluate("(() => { const s = document.createElement('style'); s.id = 'nowrap';"
                         " s.textContent = '.toolbar .seg button, .pair figcaption, .pair figcaption span, .viewer-foot span { overflow-wrap: normal }'; document.head.append(s); })()")
        unwrapped = session.evaluate(WRAP)
        session.evaluate("document.getElementById('nowrap').remove()")
        silent = [key for key in ("seg Desktop", "seg Pricingplans", "cap ", "foot ") if not (isinstance(unwrapped, dict) and any(item.startswith(key) for item in unwrapped["bad"]))]
        _expect("change-wrap", not silent, f"token at {width}x{height} with wrapping off left {silent} unreported: {unwrapped}")


def _focus(session: Session, changes: dict[str, Path], shots: Path | None) -> None:
    """A keyboard-focused Would read rule keeps its text 6px inside its focus ring and its scrollbar, on all four sides."""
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
    box = session.evaluate("(() => { const r = document.querySelector('#shot').getBoundingClientRect(); return {x: r.left, y: r.top, w: r.width, h: r.height}; })()")
    if not isinstance(box, dict) or box["w"] < 100 or box["x"] < 0 or box["y"] < 0 or box["x"] + box["w"] > 1440 or box["y"] + box["h"] > 900:
        raise ExerciseError(f"mark-drawn: #shot is not wholly in view: {box}")
    start = (box["x"] + box["w"] * 0.2, box["y"] + box["h"] * 0.2)
    stop = (box["x"] + box["w"] * 0.7, box["y"] + box["h"] * 0.7)
    _mouse(session, "mouseMoved", *start)
    _mouse(session, "mousePressed", *start, buttons=1, clicks=1)
    for step in range(1, 7):
        share = step / 6
        _mouse(session, "mouseMoved", start[0] + (stop[0] - start[0]) * share, start[1] + (stop[1] - start[1]) * share, buttons=1)
    _mouse(session, "mouseReleased", *stop, buttons=0, clicks=1)
    session.pump(0.3)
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

    # rough-keys: 1 to 4, N and P on a focused rough.
    _click(session, '#rail [data-go="roughs"]')
    _click(session, '[data-open="0"]')
    _digit(session, "3")
    pressed = session.evaluate("(document.querySelector('#side [data-r=\"mixed\"]') || {getAttribute: () => null}).getAttribute('aria-pressed')")
    _expect("rough-keys", pressed == "true", f"Mixed aria-pressed {pressed!r} after key 3")
    _letter(session, "n")
    saw = _focused(session, "#side [data-note]")
    _expect("rough-keys", saw.startswith("yes ") and saw.endswith(":"), f"after key n on a rough, focus is {saw}")
    _escape(session)
    _letter(session, "p")
    _letter(session, "n")
    saw = _focused(session, "#side [data-cr]")
    _expect("rough-keys", saw.startswith("yes ") and saw.endswith(":"), f"after key n on a picked rough, focus is {saw}")
    ran.append("rough-keys")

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

    # change-fold: the change round's pair fits its first screen at load and after a resize, keeping the frames' aspect ratio.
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
    ran.append("change-fold")
    _wrap(session, changes)
    ran.append("change-wrap")
    _focus(session, changes, shots)
    ran.append("change-focus")


def exercise(browser: str, shots: Path | None = None) -> int:
    ran: list[str] = []
    if shots is not None:
        shots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="canon-hub-", ignore_cleanup_errors=True) as temporary:
        temp = Path(temporary)
        project = temp / "project"
        project.mkdir()
        content = temp / "content.json"
        pdf = temp / "console.pdf"
        pdf.write_bytes(PDF)
        content.write_text(json.dumps(_content(pdf)), encoding="utf-8")
        _hub(project, "exercise")
        made = _hub(project, "exercise", "--input", f"content={content}")
        changes: dict[str, Path] = {}
        for slug, kind, extra in CHANGES:
            _hub(project, slug)
            _install(project, temp, slug, _canon_round())
            _install(project, temp, slug, _change(kind, **extra))
            changes[slug] = project.resolve() / ".first-four-hours" / "canon" / slug / "index.html"

        def revise(slug: str, kind: str, **fields: Any) -> None:
            _install(project, temp, slug, _change(kind, **fields))

        hub = project.resolve() / ".first-four-hours" / "canon" / "exercise" / "index.html"
        if not hub.is_file():
            raise ExerciseError(f"installed: no hub at {hub}: {made.get('result')}")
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", help="path to a Chrome, Edge, or other Chromium-based browser")
    parser.add_argument("--shots", type=Path, help="folder to write the rule-focus screenshots into, created when absent")
    arguments = parser.parse_args(sys.argv[1:])
    try:
        count = exercise(find_browser(arguments.browser), arguments.shots)
    except Exception as exc:
        print(f"Canon hub exercise failed: {exc}", file=sys.stderr)
        return 1
    print(f"Canon hub exercise passed: {count} checks.")
    return 0
