#!/usr/bin/env python3
"""Capture judge-ready images from HTML pages with a local headless Chrome or Edge.

A spec JSON names each page and its viewing context. Per page the command writes a full-page
screenshot, a screenshot per named state, a timed frame strip per named motion, and an optional PDF,
all into a new folder outside the target repository. A page whose spec entry sets `fold` also gets its
first screen, the viewport before any scroll; `fold` is never a state or motion name.

State contract for page authors: a state is applied by setting the attribute `data-capture-state` to
the state's name on the `<html>` element, so a page styles a state with a rule such as
`html[data-capture-state=open] .panel { ... }`.

Motions are read from the page's running CSS animations and transitions through
`document.getAnimations()`, captured on a frozen animation timeline; the animation's computed timing,
never a guess, gives each frame's time.
Any text glyph rendered in a face not loaded from a font file fails the capture; fonts are also checked
in states and under print media at the PDF's page size, and every face a requested PDF names, page-margin text included, must be one the page loads from a font file.
An image past 16384 px, a negative delay, or a motion too short to sample fails the capture.

The printed object also lists `defects`: in each page's look, in each state, and in print when it asks for a PDF,
content that overflows sideways, text that is clipped or overlapped, and text with too little contrast against the
ground painted behind it, each with its element, context, and measurement. A defect never fails a capture and
changes no image. Only text the page renders in its own document and open shadow roots is checked: text inside an
iframe, a canvas, or a picture is not.
"""

from __future__ import annotations

import argparse
import base64
import html
import io
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
BROWSER_NAMES = ("chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge", "microsoft-edge")
BROWSER_PATHS = (
    ("PROGRAMFILES", r"Google\Chrome\Application\chrome.exe"),
    ("PROGRAMFILES(X86)", r"Google\Chrome\Application\chrome.exe"),
    ("LOCALAPPDATA", r"Google\Chrome\Application\chrome.exe"),
    ("PROGRAMFILES(X86)", r"Microsoft\Edge\Application\msedge.exe"),
    ("PROGRAMFILES", r"Microsoft\Edge\Application\msedge.exe"),
)
MAC_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)
NO_BROWSER = "browser: no Chrome or Edge found; pass --input browser=<path>"
STATE_ATTRIBUTE = "data-capture-state"
FRAME_COUNT = 5
PAD = 24
GAP = 16
MAX_SIZE = 10000
MAX_IMAGE = 16384
SHOT_TIMEOUT = 30

# Load every declared face, ignoring the ones that fail to load; a face used only in page margins loads no other way.
LOAD_FACES = "Promise.allSettled([...document.fonts].map((face) => face.load())).then(() => true)"
# One probe per loaded face, so the platform-font report names the font file each face comes from.
# The probe is a span set in that face, with the face's own weight, style and stretch.
PROBE_HELPERS = r"""
const first = (value) => String(value).trim().split(/\s+/)[0];
const host = document.body || document.documentElement;
const probeIn = (face, text) => {
  const probe = document.createElement("span");
  const set = (name, value) => probe.style.setProperty(name, value, "important");
  set("font-family", '"' + String(face.family).replace(/["'\\]/g, "") + '"');
  set("font-weight", first(face.weight));
  set("font-style", String(face.style).startsWith("oblique") ? "oblique" : String(face.style));
  set("font-stretch", first(face.stretch));
  set("display", "inline");
  set("visibility", "visible");
  probe.textContent = text;
  host.appendChild(probe);
};
"""
PROBE_FACES = r"""
(() => {""" + PROBE_HELPERS + r"""
  const text = Array.from({ length: 94 }, (_, index) => String.fromCharCode(33 + index)).join("");
  for (const face of document.fonts) {
    if (face.status !== "loaded") continue;
    probeIn(face, text);
  }
  return true;
})()
"""
# For each loaded face, queue the given characters that fall inside its unicode-range, and report how many are queued.
QUEUE_RANGE_PROBES = r"""
(() => {""" + PROBE_HELPERS + r"""
  const characters = Array.from(__CHARACTERS__);
  const queue = [];
  for (const face of document.fonts) {
    if (face.status !== "loaded") continue;
    const ranges = [];
    for (const term of String(face.unicodeRange).split(",")) {
      const found = /^U\+([0-9A-F]+)(?:-([0-9A-F]+))?$/i.exec(term.trim());
      if (found) ranges.push([parseInt(found[1], 16), parseInt(found[2] || found[1], 16)]);
    }
    const inside = characters.filter((character) => {
      const code = character.codePointAt(0);
      return ranges.some((range) => code >= range[0] && code <= range[1]);
    });
    if (inside.length) queue.push({ face, inside, next: 0 });
  }
  window.__ffhRangeProbes = (limit) => {
    let room = limit;
    for (const item of queue) {
      if (room <= 0) break;
      const part = item.inside.slice(item.next, item.next + room);
      if (!part.length) continue;
      probeIn(item.face, part.join(""));
      item.next += part.length;
      room -= part.length;
    }
    return queue.reduce((sum, item) => sum + item.inside.length - item.next, 0);
  };
  return queue.reduce((sum, item) => sum + item.inside.length, 0);
})()
"""
RANGE_PROBE_BATCH = 4096
CMAP_LIMIT = 1 << 20

# Page-side helpers, installed after each load. They keep the matched animations between calls.
PAGE_HELPERS = r"""
(() => {
  const held = { all: [], matched: [] };
  const frames = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))));
  const finite = (a) => !!a.effect && Number.isFinite(a.effect.getComputedTiming().endTime);
  window.__ffhCapture = {
    frames,
    settle() {
      for (const a of document.getAnimations()) {
        if (!a.effect) { continue; }
        if (finite(a)) { a.finish(); } else { a.pause(); a.currentTime = 0; }
      }
      return true;
    },
    setState(name) {
      document.documentElement.setAttribute('data-capture-state', name);
      return true;
    },
    match(name) {
      held.all = document.getAnimations();
      held.matched = held.all.filter((a) => a.animationName === name || a.transitionProperty === name
        || (a.id !== '' && a.id === name));
      return held.matched.map((a) => {
        const timing = a.effect ? a.effect.getComputedTiming() : null;
        let easing = a.effect ? a.effect.getTiming().easing : 'linear';
        if (a.effect && easing === 'linear') {
          const shared = a.effect.getKeyframes().slice(0, -1).map((k) => k.easing);
          if (shared.some((e) => e !== shared[0])) { easing = null; } else if (shared.length) { easing = shared[0]; }
        }
        return {
          delay: timing ? timing.delay : null,
          duration: timing && typeof timing.duration === 'number' && Number.isFinite(timing.duration) ? timing.duration : null,
          easing,
          onDocument: a.timeline === document.timeline,
        };
      });
    },
    prepare() {
      for (const a of held.all) { a.pause(); }
      for (const a of held.all) {
        if (held.matched.includes(a) || !a.effect) { continue; }
        if (finite(a)) { a.finish(); } else { a.currentTime = 0; }
      }
      return true;
    },
    async seek(time) {
      for (const a of held.matched) { a.currentTime = time; }
      await frames();
      let box = null;
      const targets = new Set(held.matched.map((a) => a.effect && a.effect.target).filter(Boolean));
      for (const el of targets) {
        const r = el.getBoundingClientRect();
        const b = [r.left + window.scrollX, r.top + window.scrollY, r.right + window.scrollX, r.bottom + window.scrollY];
        box = box ? [Math.min(box[0], b[0]), Math.min(box[1], b[1]), Math.max(box[2], b[2]), Math.max(box[3], b[3])] : b;
      }
      return box;
    },
  };
  return true;
})()
"""


# The computed styles the defect check reads from a layout snapshot.
DEFECT_STYLES = (
    "display", "visibility", "opacity", "overflow-x", "overflow-y", "position", "transform", "translate", "scale", "rotate",
    "clip", "clip-path", "contain", "filter", "perspective", "top", "bottom", "direction", "-webkit-text-fill-color",
    "fill", "fill-opacity", "stroke", "background-color", "background-image", "background-clip",
    "border-top-width", "border-top-color", "border-right-width", "border-right-color", "border-bottom-width",
    "border-bottom-color", "border-left-width", "border-left-color", "padding-top", "padding-right", "padding-bottom",
    "padding-left", "font-family", "font-size", "font-weight", "font-style", "text-overflow", "-webkit-line-clamp",
)
KINDS = ("overflow", "clipped", "overlapped", "contrast")
TILE_HEIGHT = 2048
MEASURE_BATCH = 2000

# Ascent and descent of each line's font and of its own ink, and its advance width.
MEASURE_TEXT = r"""
((pairs) => {
  const context = document.createElement("canvas").getContext("2d");
  return pairs.map(([font, text]) => {
    context.font = font;
    const m = context.measureText(text);
    return [m.fontBoundingBoxAscent, m.fontBoundingBoxDescent, m.actualBoundingBoxAscent, m.actualBoundingBoxDescent, m.width];
  });
})
"""
# The sRGB value of each colour written in a form other than rgb().
READ_COLOURS = r"""
((values) => {
  const context = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  return values.map((value) => {
    context.clearRect(0, 0, 1, 1);
    context.fillStyle = "rgba(0,0,0,0)";
    context.fillStyle = value;
    context.fillRect(0, 0, 1, 1);
    const d = context.getImageData(0, 0, 1, 1).data;
    return [d[0], d[1], d[2], d[3] / 255];
  });
})
"""
# Style sheets the probes add and remove: constructed sheets leave no element behind, in the document or a shadow root.
# The first stops transitions for as long as anything injected is in place.
PROBE_SHEETS = r"""
(() => {
  const roots = [document];
  const textClipped = [];
  const bare = [];  // form controls that show no text of their own
  const tagged = [];  // elements marked so that their text's ink can be shown alone
  for (const root of roots) {
    for (const element of root.querySelectorAll("*")) {
      if (element.shadowRoot) roots.push(element.shadowRoot);
      if (getComputedStyle(element).backgroundClip.includes("text")) textClipped.push(element);
      if (element.matches("button, input, select, textarea")) {
        const unlabelled = ["checkbox", "radio", "range", "color"].includes(element.type);
        const shown = element.matches("input, textarea") ? element.value || element.placeholder : element.textContent.trim();
        if (unlabelled || !shown) bare.push(element);
      }
    }
  }
  const hold = new CSSStyleSheet();
  const paint = new CSSStyleSheet();
  hold.replaceSync(__HOLD__);
  const before = roots.map((root) => [...root.adoptedStyleSheets]);
  roots.forEach((root, index) => { root.adoptedStyleSheets = [...before[index], hold, paint]; });
  const frames = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))));
  for (const element of bare) element.setAttribute("data-ffh-bare", "");
  window.__ffhProbe = {
    async mode(css, mark) {
      for (const element of textClipped) {
        if (mark) element.setAttribute("data-ffh-clip", ""); else element.removeAttribute("data-ffh-clip");
      }
      paint.replaceSync(css);
      return frames();
    },
    tag(element, token) {
      tagged.push(element);
      element.setAttribute("data-ffh-ink", `${element.getAttribute("data-ffh-ink") || ""} ${token}`);
    },
    async done() {
      for (const element of bare) element.removeAttribute("data-ffh-bare");
      for (const element of tagged) element.removeAttribute("data-ffh-ink");
      await this.mode("", false);
      void document.documentElement.offsetWidth;
      roots.forEach((root, index) => { root.adoptedStyleSheets = before[index]; });
      return frames();
    },
  };
  return true;
})()
"""
# Beats a page's own !important rules on specificity.
SURE = ":not(#ffh-a#ffh-b#ffh-c)"


def probe_rule(declarations: str, *suffixes: str) -> str:
    return ",".join(f"*{SURE}{suffix}" for suffix in suffixes or ("", "::before", "::after")) + "{" + declarations + "}"


def important(declarations: str) -> str:
    return "".join(f"{declaration}!important;" for declaration in declarations.split(";"))


def svg_text_rule(declarations: str) -> str:
    return ",".join(f"svg {name}{SURE}" for name in ("text", "tspan", "textPath")) + "{" + declarations + "}"


def plain_text(colour: str, stroke: str) -> str:
    """Rules that paint every glyph in one colour, without its shadow or decoration."""
    fill = important(f"-webkit-text-fill-color:{colour};-webkit-text-stroke:{stroke};text-shadow:none;text-decoration-color:transparent")
    return (probe_rule(fill, "", "::before", "::after", "::placeholder")
            + probe_rule(important(f"color:{colour}"), "::marker", "::placeholder"))


def thick_text(colour: str) -> str:
    """Every glyph thickened, so that each pixel of its ink is fully covered and none is an antialiased edge."""
    return plain_text(colour, f"3px {colour}") + svg_text_rule(important(
        f"fill:{colour};stroke:{colour};stroke-width:3px;vector-effect:non-scaling-stroke;fill-opacity:1;stroke-opacity:1"))


HOLD_CSS = probe_rule(important("transition:none;caret-color:transparent"), "", "::before", "::after", "::marker", "::placeholder")
# The ground without the text.
GROUND_CSS = (plain_text("transparent", "0 transparent")
              + svg_text_rule(important("fill:transparent;stroke:transparent"))
              + f"[data-ffh-clip]{SURE}{{{important('background-image:none;background-color:transparent')}}}")
# A form control given another background or border loses its native look and can change size, so these are left alone.
UNPAINTED = ":not(button,input,select,textarea)"


def ink_css(colour: str) -> str:
    """The text's ink without what covers it: glyphs in one colour, every other paint taken away."""
    bare = important("background-color:transparent;background-image:none;border-color:transparent;box-shadow:none;"
                     "outline-color:transparent;column-rule-color:transparent;mix-blend-mode:normal")
    hidden = [f"{name}{SURE}" for name in ("img", "video", "canvas", "iframe", "object", "embed", "input[type=image]",
                                           "[data-ffh-bare]")]
    hidden += [f"svg {name}:not(clipPath *, mask *){SURE}" for name in
               ("rect", "circle", "ellipse", "path", "line", "polyline", "polygon", "image", "use")]
    return (probe_rule(bare, UNPAINTED, f"{UNPAINTED}::before", f"{UNPAINTED}::after") + plain_text(colour, "0 transparent")
            + ",".join(hidden) + f"{{{important('visibility:hidden')}}}"
            + svg_text_rule(important(f"fill:{colour};stroke:none;fill-opacity:1")))


def one_ink_css(group: int, colour: str) -> str:
    """Added to `ink_css`: only the texts tagged for this group show their ink, and no other form control paints over them."""
    # The fill follows the colour, so that a list marker, which takes only a colour, is not left with its item's clear fill.
    rules = (probe_rule(important("color:transparent;-webkit-text-fill-color:currentcolor"),
                        "", "::before", "::after", "::marker", "::placeholder", "::first-letter", "::first-line")
             + f"svg a{SURE}{{{important('fill:transparent')}}}" + svg_text_rule(important("fill:transparent"))
             + ",".join(f"{name}{SURE}" for name in ("button", "input", "select", "textarea"))
             + f"{{{important('visibility:hidden')}}}")
    for part, suffixes in (("element", ("", "::first-letter", "::first-line")), ("before", ("::before",)), ("after", ("::after",)),
                           ("marker", ("::marker",)), ("placeholder", ("::placeholder",))):
        chosen = f'[data-ffh-ink~="{part}{group}"]{SURE}'
        rules += (f"{chosen}{{{important('visibility:visible')}}}"
                  + ",".join(chosen + suffix for suffix in suffixes) + f"{{{important(f'color:{colour};fill:{colour}')}}}")
    return rules


# Judge each line of one tile from its renders: its ink in black and in white, the page with its text black, white and
# taken away, and the page as it is. Say too of each pair of texts that meet whether their letters do, from the ink each
# paints alone.
ANALYSE_TILE = r"""
(async (tile) => {
  const read = async (data) => {
    const bytes = Uint8Array.from(atob(data), (character) => character.charCodeAt(0));
    const bitmap = await createImageBitmap(new Blob([bytes], { type: "image/png" }), { colorSpaceConversion: "none" });
    const canvas = document.createElement("canvas");
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    context.drawImage(bitmap, 0, 0);
    return context;
  };
  const images = {};
  for (const [name, data] of Object.entries(tile.images)) images[name] = await read(data);
  const linear = (value) => {
    const c = value / 255;
    return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  };
  const light = (rgb) => 0.2126 * linear(rgb[0]) + 0.7152 * linear(rgb[1]) + 0.0722 * linear(rgb[2]);
  const coverage = (black, white, at, opacity) => {
    let ink = 0;
    for (let c = 0; c < 3; c += 1) ink += (white[at + c] - black[at + c]) / 765 / opacity;
    return ink;
  };
  // The pixels both texts paint must span more than 2 px both ways: a hairline touch is no overlap.
  const meets = tile.meets.map(({ box: [x0, y0, x1, y1], texts }) => {
    const width = x1 - x0, height = y1 - y0;
    const inks = texts.map(([group, opacity]) => [
      images[`ink${group}Black`].getImageData(x0, y0, width, height).data,
      images[`ink${group}White`].getImageData(x0, y0, width, height).data, opacity]);
    let left = width, top = height, right = 0, bottom = 0;
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const at = 4 * (y * width + x);
        if (!inks.every(([black, white, opacity]) => coverage(black, white, at, opacity) >= 0.5)) continue;
        left = Math.min(left, x);
        top = Math.min(top, y);
        right = Math.max(right, x + 1);
        bottom = Math.max(bottom, y + 1);
      }
    }
    return right - left > 2 && bottom - top > 2;
  });
  const lines = tile.lines.map((line) => {
    const [x0, y0, x1, y1] = line.box;
    const width = x1 - x0, height = y1 - y0;
    if (width < 1 || height < 1) return { worst: null, covered: null };
    const data = {};
    for (const [name, context] of Object.entries(images)) data[name] = context.getImageData(x0, y0, width, height).data;
    const count = Math.max(1, Math.round(width / line.step));
    const stretches = Array.from({ length: count }, () => ({ ratios: [], covered: [] }));
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const at = 4 * (y * width + x);
        if (coverage(data.inkBlack, data.inkWhite, at, line.opacity) < (line.thin ? 0.95 : 0.5)) continue;
        const stretch = stretches[Math.min(count - 1, Math.floor(x * count / width))];
        let reach = 0;
        for (let c = 0; c < 3; c += 1) reach = Math.max(reach, Math.abs(data.white[at + c] - data.black[at + c]));
        // Ink of another text is not this line's: where it shows nothing, that of one painted below; where it shows, above.
        const px = x0 + x, py = y0 + y;
        const inside = (r) => px >= r[0] && px < r[2] && py >= r[1] && py < r[3];
        if (tile.unseen.some(inside)) continue;
        if (reach < 3) {
          if (!line.below.some(inside)) stretch.covered.push([px, py]);
          continue;
        }
        if (line.above.some(inside)) continue;
        const ground = [data.ground[at], data.ground[at + 1], data.ground[at + 2]];
        const painted = [0, 1, 2].map((c) => {
          if (!line.colour) return data.page[at + c];
          const opaque = data.black[at + c] + line.colour[c] / 255 * (data.white[at + c] - data.black[at + c]);
          return ground[c] + line.colour[3] * (opaque - ground[c]);
        });
        const a = light(painted), b = light(ground);
        stretch.ratios.push((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05));
      }
    }
    let worst = null, covered = null;
    for (const stretch of stretches) {
      const hidden = stretch.covered.length, shown = stretch.ratios.length;
      if (covered === null && hidden && hidden >= 0.1 * (hidden + shown)) covered = stretch.covered[Math.floor(hidden / 2)];
      if (!shown) continue;
      stretch.ratios.sort((a, b) => a - b);
      const most = stretch.ratios[Math.floor(shown / 2)];
      if (worst === null || most < worst) worst = most;
    }
    return { worst, covered };
  });
  return { lines, meets };
})
"""
# The left and right margins, in px, of the last applicable @page rule without a selector. A file sheet the page may
# not read through the CSSOM is read again from its text.
PRINT_MARGINS = r"""
((texts) => {
  let last = null;
  const applies = (query) => !query || !query.trim() || matchMedia(query).matches;
  const imports = /@import\s+(?:url\(\s*)?["']?([^"')\s;]+)["']?\s*\)?([^;]*);/g;
  const fromText = (url, seen) => {
    if (texts[url] === undefined || seen.has(url)) return;
    seen.add(url);
    for (const found of texts[url].matchAll(imports)) {
      if (applies(found[2])) fromText(new URL(found[1], url).href, seen);
    }
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(texts[url]);
    walk(sheet.cssRules, url);
  };
  const fromSheet = (sheet, url) => {
    if (!sheet || sheet.disabled || !applies(sheet.media.mediaText)) return;
    let rules = null;
    try { rules = sheet.cssRules; } catch (error) { rules = null; }
    if (rules) walk(rules, url); else fromText(url, new Set());
  };
  const walk = (rules, base) => {
    for (const rule of rules) {
      if (rule instanceof CSSPageRule) { if (!rule.selectorText) last = rule; }
      else if (rule instanceof CSSImportRule) {
        if (applies(rule.media.mediaText)) fromSheet(rule.styleSheet, new URL(rule.href, base).href);
      }
      else if (rule instanceof CSSMediaRule) { if (applies(rule.media.mediaText)) walk(rule.cssRules, base); }
      else if (rule instanceof CSSSupportsRule) { if (CSS.supports(rule.conditionText)) walk(rule.cssRules, base); }
      else if (rule.cssRules) walk(rule.cssRules, base);
    }
  };
  for (const sheet of [...document.styleSheets, ...document.adoptedStyleSheets]) fromSheet(sheet, sheet.href || location.href);
  const px = (value) => {
    if (!value || value === "auto") return 0;
    const ruler = document.createElement("div");
    ruler.style.cssText = "position:absolute;visibility:hidden;margin:0;padding:0;border:0;min-width:0;max-width:none";
    ruler.style.setProperty("width", value, "important");
    document.documentElement.appendChild(ruler);
    const width = ruler.getBoundingClientRect().width;
    ruler.remove();
    return width;
  };
  return last ? px(last.style.getPropertyValue("margin-left")) + px(last.style.getPropertyValue("margin-right")) : 0;
})
"""


class CaptureError(Exception):
    """A launch or protocol failure that stops the run at once."""


class ProtocolReply(CaptureError):
    """The browser answered a DevTools call with an error."""


class NoReply(CaptureError):
    """The browser gave no answer to a DevTools call in time."""


class EntryProblem(Exception):
    """A problem with one spec entry; it skips that entry's remaining captures."""


@dataclass
class Motion:
    name: str
    animation: str
    state: str | None


@dataclass
class Entry:
    ident: str
    page: Path
    width: int
    height: int
    states: list[str] = field(default_factory=list)
    motions: list[Motion] = field(default_factory=list)
    pdf: bool = False
    fold: bool = False


def number(value: float) -> int | float:
    rounded = round(value, 3)
    return int(rounded) if rounded == int(rounded) else rounded


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_spec(spec: Path) -> tuple[list[Entry], list[str]]:
    problems: list[str] = []
    try:
        data = json.loads(spec.read_bytes().decode("utf-8").removeprefix("﻿"))
    except OSError as exc:
        return [], [f"spec: cannot read {spec}: {exc.strerror or exc}"]
    except (UnicodeDecodeError, ValueError) as exc:
        return [], [f"spec: {spec} is not UTF-8 JSON: {exc}"]
    if not isinstance(data, dict):
        return [], ["spec: the top level must be an object with exactly the key pages"]
    for key in sorted(set(data) - {"pages"}):
        problems.append(f"spec: unknown key {key!r}")
    pages = data.get("pages")
    if not isinstance(pages, list) or not pages:
        problems.append("spec: pages must be a non-empty list")
        return [], problems
    entries: list[Entry] = []
    seen: set[str] = set()
    for index, raw in enumerate(pages):
        where = f"spec: pages[{index}]"
        if not isinstance(raw, dict):
            problems.append(f"{where} must be an object")
            continue
        for key in sorted(set(raw) - {"id", "page", "width", "height", "states", "motions", "pdf", "fold"}):
            problems.append(f"{where} has unknown key {key!r}")
        for key in ("id", "page", "width", "height"):
            if key not in raw:
                problems.append(f"{where} lacks {key}")
        ident = raw.get("id")
        if "id" in raw:
            if not isinstance(ident, str) or not NAME_RE.match(ident):
                problems.append(f"{where}.id must match {NAME_RE.pattern}")
                ident = None
            elif ident in seen:
                problems.append(f"{where}.id {ident!r} is not unique")
                ident = None
            else:
                seen.add(ident)
        label = f"spec: pages[{index}]" + (f" ({ident})" if isinstance(ident, str) else "")
        page: Path | None = None
        if "page" in raw:
            value = raw["page"]
            if not isinstance(value, str) or not value:
                problems.append(f"{label}.page must be a path string")
            else:
                candidate = (spec.parent / value).resolve()
                if candidate.suffix.lower() not in (".html", ".htm"):
                    problems.append(f"{label}.page {value!r} must be an .html or .htm file")
                elif not candidate.is_file():
                    problems.append(f"{label}.page {value!r} does not exist")
                else:
                    page = candidate
        sizes: dict[str, int] = {}
        for key in ("width", "height"):
            if key in raw:
                value = raw[key]
                if not is_int(value) or not 1 <= value <= MAX_SIZE:
                    problems.append(f"{label}.{key} must be an integer from 1 to {MAX_SIZE}")
                else:
                    sizes[key] = value
        states: list[str] = []
        names: set[str] = set()
        raw_states = raw.get("states", [])
        if not isinstance(raw_states, list):
            problems.append(f"{label}.states must be a list")
            raw_states = []
        for name in raw_states:
            if name == "fold":
                problems.append(f"{label} name 'fold' is kept for the first screen")
            elif not isinstance(name, str) or not NAME_RE.match(name):
                problems.append(f"{label}.states entries must match {NAME_RE.pattern}")
            elif name in names:
                problems.append(f"{label} name {name!r} is not unique")
            else:
                names.add(name)
                states.append(name)
        motions: list[Motion] = []
        raw_motions = raw.get("motions", [])
        if not isinstance(raw_motions, list):
            problems.append(f"{label}.motions must be a list")
            raw_motions = []
        for item in raw_motions:
            if not isinstance(item, dict):
                problems.append(f"{label}.motions entries must be objects")
                continue
            for key in sorted(set(item) - {"name", "animation", "state"}):
                problems.append(f"{label}.motions entry has unknown key {key!r}")
            name = item.get("name")
            animation = item.get("animation")
            state = item.get("state")
            ok = True
            if name == "fold":
                problems.append(f"{label} name 'fold' is kept for the first screen")
                continue
            if not isinstance(name, str) or not NAME_RE.match(name):
                problems.append(f"{label}.motions name must match {NAME_RE.pattern}")
                ok = False
            elif name in names:
                problems.append(f"{label} name {name!r} is not unique")
                ok = False
            else:
                names.add(name)
            if not isinstance(animation, str) or not animation:
                problems.append(f"{label}.motions {name!r} needs a non-empty animation")
                ok = False
            if "state" in item and (not isinstance(state, str) or state not in states):
                problems.append(f"{label}.motions {name!r} state must be one of the entry's states")
                ok = False
            if ok:
                motions.append(Motion(str(name), str(animation), state if isinstance(state, str) else None))
        pdf = raw.get("pdf", False)
        if not isinstance(pdf, bool):
            problems.append(f"{label}.pdf must be true or false")
            pdf = False
        fold = raw.get("fold", False)
        if not isinstance(fold, bool):
            problems.append(f"{label}.fold must be true or false")
            fold = False
        if isinstance(ident, str) and page is not None and len(sizes) == 2:
            entries.append(Entry(ident, page, sizes["width"], sizes["height"], states, motions, pdf, fold))
    return entries, problems


def out_problems(out: Path, repo_root: Path) -> list[str]:
    problems: list[str] = []
    if os.path.lexists(out):
        problems.append(f"out: {out} already exists")
    if not out.parent.is_dir():
        problems.append(f"out: the parent folder {out.parent} does not exist")
    try:
        out.relative_to(repo_root)
    except ValueError:
        pass
    else:
        problems.append(f"out: {out} is inside the repository {repo_root}; pass a folder outside it")
    return problems


def find_browser(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    for name in BROWSER_NAMES:
        found = shutil.which(name)
        if found and Path(found).exists():
            return found
    candidates: list[Path] = []
    for variable, relative in BROWSER_PATHS:
        base = os.environ.get(variable)
        if base:
            candidates.append(Path(base) / relative)
    candidates.extend(Path(path) for path in MAC_PATHS)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


class Connection:
    """One DevTools WebSocket connection to a page target."""

    def __init__(self) -> None:
        self.loads: list[dict[str, Any]] = []
        self.sock: socket.socket | None = None
        self.buffer = b""
        self.next_id = 0

    def handshake(self, url: str) -> None:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or "127.0.0.1"
        sock = socket.create_connection((host, parsed.port or 80), timeout=10)
        self.sock = sock
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (f"GET {parsed.path} HTTP/1.1\r\nHost: {host}:{parsed.port}\r\nUpgrade: websocket\r\n"
                   f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        sock.sendall(request.encode("ascii"))
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                raise CaptureError("the DevTools WebSocket handshake closed")
            response += chunk
        head, _, rest = response.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n", 1)[0] + b" ":
            raise CaptureError(f"the DevTools WebSocket handshake was refused: {head.decode('latin-1')}")
        self.buffer = rest

    def send_frame(self, opcode: int, payload: bytes) -> None:
        if self.sock is None:
            raise CaptureError("the DevTools socket is not connected")
        header = bytes([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header += bytes([0x80 | length])
        elif length < 65536:
            header += bytes([0x80 | 126]) + struct.pack("!H", length)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", length)
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def parse_frame(self) -> tuple[bool, int, bytes] | None:
        data = self.buffer
        if len(data) < 2:
            return None
        fin = bool(data[0] & 0x80)
        opcode = data[0] & 0x0F
        masked = bool(data[1] & 0x80)
        length = data[1] & 0x7F
        offset = 2
        if length == 126:
            if len(data) < 4:
                return None
            length = struct.unpack("!H", data[2:4])[0]
            offset = 4
        elif length == 127:
            if len(data) < 10:
                return None
            length = struct.unpack("!Q", data[2:10])[0]
            offset = 10
        mask = b""
        if masked:
            if len(data) < offset + 4:
                return None
            mask = data[offset:offset + 4]
            offset += 4
        if len(data) < offset + length:
            return None
        payload = data[offset:offset + length]
        if masked:
            payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.buffer = data[offset + length:]
        return fin, opcode, payload

    def read_message(self, deadline: float) -> str | None:
        """Return one whole text message, or None when the deadline passes first."""
        if self.sock is None:
            raise CaptureError("the DevTools socket is not connected")
        parts: list[bytes] = []
        while True:
            frame = self.parse_frame()
            if frame is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if parts:
                        raise CaptureError("a DevTools message did not complete in time")
                    return None
                self.sock.settimeout(remaining)
                try:
                    chunk = self.sock.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    raise CaptureError("the DevTools connection closed")
                self.buffer += chunk
                continue
            fin, opcode, payload = frame
            if opcode == 0x9:
                self.send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x8:
                raise CaptureError("the DevTools connection sent close")
            parts.append(payload)
            if fin:
                return b"".join(parts).decode("utf-8")

    def receive(self, deadline: float) -> dict[str, Any] | None:
        text = self.read_message(deadline)
        if text is None:
            return None
        message: dict[str, Any] = json.loads(text)
        if message.get("method") == "Page.loadEventFired":
            self.loads.append(message)
        return message

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> dict[str, Any]:
        self.next_id += 1
        ident = self.next_id
        self.send_frame(0x1, json.dumps({"id": ident, "method": method, "params": params or {}}).encode("utf-8"))
        deadline = time.monotonic() + timeout
        while True:
            message = self.receive(deadline)
            if message is None:
                raise NoReply(f"{method} got no reply within {timeout:g} s")
            if message.get("id") == ident:
                if "error" in message:
                    raise ProtocolReply(f"{method} failed: {message['error']}")
                result: dict[str, Any] = message.get("result", {})
                return result

    def navigate(self, url: str) -> None:
        self.loads.clear()
        result = self.call("Page.navigate", {"url": url})
        if result.get("errorText"):
            raise CaptureError(f"navigation to {url} failed: {result['errorText']}")
        deadline = time.monotonic() + 20
        while not self.loads:
            if self.receive(deadline) is None:
                raise CaptureError(f"{url} did not finish loading within 20 s")

    def evaluate(self, expression: str) -> Any:
        result = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in result:
            details = result["exceptionDetails"]
            description = details.get("exception", {}).get("description") or details.get("text")
            raise CaptureError(f"page script failed: {description}")
        return result.get("result", {}).get("value")


class Browser(Connection):
    """One headless browser on one throwaway profile, spoken to over the DevTools protocol."""

    def __init__(self, browser: str, profile: Path) -> None:
        super().__init__()
        self.profile = profile
        self.closed = False
        try:
            self.process = subprocess.Popen(
                [browser, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}",
                 "--no-first-run", "--no-default-browser-check", "--disable-extensions", "about:blank"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise CaptureError(f"cannot start {browser}: {exc.strerror or exc}") from exc

    def connect(self) -> None:
        port_file = self.profile / "DevToolsActivePort"
        deadline = time.monotonic() + 20
        port = ""
        while time.monotonic() < deadline:
            try:
                lines = port_file.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                lines = []  # absent, or still being written by the browser
            if lines and lines[0].strip().isdigit():
                port = lines[0].strip()
                break
            if self.process.poll() is not None:
                raise CaptureError("the browser exited before it opened a DevTools port")
            time.sleep(0.1)
        if not port:
            raise CaptureError("no DevTools port within 20 s")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        target = ""
        while not target:
            try:
                with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
                    listing = json.loads(response.read().decode("utf-8"))
                target = next((entry["webSocketDebuggerUrl"] for entry in listing if entry.get("type") == "page"), "")
            except OSError:
                target = ""
            if not target:
                if time.monotonic() >= deadline:
                    raise CaptureError("no DevTools page target within 20 s")
                time.sleep(0.1)
        self.handshake(target)
        self.call("Page.enable")
        self.call("DOM.enable")
        self.call("CSS.enable")
        self.call("Animation.enable")
        self.call("Emulation.setScrollbarsHidden", {"hidden": True})

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.sock is not None and self.process.poll() is None:
            try:
                self.next_id += 1
                self.send_frame(0x1, json.dumps({"id": self.next_id, "method": "Browser.close", "params": {}}).encode("utf-8"))
            except OSError:
                pass
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass


def walk(root: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield every node of a pierced document in document order, pseudo-elements and iframe documents included."""
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        pseudo = node.get("pseudoElements", [])
        before = [item for item in pseudo if item.get("pseudoType") in ("marker", "before")]
        after = [item for item in pseudo if item.get("pseudoType") not in ("marker", "before")]
        content = [node["contentDocument"]] if "contentDocument" in node else []
        stack.extend(reversed(before + node.get("shadowRoots", []) + node.get("children", []) + content + after))


def own_text(node: dict[str, Any]) -> str:
    texts = [str(child.get("nodeValue", "")) for child in node.get("children", []) if child.get("nodeType") == 3]
    return " ".join(" ".join(texts).split())


def find_fallback(page: Connection) -> tuple[str, str] | None:
    """Return the text label and fallback face of the node a capture should name, or None when every glyph has a font file."""
    root = page.call("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
    first: tuple[str, str] | None = None
    for node in walk(root):
        pseudo = "pseudoType" in node
        if node.get("nodeType") != 1 and not pseudo:
            continue
        fonts = page.call("CSS.getPlatformFontsForNode", {"nodeId": node["nodeId"]}).get("fonts", [])
        fallback = [font for font in fonts if not font.get("isCustomFont") and font.get("glyphCount", 0) > 0]
        if not fallback:
            continue
        text = own_text(node)
        label = text[:40] if text else str(node.get("nodeName", ""))
        found = (label, str(fallback[0].get("familyName", "")))
        if text or pseudo:
            return found
        if first is None:
            first = found
    return first


def loaded_font_names(page: Connection) -> set[str]:
    """Return the PostScript name of every font file the pierced document's text is set in."""
    root = page.call("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
    names: set[str] = set()
    for node in walk(root):
        if node.get("nodeType") != 1 and "pseudoType" not in node:
            continue
        for font in page.call("CSS.getPlatformFontsForNode", {"nodeId": node["nodeId"]}).get("fonts", []):
            if font.get("isCustomFont"):
                names.add(str(font.get("postScriptName", "")))
    return names


def pdf_font_names(data: bytes) -> list[str]:
    """Return the font names a PDF's font dictionaries carry, in file order, without their subset tags."""
    names: list[str] = []
    for match in re.finditer(rb"/BaseFont\s*/([^\s()<>\[\]{}/%]+)", data):
        raw = re.sub(rb"#([0-9A-Fa-f]{2})", lambda escape: bytes([int(escape.group(1), 16)]), match.group(1))
        names.append(re.sub(r"^[A-Z]{6}\+", "", raw.decode("latin-1")))
    return names


def pdf_characters(data: bytes) -> list[str]:
    """Return the distinct characters a PDF's character maps say it draws, from its ToUnicode streams."""

    def code_of(digits: bytes) -> bytes:
        digits = re.sub(rb"\s", b"", digits)
        return bytes.fromhex(digits[: len(digits) // 2 * 2].decode("ascii"))

    found: set[str] = set()
    view = memoryview(data)
    for stream in re.finditer(rb"(?<!end)stream(?:\r\n|\n)", data):
        inflater = zlib.decompressobj()
        try:
            body = inflater.decompress(view[stream.end():], CMAP_LIMIT)
        except zlib.error:
            continue
        if not inflater.eof or b"begincmap" not in body:
            continue
        for section in re.finditer(rb"beginbfchar(.*?)endbfchar", body, re.S):
            for pair in re.finditer(rb"<[0-9A-Fa-f\s]*>\s*<([0-9A-Fa-f\s]*)>", section.group(1)):
                found.update(code_of(pair.group(1)).decode("utf-16-be", errors="replace"))
        for section in re.finditer(rb"beginbfrange(.*?)endbfrange", body, re.S):
            for item in re.finditer(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(?:<([0-9A-Fa-f]*)>|\[([^\]]*)\])", section.group(1)):
                if item.group(4) is not None:
                    for entry in re.findall(rb"<([0-9A-Fa-f]*)>", item.group(4)):
                        found.update(code_of(entry).decode("utf-16-be", errors="replace"))
                    continue
                start = code_of(item.group(3))
                span = int(item.group(2), 16) - int(item.group(1), 16)
                last = int.from_bytes(start[-2:], "big")
                for step in range(min(max(span, 0), 0xFFFF) + 1):
                    unit = ((last + step) & 0xFFFF).to_bytes(2, "big")
                    found.update((start[:-2] + unit if len(start) >= 2 else start).decode("utf-16-be", errors="replace"))
    return sorted(found)


Box = tuple[float, float, float, float]


@dataclass(eq=False)
class Node:
    """One element or generated pseudo-element of the page's document and open shadow roots, with its layout."""

    parent: Node | None
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    pseudo: str = ""
    backend: int = 0
    index: int = -1
    tree: int = 0
    order: int = 0
    svg: bool = False
    children: list[Node] = field(default_factory=list)
    words: list[str] = field(default_factory=list)
    style: dict[str, str] | None = None
    bounds: Box = (0, 0, 0, 0)
    client: Box = (0, 0, 0, 0)
    scroll: Box = (0, 0, 0, 0)
    paint: int = 0
    runs: list[tuple[str, Box, int, dict[str, str]]] = field(default_factory=list)

    def chain(self) -> Iterator[Node]:
        node: Node | None = self
        while node is not None:
            yield node
            node = node.parent


@dataclass(eq=False)
class Line:
    """One rendered line of text, or the text a form control shows."""

    node: Node
    text: str
    box: Box
    paint: int
    style: dict[str, str]
    ink: Box = (0, 0, 0, 0)
    seen: Box | None = None
    size: float = 0
    colour: list[float] | None = None
    opacity: float = 1
    control: str = ""


def box_of(values: list[float]) -> Box:
    return (values[0], values[1], values[0] + values[2], values[1] + values[3]) if values else (0, 0, 0, 0)


def meet(one: Box, other: Box) -> Box | None:
    box = (max(one[0], other[0]), max(one[1], other[1]), min(one[2], other[2]), min(one[3], other[3]))
    return box if box[2] > box[0] and box[3] > box[1] else None


def pixels(value: str) -> float:
    found = re.match(r"-?[\d.]+", value)
    return float(found.group()) if found else 0


def rgba(value: str) -> list[float] | None:
    found = re.match(r"rgba?\(([^)]*)\)", value)
    parts = [float(part) for part in re.split(r"[,\s/]+", found.group(1).strip())] if found else []
    return parts + [1.0] * (4 - len(parts)) if parts else None


def transformed(style: dict[str, str]) -> bool:
    return any(style[name] != "none" for name in ("transform", "translate", "scale", "rotate"))


def contains(style: dict[str, str], position: str) -> bool:
    """Whether an element with this style is the containing block of a descendant positioned `position`."""
    return (transformed(style) or style["filter"] != "none" or style["perspective"] != "none"
            or bool(re.search("paint|layout|strict|content", style["contain"]))
            or position == "absolute" and style["position"] != "static")


def moved(node: Node, stop: Node | None) -> bool:
    """Whether the node, or an ancestor inside `stop`, is transformed or positioned out of flow."""
    for item in node.chain():
        if item is stop:
            break
        if item.style and (transformed(item.style) or item.style["position"] in ("absolute", "fixed")):
            return True
    return False


def opacity_of(node: Node) -> float:
    return math.prod(float(item.style["opacity"]) for item in node.chain() if item.style)


def undisplayed(node: Node) -> bool:
    """Whether none of the node shows: hidden, clear, under `display:none`, or in SVG drawn only where referred to."""
    # The layout snapshot lists SVG text under a `display:none` group.
    return (bool(node.style and node.style["visibility"] != "visible") or opacity_of(node) == 0
            or any(item.style and item.style["display"] == "none"
                   or item.svg and item.tag in ("defs", "symbol", "clipPath", "mask", "marker", "pattern") for item in node.chain()))


def shape_box(node: Node) -> Box | None:
    """The box a clip-path or clip leaves of an element, or None when it sets neither."""
    style = node.style
    if style is None:
        return None
    x0, y0, x1, y1 = node.bounds
    width, height = x1 - x0, y1 - y0

    def length(text: str, whole: float) -> float:
        return pixels(text) * whole / 100 if text.endswith("%") else pixels(text)

    found = re.match(r"(inset|circle|ellipse|polygon)\((.*)\)", style["clip-path"])
    if found:
        kind, body = found.groups()
        if kind == "inset":
            sides = body.split(" round ")[0].split()
            top = sides[0]
            right = sides[1] if len(sides) > 1 else top
            bottom = sides[2] if len(sides) > 2 else top
            left = sides[3] if len(sides) > 3 else right
            return (x0 + length(left, width), y0 + length(top, height), x1 - length(right, width), y1 - length(bottom, height))
        if kind == "polygon":
            points = [pair.split()[-2:] for pair in body.split(",") if len(pair.split()) >= 2]
            xs = [x0 + length(point[0], width) for point in points]
            ys = [y0 + length(point[1], height) for point in points]
            return (min(xs), min(ys), max(xs), max(ys)) if points else None
        radii = body.split(" at ")[0].split()
        if radii and all(pixels(radius) == 0 and radius[0].isdigit() for radius in radii):
            return (x0, y0, x0, y0)
        return None
    found = re.match(r"rect\((.*)\)", style["clip"])
    if found and style["position"] in ("absolute", "fixed"):
        edges = re.split(r"[,\s]+", found.group(1).strip())
        fallback = (0, width, height, 0)
        top, right, bottom, left = (fallback[n] if edge == "auto" else pixels(edge) for n, edge in enumerate(edges))
        return (x0 + left, y0 + top, x0 + right, y0 + bottom)
    return None


def css_name(value: str) -> str:
    escaped = re.sub(r"([^A-Za-z0-9_\u0080-\uffff-])", r"\\\1", value)
    return re.sub(r"^(-?)([0-9])", lambda found: f"{found.group(1)}\\3{found.group(2)} ", escaped)


class Layout:
    """The page as currently laid out: its nodes, its lines of text, and what is wrong with them."""

    def __init__(self, page: Connection, width: int, height: int, printing: bool) -> None:
        self.page = page
        self.width = width
        self.height = height
        self.printing = printing
        self.nodes: list[Node] = []
        self.lines: list[Line] = []
        self.hosts: dict[int, Node] = {}
        self.ids: dict[tuple[int, str], int] = {}
        self.by_backend: dict[int, Node] = {}
        self.text_owner: dict[int, Node] = {}
        self.found: list[tuple[str, Node, str, Node | None]] = []
        self.meeting: list[tuple[Line, Line, Box]] = []  # texts whose boxes meet, under then over, and where
        self.new_boxes: list[Node] = []
        self.unseen: list[Box] = []
        tree = page.call("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
        snapshot = page.call("DOMSnapshot.captureSnapshot",
                             {"computedStyles": list(DEFECT_STYLES), "includePaintOrder": True, "includeDOMRects": True})
        size = page.call("Page.getLayoutMetrics")["cssContentSize"]
        self.content = (math.ceil(size["width"]), math.ceil(size["height"]))
        for child in tree.get("children", []):
            if child.get("nodeType") == 1:
                self.add(child, None, 0)
        self.attach(snapshot)
        self.read_root()

    def add(self, raw: dict[str, Any], parent: Node | None, tree: int) -> None:
        """Take in one element of the pierced document, in document order, with everything it holds."""
        flat = raw.get("attributes", [])
        tag = str(raw.get("localName") or raw.get("nodeName", ""))
        node = Node(parent, tag, dict(zip(flat[::2], flat[1::2])), str(raw.get("pseudoType", "")), raw["backendNodeId"],
                    tree=tree, order=len(self.nodes))
        node.svg = tag == "svg" or bool(parent and parent.svg and parent.tag != "foreignObject")
        if node.pseudo and parent:
            node.tag, node.svg = parent.tag, parent.svg
        self.nodes.append(node)
        self.by_backend[node.backend] = node
        if parent and not node.pseudo:
            parent.children.append(node)
        if "id" in node.attrs:
            self.ids[(tree, node.attrs["id"])] = self.ids.get((tree, node.attrs["id"]), 0) + 1
        pseudo = raw.get("pseudoElements", [])
        for item in pseudo:
            if item.get("pseudoType") in ("marker", "before"):
                self.add(item, node, tree)
        for root in raw.get("shadowRoots", []):
            if root.get("shadowRootType") != "open":
                continue
            number_of_tree = len(self.hosts) + 1
            self.hosts[number_of_tree] = node
            for child in root.get("children", []):
                self.add_child(child, node, number_of_tree)
        for child in raw.get("children", []):
            self.add_child(child, node, tree)
        for item in pseudo:
            if item.get("pseudoType") == "after":
                self.add(item, node, tree)

    def add_child(self, child: dict[str, Any], node: Node, tree: int) -> None:
        if child.get("nodeType") == 1:
            self.add(child, node, tree)
        elif child.get("nodeType") == 3:
            self.text_owner[child["backendNodeId"]] = node
            if node.tag not in ("script", "style"):
                for item in node.chain():
                    item.words.append(str(child.get("nodeValue", "")))

    def attach(self, snapshot: dict[str, Any]) -> None:
        """Give each node its boxes, styles and text lines from the layout snapshot of the page's own document."""
        self.strings: list[str] = snapshot["strings"]
        document = snapshot["documents"][0]
        nodes, layout, boxes = document["nodes"], document["layout"], document["textBoxes"]
        lines: dict[int, list[tuple[Box, int, int]]] = {}
        for at, box, start, length in zip(boxes["layoutIndex"], boxes["bounds"], boxes["start"], boxes["length"]):
            lines.setdefault(at, []).append((box_of(box), start, length))
        pseudo = nodes.get("pseudoType", {})
        first_letters = {index for index, value in zip(pseudo.get("index", []), pseudo.get("value", []))
                         if self.strings[value] == "first-letter"}
        for at, index in enumerate(layout["nodeIndex"]):
            backend = nodes["backendNodeId"][index]
            node = self.by_backend.get(backend) or self.text_owner.get(backend)
            if node is None and index in first_letters:  # the element's own text, in a box the tree does not list
                node = self.by_backend.get(nodes["backendNodeId"][nodes["parentIndex"][index]])
            if node is None:
                continue
            values = [self.strings[item] if item >= 0 else "" for item in layout["styles"][at]]
            style = dict(zip(DEFECT_STYLES, values)) if values else None
            text = layout["text"][at]
            if text < 0:
                if backend in self.by_backend and node.style is None:
                    node.index, node.style, node.paint = index, style, layout["paintOrders"][at]
                    node.bounds = box_of(layout["bounds"][at])
                    node.client = tuple(layout["clientRects"][at] or (0, 0, 0, 0))
                    node.scroll = tuple(layout["scrollRects"][at] or (0, 0, 0, 0))
                continue
            style = style or node.style
            string = self.strings[text]
            if style is None:
                continue
            units = string.encode("utf-16-le", "surrogatepass")
            parts = [(units[start * 2:(start + length) * 2].decode("utf-16-le", "replace"), box)
                     for box, start, length in lines.get(at, [])]
            if node.svg:
                parts = [(string, box_of(layout["bounds"][at]))]
            node.runs.extend((part, box, layout["paintOrders"][at], style) for part, box in parts if part.strip())
        self.controls(nodes)

    def controls(self, nodes: dict[str, Any]) -> None:
        """The value or placeholder each form control shows, whose box is the control's content box."""
        values: dict[int, str] = {}
        for name in ("inputValue", "textValue"):
            data = nodes.get(name, {})
            values.update((index, self.strings[value] if value >= 0 else "")
                          for index, value in zip(data.get("index", []), data.get("value", [])))
        selected = set(nodes.get("optionSelected", {}).get("index", []))
        option_at = {backend: index for index, backend in enumerate(nodes["backendNodeId"])}
        for node in self.nodes:
            if node.tag not in ("input", "textarea", "select") or node.style is None or node.pseudo:
                continue
            kind, placeholder = node.attrs.get("type", "").lower(), False
            if kind in ("hidden", "checkbox", "radio", "range", "color", "file", "image"):
                continue
            if node.tag == "select":
                options = [item for item in self.nodes if item.tag == "option" and node in item.chain()]
                chosen = next((item for item in options if option_at.get(item.backend) in selected), None)
                value = (chosen.attrs.get("label") or "".join(chosen.words)) if chosen else ""
            else:
                value = values.get(node.index, node.attrs.get("value", ""))
                if not value and node.attrs.get("placeholder"):
                    value, placeholder = node.attrs["placeholder"], True
                elif kind == "password":
                    value = "\u2022" * len(value)
            if not value.strip():
                continue
            x, y = node.bounds[0] + node.client[0], node.bounds[1] + node.client[1]
            box = (x + pixels(node.style["padding-left"]), y + pixels(node.style["padding-top"]),
                   x + node.client[2] - pixels(node.style["padding-right"]), y + node.client[3] - pixels(node.style["padding-bottom"]))
            node.runs = [(value, box, node.paint, node.style)]
            node.words = [value]
            self.lines.append(Line(node, value, box, node.paint, node.style, control="placeholder" if placeholder else "value"))

    def read_root(self) -> None:
        """Whether the page scrolls sideways, and which elements hand their overflow to the viewport."""
        root = self.nodes[0] if self.nodes else None
        body = next((item for item in root.children if item.tag == "body"), None) if root else None
        self.propagated: list[Node] = [root] if root else []
        source = root
        if root and root.style and body and body.style and root.style["overflow-x"] == root.style["overflow-y"] == "visible":
            self.propagated.append(body)
            source = body
        self.wide = self.printing or not (source and source.style and source.style["overflow-x"] in ("hidden", "clip"))
        self.rtl = bool(root and root.style and root.style["direction"] == "rtl")

    def path(self, node: Node) -> str:
        """`#id` when the id is unique in the node's tree, else a CSS path that selects it alone."""
        if node.pseudo and node.parent:
            return f"{self.path(node.parent)}::{node.pseudo}"
        parts: list[str] = []
        current: Node | None = node
        while current is not None and current.tree == node.tree:
            ident = current.attrs.get("id", "")
            if ident and self.ids[(current.tree, ident)] == 1:
                parts.append(f"#{css_name(ident)}")
                break
            parent = current.parent
            siblings = [item for item in parent.children if item.tree == current.tree] if parent else [current]
            alone = sum(item.tag == current.tag for item in siblings) == 1
            step = current.tag if alone else f"{current.tag}:nth-child({siblings.index(current) + 1})"
            parts.append(f":host > {step}" if parent and parent.tree != current.tree else step)
            current = parent
        own = " > ".join(reversed(parts))
        return f"{self.path(self.hosts[node.tree])} >>> {own}" if node.tree else own

    def clips(self, node: Node) -> Iterator[tuple[Node, Box, str, str]]:
        """Each box that clips the node, nearest first, with how it treats each axis."""
        waiting = ""
        for item in node.chain():
            style = item.style
            if style is None:
                continue
            if waiting and contains(style, waiting):
                waiting = ""
            shape = shape_box(item)
            if shape is not None:
                yield item, shape, "hidden", "hidden"
            if waiting:
                continue
            across, down = style["overflow-x"], style["overflow-y"]
            if re.search("paint|strict|content", style["contain"]):
                across = down = "clip"
            if ((across, down) != ("visible", "visible") and item not in self.propagated and style["display"] != "inline"
                    and not item.pseudo and (not item.svg or item.tag == "svg")):
                x, y = item.bounds[0] + item.client[0], item.bounds[1] + item.client[1]
                inner = (x, y, x + item.client[2], y + item.client[3]) if item.client[2] or item.client[3] else item.bounds
                yield item, inner, across, down
            if style["position"] in ("absolute", "fixed"):
                waiting = style["position"]

    def right(self) -> int:
        """The page's right edge: the viewport's, unless the page can be scrolled sideways past it."""
        return self.content[0] if self.wide and not self.printing else self.width

    def parked(self, node: Node) -> bool:
        """Whether the node sits in a fixed box transformed or placed wholly outside the viewport, as a closed sheet is."""
        view = (0, 0, self.width, self.height)
        return any(item.style and item.style["position"] == "fixed" and not meet(item.bounds, view) for item in node.chain())

    def reveal(self, node: Node, box: Box) -> tuple[Box | None, Node | None] | None:
        """What shows of a line and the box that cuts more than 1 px off it, or None when it is deliberately hidden."""
        if box[2] <= 0 or box[3] <= 0 or (box[0] >= self.right() or box[1] >= self.content[1]) and moved(node, None):
            return None
        edges = list(box)  # where scrolling can bring the line, to judge what cuts it
        showing: Box | None = box  # where it is painted with every scroller at rest
        cutter: Node | None = None
        for clipper, rect, across, down in self.clips(node):
            if rect[2] - rect[0] <= 1 or rect[3] - rect[1] <= 1:
                return None
            if showing:
                showing = meet(showing, (rect[0] if across != "visible" else showing[0], rect[1] if down != "visible" else showing[1],
                                         rect[2] if across != "visible" else showing[2], rect[3] if down != "visible" else showing[3]))
            for axis, mode in enumerate((across, down)):
                if mode == "visible":
                    continue
                low, high, first, last = edges[axis], edges[axis + 2], rect[axis], rect[axis + 2]
                if mode in ("auto", "scroll") and not self.printing:
                    # A scroller brings any of it into its box.
                    size = min(high - low, last - first)
                    low = min(max(low, first), last - size)
                    high = low + size
                else:
                    if (high <= first or low >= last) and moved(node, clipper):
                        return None
                    if cutter is None and max(first - low, high - last) > 1:
                        cutter = clipper
                    low, high = max(low, first), min(high, last)
                edges[axis], edges[axis + 2] = low, max(low, high)
        return showing, cutter

    def scale(self, node: Node) -> float:
        total = 1.0
        for item in node.chain():
            if not item.style:
                continue
            found = re.match(r"matrix(3d)?\(([^)]*)\)", item.style["transform"])
            if found:
                v = [float(part) for part in found.group(2).split(",")]
                a, b, c, d = (v[0], v[1], v[4], v[5]) if found.group(1) else v[:4]
                total *= math.sqrt(abs(a * d - b * c))
            if item.style["scale"] != "none":
                across, down = (item.style["scale"].split() * 2)[:2]
                total *= math.sqrt(abs(float(across) * float(down)))
        return total

    def turned(self, node: Node) -> bool:
        for item in node.chain():
            if item.style:
                found = re.match(r"matrix(3d)?\(([^)]*)\)", item.style["transform"])
                if item.style["rotate"] != "none" or found and abs(float(found.group(2).split(",")[1])) > 0.001:
                    return True
        return False

    def read_lines(self) -> None:
        """Keep each line that is not deliberately hidden, with its ink, its colour, and what shows of it."""
        lines = self.lines + [Line(node, text, box, paint, style) for node in self.nodes
                              if node.tag not in ("input", "textarea", "select") or node.pseudo
                              for text, box, paint, style in node.runs]
        fonts = [["{font-style} {font-weight} {font-size} {font-family}".format(**line.style), line.text] for line in lines]
        metrics: list[list[float]] = []
        for start in range(0, len(fonts), MEASURE_BATCH):
            metrics += self.page.evaluate(f"({MEASURE_TEXT})({json.dumps(fonts[start:start + MEASURE_BATCH])})")
        colours = self.colours(lines)
        kept: list[Line] = []
        for line, (above, below, rise, fall, advance), colour in zip(lines, metrics, colours):
            node, style = line.node, line.style
            line.opacity = opacity_of(node)
            clipped_fill = any(item.style and "text" in item.style["background-clip"] for item in node.chain())
            if style["visibility"] != "visible" or undisplayed(node):
                continue
            if self.parked(node):
                self.unseen.append(line.box)  # a screenshot still shows it, where no reader ever does
                continue
            if colour is not None and colour[3] == 0:
                if not clipped_fill:
                    self.unseen.append(line.box)  # the ink render would show it
                    continue
                colour = None
            line.colour = colour
            line.ink = line.box
            natural = above + below
            tall = (line.box[3] - line.box[1]) / natural if natural else 1
            line.size = pixels(style["font-size"])
            if node.svg:
                line.size *= 1 if abs(tall - 1) < 0.03 else tall
            else:
                line.size *= self.scale(node)
            if not line.control and not self.turned(node) and 0 < tall and (node.svg or abs(tall - self.scale(node)) < 0.1):
                baseline = line.box[1] + above * tall
                line.ink = (line.box[0], baseline - rise * tall, line.box[2], baseline + fall * tall)
            shown = self.reveal(node, line.ink)
            if shown is None:
                continue
            line.seen, cutter = shown
            if cutter is not None:
                self.cut(node, cutter)
            if line.control and node.tag != "textarea" and advance > line.box[2] - line.box[0] + 1:
                self.found.append(("clipped", node, f"{line.control} wider than its box", None))
            kept.append(line)
        self.lines = kept

    def colours(self, lines: list[Line]) -> list[list[float] | None]:
        """The colour each line's glyphs are filled with, or None where no single colour fills them."""
        written: list[str] = []
        for line in lines:
            style = line.style
            if line.control == "placeholder":
                handle = self.page.call("DOM.resolveNode", {"backendNodeId": line.node.backend})["object"]["objectId"]
                written.append(self.page.call("Runtime.callFunctionOn", {
                    "objectId": handle, "returnByValue": True,
                    "functionDeclaration": "function () { return getComputedStyle(this, '::placeholder').color; }",
                })["result"]["value"])
            elif line.node.svg:
                written.append(style["fill"] if style["fill"] != "none" else style["stroke"])
            else:
                written.append(style["-webkit-text-fill-color"])
        other = sorted({value for value in written if rgba(value) is None and value != "none" and not value.startswith("url(")})
        read = dict(zip(other, self.page.evaluate(f"({READ_COLOURS})({json.dumps(other)})"))) if other else {}
        result: list[list[float] | None] = []
        for line, value in zip(lines, written):
            colour = rgba(value) or read.get(value)
            if value == "none":
                colour = [0, 0, 0, 0]
            if colour and line.node.svg:
                colour = [*colour[:3], colour[3] * float(line.style["fill-opacity"] or 1)]
            result.append(colour)
        return result

    def cut(self, node: Node, cutter: Node) -> None:
        by = "its own box" if cutter is node else self.path(cutter)
        self.found.append(("clipped", node, f"cut by {by}", cutter))

    def overflows(self) -> None:
        edge = "left" if self.rtl else "right"

        def past(box: Box) -> float:
            return -box[0] if self.rtl else box[2] - self.width

        named: set[Node] = set()
        if self.wide:
            for node in self.nodes:
                if (node.style is None or node.svg and node.tag != "svg" or undisplayed(node)
                        or any(item in named for item in node.chain())
                        or not self.printing and any(item.style and item.style["position"] == "fixed" for item in node.chain())):
                    continue
                shape = shape_box(node)
                if (shape is not None and (shape[2] - shape[0] <= 1 or shape[3] - shape[1] <= 1)
                        or node.bounds[2] <= 0 or node.bounds[3] <= 0
                        or node.bounds[0] >= self.right() and moved(node, None)):
                    continue
                box = meet(node.bounds, node.bounds)
                for clipper, rect, across, down in self.clips(node):
                    if clipper is not node and box:
                        box = meet(box, (rect[0] if across != "visible" else box[0], rect[1] if down != "visible" else box[1],
                                         rect[2] if across != "visible" else box[2], rect[3] if down != "visible" else box[3]))
                if box and past(box) > 1:
                    named.add(node)
                    self.found.append(("overflow", node, f"{round(past(box))}px past the {edge} edge", None))
        for line in self.lines:
            if line.seen is None or any(item in named for item in line.node.chain()):
                continue
            left, right = -line.seen[0], line.seen[2] - self.width
            if left > 1:
                self.found.append(("overflow", line.node, f"{round(left)}px past the left edge", None))
            elif right > 1:
                self.found.append(("overflow", line.node, f"{round(right)}px past the right edge", None))

    def boxes(self) -> None:
        """Sideways scrollers on screen, and boxes that drop text without laying its lines out."""
        for node in self.nodes:
            style = node.style
            if (style is None or node.pseudo or node.svg or node in self.propagated or undisplayed(node)
                    or node.tag in ("input", "select") or self.reveal(node, node.bounds) is None):
                continue
            across = node.scroll[2] - node.client[2]
            down = node.scroll[3] - node.client[3]
            if node.tag == "textarea":
                if across > 1 or self.printing and down > 1:
                    self.found.append(("clipped", node, "value larger than its box", None))
                continue
            if not self.printing and style["overflow-x"] in ("auto", "scroll") and across > 1:
                self.found.append(("overflow", node, f"scrolls {round(across)}px sideways", None))
            if ((style["-webkit-line-clamp"] not in ("none", "") and down > 1
                    or style["text-overflow"] == "ellipsis" and style["overflow-x"] in ("hidden", "clip") and across > 1)
                    and not any(clipper is node for *_, clipper in self.found)):
                self.cut(node, node)

    def block(self, node: Node) -> Node:
        for item in node.chain():
            if node.svg:
                if item.tag == "text":
                    return item
            elif item.pseudo != "marker" and item.style and item.style["display"] not in ("inline", "contents", "ruby", "ruby-text"):
                return item
        return node

    def cleared(self, line: Line, cover: Node) -> bool:
        """Whether a fixed or sticky box covers the line only until the page is scrolled."""
        pinned = next((item for item in cover.chain() if item.style and item.style["position"] in ("fixed", "sticky")), None)
        if pinned is None or pinned.style is None or pinned in line.node.chain() or line.seen is None:
            return False
        if self.parked(pinned):
            return True
        if self.printing:
            return False
        top, bottom = pinned.bounds[1], pinned.bounds[3]
        first, last, travel = 0.0, float(self.height), float(self.content[1] - self.height)
        if pinned.style["position"] == "sticky":
            port = next((item for item in pinned.chain() if item is not pinned and item.style and item not in self.propagated
                         and item.style["overflow-y"] != "visible"), None)
            if port is not None:
                first, last, travel = port.bounds[1], port.bounds[3], port.scroll[3] - port.client[3]
            tall = bottom - top
            if pinned.style["top"] != "auto":
                top = first + pixels(pinned.style["top"])
                bottom = top + tall
            elif pinned.style["bottom"] != "auto":
                bottom = last - pixels(pinned.style["bottom"])
                top = bottom - tall
        y0, y1 = line.seen[1], line.seen[3]
        above = max(0, y1 - top) <= min(travel, y0 - first)
        below = max(0, y1 - last) <= min(travel, y0 - bottom)
        return above or below

    def under_new(self, line: Line) -> bool:
        """Whether the line lies under an out-of-flow box or scrim that this state shows and the look does not."""
        return line.seen is not None and any(
            box.paint > line.paint and box not in line.node.chain() and meet(box.bounds, line.seen) for box in self.new_boxes)

    def floating(self) -> dict[str, Node]:
        """The out-of-flow boxes that show on the page, by path."""
        page = (0, 0, self.right(), self.content[1])
        view = (0, 0, self.width, self.height)
        return {self.path(node): node for node in self.nodes
                if node.style and node.style["position"] in ("absolute", "fixed") and not undisplayed(node)
                and meet(node.bounds, view if node.style["position"] == "fixed" else page)}

    def text_over_text(self) -> None:
        """Keep each pair of texts whose boxes meet; `painted` reports those whose letters meet too."""
        lines = sorted((line for line in self.lines if line.seen), key=lambda line: line.seen[1] if line.seen else 0)
        for at, one in enumerate(lines):
            assert one.seen
            for other in lines[at + 1:]:
                assert other.seen
                if other.seen[1] >= one.seen[3] - 2:
                    break
                shared = meet(one.seen, other.seen)
                if (shared is None or shared[2] - shared[0] <= 2 or shared[3] - shared[1] <= 2
                        or one.node is other.node or self.block(one.node) is self.block(other.node)):
                    continue
                under, over = sorted((one, other), key=lambda line: (line.paint, line.node.order))
                if not self.cleared(under, over.node) and not self.under_new(under):
                    self.meeting.append((under, over, shared))

    def ink_groups(self) -> dict[Node, int]:
        """A group for each text of a meeting pair, such that no two whose boxes come within 2 px share one."""
        nodes = {line.node for under, over, _ in self.meeting for line in (under, over)}
        lines = sorted(((line.seen, line.node) for line in self.lines if line.seen and line.node in nodes), key=lambda item: item[0][1])
        near: dict[Node, set[Node]] = {}
        for at, ((x0, y0, x1, y1), one) in enumerate(lines):
            for box, other in lines[at + 1:]:
                if box[1] >= y1 + 2:
                    break
                if one is not other and meet((x0 - 2, y0 - 2, x1 + 2, y1 + 2), box):
                    near.setdefault(one, set()).add(other)
                    near.setdefault(other, set()).add(one)
        groups: dict[Node, int] = {}
        for _, node in lines:
            if node not in groups:
                taken = {groups[other] for other in near.get(node, ()) if other in groups}
                groups[node] = next(group for group in range(len(taken) + 1) if group not in taken)
        return groups

    def tag_ink(self, groups: dict[Node, int]) -> None:
        """Mark each grouped text's element for `one_ink_css`; the probe takes the marks away when it is done."""
        placeholders = {line.node for line in self.lines if line.control == "placeholder"}
        for node, group in groups.items():
            element, part = node, "placeholder" if node in placeholders else "element"
            if node.pseudo and node.parent:
                element, part = node.parent, node.pseudo
            handle = self.page.call("DOM.resolveNode", {"backendNodeId": element.backend})["object"]["objectId"]
            self.page.call("Runtime.callFunctionOn", {
                "objectId": handle, "arguments": [{"value": f"{part}{group}"}],
                "functionDeclaration": "function (token) { window.__ffhProbe.tag(this, token); }",
            })

    def cover(self, line: Line, x: float, y: float) -> Node | None:
        """The topmost box painted above the line at a point."""
        def paints(node: Node) -> bool:
            style = node.style
            if style is None:
                return False
            solid = [style["background-color"]] + [style[f"border-{side}-color"] for side in ("top", "right", "bottom", "left")
                                                   if pixels(style[f"border-{side}-width"])]
            return (style["background-image"] != "none" or any((rgba(value) or [1, 1, 1, 1])[3] > 0 for value in solid)
                    or node.tag in ("img", "video", "canvas", "iframe", "object", "embed", "svg", "input", "textarea", "select",
                                    "rect", "circle", "ellipse", "path", "polygon", "image"))

        above = [node for node in self.nodes
                 if (node.paint, node.order) > (line.paint, line.node.order)
                 and node.bounds[0] <= x < node.bounds[2] and node.bounds[1] <= y < node.bounds[3]
                 and node not in line.node.chain() and paints(node) and not undisplayed(node)]
        return max(above, key=lambda node: (node.paint, node.order), default=None)

    def own_block(self, cover: Node, line: Line) -> bool:
        """Whether what covers a line is inline text of the same block, whose tight leading is a typographic choice."""
        return bool(cover.runs) and not cover.svg and self.block(cover) is self.block(line.node)

    def painted(self, shot: Any) -> None:
        """Find text printed over text, painted-over text and too-faint text from renders of the areas text occupies."""
        page = (0, 0, self.content[0], self.content[1])
        texts: list[tuple[Line, tuple[int, int, int, int]]] = []
        for line in self.lines:
            box = meet(line.seen, page) if line.seen else None
            if box:
                texts.append((line, (math.floor(box[0]), math.floor(box[1]), math.ceil(box[2]), math.ceil(box[3]))))
        placed = [item for item in texts if not self.under_new(item[0])]
        tiles: list[list[tuple[Line, tuple[int, int, int, int]]]] = []
        for item in sorted(placed, key=lambda item: item[1][1]):
            if not tiles or item[1][3] - tiles[-1][0][1][1] > TILE_HEIGHT:
                tiles.append([])
            tiles[-1].append(item)
        if not tiles:
            return
        areas = []
        for tile in tiles:
            left, top = min(box[0] for _, box in tile), tile[0][1][1]
            areas.append((left, top, max(box[2] for _, box in tile) - left, max(box[3] for _, box in tile) - top))
        renders: list[dict[str, str]] = []
        for tile, area in zip(tiles, areas):
            unfilled = any(line.colour is None for line, _ in tile)
            renders.append({"page": shot(*area)} if unfilled else {})
        tile_of = {line: index for index, tile in enumerate(tiles) for line, _ in tile}
        pairs: list[list[tuple[Line, Line, Box]]] = [[] for _ in tiles]
        for under, over, shared in self.meeting:
            if under in tile_of:
                pairs[tile_of[under]].append((under, over, shared))
        groups = self.ink_groups()
        self.page.evaluate(PROBE_SHEETS.replace("__HOLD__", json.dumps(HOLD_CSS)))
        try:
            for name, css, mark in (("inkBlack", ink_css("#000"), False), ("inkWhite", ink_css("#fff"), False),
                                    ("black", thick_text("#000"), False), ("white", thick_text("#fff"), False),
                                    ("ground", GROUND_CSS, True)):
                self.page.evaluate(f"window.__ffhProbe.mode({json.dumps(css)}, {json.dumps(mark)})")
                for render, area in zip(renders, areas):
                    render[name] = shot(*area)
            self.tag_ink(groups)
            for group in range(max(groups.values(), default=-1) + 1):
                wanted = [index for index, met in enumerate(pairs)
                          if any(groups[line.node] == group for under, over, _ in met for line in (under, over))]
                for shade, colour in (("Black", "#000"), ("White", "#fff")):
                    css = ink_css(colour) + one_ink_css(group, colour)
                    self.page.evaluate(f"window.__ffhProbe.mode({json.dumps(css)}, false)")
                    for index in wanted:
                        renders[index][f"ink{group}{shade}"] = shot(*areas[index])
        finally:
            self.page.evaluate("window.__ffhProbe.done()")
        near: dict[int, list[tuple[Line, tuple[int, int, int, int]]]] = {}  # texts by the 64 px bands they reach
        for item in texts:
            for band in range(item[1][1] // 64, item[1][3] // 64 + 1):
                near.setdefault(band, []).append(item)
        faint: dict[Node, tuple[float, float]] = {}
        struck: set[tuple[Line, Line, Box]] = set()  # the pairs whose letters meet
        covered: list[tuple[str, Node, str, Node | None]] = []
        for tile, area, images, met in zip(tiles, areas, renders, pairs):
            def local(box: Box) -> list[float]:  # in the tile's own pixels
                return [box[0] - area[0], box[1] - area[1], box[2] - area[0], box[3] - area[1]]

            def reach(box: Box) -> Box:  # thickened glyphs reach 2 px past a text's box
                return (box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2)

            asked = []
            for line, box in tile:
                others = {other: rect for band in range(box[1] // 64, box[3] // 64 + 1) for other, rect in near.get(band, [])
                          if other.node is not line.node and meet(rect, box)}.items()
                rank = (line.paint, line.node.order)
                asked.append({
                    "box": local(box), "colour": line.colour, "opacity": line.opacity,
                    "thin": line.node.pseudo == "marker", "step": max(8, line.box[3] - line.box[1]),
                    "below": [local(rect) for other, rect in others if (other.paint, other.node.order) < rank],
                    "above": [local(reach(rect)) for other, rect in others if (other.paint, other.node.order) > rank],
                })
            unseen = [local(reach(box)) for box in self.unseen]
            meets = []
            for under, over, (x0, y0, x1, y1) in met:
                meets.append({"box": local(reach((math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1)))),
                              "texts": [[groups[line.node], line.opacity] for line in (under, over)]})
            asking = {"images": images, "lines": asked, "unseen": unseen, "meets": meets}
            results = self.page.evaluate(f"({ANALYSE_TILE})({json.dumps(asking)})")
            struck.update(pair for pair, letters in zip(met, results["meets"]) if letters)
            for (line, _), result in zip(tile, results["lines"]):
                if result["covered"]:
                    x, y = result["covered"][0] + area[0], result["covered"][1] + area[1]
                    cover = self.cover(line, x, y)
                    if cover is None or not (self.cleared(line, cover) or self.own_block(cover, line)):
                        by = self.path(cover) if cover else "another element"
                        covered.append(("overlapped", line.node, f"under {by}", None))
                large = line.size >= 23.99 or line.size >= 18.65 and pixels(line.style["font-weight"]) >= 700
                need = 3 if large else 4.5
                worst = result["worst"]
                if worst is None or worst >= need or disabled(line.node):
                    continue
                if line.node not in faint or worst < faint[line.node][0]:
                    faint[line.node] = (worst, need)
        # A text's first overlap is the one named, so what another text prints over it comes before what covers it.
        self.found.extend(("overlapped", under.node, f"overlaps {self.path(over.node)}", None)
                          for under, over, shared in self.meeting if (under, over, shared) in struck)
        self.found.extend(covered)
        for node, (worst, need) in faint.items():
            self.found.append(("contrast", node, f"{math.floor(worst * 10 + 1e-9) / 10:.1f}:1, needs {need:g}:1", None))

    def entries(self, ident: str, context: str) -> list[dict[str, Any]]:
        """One entry per fault, in document order."""
        result: list[dict[str, Any]] = []
        groups: dict[tuple[Any, ...], dict[str, Any]] = {}
        counted: set[tuple[str, Node]] = set()
        for kind, node, detail, clipper in sorted(self.found, key=lambda item: (item[1].order, KINDS.index(item[0]))):
            if (kind, node) in counted:
                continue
            counted.add((kind, node))
            parents = tuple(item.tag for item in node.chain() if item is not node)
            keys: list[tuple[Any, ...]] = [(kind, node.tag, node.pseudo, tuple(sorted(node.attrs.get("class", "").split())), parents, detail)]
            if clipper is not None:
                keys.append((kind, clipper))
            group = next((groups[key] for key in keys if key in groups), None)
            if group is None:
                words = " ".join(run[0] for run in node.runs) or "".join(node.words)
                group = {"id": ident, "context": context, "kind": kind, "element": self.path(node),
                         "text": " ".join(words.split())[:60], "count": 1, "detail": detail}
                result.append(group)
            else:
                group["count"] += 1
            groups.update((key, group) for key in keys)
        return result


def disabled(node: Node) -> bool:
    controls = ("button", "input", "select", "textarea", "option", "optgroup", "fieldset")
    return any(item.attrs.get("aria-disabled") == "true" or "disabled" in item.attrs and item.tag in controls for item in node.chain())


class Capturer:
    """Captures one spec entry at a time into the staging folder."""

    def __init__(self, page: Connection, staging: Path, temp: Path) -> None:
        self.page = page
        self.staging = staging
        self.temp = temp
        self.captures: list[dict[str, Any]] = []
        self.defects: list[dict[str, Any]] = []
        self.floating: set[str] = set()
        self.strips = 0

    def ready(self) -> None:
        self.page.evaluate(
            "document.fonts.ready.then(() => new Promise((resolve) =>"
            " requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)))))")

    def load(self, entry: Entry) -> None:
        self.page.call("Emulation.setDeviceMetricsOverride",
                       {"width": entry.width, "height": entry.height, "deviceScaleFactor": 1, "mobile": False})
        self.page.navigate(entry.page.as_uri())
        self.page.evaluate(PAGE_HELPERS)
        self.ready()

    def frames(self) -> None:
        self.page.evaluate("window.__ffhCapture.frames()")

    def settle(self) -> None:
        self.page.evaluate("window.__ffhCapture.settle()")

    def content_size(self) -> tuple[int, int]:
        size = self.page.call("Page.getLayoutMetrics")["cssContentSize"]
        return math.ceil(size["width"]), math.ceil(size["height"])

    def shot(self, entry: Entry, file: str, x: int, y: int, width: int, height: int, beyond: bool = True) -> bytes:
        if width > MAX_IMAGE or height > MAX_IMAGE:
            raise EntryProblem(f"{entry.ident}: {file} would be {width}x{height} px, past the browser's {MAX_IMAGE} px capture limit")
        clip = {"x": x, "y": y, "width": width, "height": height, "scale": 1}
        try:
            data = self.page.call("Page.captureScreenshot",
                                  {"format": "png", "captureBeyondViewport": beyond, "clip": clip},
                                  timeout=SHOT_TIMEOUT)["data"]
        except NoReply as exc:
            raise CaptureError(f"{entry.ident}: {file} ({width}x{height} px) got no screenshot within {SHOT_TIMEOUT} s") from exc
        return base64.b64decode(data)

    def check_fonts(self, label: str) -> None:
        found = find_fallback(self.page)
        if found is not None:
            raise EntryProblem(f'{label}: text "{found[0]}" renders in fallback face {found[1]}')

    def restore(self, method: str, params: dict[str, Any]) -> None:
        """Undo an emulation setting without letting a failure here replace the error being reported."""
        try:
            self.page.call(method, params)
        except (CaptureError, OSError):
            pass

    def write(self, name: str, data: bytes) -> str:
        (self.staging / name).write_bytes(data)
        return name

    def check_defects(self, entry: Entry, where: str, width: int, printing: bool = False, height: int = 0) -> None:
        """Add the page's defects as it is now laid out; `where` follows the entry's size in their context."""
        context = f"{entry.width}x{entry.height}{where}"

        def shot(x: int, y: int, w: int, h: int) -> str:
            data = self.shot(entry, f"{entry.ident}'s defect check", x, y, w, h)
            return base64.b64encode(data).decode("ascii")

        try:
            layout = Layout(self.page, width, height or entry.height, printing)
            floating = layout.floating()
            if where.startswith(" in state "):
                layout.new_boxes = [node for path, node in floating.items() if path not in self.floating]
            elif not printing:
                self.floating = set(floating)
            layout.read_lines()
            layout.overflows()
            layout.boxes()
            layout.text_over_text()
            layout.painted(shot)
            self.defects.extend(layout.entries(entry.ident, context))
        except (CaptureError, EntryProblem):
            raise
        except Exception as exc:  # a list cut short must never pass for a clean page
            raise CaptureError(f"{entry.ident}: checking {context} for defects failed: {type(exc).__name__}: {exc}") from exc

    def style_sheets(self) -> dict[str, str]:
        """The text of each style sheet the loaded page fetched, by URL."""
        tree = self.page.call("Page.getResourceTree")["frameTree"]
        texts: dict[str, str] = {}
        for resource in tree["resources"]:
            if resource["type"] != "Stylesheet" or resource.get("failed"):
                continue
            body = self.page.call("Page.getResourceContent", {"frameId": tree["frame"]["id"], "url": resource["url"]})
            content = body["content"]
            texts[resource["url"]] = base64.b64decode(content).decode("utf-8", "replace") if body["base64Encoded"] else content
        return texts

    def check_print(self, entry: Entry, width: int, height: int) -> None:
        """Check the page as it prints: a fresh load, at the PDF page's width less its @page side margins."""
        self.load(entry)
        self.settle()
        self.page.evaluate(LOAD_FACES)
        self.ready()
        try:
            self.page.call("Emulation.setEmulatedMedia", {"media": "print"})
            self.page.call("Emulation.setDeviceMetricsOverride",
                           {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
            self.ready()
            margins = self.page.evaluate(f"({PRINT_MARGINS})({json.dumps(self.style_sheets())})")
            inner = max(1, round(width - margins))
            self.page.call("Emulation.setDeviceMetricsOverride",
                           {"width": inner, "height": height, "deviceScaleFactor": 1, "mobile": False})
            self.ready()
            self.settle()
            self.check_defects(entry, " in print", inner, printing=True, height=height)
        finally:
            self.restore("Emulation.setEmulatedMedia", {"media": ""})

    def look(self, entry: Entry) -> None:
        self.load(entry)
        self.settle()
        self.check_fonts(entry.ident)
        width, height = self.content_size()
        file = f"{entry.ident}.png"
        name = self.write(file, self.shot(entry, file, 0, 0, width, height))
        self.captures.append({"id": entry.ident, "kind": "look", "file": name})
        self.check_defects(entry, "", entry.width)

    def fold(self, entry: Entry) -> None:
        self.load(entry)
        self.settle()
        self.page.evaluate("window.scrollTo(0, 0)")
        self.ready()
        file = f"{entry.ident}--fold.png"
        name = self.write(file, self.shot(entry, file, 0, 0, entry.width, entry.height, beyond=False))
        self.captures.append({"id": entry.ident, "kind": "fold", "file": name})

    def state(self, entry: Entry, state: str) -> None:
        self.page.evaluate(f"window.__ffhCapture.setState({json.dumps(state)})")
        self.ready()
        self.settle()
        self.check_fonts(f"{entry.ident} in state {state}")
        width, height = self.content_size()
        file = f"{entry.ident}--{state}.png"
        name = self.write(file, self.shot(entry, file, 0, 0, width, height))
        self.captures.append({"id": entry.ident, "kind": "state", "file": name, "state": state})
        self.check_defects(entry, f" in state {state}", entry.width)

    def motion(self, entry: Entry, motion: Motion) -> None:
        self.page.call("Animation.setPlaybackRate", {"playbackRate": 0})
        try:
            self.capture_motion(entry, motion)
        finally:
            self.restore("Animation.setPlaybackRate", {"playbackRate": 1})

    def capture_motion(self, entry: Entry, motion: Motion) -> None:
        self.load(entry)
        if motion.state is not None:
            self.page.evaluate(f"window.__ffhCapture.setState({json.dumps(motion.state)})")
        self.frames()
        found = self.page.evaluate(f"window.__ffhCapture.match({json.dumps(motion.animation)})")
        if not found:
            raise EntryProblem(f"{entry.ident}: motion {motion.name} matches no running animation named {motion.animation}")
        first = found[0]
        for item in found:
            if item["easing"] is None:
                raise EntryProblem(f"{entry.ident}: motion {motion.name} has differing keyframe easings in one animation")
            if not item["onDocument"] or item["duration"] is None or item["delay"] is None:
                raise EntryProblem(f"{entry.ident}: motion {motion.name} needs animations on the document timeline with a numeric duration")
            if (item["delay"], item["duration"], item["easing"]) != (first["delay"], first["duration"], first["easing"]):
                raise EntryProblem(f"{entry.ident}: motion {motion.name} matches animations that differ in delay, duration, or easing")
        delay = float(first["delay"])
        duration = float(first["duration"])
        end = delay + duration
        if number(delay) < 0:
            raise EntryProblem(f"{entry.ident}: motion {motion.name} has a negative delay of {number(delay)} ms, "
                               "which a verdict's motion timing cannot carry")
        if not end > 0:
            raise EntryProblem(f"{entry.ident}: motion {motion.name} ends at {number(end)} ms, which is not above 0")
        times = [round(end * index / FRAME_COUNT, 3) for index in range(FRAME_COUNT + 1)]
        times[-1] = end
        frames_ms = [number(moment) for moment in times]
        if any(later <= earlier for earlier, later in zip(frames_ms, frames_ms[1:])):
            raise EntryProblem(f"{entry.ident}: motion {motion.name} ends at {number(end)} ms, too short for six distinct frame times")
        self.page.evaluate("window.__ffhCapture.prepare()")
        union: list[float] | None = None
        for moment in times:
            box = self.page.evaluate(f"window.__ffhCapture.seek({json.dumps(moment)})")
            if box:
                union = list(box) if union is None else [min(union[0], box[0]), min(union[1], box[1]),
                                                         max(union[2], box[2]), max(union[3], box[3])]
        if union is None:
            raise EntryProblem(f"{entry.ident}: motion {motion.name} has no element to frame")
        content_width, content_height = self.content_size()
        left = max(0, math.floor(union[0] - PAD))
        top = max(0, math.floor(union[1] - PAD))
        right = min(content_width, math.ceil(union[2] + PAD))
        bottom = min(content_height, math.ceil(union[3] + PAD))
        width, height = max(1, right - left), max(1, bottom - top)
        file = f"{entry.ident}--{motion.name}.png"
        frames: list[bytes] = []
        for moment in times:
            self.page.evaluate(f"window.__ffhCapture.seek({json.dumps(moment)})")
            frames.append(self.shot(entry, file, left, top, width, height))
        easing = str(first["easing"])
        header = f"{motion.name} · duration {number(duration)} ms · delay {number(delay)} ms · easing {easing}"
        strip = self.strip(entry, file, header, frames, frames_ms, width, height)
        name = self.write(file, strip)
        self.captures.append({"id": entry.ident, "kind": "motion", "file": name, "motion": motion.name,
                              "frames_ms": frames_ms, "duration_ms": number(duration), "delay_ms": number(delay),
                              "easing": easing})

    def strip(self, entry: Entry, file: str, header: str, frames: list[bytes], frames_ms: list[int | float],
              width: int, height: int) -> bytes:
        self.strips += 1
        folder = self.temp / f"strip-{self.strips}"
        folder.mkdir()
        figures = []
        for index, (frame, moment) in enumerate(zip(frames, frames_ms)):
            (folder / f"frame-{index}.png").write_bytes(frame)
            figures.append(f'<figure><img src="frame-{index}.png" alt=""><figcaption>{moment} ms</figcaption></figure>')
        row = len(frames) * width + (len(frames) - 1) * GAP
        page = (
            '<!doctype html><html><head><meta charset="utf-8"><style>'
            "html,body{margin:0;background:#fff;color:#000}"
            f'body{{box-sizing:content-box;width:max-content;min-width:{row}px;padding:{GAP}px;font:16px/24px "Segoe UI",Arial,sans-serif}}'
            f"h1{{font:inherit;font-weight:600;margin:0 0 {GAP}px;white-space:nowrap}}"
            f".row{{display:flex;gap:{GAP}px}}"
            f"figure{{margin:0;width:{width}px}}"
            f"img{{display:block;width:{width}px;height:{height}px}}"
            "figcaption{margin-top:8px;height:24px}"
            f'</style></head><body><h1>{html.escape(header)}</h1><div class="row">{"".join(figures)}</div></body></html>'
        )
        path = folder / "strip.html"
        path.write_text(page, encoding="utf-8", newline="\n")
        total = row + 2 * GAP
        self.page.call("Emulation.setDeviceMetricsOverride",
                       {"width": total, "height": height + 400, "deviceScaleFactor": 1, "mobile": False})
        self.page.navigate(path.as_uri())
        size = self.page.evaluate("[document.body.offsetWidth, document.body.offsetHeight]")
        strip_width, strip_height = int(size[0]), int(size[1])
        self.page.call("Emulation.setDeviceMetricsOverride",
                       {"width": strip_width, "height": strip_height, "deviceScaleFactor": 1, "mobile": False})
        return self.shot(entry, file, 0, 0, strip_width, strip_height)

    def check_pdf_faces(self, entry: Entry, data: bytes) -> None:
        """Fail when the PDF names a font that is no face the page loads from a font file, margin text included."""
        # Print media can unload faces on a page with media rules, so load them again before probing.
        self.page.evaluate(LOAD_FACES)
        self.ready()
        self.page.evaluate(PROBE_FACES)
        self.ready()
        names = pdf_font_names(data)
        allowed = loaded_font_names(self.page)
        missing = [name for name in names if name not in allowed]
        if missing:
            # Faces whose unicode-range excludes ASCII show nothing to the probes above, so probe the characters the PDF draws.
            self.probe_ranges([character for character in pdf_characters(data) if not " " <= character <= "~"])
            allowed = loaded_font_names(self.page)
            missing = [name for name in names if name not in allowed]
        if missing:
            raise EntryProblem(f"{entry.ident} in print: the PDF sets text in face {missing[0]}, "
                               "which matches no font file the page loads")

    def probe_ranges(self, characters: list[str]) -> None:
        """Probe each loaded face with the given characters that lie in its unicode-range, a few thousand at a time."""
        left = self.page.evaluate(QUEUE_RANGE_PROBES.replace("__CHARACTERS__", json.dumps("".join(characters))))
        while left:
            left = self.page.evaluate(f"window.__ffhRangeProbes({RANGE_PROBE_BATCH})")
            self.ready()

    def pdf(self, entry: Entry) -> None:
        # A fresh load, so the PDF shows the page's own look and not the last state or motion seek.
        self.load(entry)
        self.settle()
        # Text only in a page margin never loads its face on its own, so it would print in a fallback face.
        self.page.evaluate(LOAD_FACES)
        self.ready()
        data = base64.b64decode(self.page.call("Page.printToPDF", {
            "preferCSSPageSize": True, "printBackground": True, "scale": 1,
            "marginTop": 0, "marginBottom": 0, "marginLeft": 0, "marginRight": 0,
        }, timeout=60)["data"])
        box = re.search(rb"/MediaBox\s*\[([^\]]*)\]", data)
        points = [float(item) for item in re.findall(rb"-?\d+(?:\.\d+)?", box.group(1))] if box else []
        if len(points) != 4:
            raise EntryProblem(f"{entry.ident}: the PDF names no page size")
        # The PDF's page is in points; a CSS px is 3/4 pt. Check the fonts at that page, in print media.
        width, height = round((points[2] - points[0]) * 4 / 3), round((points[3] - points[1]) * 4 / 3)
        try:
            self.page.call("Emulation.setDeviceMetricsOverride",
                           {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
            self.page.call("Emulation.setEmulatedMedia", {"media": "print"})
            self.ready()
            self.check_fonts(f"{entry.ident} in print")
            self.check_pdf_faces(entry, data)
        finally:
            self.restore("Emulation.setEmulatedMedia", {"media": ""})
        name = self.write(f"{entry.ident}.pdf", data)
        self.captures.append({"id": entry.ident, "kind": "pdf", "file": name})
        self.check_print(entry, width, height)

    def entry(self, entry: Entry) -> None:
        self.look(entry)
        if entry.fold:
            self.fold(entry)
        for state in entry.states:
            self.state(entry, state)
        for motion in entry.motions:
            self.motion(entry, motion)
        if entry.pdf:
            self.pdf(entry)


def run(arguments: argparse.Namespace) -> int:
    repo_root = Path(arguments.repo_root).resolve()
    spec = Path(arguments.spec).resolve()
    out = Path(arguments.out).resolve()
    entries, problems = parse_spec(spec)
    problems.extend(out_problems(out, repo_root))
    browser = find_browser(arguments.browser)
    if browser is None:
        problems.append(NO_BROWSER)
    if problems or browser is None:
        print("\n".join(problems))
        return 1
    staging: Path | None = None
    try:
        staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.capture-", dir=out.parent))
        with tempfile.TemporaryDirectory(prefix="canon-capture-", ignore_cleanup_errors=True) as temporary:
            temp = Path(temporary)
            (temp / "profile").mkdir()
            session = Browser(browser, temp / "profile")
            try:
                session.connect()
                product = str(session.call("Browser.getVersion").get("product", "an unknown browser"))
                capturer = Capturer(session, staging, temp)
                for entry in entries:
                    try:
                        capturer.entry(entry)
                    except EntryProblem as problem:
                        problems.append(str(problem))
            finally:
                session.close()
        if problems:
            print("\n".join(problems))
            return 1
        staging.rename(out)
        report = {
            "browser": product,
            "out": str(out),
            "captures": [{**item, "file": str(out / item["file"])} for item in capturer.captures],
            "defects": capturer.defects,
        }
        print(json.dumps(report, ensure_ascii=False))
        return 0
    except CaptureError as exc:
        print("\n".join([*problems, f"browser: {exc}"]))
        return 1
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def main() -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--spec", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--browser")
    arguments = parser.parse_args()
    try:
        return run(arguments)
    except Exception as exc:  # a failure no check anticipated still prints one line and leaves stderr empty
        print(f"capture: unexpected {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
