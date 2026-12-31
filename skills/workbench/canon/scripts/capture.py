#!/usr/bin/env python3
"""Capture judge-ready images from HTML pages with a local headless Chrome or Edge.

A spec JSON names each page and its viewing context. Per page the command writes a full-page
screenshot, a screenshot per named state, a frame strip per named motion, and an optional PDF,
all into a new folder outside the target repository. A page whose spec entry sets `fold` also gets its
first screen, the viewport before any scroll; `fold` is never a state or motion name.

Capture's own scripts run apart from the page's, so no name the page declares reaches them.

State contract for page authors: a state is applied by setting the attribute `data-capture-state` to
the state's name on the `<html>` element, so a page styles a state with a rule such as
`html[data-capture-state=open] .panel { ... }`.

Motions are read from the page's running CSS animations and transitions through
`document.getAnimations()`, captured on a frozen animation timeline. A timed motion's strip seeks its
animation; the computed timing, never a guess, gives each frame's time.

A motion driven by scrolling, one whose animations are on a scroll timeline (`scroll()`, `view()`, a
named timeline, `ScrollTimeline`, `ViewTimeline`), is captured by really scrolling: its strip holds the
viewport at six evenly spaced scroll positions in px across the part of its scroll range the page can
reach, each read from the scroller's start edge. Of several matches, the first whose whole range can be
reached is captured, else the one with the longest reachable part. It is refused when its matches are
only partly on a scroll timeline or differ in range or easing, when it has a delay or end delay, a view
timeline inset, a range offset that is not a sum of a percentage and px, a paused animation, nothing to
scroll, a range of no length, or too few px for six positions, when the page moves its own scroll or
relays itself out, and when no frame shows any part of a matched element. In every other image a
view-driven animation shows the moment its element is centred, as far as the page can scroll, and any
other scroll-driven one shows where its scroller stands. Motion that a page's own script drives from
scroll events or its own scroll library is never captured as scroll-driven, so it can meet no rule that
states a scroll range: a script that sets styles matches no running animation and is refused, and one
that seeks an ordinary animation reads as timed.

An entry with `reduced_motion` true is rendered, in every image, as someone who prefers reduced motion
sees it; any other entry is rendered with no preference, whatever the host is set to.
Any text glyph rendered in a face not loaded from a font file fails the capture; fonts are also checked
in states and under print media at the PDF's page size, and every face a requested PDF names, page-margin text included, must be one the page loads from a font file.
An image past 16384 px, a negative delay, or a motion too short to sample fails the capture. Before a state's image is taken, each img element in the page's own document that is not lazy-loaded has up to 10 s to load; one still loading then fails the capture.

A canvas an image shows has up to 10 s to show art before that image is taken. An image is made once more, from a
fresh load on which no picture is taken for 10 s, before a canvas is refused, since the capture's own pictures can lose
art. One of which all the page shows is then empty or one flat colour, or which the look shows covered, fails the
capture, and so does one that an image should show and that is covered in every such image, though one an image shows
may be covered in another. The entry's `blank`, a list for canvases meant to show nothing or to stay hidden, names a
canvas as the failure does and spares it. A canvas inside a closed shadow root is named by the element that hosts the
root. A canvas inside an iframe, or one that a page adds or first shows after loading, is not checked. One in a section
the browser skips under `content-visibility: auto` fails an image whose area holds it, drawn or not, unless `blank` names it. A picture can
lay the page out at 1x1 for a moment, so on rare occasions art drawn late, only once, and sized from the window is
captured too small. A page with a canvas to check is
printed to its PDF in the very form it is judged in: print media at the PDF's page size.

The printed object also lists `defects`: in each page's look, in each state, and in print when it asks for a PDF,
content that overflows sideways, text that is clipped or overlapped, and text with too little contrast against the
ground painted behind it, each with its element, context, and measurement; print is checked on each kind of page the
document prints on. A defect never fails a capture and changes no image. Only text the page renders in its own
document and open shadow roots is checked: text inside an iframe, a canvas, or a picture is not.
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
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from itertools import takewhile
from pathlib import Path
from typing import Any, Callable, Iterator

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
ART_WAIT = 10  # seconds a canvas has to show art
IMAGE_WAIT = 10  # seconds the images a state shows have to load
ART_AGAIN = 0.2  # seconds between two judgments of the canvases
ART_STILL = 3  # seconds more for art that shows to hold still
ART_APART = 0.5  # seconds between two shots that must be the same
ART_PICTURES = 5  # pictures to be kept that may each disturb the page before the entry fails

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
WORLD_GONE = "Cannot find context with specified id"  # the browser's words for a world whose document has gone
CMAP_LIMIT = 1 << 20

# Page-side helpers, installed after each load. They keep the matched animations between calls.
PAGE_HELPERS = r"""
(() => {
  const held = { all: [], matched: [] };
  const frames = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))));
  const finite = (a) => !!a.effect && Number.isFinite(a.effect.getComputedTiming().endTime);
  const scrolled = (a) => typeof ScrollTimeline === 'function' && a.timeline instanceof ScrollTimeline;
  const percent = (value) => typeof value === 'number' ? value : value.to('percent').value;
  const viewport = (el) => el === document.scrollingElement;
  // The physical axis a scroll timeline runs along in its scroller.
  const axisOf = (timeline) => {
    if (timeline.axis === 'x' || timeline.axis === 'y') { return timeline.axis; }
    const el = viewport(timeline.source) ? document.documentElement : timeline.source;
    const flat = getComputedStyle(el).writingMode === 'horizontal-tb';
    return (timeline.axis === 'inline') === flat ? 'x' : 'y';
  };
  const maximum = (timeline) => {
    const el = timeline.source;
    if (!el) { return 0; }
    return axisOf(timeline) === 'x' ? el.scrollWidth - el.clientWidth : el.scrollHeight - el.clientHeight;
  };
  // The scroll offsets in px at a timeline's 0% and 100%.
  const offsets = (timeline) => {
    if (!(timeline instanceof ViewTimeline)) { return [0, maximum(timeline)]; }
    const { startOffset: low, endOffset: high } = timeline;
    return low && high ? [low.to('px').value, high.to('px').value] : null;
  };
  // How far a view timeline's inset moves its span: its offsets set against those of its zero-inset twin, in px at the
  // start and the end. Null for any other timeline, or when either has no offsets. The twin drives no animation.
  const insetOf = (timeline) => {
    if (!(timeline instanceof ViewTimeline)) { return null; }
    const live = offsets(timeline);
    const twin = offsets(new ViewTimeline({ subject: timeline.subject, axis: timeline.axis, inset: [CSS.px(0), CSS.px(0)] }));
    return live && twin ? [live[0] - twin[0], twin[1] - live[1]] : null;
  };
  // At rest a view timeline is held with its element centred, as far as the scroller reaches; any other scroll timeline
  // runs on. One already paused, or with nowhere to go, is left as it is.
  const rest = (a) => {
    const timeline = a.timeline;
    if (!(timeline instanceof ViewTimeline)) { return; }
    const span = offsets(timeline);
    if (a.startTime === null || span === null || timeline.currentTime === null || span[0] === span[1]) { return; }
    const at = (offset) => (offset - span[0]) / (span[1] - span[0]) * 100;
    const low = at(0);
    const high = at(maximum(timeline));
    if (!(high > low)) { return; }
    const from = percent(a.startTime);
    a.pause();
    a.currentTime = CSS.percent(Math.min(high, Math.max(low, 50)) - from);
  };
  const centre = (el) => {
    if (el && !viewport(el)) { el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' }); }
  };
  // One end of an animation's range as its name, percentage and px; null when the offset is no sum of the two.
  const rangeEnd = (value, normal) => {
    if (value === 'normal') { return ['cover', normal, 0]; }
    const parts = { percent: 0, px: 0 };
    try {
      for (const term of value.offset.toSum('percent', 'px').values) { parts[term.unit] += term.value; }
    } catch (error) {
      return null;
    }
    return [!value.rangeName || value.rangeName === 'none' ? 'cover' : value.rangeName, parts.percent, parts.px];
  };
  // Holds the timed animations not held yet, leaving every scroll-driven one running.
  const holdTimed = () => {
    const fresh = document.getAnimations().filter((a) => !scrolled(a) && !held.timed.has(a));
    for (const a of fresh) { held.timed.add(a); a.pause(); }
    for (const a of fresh) {
      if (!a.effect) { continue; }
      if (finite(a)) { a.finish(); } else { a.currentTime = 0; }
    }
  };
  // The px a computed stroke-width gives an SVG element; a percentage is one of the normalized diagonal of its svg.
  const strokeWidth = (el) => {
    const style = getComputedStyle(el);
    if (style.stroke === 'none') { return 0; }
    const svg = el.ownerSVGElement || el;
    const view = svg.viewBox && svg.viewBox.baseVal;
    const size = view && view.width > 0 && view.height > 0 ? view : svg.getBoundingClientRect();
    const parts = { percent: 0, px: 0 };
    try {
      for (const term of CSSNumericValue.parse(style.strokeWidth).toSum('px', 'percent').values) {
        parts[term.unit] += term.value;
      }
    } catch (error) {
      return 0;
    }
    return parts.px + parts.percent / 100 * Math.sqrt((size.width ** 2 + size.height ** 2) / 2);
  };
  // The widest stroke an SVG element paints: its own, and a use's referenced element's and that element's descendants'.
  const strokeOf = (el) => {
    let widest = strokeWidth(el);
    if (el instanceof SVGUseElement) {
      const link = el.href.baseVal;
      const named = link.includes('#') ? document.getElementById(link.slice(link.indexOf('#') + 1)) : null;
      for (const part of named ? [named, ...named.querySelectorAll('*')] : []) {
        widest = Math.max(widest, strokeWidth(part));
      }
    }
    return widest;
  };
  // An element's box in the viewport, an SVG element's grown on every side by half its widest stroke.
  const paintBox = (el) => {
    const r = el.getBoundingClientRect();
    let grow = 0;
    if (el instanceof SVGGraphicsElement) {
      const m = el.getScreenCTM();
      grow = strokeOf(el) / 2 * (m ? Math.max(Math.hypot(m.a, m.b), Math.hypot(m.c, m.d)) : 1);
    }
    return { left: r.left - grow, top: r.top - grow, right: r.right + grow, bottom: r.bottom + grow };
  };
  // Whether a static box is the containing block of a fixed or absolute descendant.
  const holds = (style) => {
    const none = (value) => value === 'none' || value === '';
    return !none(style.transform) || !none(style.translate) || !none(style.rotate) || !none(style.scale) || !none(style.perspective)
      || !none(style.filter) || !none(style.backdropFilter) || style.transformStyle === 'preserve-3d'
      || !none(style.offsetPath) || /\b(paint|layout|strict|content)\b/.test(style.contain)
      || style.willChange.split(/[\s,]+/).some((name) => ['transform', 'translate', 'rotate', 'scale', 'perspective',
        'filter', 'backdrop-filter', 'contain', 'offset-path'].includes(name))
      || style.contentVisibility === 'auto' || style.contentVisibility === 'hidden';
  };
  // Whether an element, or any of its descendants, shows in the viewport, past every box that really clips it.
  const shows = () => {
    const targets = new Set(held.matched.map((a) => a.effect && a.effect.target).filter(Boolean));
    const shown = (el) => {
      const r = paintBox(el);
      let left = Math.max(r.left, 0);
      let top = Math.max(r.top, 0);
      let right = Math.min(r.right, window.innerWidth);
      let bottom = Math.min(r.bottom, window.innerHeight);
      let escape = getComputedStyle(el).position;
      for (let up = el.parentElement; up && up !== document.body && up !== document.documentElement; up = up.parentElement) {
        const style = getComputedStyle(up);
        if (style.display === 'contents') { continue; }
        if (style.display === 'inline' && !(up instanceof SVGElement)) {
          // Chrome lets a filter or backdrop filter, or a will-change naming one, make an inline box hold a fixed or
          // absolute descendant, though it ignores the other signals of `holds` on one. A will-change naming position
          // holds an absolute one, as a position other than static does.
          const filtered = (value) => value !== 'none' && value !== '';
          const willChange = style.willChange.split(/[\s,]+/);
          const lifts = filtered(style.filter) || filtered(style.backdropFilter)
            || willChange.some((name) => name === 'filter' || name === 'backdrop-filter');
          const placed = style.position !== 'static' || willChange.includes('position');
          if (((escape === 'fixed' || escape === 'absolute') && lifts) || (escape !== 'fixed' && placed)) {
            escape = style.position;
          }
          continue;
        }
        if (escape === 'fixed' && !holds(style)) { continue; }
        if (escape === 'absolute' && style.position === 'static' && !holds(style)) { continue; }
        if (style.overflowX !== 'visible' || style.overflowY !== 'visible' || /\b(paint|strict|content)\b/.test(style.contain)) {
          const box = up.getBoundingClientRect();
          left = Math.max(left, box.left);
          top = Math.max(top, box.top);
          right = Math.min(right, box.right);
          bottom = Math.min(bottom, box.bottom);
        }
        escape = style.position;
      }
      return right > left && bottom > top;
    };
    for (const target of targets) {
      if ([target, ...target.querySelectorAll('*')].some(shown)) { return true; }
    }
    return false;
  };
  window.__ffhCapture = {
    frames,
    settle() {
      for (const a of document.getAnimations()) {
        if (!a.effect) { continue; }
        if (scrolled(a)) { rest(a); } else if (finite(a)) { a.finish(); } else { a.pause(); a.currentTime = 0; }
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
          scrolled: scrolled(a),
        };
      });
    },
    prepare() {
      for (const a of held.all) { if (!scrolled(a)) { a.pause(); } }
      for (const a of held.all) {
        if (held.matched.includes(a) || !a.effect) { continue; }
        if (scrolled(a)) { rest(a); } else if (finite(a)) { a.finish(); } else { a.currentTime = 0; }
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
    // What a scroll-driven motion's matches say of their ranges, each with its scroller on screen.
    measure() {
      return held.matched.map((a) => {
        const timeline = a.timeline;
        centre(timeline.source);
        const timing = a.effect ? a.effect.getTiming() : null;
        // An infinite count leaves no length, whatever end time the browser gives it.
        const endless = !timing || timing.iterations === Infinity;
        return {
          delayed: !!timing && (timing.delay !== 0 || timing.endDelay !== 0),
          range: [rangeEnd(a.rangeStart, 0), rangeEnd(a.rangeEnd, 100)],
          view: timeline instanceof ViewTimeline,
          offsets: offsets(timeline),
          inset: insetOf(timeline),
          max: maximum(timeline),
          time: timeline.currentTime === null ? null : percent(timeline.currentTime),
          start: a.startTime === null ? null : percent(a.startTime),
          length: endless ? 0 : percent(a.effect.getComputedTiming().endTime),
        };
      });
    },
    // Makes ready to scroll the chosen match's scroller: on screen, free of snapping, the timed animations held.
    take(index) {
      held.chosen = held.matched[index];
      const timeline = held.chosen.timeline;
      const source = timeline.source;
      centre(source);
      (viewport(source) ? document.documentElement : source).style.setProperty('scroll-snap-type', 'none', 'important');
      held.side = axisOf(timeline) === 'x' ? 'left' : 'top';
      // A scroller that counts back from its start edge takes a negative offset; any other stays at 0.
      source.scrollTo({ [held.side]: -1e7, behavior: 'instant' });
      held.sign = (held.side === 'left' ? source.scrollLeft : source.scrollTop) < 0 ? -1 : 1;
      held.timed = new Set();
      holdTimed();
      return true;
    },
    // Scrolls to a distance from the start edge, then says where the timeline and the page stand.
    async go(position) {
      const timeline = held.chosen.timeline;
      timeline.source.scrollTo({ [held.side]: held.sign * position, behavior: 'instant' });
      await frames();
      holdTimed();
      await frames();
      return {
        time: timeline.currentTime === null ? null : percent(timeline.currentTime),
        x: window.scrollX,
        y: window.scrollY,
        shows: shows(),
      };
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
    "zoom", "-webkit-text-stroke-width", "-webkit-text-stroke-color", "stroke-width", "stroke-opacity", "mask-image",
    "mix-blend-mode", "margin-top", "margin-left", "left", "right", "text-indent", "letter-spacing", "word-spacing",
    "text-transform", "font-variant-caps", "page", "break-before", "break-after", "break-inside", "text-align",
    "line-height", "orphans", "widows", "box-decoration-break", "-webkit-box-decoration-break", "z-index", "backdrop-filter",
)
# Boxes a page break moves whole.
REPLACED = ("img", "video", "canvas", "iframe", "object", "embed", "input", "select", "textarea", "svg")
# What a form control's placeholder is painted in, which its element's styles do not say.
PLACEHOLDER_STYLES = (
    "font-family", "font-size", "font-weight", "font-style", "letter-spacing", "word-spacing", "text-transform",
    "font-variant-caps", "text-indent", "opacity", "-webkit-text-fill-color", "-webkit-text-stroke-width",
    "-webkit-text-stroke-color",
)
FORCED_BREAKS = ("page", "left", "right", "recto", "verso", "always")
KINDS = ("overflow", "clipped", "overlapped", "contrast")
TILE_HEIGHT = 2048
LAYOUT_NOISE = 1 / 128  # less than the 1/64 px Chrome lays out in
MEASURE_BATCH = 2000

# Ascent and descent of each line's font and of its own ink, and its advance width, in the type it is painted in.
MEASURE_TEXT = r"""
((pairs) => {
  const context = document.createElement("canvas").getContext("2d");
  return pairs.map(([font, text, letters, words, caps, transform]) => {
    context.font = font;
    context.letterSpacing = letters === "normal" ? "0px" : letters;
    context.wordSpacing = words === "normal" ? "0px" : words;
    context.fontVariantCaps = caps;
    const shown = transform === "uppercase" ? text.toUpperCase() : transform === "lowercase" ? text.toLowerCase()
      : transform === "capitalize" ? text.replace(/(^|\s)(\S)/g, (all, space, first) => space + first.toUpperCase()) : text;
    const m = context.measureText(shown);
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
  // The canvas check hands in each closed shadow root of the document; the defect check hands in none.
  const roots = [document, ...(window.__ffhClosed || [])];
  delete window.__ffhClosed;
  const slots = new Map();  // each node a slot takes, and that slot, which `assignedSlot` hides for a closed root
  const textClipped = [];  // elements with a background clipped to text, and which of their parts have one
  const bare = [];  // form controls that show no text of their own
  const tagged = [];  // the marks put on elements, so that all of them can be taken away
  for (const root of roots) {
    for (const element of root.querySelectorAll("*")) {
      if (element.shadowRoot) roots.push(element.shadowRoot);
      if (element instanceof HTMLSlotElement) for (const node of element.assignedNodes()) slots.set(node, element);
      const parts = ["self", "before", "after", "first-letter", "first-line"].filter((part) =>
        getComputedStyle(element, part === "self" ? null : "::" + part).backgroundClip.includes("text"));
      if (parts.length) textClipped.push([element, parts.join(" ")]);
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
    roots,  // the document, each open shadow root, and each closed one handed in
    slots,
    drawn: new Map(),  // for the canvas check: each `use`, and the `id` of what the browser drew for it
    async mode(css, mark) {
      for (const [element, parts] of textClipped) {
        if (mark) element.setAttribute("data-ffh-clip", parts); else element.removeAttribute("data-ffh-clip");
      }
      paint.replaceSync(css);
      return frames();
    },
    tag(element, name, token) {
      tagged.push([element, name]);
      element.setAttribute(name, `${element.getAttribute(name) || ""} ${token}`.trim());
    },
    untag(name) {
      for (const [element, marked] of tagged) if (marked === name) element.removeAttribute(name);
    },
    async done() {
      for (const element of bare) element.removeAttribute("data-ffh-bare");
      for (const [element, name] of tagged) element.removeAttribute(name);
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
# A selector for one element alone, among the document's style sheets or those of its shadow root.
SELECTOR_OF = r"""
  const selectorOf = (element) => {
    const root = element.getRootNode();
    const steps = [];
    const nth = (one, among) => `*:nth-child(${[...among].indexOf(one) + 1})`;
    let at = element;
    for (; at.parentElement; at = at.parentElement) steps.unshift(nth(at, at.parentElement.children));
    steps.unshift(root === document ? ":root" : `:host > ${nth(at, root.children)}`);
    return steps.join(" > ");
  };
"""
# The declarations a measurement sets and takes back, in the document or one of its shadow roots, which hold however the
# page declares their properties. Each goes into a sheet the root adopts; where a computed value shows that it lost there,
# into the element's `style` attribute, or, for a pseudo-element of the document, into a layer that a `style` element put
# first in `head` places before every other. An `!important` in a shadow root's own rules may still win.
OVERRIDES = r"""
  const overrides = (root, sure) => {
    const adopted = [...root.adoptedStyleSheets];
    const sheets = [];
    const undone = [];
    let first = null;  // the `style` element in `head`, while it is there
    const use = () => { root.adoptedStyleSheets = [...adopted, ...sheets]; };
    const ruled = (selector, declared) =>
      `${selector}{${declared.map(([name, value]) => `${name}:${value}!important`).join(";")}}`;
    // Gives each [element, part, declarations] its declarations; `holds` tells from a computed value whether one did.
    const set = (rules, holds) => {
      const sheet = new CSSStyleSheet();
      const styled = [];  // each element whose `style` attribute changes, with the text it had
      let added = false;
      sheets.push(sheet);  // listed before anything can throw, so that undoing takes this one and no other
      undone.push(() => {
        for (const [element, text] of styled) {
          element.getAttribute("style");  // unless it was read, removing it leaves `style=""` behind
          element.removeAttribute("style");
          if (text !== null) element.setAttribute("style", text);
        }
        if (added) { first.remove(); first = null; }
        sheets.splice(sheets.indexOf(sheet), 1);
        use();
      });
      const targets = rules.map(([element, part, declared]) =>
        [element, part, Object.entries(declared), selectorOf(element) + sure + part]);
      const text = targets.map(([, , declared, selector]) => ruled(selector, declared)).join("");
      sheet.replaceSync(text);
      use();
      const layered = [];
      for (const [element, part, declared, selector] of targets) {
        const style = getComputedStyle(element, part || null);
        const lost = declared.filter(([name]) => !holds(style.getPropertyValue(name), name));
        if (!lost.length) continue;
        if (!part) {
          styled.push([element, element.getAttribute("style")]);
          for (const [name, value] of lost) element.style.setProperty(name, value, "important");
        } else if (root === document) layered.push(ruled(selector, lost));
      }
      if (!layered.length || !document.head) return;
      if (!first) {
        first = document.createElement("style");
        first.textContent = "@layer ffh-first;";
        document.head.prepend(first);
        added = true;
      }
      sheet.replaceSync(`${text}@layer ffh-first{${layered.join("")}}`);
    };
    return {
      set,
      // No transition starts on these while what is set after this changes.
      still(targets) {
        const none = { "transition-duration": "0s", "transition-delay": "0s" };
        set(targets.map(([element, part]) => [element, part, none]),
            (value) => value.split(",").every((time) => !parseFloat(time)));
      },
      back() {
        while (undone.length) {
          undone.pop()();
          document.documentElement.getBoundingClientRect();  // taken in before the next goes, so no transition starts
        }
      },
    };
  };
"""
# Moves a sticky box's own offsets by `travel` px, which rests it where its list scrolled that far up would: a scroll
# moves the edges it sticks within by as much. No scroll position changes, and `__ffhBack` undoes it.
SHIFT_STICKY = r"""
function (sure, part, travel) {""" + SELECTOR_OF + OVERRIDES + r"""
  const held = overrides(this.getRootNode(), sure);
  window.__ffhBack = () => held.back();
  held.still([[this, part]]);
  const style = getComputedStyle(this, part || null);
  const was = { top: style.top, bottom: style.bottom };
  const offsets = [["top", travel], ["bottom", -travel]].filter(([side]) => was[side] !== "auto")
    .map(([side, by]) => [side, `calc(${was[side]} + ${by}px)`]);
  held.set([[this, part, Object.fromEntries(offsets)]], (value, side) => value !== was[side]);
}
"""
# The bottom margins that end the document's flow, for which Chrome prints no further page: those of the last box in each
# block box's flow, down from the root, but not those a box holds, which a table, flex, or grid box does, and one with
# bottom padding or a border. `__ffhCut` takes them away, so that the height can be read with and without them, all else
# counting as Chrome counts it, and `__ffhBack` leaves the page as it was.
FLOW_END = r"""
((sure) => {""" + SELECTOR_OF + OVERRIDES + r"""
  const block = /^(block|flow-root|list-item)$/;
  const boxed = /^(block|flow-root|list-item|table|flex|grid)$/;
  const inFlow = (style) => style.display !== "none" && style.position !== "absolute" && style.position !== "fixed"
    && style.float === "none";
  // The last box in the element's flow, as an element or one of its pseudo-elements: none where a line ends it.
  const lastIn = (element) => {
    const generated = (part) => {
      const style = getComputedStyle(element, part);
      if (style.content === "none" || style.content === "normal" || !inFlow(style)) return undefined;
      return boxed.test(style.display) ? [element, part] : null;
    };
    const after = generated("::after");
    if (after !== undefined) return after;
    for (const node of [...element.childNodes].reverse()) {
      if (node.nodeType === Node.TEXT_NODE && node.textContent.trim()) return null;
      if (node.nodeType !== Node.ELEMENT_NODE) continue;
      const style = getComputedStyle(node);
      if (!inFlow(style)) continue;
      if (style.display === "contents") return lastIn(node);
      return boxed.test(style.display) ? [node, ""] : null;
    }
    return generated("::before") || null;
  };
  // Whether the last margin in a box passes out of it, to end the flow where the box does.
  const open = (element) => {
    const style = getComputedStyle(element);
    return block.test(style.display) && !parseFloat(style.paddingBottom) && !parseFloat(style.borderBottomWidth);
  };
  const chain = [[document.documentElement, ""]];
  for (let [at, part] = chain[0]; !part && !at.shadowRoot && open(at);) {
    const found = lastIn(at);
    if (!found) break;
    chain.push(found);
    [at, part] = found;
  }
  const held = overrides(document, sure);
  const scrolled = chain.map(([element]) => [element, element.scrollTop]);
  const [across, down] = [scrollX, scrollY];
  window.__ffhBack = () => {
    held.back();
    for (const [element, top] of scrolled) if (element.scrollTop !== top) element.scrollTop = top;
    if (scrollX !== across || scrollY !== down) scrollTo(across, down);
  };
  window.__ffhCut = () => held.set(chain.map(([element, part]) => [element, part, { "margin-bottom": "0px" }]),
                                   (value) => value === "0px");
  held.still(chain);
})
"""


def probe_rule(declarations: str, *suffixes: str) -> str:
    return ",".join(f"*{SURE}{suffix}" for suffix in suffixes or ("", "::before", "::after")) + "{" + declarations + "}"


def important(declarations: str) -> str:
    return "".join(f"{declaration}!important;" for declaration in declarations.split(";"))


def svg_text_rule(declarations: str) -> str:
    return ",".join(f"svg {name}{SURE}" for name in ("text", "tspan", "textPath")) + "{" + declarations + "}"


def marked_rule(name: str, token: str, declarations: str, *suffixes: str) -> str:
    """A rule for the elements the probe marked `token` under `data-ffh-<name>`."""
    chosen = f'[data-ffh-{name}~="{token}"]{SURE}'
    return ",".join(chosen + suffix for suffix in suffixes or ("",)) + "{" + important(declarations) + "}"


def plain_text(colour: str, stroke: str) -> str:
    """Rules that paint every glyph in one colour, without its shadow or decoration."""
    fill = important(f"-webkit-text-fill-color:{colour};-webkit-text-stroke:{stroke};text-shadow:none;text-decoration-color:transparent")
    return (probe_rule(fill, "", "::before", "::after", "::placeholder")
            + probe_rule(important(f"color:{colour}"), "::marker", "::placeholder"))


def thick_text(colour: str) -> str:
    """Every glyph thickened, so that each pixel of its ink is fully covered and none is an antialiased edge."""
    return plain_text(colour, f"3px {colour}") + svg_text_rule(important(
        f"fill:{colour};stroke:{colour};stroke-width:3px;vector-effect:non-scaling-stroke;fill-opacity:1;stroke-opacity:1"))


NO_GLYPH = "-webkit-text-fill-color:transparent;-webkit-text-stroke:0 transparent;text-shadow:none;text-decoration-color:transparent"
# Text and parked boxes that no reader sees are left out of every render. A shown box inside a parked one stays.
HIDE_CSS = (
    marked_rule("hide", "text", NO_GLYPH, "", "::first-letter", "::first-line")
    + marked_rule("hide", "text", "color:transparent;" + NO_GLYPH, "::marker", "::placeholder")
    + marked_rule("hide", "text", "fill:transparent;stroke:transparent", ":is(svg *)")
    + "".join(marked_rule("hide", part, "color:transparent;" + NO_GLYPH, f"::{part}") for part in ("before", "after", "marker"))
    + "".join(marked_rule("hide", f"box{suffix}", "visibility:hidden", pseudo)
              for suffix, pseudo in (("", ""), ("-before", "::before"), ("-after", "::after"), ("-marker", "::marker")))
    + ':where([data-ffh-hide~="show"]){visibility:visible!important}')
HOLD_CSS = probe_rule(important("transition:none;caret-color:transparent"), "", "::before", "::after", "::marker", "::placeholder")
# The ground without the text.
GROUND_CSS = (plain_text("transparent", "0 transparent")
              + svg_text_rule(important("fill:transparent;stroke:transparent"))
              + "".join(marked_rule("clip", part, "background-image:none;background-color:transparent", pseudo)
                        for part, pseudo in (("self", ""), ("before", "::before"), ("after", "::after"),
                                             ("first-letter", "::first-letter"), ("first-line", "::first-line"))))
# A form control given another background or border loses its native look and can change size, so these are left alone.
UNPAINTED = ":not(button,input,select,textarea)"
# Undoes what fades a text, to find its glyphs. Each value leaves boxes and stacking where the effect put them.
FADE_CSS = ("".join(
    marked_rule("fade", kind + suffix, rule, pseudo)
    for kind, rule in (("opacity", "opacity:.999"), ("filter", "filter:opacity(1)"),
                       ("mask", "mask-image:linear-gradient(#000,#000);mask-mode:alpha;mask-size:auto;mask-repeat:repeat"),
                       ("blend", "mix-blend-mode:normal;isolation:isolate"))
    for suffix, pseudo in (("", ""), ("-before", "::before"), ("-after", "::after")))
    + marked_rule("fade", "opacity-placeholder", "opacity:1", "::placeholder"))
# A box that blurs what lies behind it would leave no ink to find. Each such box and pseudo-element, marked `sharp`, gets a
# filter that changes nothing, so that it still holds and stacks what it did; no other box gets one, which would make it.
SHARP_CSS = "".join(marked_rule("sharp", part, "backdrop-filter:opacity(1)", "" if part == "self" else f"::{part}")
                    for part in ("self", "before", "after", "marker"))
# The parts of a marked element that carry a text of their own, and the selectors that paint each.
INK_PARTS = (("element", ("", "::first-letter", "::first-line")), ("before", ("::before",)), ("after", ("::after",)),
             ("marker", ("::marker",)), ("placeholder", ("::placeholder",)))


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


def one_ink_css(group: int, colour: str, outlines: list[str]) -> str:
    """Added to `ink_css`: only the texts tagged for this group show their ink, and no other form control paints over them.

    A text with a clear fill shows its stroke alone, at the width `outlines` names.
    """
    # The fill follows the colour, so that a list marker, which takes only a colour, is not left with its item's clear fill.
    rules = (probe_rule(important("color:transparent;-webkit-text-fill-color:currentcolor"),
                        "", "::before", "::after", "::marker", "::placeholder", "::first-letter", "::first-line")
             + f"svg a{SURE}{{{important('fill:transparent')}}}" + svg_text_rule(important("fill:transparent"))
             + ",".join(f"{name}{SURE}" for name in ("button", "input", "select", "textarea"))
             + f"{{{important('visibility:hidden')}}}")
    for part, suffixes in INK_PARTS:
        chosen = f'[data-ffh-ink~="{part}{group}"]{SURE}'
        rules += (f"{chosen}{{{important('visibility:visible')}}}"
                  + ",".join(chosen + suffix for suffix in suffixes) + f"{{{important(f'color:{colour};fill:{colour}')}}}")
        for width in outlines:
            hollow = f'{chosen}[data-ffh-hollow="{width}"]'
            stroke = (f"fill:transparent;stroke:{colour}" if width == "svg"
                      else f"-webkit-text-fill-color:transparent;-webkit-text-stroke:{width} {colour}")
            rules += ",".join(hollow + suffix for suffix in suffixes) + f"{{{important(stroke)}}}"
    return rules


def alone_css(group: int, colour: str) -> str:
    """The ground with only the texts tagged for this group on it, thickened, to read what each of them paints itself."""
    rules = GROUND_CSS
    for part, suffixes in INK_PARTS:
        chosen = f'[data-ffh-ink~="{part}{group}"]{SURE}'
        paint = f"-webkit-text-fill-color:{colour};-webkit-text-stroke:3px {colour}"
        if part in ("marker", "placeholder"):
            paint += f";color:{colour}"
        rules += ",".join(chosen + suffix for suffix in suffixes) + f"{{{important(paint)}}}"
        rules += f"{chosen}:is(svg *){{{important(f'fill:{colour};stroke:{colour};fill-opacity:1;stroke-opacity:1')}}}"
    return rules


def look_css(part: str, drawing: bool) -> str:
    """Rules that paint only the box of the element marked `look`, or of its pseudo-element `part`, on no ground of the
    page's, without what it holds save for a drawing."""
    alone = SURE + ":not(#ffh-d)"  # beats the rules that keep parts of a fixed box shown
    chosen = f"[data-ffh-look]{alone}" + (f"::{part}" if part else "")
    shown = f"{chosen},{chosen} *" if drawing else chosen
    rules = (",".join(f"*{alone}{suffix}" for suffix in ("", "::before", "::after", "::marker"))
             + f"{{{important('visibility:hidden')}}}"
             + f":is(html,body){alone}{{{important('background:transparent')}}}"
             + f"{shown}{{{important('visibility:visible')}}}")
    if drawing:
        return rules
    texts = chosen if part else ",".join(chosen + suffix for suffix in ("", "::first-letter", "::first-line"))
    rules += f"{texts}{{{important(NO_GLYPH)}}}"
    if not part:
        rules += f"{chosen}::marker,{chosen}::placeholder{{{important('color:transparent;' + NO_GLYPH)}}}"
    return rules


# Judge each line of one tile from its renders: its ink in black and in white, the page with its text black, white and
# taken away, and the page as it is. Say too of each pair of texts that meet whether their letters do, from the ink each
# paints alone. A faded line's ink and cover are found with its fading undone, its colours with it in place.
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
  const coverage = (black, white, at) => {
    let ink = 0;
    for (let c = 0; c < 3; c += 1) ink += (white[at + c] - black[at + c]) / 765;
    return ink;
  };
  // The pixels both texts paint must span more than 2 px both ways: a hairline touch is no overlap.
  const meets = tile.meets.map(({ box: [x0, y0, x1, y1], groups }) => {
    const width = x1 - x0, height = y1 - y0;
    const inks = groups.map((group) => [
      images[`ink${group}Black`].getImageData(x0, y0, width, height).data,
      images[`ink${group}White`].getImageData(x0, y0, width, height).data]);
    let left = width, top = height, right = 0, bottom = 0;
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const at = 4 * (y * width + x);
        if (!inks.every(([black, white]) => coverage(black, white, at) >= 0.5)) continue;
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
    const seen = line.faded ? [data.fullBlack, data.fullWhite] : [data.black, data.white];
    // A line that is not faded keeps the faint ink of another faded text out of its own.
    const ink = line.faded ? [data.inkFullBlack, data.inkFullWhite] : [data.inkBlack, data.inkWhite];
    const count = Math.max(1, Math.round(width / line.step));
    const stretches = Array.from({ length: count }, () => ({ ratios: [], covered: [] }));
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const at = 4 * (y * width + x);
        if (coverage(ink[0], ink[1], at) < (line.thin ? 0.95 : 0.5)) continue;
        const stretch = stretches[Math.min(count - 1, Math.floor(x * count / width))];
        let reach = 0;
        for (let c = 0; c < 3; c += 1) reach = Math.max(reach, Math.abs(seen[1][at + c] - seen[0][at + c]));
        // Ink of another text is not this line's: where it shows nothing, that of one painted below; where it shows, above.
        const px = x0 + x, py = y0 + y;
        const inside = (r) => px >= r[0] && px < r[2] && py >= r[1] && py < r[3];
        if (reach < 3) {
          if (!line.below.some(inside)) stretch.covered.push([px, py]);
          continue;
        }
        if (line.above.some(inside)) continue;
        if (!data.ground) {
          stretch.ratios.push(0);
          continue;
        }
        const ground = [data.ground[at], data.ground[at + 1], data.ground[at + 2]];
        const against = light(ground);
        // An outlined text reads by the better of its fill and its stroke.
        const ratios = [line.colour, line.stroke].filter((colour, index) => index === 0 || colour).map((colour) => {
          const painted = [0, 1, 2].map((c) => {
            if (!colour) return data.page[at + c];
            const opaque = data.black[at + c] + colour[c] / 255 * (data.white[at + c] - data.black[at + c]);
            return ground[c] + colour[3] * (opaque - ground[c]);
          });
          const a = light(painted);
          return (Math.max(a, against) + 0.05) / (Math.min(a, against) + 0.05);
        });
        stretch.ratios.push(Math.max(...ratios));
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
# Marks every element that lies in none of the fixed boxes `chosen`, shadow roots included.
TAG_OUTSIDE = r"""
((chosen) => {
  const held = new Set(chosen);
  const inside = (element) => {
    for (let at = element; at; at = at.assignedSlot || at.parentElement || at.getRootNode().host) {
      if ((at.getAttribute("data-ffh-fixed") || "").split(" ").some((token) => held.has(token))) return true;
    }
    return false;
  };
  const roots = [document];
  for (const root of roots) {
    for (const element of root.querySelectorAll("*")) {
      if (element.shadowRoot) roots.push(element.shadowRoot);
      if (!inside(element)) window.__ffhProbe.tag(element, "data-ffh-flow", "1");
    }
  }
})
"""
# From a picture of the fixed boxes alone, whose alpha is what they hide: null for a line that some offset leaves wholly
# free of them, else the number the page keeps it by until `CHOOSE_OFFSETS` has judged it. An offset is how far down the
# boxes are set against the line. A stretch is as in `ANALYSE_TILE`, and a line takes an offset where no stretch is
# hidden by more than a twentieth of full opacity above the most hidden one where that one is hidden least. What is
# hidden is worked out from the picture each time it is asked for: a tall screen makes too many offsets to keep.
FIND_HIDDEN = r"""
(async (asked) => {
  const bytes = Uint8Array.from(atob(asked.picture), (character) => character.charCodeAt(0));
  const bitmap = await createImageBitmap(new Blob([bytes], { type: "image/png" }), { colorSpaceConversion: "none" });
  const canvas = document.createElement("canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.drawImage(bitmap, 0, 0);
  const across = bitmap.width, down = bitmap.height, wide = across + 1;
  const data = context.getImageData(0, 0, across, down).data;
  const sums = new Float64Array(wide * (down + 1));  // the alpha above and to the left of each corner
  for (let y = 0; y < down; y += 1) {
    let row = 0;
    for (let x = 0; x < across; x += 1) {
      row += data[4 * (y * across + x) + 3];
      sums[(y + 1) * wide + x + 1] = sums[y * wide + x + 1] + row;
    }
  }
  const over = (x0, y0, x1, y1) => sums[y1 * wide + x1] - sums[y0 * wide + x1] - sums[y1 * wide + x0] + sums[y0 * wide + x0];
  const kept = window.__ffhHidden || (window.__ffhHidden = []);
  return asked.lines.map(({ box: [x0, y0, x1, y1], step, span: [first, last] }) => {
    const width = x1 - x0;
    const count = Math.max(1, Math.round(width / step));
    let most = 0, all = 0;  // what is hidden at the offset last measured
    const measure = (offset) => {
      const top = Math.max(0, y0 - offset), bottom = Math.min(down, y1 - offset);
      most = 0;
      all = 0;
      for (let at = 0; at < count; at += 1) {
        const left = Math.max(0, x0 + Math.ceil(at * width / count));
        const right = Math.min(across, x0 + Math.ceil((at + 1) * width / count));
        if (right <= left || bottom <= top) continue;
        const sum = over(left, top, right, bottom);
        all += sum;
        most = Math.max(most, sum / (255 * (right - left) * (bottom - top)));
      }
    };
    let least = Infinity;
    for (let offset = first; offset <= last; offset += 1) {
      measure(offset);
      if (!all) return null;
      least = Math.min(least, most);
    }
    // All that is hidden at an offset the line takes, and 0 at any other.
    const taken = (offset) => {
      if (offset < first || offset > last) return 0;
      measure(offset);
      return most <= least + 0.05 ? all : 0;
    };
    let from = first, to = last;
    while (!taken(from)) from += 1;
    while (!taken(to)) to -= 1;
    return kept.push({ taken, from, to }) - 1;
  });
})
"""
# The offsets to judge each group of lines at, each with the lines it serves. The line that runs out of offsets first
# leads: of its offsets, one that most other waiting lines take too, and of those one that hides the least of them all.
CHOOSE_OFFSETS = r"""
((groups) => groups.map((group) => {
  const kept = window.__ffhHidden;
  const rounds = [];
  let waiting = group;
  while (waiting.length) {
    const lead = kept[waiting.reduce((one, other) => kept[other].to < kept[one].to ? other : one)];
    let lines = 0, hidden = 0, alike = [];
    for (let offset = lead.from; offset <= lead.to; offset += 1) {
      if (!lead.taken(offset)) continue;
      let taking = 0, sum = 0;
      for (const index of waiting) {
        const all = kept[index].taken(offset);
        if (all) {
          taking += 1;
          sum += all;
        }
      }
      if (taking > lines || taking === lines && sum < hidden) {
        [lines, hidden, alike] = [taking, sum, [offset]];
      } else if (taking === lines && sum === hidden) {
        alike.push(offset);
      }
    }
    const offset = alike[Math.floor(alike.length / 2)];  // the middle one, clear of the boxes' edges
    rounds.push([offset, waiting.filter((index) => kept[index].taken(offset))]);
    waiting = waiting.filter((index) => !kept[index].taken(offset));
  }
  return rounds;
}))
"""
# How far apart two pictures of one area are at each point, in the channel where they differ most.
LOOK_AT = r"""
(async (asked) => {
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
  const black = await read(asked.black), white = await read(asked.white);
  return asked.points.map(([x, y]) => {
    const under = black.getImageData(x, y, 1, 1).data, over = white.getImageData(x, y, 1, 1).data;
    return Math.max(...[0, 1, 2].map((c) => Math.abs(over[c] - under[c])));
  });
})
"""
# The area of each kind of page the document prints on: the page's size less its margins, cascaded from the @page rules
# per property, a named rule over `:first` and `:first` over a plain one. A file sheet the page may not read through the
# CSSOM is read again from its text.
PAGE_AREAS = r"""
((texts) => {
  const pages = [];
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
      if (rule instanceof CSSPageRule) pages.push(rule);
      else if (rule instanceof CSSImportRule) {
        if (applies(rule.media.mediaText)) fromSheet(rule.styleSheet, new URL(rule.href, base).href);
      }
      else if (rule instanceof CSSMediaRule) { if (applies(rule.media.mediaText)) walk(rule.cssRules, base); }
      else if (rule instanceof CSSSupportsRule) { if (CSS.supports(rule.conditionText)) walk(rule.cssRules, base); }
      else if (rule.cssRules) walk(rule.cssRules, base);
    }
  };
  for (const sheet of [...document.styleSheets, ...document.adoptedStyleSheets]) fromSheet(sheet, sheet.href || location.href);
  const px = (value, whole) => {
    if (!value || value === "auto") return 0;
    if (value.endsWith("%")) return parseFloat(value) * whole / 100;
    const ruler = document.createElement("div");
    ruler.style.cssText = "position:absolute;visibility:hidden;margin:0;padding:0;border:0;min-width:0;max-width:none";
    ruler.style.setProperty("width", value, "important");
    document.documentElement.appendChild(ruler);
    const width = ruler.getBoundingClientRect().width;
    ruler.remove();
    return width;
  };
  const sheets = {
    a5: ["148mm", "210mm"], a4: ["210mm", "297mm"], a3: ["297mm", "420mm"], b5: ["176mm", "250mm"], b4: ["250mm", "353mm"],
    "jis-b5": ["182mm", "257mm"], "jis-b4": ["257mm", "364mm"], letter: ["8.5in", "11in"], legal: ["8.5in", "14in"],
    ledger: ["11in", "17in"],
  };
  const area = (name, opening) => {
    const matches = [];
    pages.forEach((rule, order) => {
      let rank = -1;
      for (const selector of (rule.selectorText || "").split(",")) {
        const [named, ...pseudos] = selector.trim().split(":");
        if ((named.trim() && named.trim() !== name) || pseudos.some((one) => one.trim() !== "first" || !opening)) continue;
        rank = Math.max(rank, (named.trim() ? 2 : 0) + (pseudos.length ? 1 : 0));
      }
      if (rank >= 0) matches.push({ style: rule.style, rank, order });
    });
    const pick = (property) => {
      const found = matches.filter((one) => one.style.getPropertyValue(property));
      const weigh = (one) => (one.style.getPropertyPriority(property) ? 4 : 0) + one.rank;
      found.sort((a, b) => weigh(a) - weigh(b) || a.order - b.order);
      return found.length ? found[found.length - 1].style.getPropertyValue(property) : "";
    };
    const words = pick("size").toLowerCase().split(/\s+/).filter(Boolean);
    const lengths = words.filter((word) => /^[\d.]/.test(word));
    let width, height;
    if (lengths.length) {
      width = px(lengths[0]);
      height = px(lengths[1] || lengths[0]);
    } else {
      // A document that names no size prints on Letter.
      [width, height] = (sheets[words.find((word) => word in sheets)] || sheets.letter).map((value) => px(value));
      if (words.includes("landscape")) [width, height] = [height, width];
    }
    const margin = (side, whole) => px(pick("margin-" + side), whole);
    const tall = height - margin("top", height) - margin("bottom", height);
    // The area's size for layout, then where a page of it ends: its height rounded up from the 1/64 px Chrome uses.
    return [Math.max(1, Math.round(width - margin("left", width) - margin("right", width))), Math.max(1, Math.round(tall)),
            Math.max(1, Math.ceil(Math.round(tall * 64) / 64))];
  };
  const names = new Set();
  const roots = [document];
  for (const root of roots) {
    for (const element of root.querySelectorAll("*")) {
      if (element.shadowRoot) roots.push(element.shadowRoot);
      const name = getComputedStyle(element).page;
      if (name && name !== "auto") names.add(name);
    }
  }
  let first = "";
  for (let element = document.body; element; element = [...element.children].find((child) =>
      child.getClientRects().length && !["fixed", "absolute"].includes(getComputedStyle(child).position))) {
    const name = getComputedStyle(element).page;
    if (name && name !== "auto") first = name;
  }
  const named = { "": area("", false) };
  for (const name of names) named[name] = area(name, false);
  return { first: area(first, true), named };
})
"""


# The canvas check. A canvas is judged from screenshots alone: reading it from the page's own script wipes some drawings
# from what is captured next and is refused for others.
def art_rule(token: str, declarations: str) -> str:
    """A rule for the elements the check marked `token`; it beats the rule that hides every element."""
    return f'[data-ffh-art~="{token}"]{SURE}:not(#ffh-d){{{important(declarations)}}}'


# No transition starts while the check changes styles; `transition:none` would end those already running.
ART_HOLD_CSS = probe_rule(important("transition-duration:0s;transition-delay:0s"),
                          "", "::before", "::after", "::marker", "::placeholder")
# What could change a canvas's drawing, on it and on all around it, and what it becomes: nothing that changes it.
ART_EFFECTS = {"filter": "opacity(1)", "backdrop-filter": "opacity(1)", "mix-blend-mode": "normal", "mask-image": "none"}
# The effects set only where the element has one: each makes its element hold fixed boxes, so gaining or losing one
# would move a canvas.
ART_HELD = ("filter", "backdrop-filter")
# What CSS paints of an element's own: on the canvas's box, and on the boxes around it.
ART_DRESS = {"background-color": "transparent", "background-image": "none", "box-shadow": "none", "outline-color": "transparent",
             "border-top-color": "transparent", "border-right-color": "transparent", "border-bottom-color": "transparent",
             "border-left-color": "transparent", "border-image-source": "none", "text-shadow": "none",
             "-webkit-text-fill-color": "transparent", "-webkit-text-stroke-color": "transparent"}
# The canvas's bitmap moved out of its box.
ART_CLIP = art_rule("self", "overflow:clip;overflow-clip-margin:content-box")
ART_GONE_CSS = ART_CLIP + art_rule("object-position", "object-position:100000px 0")
# The canvas alone, on no ground.
ART_ALONE_CSS = (",".join(f"*:not([data-ffh-keep]){SURE}{part}" for part in ("", "::before", "::after", "::marker", "::backdrop"))
                 + "{visibility:hidden!important}"
                 + f":is(html,body){SURE},::backdrop{{background:transparent!important}}"
                 + ART_CLIP + art_rule("self", "visibility:visible") + art_rule("visibility", "visibility:visible")
                 + "".join(art_rule(name, f"{name}:{value}")
                           for name, value in {**ART_EFFECTS, **ART_DRESS, "fill": "none", "stroke": "none"}.items()))


def art_shape_css(width: float, height: float, position: str) -> str:
    """The canvas alone with a plain ground where its bitmap was, so without the bars `object-fit` leaves."""
    return (ART_ALONE_CSS + art_rule("object-position", "object-position:100000px 0")
            + art_rule("ground", "background-image:linear-gradient(#000,#000)")
            + art_rule("self", f"background-size:{width}px {height}px;background-position:{position};"
                               "background-repeat:no-repeat;background-origin:content-box;background-clip:content-box"))


# Mark a canvas and all around it with each property the check may change there: one that a transition is moving stays,
# since changing it would end the transition. An element whose visibility is moving is never hidden. An SVG element
# around the canvas is marked to stay visible, since nothing in a hidden `svg` is painted. What a `clipPath` is made of
# clips only while visible, so all of it keeps the visibility the page gave it: the `clipPath` is marked to stay visible
# where the page shows it, and its content, with what each `use` in it draws, is spared from the rule that hides every
# element. What a `use` draws is the element the browser drew a copy of for it, found again by the copy's `id` in the
# `use` element's own tree. Neither a `clipPath` nor a drawn element is looked into past an `image` or a
# `foreignObject`, and a drawn element that is one is not spared at all; what encloses the `clipPath` or the drawn
# element never matters. What is spared loses its fill and stroke, never its opacity, so none of it adds a colour and
# all of it still clips. Return the size `object-fit` gives the bitmap and where `object-position` puts it, in the
# canvas's own px.
ART_MARK = r"""
function (dress, effects, held) {
  // Read before the marks, which the rules of the last canvas's shots still answer to.
  const style = getComputedStyle(this), position = style.objectPosition, fit = style.objectFit;
  const across = this.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
  const down = this.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
  for (const a of document.getAnimations()) {
    if (a.transitionProperty === "visibility" && a.effect && a.effect.target) {
      window.__ffhProbe.tag(a.effect.target, "data-ffh-keep", "1");
    }
  }
  // Mark `at` with each name whose property no transition is moving, and with an effect only where it has one.
  const mark = (at, names) => {
    const moving = new Set(at.getAnimations().map((a) => a.transitionProperty));
    const styled = getComputedStyle(at);
    const marked = names.filter((name) => !moving.has(name === "ground" ? "background-image" : name)
      && (!held.includes(name) || styled.getPropertyValue(name) !== "none"));
    window.__ffhProbe.tag(at, "data-ffh-art", marked.join(" "));
  };
  for (let at = this, first = true; at; first = false) {
    const own = first ? ["self", "object-position", "ground"] : at instanceof SVGElement ? ["visibility"] : [];
    mark(at, [...own, ...dress, ...effects]);
    at = at.assignedSlot || window.__ffhProbe.slots.get(at) || at.parentElement || at.getRootNode().host;
  }
  const clips = window.__ffhProbe.roots.flatMap((root) => [...root.querySelectorAll("clipPath")]);
  for (const clip of clips) if (getComputedStyle(clip).visibility === "visible") mark(clip, ["visibility"]);
  const parts = new Set();
  // Add `one` and all in it to the parts, stopping at a picture.
  const take = (one) => {
    if (one.matches("image, foreignObject")) return;
    parts.add(one);
    for (const child of one.children) take(child);
  };
  for (const clip of clips) for (const child of clip.children) take(child);
  for (const part of parts) {  // a set's walk also reaches what is added to it on the way
    if (part instanceof SVGUseElement) {
      const id = window.__ffhProbe.drawn.get(part);
      const drawn = id && part.getRootNode().getElementById(id);
      if (drawn instanceof SVGElement) take(drawn);
    }
    window.__ffhProbe.tag(part, "data-ffh-keep", "1");
    mark(part, ["fill", "stroke", ...dress, ...effects]);
  }
  const contain = Math.min(across / this.width, down / this.height);
  const scale = { contain, cover: Math.max(across / this.width, down / this.height), none: 1,
                  "scale-down": Math.min(1, contain) }[fit];
  const size = scale === undefined ? [across, down] : [this.width * scale, this.height * scale];
  return [...size, position];
}
"""
# Up to two of the colours the canvas alone shows where its shape is whole, all clear pixels counting as one colour, or
# null where not one of its pixels shows. Pixels beside a partly covered one mix at the shape's edge, so those away from
# one are also told apart.
ART_COLOURS = r"""
(async (asked) => {
  const read = async (data) => {
    const bytes = Uint8Array.from(atob(data), (character) => character.charCodeAt(0));
    const bitmap = await createImageBitmap(new Blob([bytes], { type: "image/png" }), { colorSpaceConversion: "none" });
    const canvas = document.createElement("canvas");
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    context.drawImage(bitmap, 0, 0);
    return context.getImageData(0, 0, bitmap.width, bitmap.height);
  };
  const own = await read(asked.own), shape = await read(asked.shape);
  const { width, height } = shape;
  const alpha = (x, y) => shape.data[4 * (y * width + x) + 3];
  let full = 0;
  for (let at = 3; at < shape.data.length; at += 4) full = Math.max(full, shape.data[at]);
  if (!full) return null;
  const beside = (x, y) => {
    for (let v = Math.max(0, y - 1); v <= Math.min(height - 1, y + 1); v += 1) {
      for (let u = Math.max(0, x - 1); u <= Math.min(width - 1, x + 1); u += 1) {
        if (alpha(u, v) > 0 && alpha(u, v) < full) return true;
      }
    }
    return false;
  };
  const whole = new Set(), clear = new Set();
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      if (alpha(x, y) !== full) continue;
      const at = 4 * (y * width + x);
      const colour = own.data[at + 3] ? own.data.slice(at, at + 4).join() : "clear";
      if (whole.size < 2) whole.add(colour);
      if (clear.size < 2 && !beside(x, y)) clear.add(colour);
    }
  }
  return { whole: [...whole], clear: [...clear] };
})
"""


# What the page hears of its window's size while canvases are pictured: a picture can lay the page out at 1x1 and back,
# which can clear a canvas. A page hears of it within two frames of the picture.
HEAR_SIZES = r"""
(() => {
  if (!window.__ffhSizes) {
    window.__ffhSizes = [];
    addEventListener("resize", () => window.__ffhSizes.push([innerWidth, innerHeight]), true);
  }
  window.__ffhSizes.length = 0;
  return true;
})()
"""
HEARD_SIZES = ("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame("
               "() => done(window.__ffhSizes.splice(0)))))")


def pieces(box: tuple[int, int, int, int]) -> list[tuple[int, int, int, int]]:
    """`box` as x, y, width, and height, cut so that no side is longer than one picture may be."""
    left, top, right, bottom = box
    return [(x, y, min(MAX_IMAGE, right - x), min(MAX_IMAGE, bottom - y))
            for y in range(top, bottom, MAX_IMAGE) for x in range(left, right, MAX_IMAGE)]


def two_colours(found: list[dict[str, list[str]]]) -> bool:
    """Whether the pieces of a canvas hold two colours or more together; pixels beside a partly covered one count only
    where there are no others."""
    clear = {colour for piece in found for colour in piece["clear"]}
    return len(clear or {colour for piece in found for colour in piece["whole"]}) > 1


class CaptureError(Exception):
    """A launch or protocol failure that stops the run at once."""


class ProtocolReply(CaptureError):
    """The browser answered a DevTools call with an error."""


class NoReply(CaptureError):
    """The browser gave no answer to a DevTools call in time."""


class EntryProblem(Exception):
    """A problem with one spec entry; it skips that entry's remaining captures."""


class ArtRefused(EntryProblem):
    """A canvas an image is refused for; the image is made once more, from a fresh load, before the entry fails."""


SKIPPED_BOX = """function () {
    const sure = { opacityProperty: true, visibilityProperty: true };
    if (!this.checkVisibility(sure) || this.checkVisibility({ ...sure, contentVisibilityAuto: true })) return null;
    const box = this.getBoundingClientRect();
    return [box.left + scrollX, box.top + scrollY, box.right + scrollX, box.bottom + scrollY];
}"""


def canvas_names(found: list[tuple[int, str]] | set[tuple[int, str]]) -> str:
    """The names of canvases given with their places in the document, in that order and each once."""
    return ", ".join(dict.fromkeys(name for _, name in sorted(found)))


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
    blank: list[str] = field(default_factory=list)
    reduced_motion: bool = False


def number(value: float) -> int | float:
    rounded = round(value, 3)
    return int(rounded) if rounded == int(rounded) else rounded


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def canonical_range(ends: list[list[Any]], view: bool) -> str:
    """A scroll range as a Motion rule writes it: two ends, each named on a view timeline and bare on any other."""
    written: list[str] = []
    for name, percent, px in ends:
        percent, px = number(percent), number(px)
        if percent and px:
            offset = f"calc({percent}% {'-' if px < 0 else '+'} {abs(px)}px)"
        elif px:
            offset = f"{px}px"
        else:
            offset = f"{percent}%"
        written.append(f"{name} {offset}" if view else offset)
    return " ".join(written)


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
        for key in sorted(set(raw) - {"id", "page", "width", "height", "states", "motions", "pdf", "fold", "blank",
                                      "reduced_motion"}):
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
        blank = raw.get("blank", [])
        if not isinstance(blank, list) or not all(isinstance(item, str) and item for item in blank):
            problems.append(f"{label}.blank must be a list of canvas names")
            blank = []
        reduced_motion = raw.get("reduced_motion", False)
        if not isinstance(reduced_motion, bool):
            problems.append(f"{label}.reduced_motion must be true or false")
            reduced_motion = False
        if isinstance(ident, str) and page is not None and len(sizes) == 2:
            entries.append(Entry(ident, page, sizes["width"], sizes["height"], states, motions, pdf, fold, blank,
                                 reduced_motion))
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
        self.frame = ""  # the main frame
        self.world = 0  # the isolated world of the document it holds, where every script of capture's own runs
        self.helpers: str | None = None  # while a page loads, what a new world gets when the page has moved on its own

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
        self.frame = result["frameId"]
        self.enter_world()

    def enter_world(self) -> None:
        """Make the world for the current document: it shares the document with the page, and no name the page declares."""
        self.world = self.call("Page.createIsolatedWorld", {"frameId": self.frame})["executionContextId"]

    def script(self, params: dict[str, Any]) -> dict[str, Any]:
        """Run a script in capture's own world, once more in a new one when the page has moved itself to another document."""
        try:
            return self.call("Runtime.evaluate", {**params, "contextId": self.world})
        except ProtocolReply as exc:
            if WORLD_GONE not in str(exc):  # a script that started is never run again
                raise
        self.enter_world()
        if self.helpers is not None:
            self.call("Runtime.evaluate", {"expression": self.helpers, "contextId": self.world})
        return self.call("Runtime.evaluate", {**params, "contextId": self.world})

    def resolve(self, backend: int) -> str:
        """A handle on a node in capture's own world, where a function called on it runs too."""
        found = self.call("DOM.resolveNode", {"backendNodeId": backend, "executionContextId": self.world})
        handle: str = found["object"]["objectId"]
        return handle

    def evaluate(self, expression: str) -> Any:
        result = self.script({"expression": expression, "returnByValue": True, "awaitPromise": True})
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
                 "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                 # Without it most pictures beyond the viewport lay the page out at 1x1 and back.
                 "--run-all-compositor-stages-before-draw", "about:blank"],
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
Point = tuple[float, float]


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
    stacks: bool = False  # whether its box is a stacking context
    # Each run's text, box, paint order, style, text node, and where its last visible character ends in that node's text.
    runs: list[tuple[str, Box, int, dict[str, str], int, int]] = field(default_factory=list)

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
    source: int = 0  # the text node the line comes from
    control: str = ""
    quad: list[Point] | None = None  # the painted corners of a turned line's ink
    ink: Box = (0, 0, 0, 0)
    seen: Box | None = None
    size: float = 0
    colour: list[float] | None = None
    stroke: list[float] | None = None
    outline: str = ""  # the stroke width of a text whose fill is clear
    faded: bool = False
    end: int = 1  # where the line's last visible character ends in its text node's text


@dataclass(frozen=True)
class Frame:
    """Where an element's own coordinates, from the top left of its border box, lie on the painted page."""

    x: float
    y: float
    across: Point  # the painted movement of one px along the element's own x
    down: Point
    width: float
    height: float

    @property
    def turned(self) -> bool:
        return abs(self.across[1]) > 1e-4 or abs(self.down[0]) > 1e-4

    def corners(self, box: Box) -> list[Point]:
        """The painted corners of a box given in the element's own coordinates."""
        return [(self.x + x * self.across[0] + y * self.down[0], self.y + x * self.across[1] + y * self.down[1])
                for x, y in corners(box)]

    def local(self, points: list[Point]) -> Box:
        """The box around painted points in the element's own coordinates."""
        det = self.across[0] * self.down[1] - self.across[1] * self.down[0]
        if abs(det) < 1e-9:
            return (0, 0, 0, 0)
        return around([(((x - self.x) * self.down[1] - (y - self.y) * self.down[0]) / det,
                        ((y - self.y) * self.across[0] - (x - self.x) * self.across[1]) / det) for x, y in points])


@dataclass
class Fault:
    """One thing found wrong with one element, in a form that outlives the layout it was found in."""

    order: int
    kind: str
    detail: str
    path: str
    like: tuple[Any, ...]  # what two like elements share
    words: str
    clipper: str | None


@dataclass
class Areas:
    """The page areas of a document that prints on more than one, and what the first area's pass read for the others."""

    first: tuple[int, int]
    named: dict[str, tuple[int, int]]
    taken: dict[int, int] = field(default_factory=dict)  # for each text node, where its characters on page one end
    whole: set[int] = field(default_factory=set)  # the nodes that end on page one
    placed: dict[int, float] = field(default_factory=dict)  # for each fixed box, how far down the page it lies


@dataclass(frozen=True)
class Page:
    """One printed page, down the laid-out document."""

    top: float
    first: float  # where its own content starts, below any repeated head
    last: float  # where the next page's starts

    def holds(self, box: tuple[int, int, int, int]) -> bool:
        return self.first - 0.5 <= (box[1] + box[3]) / 2 < self.last - 0.5


@dataclass(frozen=True)
class Atom:
    """What a page break does not cut in two: a line, a picture, or a box that avoids a break inside it."""

    node: Node
    top: float
    bottom: float
    block: Node | None = None  # the block a line belongs to
    left_over: bool = False  # not on page one


def box_of(values: list[float]) -> Box:
    return (values[0], values[1], values[0] + values[2], values[1] + values[3]) if values else (0, 0, 0, 0)


def corners(box: Box) -> list[Point]:
    return [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])]


def around(points: list[Point]) -> Box:
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return (min(xs), min(ys), max(xs), max(ys))


def meet(one: Box, other: Box) -> Box | None:
    box = (max(one[0], other[0]), max(one[1], other[1]), min(one[2], other[2]), min(one[3], other[3]))
    return box if box[2] > box[0] and box[3] > box[1] else None


def lower(box: Box, by: float) -> Box:
    return (box[0], box[1] + by, box[2], box[3] + by)


def beyond(box: Box, side: str, edges: Box) -> bool:
    """Whether the box lies wholly past one edge. A box of no size counts by where it is."""
    left, top, right, bottom = edges
    if side == "left":
        return box[2] <= left and box[0] < left
    if side == "top":
        return box[3] <= top and box[1] < top
    return box[0] >= right if side == "right" else box[1] >= bottom


def pixels(value: str) -> float:
    found = re.match(r"-?[\d.]+", value)
    return float(found.group()) if found else 0


def split_outside(text: str, separator: str) -> list[str]:
    """The parts of a CSS value at a separator that lies outside every parenthesis."""
    parts, depth, current = [], 0, ""
    for character in text:
        depth += (character == "(") - (character == ")")
        if character == separator and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += character
    return [part.strip() for part in [*parts, current] if part.strip()]


def css_length(text: str, whole: float) -> float | None:
    """A computed length in px: px, a percentage of `whole`, or a calc() sum of them; None for anything else."""
    text = text.strip()
    if text.startswith(("calc(", "(")) and text.endswith(")"):
        total, sign = 0.0, 1
        for term in split_outside(text[text.index("(") + 1:-1], " "):
            if term in ("+", "-"):
                sign = -1 if term == "-" else 1
                continue
            value = css_length(term, whole)
            if value is None:
                return None
            total, sign = total + sign * value, 1
        return total
    found = re.fullmatch(r"(-?(?:\d+(?:\.\d*)?|\.\d+)(?:e-?\d+)?)(px|%)?", text)
    if not found:
        return None
    number_ = float(found.group(1))
    if found.group(2) == "%":
        return number_ * whole / 100
    return number_ if found.group(2) or number_ == 0 else None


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


def cloned(node: Node) -> bool:
    """Whether every page a box is cut over repeats its padding and border."""
    return bool(node.style and "clone" in (node.style["box-decoration-break"], node.style["-webkit-box-decoration-break"]))


def out_of_flow(node: Node) -> bool:
    return any(item.style and item.style["position"] in ("absolute", "fixed") for item in node.chain())


def opacity_of(node: Node) -> float:
    return math.prod(float(item.style["opacity"]) for item in node.chain() if item.style)


def undisplayed(node: Node) -> bool:
    """Whether none of the node shows: hidden, clear, under `display:none`, or in SVG drawn only where referred to."""
    # The layout snapshot lists SVG text under a `display:none` group.
    return (bool(node.style and node.style["visibility"] != "visible") or opacity_of(node) == 0
            or any(item.style and (item.style["display"] == "none"
                                   or re.search(r"opacity\(\s*0(\.0*)?%?\s*\)", item.style["filter"]))
                   or item.svg and item.tag in ("defs", "symbol", "clipPath", "mask", "marker", "pattern") for item in node.chain()))


def shape_box(node: Node, width: float, height: float) -> Box | None:
    """The box a clip-path or clip leaves of an element, in its own coordinates, or None when none can be told."""
    style = node.style
    if style is None:
        return None
    found = re.match(r"(inset|circle|ellipse|polygon)\((.*)\)", style["clip-path"])
    if found:
        kind, body = found.groups()
        if kind == "inset":
            sides = split_outside(body.split(" round ")[0], " ")
            top = sides[0]
            right = sides[1] if len(sides) > 1 else top
            bottom = sides[2] if len(sides) > 2 else top
            left = sides[3] if len(sides) > 3 else right
            t, r, b, lead = (css_length(top, height), css_length(right, width), css_length(bottom, height),
                             css_length(left, width))
            if t is None or r is None or b is None or lead is None:
                return None
            return (lead, t, width - r, height - b)
        if kind == "polygon":
            points = [pair for pair in (split_outside(part, " ") for part in split_outside(body, ",")) if len(pair) == 2]
            xs = [value for value in (css_length(x, width) for x, _ in points) if value is not None]
            ys = [value for value in (css_length(y, height) for _, y in points) if value is not None]
            if not points or len(xs) < len(points) or len(ys) < len(points):
                return None
            return (min(xs), min(ys), max(xs), max(ys))
        radii = body.split(" at ")[0].split()
        if radii and all(pixels(radius) == 0 and radius[0].isdigit() for radius in radii):
            return (0, 0, 0, 0)
        return None
    found = re.match(r"rect\((.*)\)", style["clip"])
    if found and style["position"] in ("absolute", "fixed"):
        edges = re.split(r"[,\s]+", found.group(1).strip())
        fallback = (0, width, height, 0)
        first, end, last, start = (fallback[n] if edge == "auto" else pixels(edge) for n, edge in enumerate(edges))
        return (start, first, end, last)
    return None


def indented_away(indent: tuple[bool, float, float, float], turned: bool, low: float, high: float, first: float,
                  last: float) -> bool:
    """Whether text from `low` to `high` lies wholly past a box's side because its indent carried its line's start there."""
    rtl, lead, painted, own = indent
    if rtl:
        low, high, first, last = -high, -low, -last, -first
    start, shift = (low, own) if turned else (low - lead, painted)
    past = low >= last - 0.5 and start >= last - 0.5 or high <= first + 0.5 and start < first - 0.5
    return past and first - 0.5 <= start - shift < last - 0.5


def css_name(value: str) -> str:
    escaped = re.sub(r"([^A-Za-z0-9_\u0080-\uffff-])", r"\\\1", value)
    return re.sub(r"^(-?)([0-9])", lambda found: f"{found.group(1)}\\3{found.group(2)} ", escaped)


class Layout:
    """The page as currently laid out: its nodes, its lines of text, and what is wrong with them.

    In print, `pages` holds the areas of a document that prints on more than one.
    """

    def __init__(self, page: Connection, width: int, height: int, printing: bool, pages: Areas | None = None,
                 end: int = 0) -> None:
        self.page = page
        self.width = width
        self.height = height
        self.end = end or height  # where a printed page of this area ends
        self.printing = printing
        self.pages = pages
        self.nodes: list[Node] = []
        self.lines: list[Line] = []
        self.hosts: dict[int, Node] = {}
        self.ids: dict[tuple[int, str], int] = {}
        self.by_backend: dict[int, Node] = {}
        self.text_owner: dict[int, Node] = {}
        self.frames: dict[Node, Frame] = {}
        self.fixed: dict[Node, Node | None] = {}
        self.found: list[tuple[str, Node, str, Node | None]] = []
        self.meeting: list[tuple[Line, Line, Box]] = []  # texts whose boxes meet, under then over, and where
        self.elsewhere: list[Line] = []  # text the renders show that prints on a page of another area
        self.new_boxes: list[Node] = []
        self.unpainted: set[Node] = set()  # elements none of whose text any reader sees
        self.parked_nodes: set[Node] = set()
        self.shown_inside: list[Node] = []  # what shows from inside a parked box
        self.vanished: set[Node] = set()  # text an effect fades to nothing, which nothing is printed over or under
        self.holding: set[Node] = set()  # what holds a text waiting off the page in a moved row
        self.readable: list[Line] = []  # every line a reader could see, whether or not the page's edges leave it
        self.sighted: dict[Node, bool] = {}  # whether any line in a box is in sight
        self.shifts: dict[tuple[Node, int], float] = {}  # how far a sticky box moves once its box is scrolled so far
        self.restore: Callable[[str, dict[str, Any]], None]  # undoes an emulation setting; `painted` gives it
        self.dented: set[Node] = set()  # what holds a text its indent carried out of sight
        self.block_runs: dict[Node, list[Box]] | None = None
        tree = page.call("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
        snapshot = page.call("DOMSnapshot.captureSnapshot",
                             {"computedStyles": list(DEFECT_STYLES), "includePaintOrder": True, "includeDOMRects": True})
        metrics = page.call("Page.getLayoutMetrics")
        size = metrics["cssContentSize"]
        self.content = (math.ceil(size["width"]), math.ceil(size["height"]))
        self.origin = float(size["x"])
        self.scrolled = (float(metrics["cssVisualViewport"]["pageX"]), float(metrics["cssVisualViewport"]["pageY"]))
        for child in tree.get("children", []):
            if child.get("nodeType") == 1:
                self.add(child, None, 0)
        self.attach(snapshot)
        self.read_root()
        # In print, where the last page ends.
        self.flow_end = self.lowest_room() if printing else float(self.content[1])
        self.breaks = self.page_breaks() if printing else []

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
        stacking = set(layout["stackingContexts"]["index"])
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
                    node.stacks = at in stacking
                    node.bounds = box_of(layout["bounds"][at])
                    node.client = tuple(layout["clientRects"][at] or (0, 0, 0, 0))
                    node.scroll = tuple(layout["scrollRects"][at] or (0, 0, 0, 0))
                continue
            style = style or node.style
            string = self.strings[text]
            if style is None:
                continue
            units = string.encode("utf-16-le", "surrogatepass")
            parts = [(units[start * 2:(start + length) * 2].decode("utf-16-le", "replace"), box, start)
                     for box, start, length in lines.get(at, [])]
            if node.svg:
                parts = [(string, box_of(layout["bounds"][at]), 0)]
            node.runs.extend((part, box, layout["paintOrders"][at], style, backend,
                              start + len(part.rstrip().encode("utf-16-le", "surrogatepass")) // 2)
                             for part, box, start in parts if part.strip())
        self.controls(nodes)

    def controls(self, nodes: dict[str, Any]) -> None:
        """The value or placeholder each form control shows, in the type it is painted in, in the control's content box."""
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
            style = {**node.style, **self.placeholder_style(node)} if placeholder else node.style
            left, top, width, height = node.client
            inner = (left + pixels(node.style["padding-left"]), top + pixels(node.style["padding-top"]),
                     left + width - pixels(node.style["padding-right"]), top + height - pixels(node.style["padding-bottom"]))
            frame = self.frame(node)
            quad = frame.corners(inner)
            box = around(quad)
            node.runs = [(value, box, node.paint, style, 0, 1)]
            node.words = [value]
            self.lines.append(Line(node, value, box, node.paint, style, control="placeholder" if placeholder else "value",
                                   quad=quad if frame.turned else None))

    def placeholder_style(self, node: Node) -> dict[str, str]:
        handle = self.page.resolve(node.backend)
        result: dict[str, str] = self.page.call("Runtime.callFunctionOn", {
            "objectId": handle, "returnByValue": True, "arguments": [{"value": list(PLACEHOLDER_STYLES)}],
            "functionDeclaration": "function (names) { const style = getComputedStyle(this, '::placeholder');"
                                   " return Object.fromEntries(names.map((name) => [name, style.getPropertyValue(name)])); }",
        })["result"]["value"]
        return result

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
        self.locked = bool(source and source.style and source.style["overflow-y"] in ("hidden", "clip"))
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

    def frame(self, node: Node) -> Frame:
        """Where the node's own coordinates lie once every transform and zoom on it and its ancestors has painted it."""
        found = self.frames.get(node)
        if found is not None:
            return found
        x0, y0, x1, y1 = node.bounds
        found = Frame(x0, y0, (1, 0), (0, 1), x1 - x0, y1 - y0)
        if any(item.style and (transformed(item.style) or item.style["zoom"] not in ("", "1")) for item in node.chain()):
            try:
                model = self.page.call("DOM.getBoxModel", {"backendNodeId": node.backend})["model"]
            except ProtocolReply:  # a node with no box of its own keeps the box the snapshot gave it
                model = {}
            width, height = model.get("width"), model.get("height")
            if width and height:
                points = list(zip(model["border"][::2], model["border"][1::2]))
                left, top = around(points)[:2]
                (ax, ay), (bx, by), _, (dx, dy) = points
                found = Frame(x0 + ax - left, y0 + ay - top, ((bx - ax) / width, (by - ay) / width),
                              ((dx - ax) / height, (dy - ay) / height), width, height)
        self.frames[node] = found
        return found

    def clips(self, node: Node) -> Iterator[tuple[Node, Box, str, str, Frame, Box]]:
        """Each box that clips the node, nearest first: where it paints, how it treats each axis, and its own edges."""
        waiting = ""
        for item in node.chain():
            style = item.style
            if style is None:
                continue
            if waiting and contains(style, waiting):
                waiting = ""
            if style["clip-path"] != "none" or style["clip"] != "auto":
                frame = self.frame(item)
                shape = shape_box(item, frame.width, frame.height)
                if shape is not None:
                    yield item, around(frame.corners(shape)), "hidden", "hidden", frame, shape
            if waiting:
                continue
            across, down = style["overflow-x"], style["overflow-y"]
            if re.search("paint|strict|content", style["contain"]):
                across = down = "clip"
            if ((across, down) != ("visible", "visible") and item not in self.propagated and style["display"] != "inline"
                    and not item.pseudo and (not item.svg or item.tag == "svg")):
                frame = self.frame(item)
                left, top, width, height = item.client
                inner = (left, top, left + width, top + height) if width or height else (0, 0, frame.width, frame.height)
                yield item, around(frame.corners(inner)), across, down, frame, inner
            if style["position"] in ("absolute", "fixed"):
                waiting = style["position"]

    def right(self) -> int:
        """The page's right edge: the viewport's, unless the page can be scrolled sideways past it."""
        return self.content[0] if self.wide and not self.printing else self.width

    def fixed_root(self, node: Node) -> Node | None:
        """The outermost box that holds the node to the viewport, where no scrolling moves it."""
        if node not in self.fixed:
            chain = [(item, item.style) for item in node.chain() if item.style]
            self.fixed[node] = next((chain[at][0] for at in reversed(range(len(chain))) if chain[at][1]["position"] == "fixed"
                                     and not any(contains(above, "fixed") for _, above in chain[at + 1:])), None)
        return self.fixed[node]

    def page_edges(self, node: Node) -> Box:
        """The edges past which the reader cannot take the node."""
        if self.fixed_root(node) is not None:
            return (0, 0, self.width, self.height)
        left = min(0.0, self.origin) if self.rtl and self.wide and not self.printing else 0
        return (left, 0, self.right(), self.content[1])

    def shift(self, node: Node) -> Point:
        """How far the node's own transform moves it on the painted page."""
        style = node.style
        assert style
        x = y = 0.0
        found = re.match(r"matrix(3d)?\(([^)]*)\)", style["transform"])
        if found:
            values = [float(part) for part in found.group(2).split(",")]
            x, y = (values[12], values[13]) if found.group(1) else (values[4], values[5])
        if style["translate"] != "none":
            frame = self.frame(node)
            parts = split_outside(style["translate"], " ")
            x += css_length(parts[0], frame.width) or 0
            y += (css_length(parts[1], frame.height) or 0) if len(parts) > 1 else 0
        size = self.unit(node)
        return x * size, y * size

    def unit(self, node: Node) -> float:
        """The painted size of one px of the node's own margin or translation, which its transform does not scale."""
        assert node.style
        return float(node.style["zoom"] or 1) * (self.scale(node.parent) if node.parent else 1)

    def carried(self, item: Node, side: str, edges: Box) -> bool:
        """Whether the box lies past this edge because its own transform, or a margin or offset to the left, took it there."""
        style = item.style
        assert style
        box = item.bounds
        dx, dy = self.shift(item)
        if (dx or dy) and not beyond((box[0] - dx, box[1] - dy, box[2] - dx, box[3] - dy), side, edges):
            return True
        if side != "left":
            return False
        back = min(0.0, pixels(style["margin-left"]))
        if style["position"] in ("relative", "sticky"):
            back += min(0.0, pixels(style["left"]) if style["left"] != "auto" else -pixels(style["right"]))
        back *= self.unit(item)
        return back < 0 and not beyond((box[0] - back, box[1], box[2] - back, box[3]), side, edges)

    def parked(self, node: Node, box: Box, text: bool = False) -> bool:
        """Whether the box is kept wholly past an edge of the page, as a closed drawer or an indented label is."""
        edges = self.page_edges(node)
        for side in ("left", "right", "bottom"):
            # What lies below the page of a fixed box prints on the next page.
            if not beyond(box, side, edges) or side == "bottom" and self.printing and self.fixed_root(node) is not None:
                continue
            if side == "left" and text and node.style and pixels(node.style["text-indent"]) < 0:
                return True
            if any(item.style and beyond(item.bounds, side, edges)
                   and (item.style["position"] in ("absolute", "fixed") or self.carried(item, side, edges)) for item in node.chain()):
                return True
        return False

    def moved_row(self, node: Node) -> bool:
        """Whether the node's transform only moves it, by zero included, as a slide track or a ticker rests."""
        style = node.style
        if style is None or node.svg and node.tag != "svg" or style["transform"] == style["translate"] == "none":
            return False
        found = re.match(r"matrix(3d)?\(([^)]*)\)", style["transform"])
        if found:
            values = [float(part) for part in found.group(2).split(",")]
            linear = values[:12] + values[15:] if found.group(1) else values[:4]
            still = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1) if found.group(1) else (1, 0, 0, 1)
            if any(abs(value - one) > 1e-4 for value, one in zip(linear, still)):
                return False
        if style["scale"] != "none" and any(float(part) != 1 for part in style["scale"].split()):
            return False
        if style["rotate"] != "none" and pixels(style["rotate"].split()[-1]) != 0:
            return False
        return not any(item.style and item.style["position"] in ("fixed", "sticky") for item in node.chain())

    def beside(self, item: Node, row: Node) -> bool:
        """Whether another box directly in the row lies beside the item."""
        left, top, right, bottom = item.bounds
        return any(other is not item and other.style and not undisplayed(other)
                   and other.bounds[2] > other.bounds[0] and other.bounds[1] < bottom and other.bounds[3] > top
                   and (other.bounds[0] >= right - 1 or other.bounds[2] <= left + 1)
                   for other in row.children)

    def row_of(self, item: Node) -> Node | None:
        """The moved row the box is an item of: the box lies directly in it, with another box of the row beside it."""
        row = next((above for above in item.chain() if above is not item and above.style), None)
        if item.style is None or row is None or not self.moved_row(row) or not self.beside(item, row):
            return None
        return row

    def in_sight(self, line: Line) -> bool:
        """Whether the line shows on the page at rest: no box, indent, or edge of the page hides all of it."""
        shown = self.reveal(line.node, line.ink, line.quad, text=True, waits=False)
        if not shown or not shown[0]:
            return False
        edges = self.page_edges(line.node)
        return not any(beyond(shown[0], side, edges) for side in ("left", "right", "top", "bottom"))

    def idle(self, item: Node, row: Node) -> bool:
        """Whether an item that reaches past the page's edge waits there: it shows none of its text, or it is a copy.

        A slide that peeks in shows none of its text, and a ticker repeats its group to loop. A card or a grid that
        shows part of its text lost the rest.
        """
        if item.bounds[2] - item.bounds[0] <= self.width + 0.5:
            if item not in self.sighted:
                self.sighted[item] = any(item in line.node.chain() and self.in_sight(line) for line in self.readable)
            if not self.sighted[item]:
                return True
        words = " ".join(item.words).split()
        return bool(words) and any(other is not item and other.style and not undisplayed(other)
                                   and " ".join(other.words).split() == words for other in row.children)

    def waiting(self, node: Node, box: Box) -> bool:
        """Whether a box wholly past a side of the page lies in an item of a moved row, waiting there to be moved in."""
        edges = self.page_edges(node)
        sides = [side for side in ("left", "right") if beyond(box, side, edges)]
        if not sides:
            return False
        for item in node.chain():
            row = self.row_of(item)
            if row is None:
                continue
            bounds = item.bounds
            for side in sides:
                if beyond(bounds, side, edges):
                    return True
                reaches = bounds[0] < edges[0] if side == "left" else bounds[2] > edges[2]
                if reaches and bounds[0] - 1 <= box[0] and box[2] <= bounds[2] + 1 and self.idle(item, row):
                    return True
        return False

    def holds_cut(self, box: Node, side: str, past: Callable[[Box], float]) -> bool:
        """Whether the box is, or holds, an item of a moved row that the page's edge cuts and that does not wait there."""
        for node in self.nodes:
            if (node.style is None or undisplayed(node) or box not in node.chain()
                    or beyond(node.bounds, side, self.page_edges(node))):
                continue
            shown = self.reveal(node, node.bounds, own=False)
            if shown and shown[0] and shown[1] is None and past(shown[0]) > 1:
                row = self.row_of(node)
                if row and not self.idle(node, row):
                    return True
        return False

    def indent_of(self, node: Node, box: Box) -> tuple[bool, float, float, float] | None:
        """What a `text-indent` did to the line `box` lies on, the first of its block, or None.

        Whether the block runs right to left, how far the line starts before the box, and how far the indent moved that
        start along the line, as painted and in the block's own px.
        """
        block = self.block(node)
        style = block.style
        if style is None or node.svg or node.tag in ("input", "textarea", "select") and not node.pseudo:
            return None
        width = block.client[2] - pixels(style["padding-left"]) - pixels(style["padding-right"])
        indent = css_length(style["text-indent"], width)
        if not indent:
            return None
        if self.block_runs is None:
            self.block_runs = {}
            for item in self.nodes:
                if item.runs and not item.svg and item.tag not in ("input", "textarea", "select"):
                    self.block_runs.setdefault(self.block(item), []).extend(run[1] for run in item.runs)
        runs = self.block_runs.get(block, [])
        middle = (box[1] + box[3]) / 2
        line = [run for run in runs if run[1] <= middle < run[3]]
        if not line or any(run[3] <= middle for run in runs):
            return None
        rtl = style["direction"] == "rtl"
        start, end = min(run[0] for run in line), max(run[2] for run in line)
        size = self.scale(block)
        # A line centred with room to spare moves by half its indent.
        half = "center" in style["text-align"] and (end - start) / size <= width - indent + 0.5
        move = indent / 2 if half else indent
        return rtl, end - box[2] if rtl else box[0] - start, move * size, move

    def reveal(self, node: Node, box: Box, quad: list[Point] | None = None, own: bool = True,
               text: bool = False, waits: bool = True, above: bool = False) -> tuple[Box | None, Node | None] | None:
        """What shows of a box and the box that cuts more than 1 px off it, or None when it is deliberately hidden.

        `quad` is the painted corners of a turned line's ink, `own` lets the node's own box clip it, `text` marks a
        line of text, and `waits` hides a line that waits off the page in a moved row. `above` keeps what lies less than
        a page over the top edge, which a fixed box prints on the page before. The nearest box that clips it decides
        first; the page's edges judge only what no box clips away.
        """
        edges = list(box)  # where scrolling can bring the box, to judge what cuts it
        showing: Box | None = box  # where it is painted with every scroller at rest
        cutter: Node | None = None
        gone = False
        indent = self.indent_of(node, box) if text else None
        for clipper, rect, across, down, frame, inner in self.clips(node):
            if clipper is node and not own:
                continue
            if rect[2] - rect[0] <= 1 or rect[3] - rect[1] <= 1:
                return None
            if showing:
                showing = meet(showing, (rect[0] if across != "visible" else showing[0], rect[1] if down != "visible" else showing[1],
                                         rect[2] if across != "visible" else showing[2], rect[3] if down != "visible" else showing[3]))
            turned = frame.turned  # a turned box is judged in its own frame, by the corners of what it holds
            target = frame.local(quad or corners(box)) if turned else (edges[0], edges[1], edges[2], edges[3])
            limits = inner if turned else rect
            for axis, (mode, step) in enumerate(((across, frame.across), (down, frame.down))):
                if mode == "visible":
                    continue
                low, high, first, last = target[axis], target[axis + 2], limits[axis], limits[axis + 2]
                if mode in ("auto", "scroll") and not self.printing:
                    if turned:
                        continue
                    # A scroller brings any of it into its box.
                    size = min(high - low, last - first)
                    low = min(max(low, first), last - size)
                    high = low + size
                else:
                    if axis == 0 and indent and indented_away(indent, turned, low, high, first, last):
                        self.dented.update(node.chain())
                        return None
                    if high <= first or low >= last:
                        side = (("left", "right"), ("top", "bottom"))[axis][0 if high <= first else 1]
                        if self.put_away(node, clipper, side, limits, frame if turned else None):
                            return None
                        gone = True
                    if cutter is None and max(first - low, high - last) * (math.hypot(*step) if turned else 1) > 1:
                        cutter = clipper
                    if turned:
                        continue
                    low, high = max(low, first), min(high, last)
                edges[axis], edges[axis + 2] = low, max(low, high)
        if not gone:
            reach = (edges[0], edges[1], edges[2], edges[3])
            if beyond(reach, "top", self.page_edges(node)) and not (above and reach[3] > -self.height):
                return None
            if text and waits and cutter is None and self.waiting(node, reach):
                self.holding.update(node.chain())
                return None
            if self.parked(node, reach, text):
                return None
        return showing, cutter

    def put_away(self, node: Node, clipper: Node, side: str, edges: Box, turned: Frame | None) -> bool:
        """Whether what lies wholly past an edge of the box that clips it was put there on purpose.

        Between the text and that box, the text's own element included, a transform did it, or an absolutely or fixed
        positioned box that lies wholly past the same edge. A column that shows and loses its last lines lost them.
        `turned` is the clipping box's frame where it stands on a slant, in which `edges` are given.
        """
        for item in node.chain():
            if item is clipper:
                break
            style = item.style
            if style is None:
                continue
            if transformed(style):
                return True
            if style["position"] in ("absolute", "fixed"):
                box = item.bounds
                if turned:
                    own = self.frame(item)
                    box = turned.local(own.corners((0, 0, own.width, own.height)))
                if beyond(box, side, edges):
                    return True
        return False

    def scale(self, node: Node) -> float:
        total = 1.0
        for item in node.chain():
            if not item.style:
                continue
            total *= float(item.style["zoom"] or 1)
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

    def page_name(self, node: Node | None) -> str:
        """The named page the node prints on, or an empty string."""
        items = node.chain() if node else iter(())
        return next((item.style["page"] for item in items if item.style and item.style["page"] not in ("", "auto")), "")

    def lowest_room(self) -> float:
        """Where the lowest thing Chrome gives room ends: the document's height without the bottom margins that end its
        flow, or a box placed out of the flow where that lies lower."""

        def read() -> float:  # the whole document's, in every document mode, the margins of `html` and `body` included
            return float(self.page.call("Page.getLayoutMetrics")["cssContentSize"]["height"])

        try:
            self.page.evaluate(f"({FLOW_END})({json.dumps(SURE)})")
            full = read()
            self.page.evaluate("window.__ffhCut()")
            without = read()
        finally:
            self.page.evaluate("window.__ffhBack?.()")
        # By their ratio, so that a page with no such margin ends where its whole-px content does; 0 ends no page.
        height = self.content[1] * without / full if full and without else float(self.content[1])
        placed = [min([node.bounds[3], *(rect[3] for item, rect, _, down, _, _ in self.clips(node)
                                         if item is not node and down != "visible")])
                  for node in self.nodes
                  if node.style and node.style["position"] == "absolute" and self.fixed_root(node) is None]
        return min(float(self.content[1]), max([height, *placed]))

    def page_breaks(self) -> list[float]:
        """Where a new page is forced, by a break or a change of page name, down the laid-out document."""
        found: list[float] = []
        for node in self.nodes:
            style = node.style
            if style is None or node.pseudo or node.svg or undisplayed(node) or style["position"] in ("absolute", "fixed"):
                continue
            top = node.bounds[1] - max(0.0, pixels(style["margin-top"]))
            named = style["page"] not in ("", "auto") and style["page"] != self.page_name(node.parent)
            if named or style["break-before"] in FORCED_BREAKS:
                found.append(top)
            if named or style["break-after"] in FORCED_BREAKS:
                found.append(node.bounds[3])
        breaks: list[float] = []
        for value in sorted(found):
            if 1 < value < self.flow_end - 1 and (not breaks or value - breaks[-1] > 1):
                breaks.append(value)
        return breaks

    def boundary(self) -> float:
        """Where what prints on the first page ends."""
        assert self.pages
        return min([*self.breaks[:1], self.pages.first[1]])

    def later_pass(self) -> bool:
        """Whether this layout is at another area than the first page's, so that it judges nothing of page one."""
        return self.pages is not None and (self.width, self.height) != self.pages.first

    def takes(self, node: Node, box: Box, key: int = 0, stop: int = 0) -> bool:
        """Whether this layout judges what lies at `box`: it prints on a page of this layout's area.

        A line gives its text node as `key` and where its last character ends there as `stop`: page one is divided from
        the rest by character, which every area wraps in its own way.
        """
        if self.pages is None:
            return True
        area, end = (self.width, self.height), self.boundary()
        if self.fixed_root(node) is not None:  # on every page: judged wherever this area is printed on
            return not self.later_pass() or self.flow_end > end + 1
        later = self.pages.named.get(self.page_name(node), self.pages.named[""])
        if not self.later_pass():
            return box[1] < end - 1 or area == later
        left = stop > self.pages.taken.get(key, 0) if key else node.backend not in self.pages.whole
        return left and area == later

    def take_page_one(self, lines: list[Line]) -> None:
        """Note what starts above page one's end, for the passes at the other areas to leave out."""
        if self.pages is None or self.later_pass():
            return
        end = self.boundary()
        for line in lines:
            if line.box[1] < end - 1 and self.fixed_root(line.node) is None:
                key = line.source or line.node.backend
                self.pages.taken[key] = max(line.end, self.pages.taken.get(key, 0))
        self.pages.whole.update(node.backend for node in self.nodes if node.style and node.bounds[3] <= end + 1)
        self.pages.placed.update((node.backend, node.bounds[1]) for node in self.nodes
                                 if node.style and self.fixed_root(node) is node)

    def read_lines(self) -> None:
        """Keep each line that is not deliberately hidden, with its ink, its colours, and what shows of it."""
        lines = self.lines + [Line(node, text, box, paint, style, source, end=end) for node in self.nodes
                              if node.tag not in ("input", "textarea", "select") or node.pseudo
                              for text, box, paint, style, source, end in node.runs]
        self.take_page_one(lines)
        fonts = [["{font-style} {font-weight} {font-size} {font-family}".format(**line.style), line.text,
                  *((line.style[name] for name in ("letter-spacing", "word-spacing", "font-variant-caps", "text-transform"))
                    if line.control else ("normal", "normal", "normal", "none"))] for line in lines]
        metrics: list[list[float]] = []
        for start in range(0, len(fonts), MEASURE_BATCH):
            metrics += self.page.evaluate(f"({MEASURE_TEXT})({json.dumps(fonts[start:start + MEASURE_BATCH])})")
        kept: list[Line] = []
        unread: set[Node] = set()
        readable: list[tuple[Line, float]] = []  # each with how far a form control's value runs past its box
        for line, (above, below, rise, fall, advance), (colour, stroke) in zip(lines, metrics, self.colours(lines)):
            node, style = line.node, line.style
            clipped_fill = any(item.style and "text" in item.style["background-clip"] for item in node.chain())
            if style["visibility"] != "visible" or undisplayed(node):
                continue
            if colour is not None and colour[3] == 0:
                if clipped_fill or stroke == []:
                    colour = None  # a gradient or a referenced paint fills it
                elif stroke is None:
                    unread.add(node)  # painted by nothing, though the ink render would show it
                    continue
                else:
                    line.outline = "svg" if node.svg else style["-webkit-text-stroke-width"]
            line.colour, line.stroke = colour, stroke or None
            line.ink = line.box
            natural = above + below
            tall = (line.box[3] - line.box[1]) / natural if natural else 1
            line.size = pixels(style["font-size"])
            if node.svg and not line.control and self.turned(node):  # its box stands on the slant, not the letters
                line.size *= self.painted_scale(node)
            elif node.svg:
                line.size *= 1 if abs(tall - 1) < 0.03 else tall
            else:
                line.size *= self.scale(node)
            if not line.control and self.turned(node):
                if natural:
                    line.quad = self.line_quad(line, (above - rise) / natural, (above + fall) / natural)
                    line.ink = around(line.quad) if line.quad else line.box
            elif not line.control and 0 < tall and (node.svg or abs(tall - self.scale(node)) < 0.1):
                baseline = line.box[1] + above * tall
                line.ink = (line.box[0], baseline - rise * tall, line.box[2], baseline + fall * tall)
            width = indent = 0.0
            if line.control and node.tag != "textarea" and node.style:
                # In the control's own units, which no transform or zoom changes.
                width = node.client[2] - pixels(node.style["padding-left"]) - pixels(node.style["padding-right"])
                indent = css_length(style["text-indent"], width) or 0
                # An indent as wide as the control starts its value outside it; one far enough back ends it before.
                if indent and (indent >= width - 0.5 > 0 or indent <= -(width + advance)):
                    self.dented.update(node.chain())
                    unread.add(node)
                    continue
            readable.append((line, advance + indent - width if line.control and node.tag != "textarea" else 0.0))
        # Every line is read before any is judged, so that whether a box shows text does not depend on their order.
        self.readable = [line for line, _ in readable]
        for line, over in readable:
            node = line.node
            shown = self.reveal(node, line.ink, line.quad, text=True,
                                above=self.printing and self.fixed_root(node) is not None)
            if shown is None:
                unread.add(node)
                continue
            line.seen, cutter = shown
            if not self.takes(node, line.box, line.source or node.backend, line.end):
                self.elsewhere.append(line)
                continue
            if cutter is not None:
                self.cut(node, cutter)
            if line.control and node.tag != "textarea" and node.style and over > 1:
                self.found.append(("clipped", node, f"{line.control} wider than its box", None))
            kept.append(line)
        self.lines = kept
        self.unpainted = unread - {line.node for line in [*kept, *self.elsewhere]}

    def painted_scale(self, node: Node) -> float:
        """The painted size of one px of a drawn element, a `viewBox` included, along its letters' own upright."""
        handle = self.page.resolve(node.backend)
        value = float(self.page.call("Runtime.callFunctionOn", {
            "objectId": handle, "returnByValue": True,
            "functionDeclaration": "function () { const m = this.getScreenCTM(); return m ? Math.hypot(m.c, m.d) : 1; }",
        })["result"]["value"])
        return 1 if abs(value - 1) < 0.03 else value

    def line_quad(self, line: Line, top: float, bottom: float) -> list[Point] | None:
        """The painted corners of a turned line's ink, which lies from `top` to `bottom` of the line's own height."""
        try:
            quads = self.page.call("DOM.getContentQuads", {"backendNodeId": line.source})["quads"]
        except ProtocolReply:
            return None
        best: tuple[float, list[Point]] | None = None
        for quad in quads:
            points = [(quad[at] + self.scrolled[0], quad[at + 1] + self.scrolled[1]) for at in range(0, 8, 2)]
            miss = sum(abs(one - other) for one, other in zip(around(points), line.box))
            if best is None or miss < best[0]:
                best = (miss, points)
        if best is None or best[0] > 4:
            return None
        first, second, third, fourth = best[1]

        def between(start: Point, end: Point, part: float) -> Point:
            return (start[0] + (end[0] - start[0]) * part, start[1] + (end[1] - start[1]) * part)

        return [between(first, fourth, top), between(second, third, top), between(second, third, bottom),
                between(first, fourth, bottom)]

    def colours(self, lines: list[Line]) -> list[tuple[list[float] | None, list[float] | None]]:
        """The colour each line's glyphs are filled with, or None where no single colour fills them, and their stroke's.

        The stroke is None where none shows, and empty where one shows in no single colour.
        """
        written: list[tuple[str, str]] = []
        for line in lines:
            style = line.style
            if line.node.svg:
                written.append((style["fill"], style["stroke"] if pixels(style["stroke-width"]) > 0 else "none"))
            else:
                edged = pixels(style["-webkit-text-stroke-width"]) > 0
                written.append((style["-webkit-text-fill-color"], style["-webkit-text-stroke-color"] if edged else "none"))
        other = sorted({value for pair in written for value in pair
                        if rgba(value) is None and value != "none" and not value.startswith("url(")})
        read = dict(zip(other, self.page.evaluate(f"({READ_COLOURS})({json.dumps(other)})"))) if other else {}

        def colour_of(value: str, line: Line, opacity: str) -> list[float] | None:
            colour = [0.0, 0.0, 0.0, 0.0] if value == "none" else rgba(value) or read.get(value)
            if colour and line.node.svg:
                colour = [*colour[:3], colour[3] * float(line.style[opacity] or 1)]
            return colour

        result: list[tuple[list[float] | None, list[float] | None]] = []
        for line, (fill, edge) in zip(lines, written):
            stroke = colour_of(edge, line, "stroke-opacity")
            if stroke is None:
                stroke = []
            elif stroke[3] == 0:
                stroke = None
            result.append((colour_of(fill, line, "fill-opacity"), stroke))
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
                        or not self.printing and any(item.style and item.style["position"] == "fixed" for item in node.chain())
                        or not self.takes(node, node.bounds)):
                    continue
                frame = self.frame(node)
                shape = shape_box(node, frame.width, frame.height)
                if shape is not None:
                    left, top, right, bottom = around(frame.corners(shape))
                    if right - left <= 1 or bottom - top <= 1:
                        continue
                shown = self.reveal(node, node.bounds, own=False)
                box = shown[0] if shown else None
                if shown and box and past(box) > 1:
                    # A slide waiting off the page, or a track with nothing past it but text that waits and no cut card.
                    if shown[1] is None and (self.waiting(node, node.bounds) or node in self.holding
                                             and any(self.moved_row(item) for item in node.chain())
                                             and not any(line.seen and past(line.seen) > 1 and node in line.node.chain()
                                                         for line in self.lines)
                                             and not self.holds_cut(node, edge, past)):
                        continue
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
                    or node.tag in ("input", "select") or self.reveal(node, node.bounds) is None
                    or not self.takes(node, node.bounds)):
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
                    and not any(clipper is node for *_, clipper in self.found)
                    and (node not in self.dented
                         or any(node in line.node.chain() for line in [*self.lines, *self.elsewhere]))):
                self.cut(node, node)

    def block(self, node: Node) -> Node:
        for item in node.chain():
            if node.svg:
                if item.tag == "text":
                    return item
            elif item.pseudo != "marker" and item.style and item.style["display"] not in ("inline", "contents", "ruby", "ruby-text"):
                return item
        return node

    def scrollers(self, node: Node) -> Iterator[tuple[Node, Box]]:
        """Each box that scrolls the node up and down and has room to, nearest first, and where it shows what it holds."""
        return ((item, rect) for item, rect, _, down, _, _ in self.clips(node)
                if down in ("auto", "scroll") and item.scroll[3] - item.client[3] > 1)

    def scroller(self, node: Node, own: bool = True) -> tuple[Node, Box] | None:
        """The nearest box that scrolls the node up and down and has room to, and where it shows what it holds.

        `own` lets that box be the node itself; without it, the box found is one that moves the node.
        """
        return next((found for found in self.scrollers(node) if own or found[0] is not node), None)

    def stays(self, node: Node, carrier: Node | None, listed: Node, travel: float) -> bool:
        """Whether a box keeps its place while the covered line's list, `listed`, scrolls its content `travel` px up, or
        down when that is negative.

        Going out to `carrier`, which moves the covering box with it, or to the page, two kinds of box that scroll it ask
        for a holder: the list, and one that does not itself scroll the list. A holder is the node or a box around it,
        inside that scroller, that sticks to it and rests there. A box that scrolls the list moves list, line, and node
        alike, and asks for nothing. A node no box asks about keeps its place when it is positioned, or is inside a
        `sticky` box that keeps its place by this same rule.
        """
        moving = {port for port, _ in self.scrollers(listed)} - {listed}  # the boxes that scroll the list
        holder = False
        for port, view in self.scrollers(node):
            if port is node:
                continue
            if port is carrier:
                break
            if port in moving:
                continue
            inside = takewhile(lambda item: item is not port, node.chain())
            if not any(self.holds(item, port, view, travel if port is listed else 0.0) for item in inside):
                return False
            holder = True
        assert node.style
        return holder or node.style["position"] in ("fixed", "sticky", "absolute") or any(
            item is not node and item.style is not None and item.style["position"] == "sticky"
            and self.stays(item, carrier, listed, travel) for item in node.chain())

    def holds(self, node: Node, port: Node, view: Box, travel: float) -> bool:
        """Whether a box is `sticky` to `port`, rests at the top or bottom of its view by its own `top` or `bottom`
        offset, and still does once `port` has scrolled its content `travel` px up, or down when that is negative.
        """
        style = node.style
        if style is None or style["position"] != "sticky" or self.scroll_container(node) is not port:
            return False
        assert port.style
        size, unit = self.scale(port), self.unit(node)
        # An offset is measured from inside the list's padding.
        first = view[1] + pixels(port.style["padding-top"]) * size
        last = view[3] - pixels(port.style["padding-bottom"]) * size
        for side, at, edge, inward in (("top", 1, first, 1), ("bottom", 3, last, -1)):
            offset = css_length(style[side], (last - first) / unit)
            if offset is not None and abs(node.bounds[at] - edge - inward * offset * unit) <= 1:
                return abs(travel) <= 1 or self.follows(node, travel)
        return False

    def scroll_container(self, node: Node) -> Node | None:
        """The box a `sticky` node sticks within: the nearest around it whose `overflow` hides or scrolls, with room to
        scroll or without. `clip` makes none."""
        return next((item for item in node.chain() if item is not node and item.style and item not in self.propagated
                     and item.style["display"] not in ("inline", "contents")
                     and any(item.style[f"overflow-{axis}"] in ("hidden", "auto", "scroll") for axis in "xy")), None)

    def follows(self, node: Node, travel: float) -> bool:
        """Whether a box resting at an edge moves `travel` px down with that edge, as it does until its natural place, or
        the end of the box that contains it, passes the edge once its list has scrolled that far."""
        return abs(self.shifted(node, travel) - travel) <= 1

    def shifted(self, node: Node, travel: float) -> float:
        """How far down a `sticky` box moves on the page once what it sticks in has scrolled `travel` px."""
        key = (node, round(travel))
        if key not in self.shifts:
            element = node.parent if node.pseudo and node.parent else node
            handle = self.page.resolve(element.backend)

            def top() -> float:
                model = self.page.call("DOM.getBoxModel", {"backendNodeId": node.backend})["model"]
                return float(min(model["border"][1::2]))

            rested = top()
            arguments = [SURE, f"::{node.pseudo}" if node.pseudo else "", travel / self.unit(node)]
            try:
                self.page.call("Runtime.callFunctionOn", {"objectId": handle, "functionDeclaration": SHIFT_STICKY,
                                                          "arguments": [{"value": value} for value in arguments]})
                self.shifts[key] = top() - rested
            finally:
                self.page.evaluate("window.__ffhBack?.()")
        return self.shifts[key]

    def scrolls_clear(self, line: Line, pinned: Node, scroller: Node, view: Box, top: float, bottom: float) -> bool:
        """Whether scrolling the line's own box, the page, or both brings the whole line into view, clear of a box from
        `top` to `bottom` that its own box does not move."""
        size = self.scale(scroller)
        at, room = scroller.scroll[1] * size, (scroller.scroll[3] - scroller.client[3]) * size
        # No page scroll moves what is held to the viewport.
        travel = max(0.0, float(self.content[1] - self.height)) if self.fixed_root(line.node) is None else 0.0
        first, last = line.box[1], line.box[3]
        # How far the scroller may move the line and keep it in its view, and how far both may, with it on screen.
        low, high = max(-at, last - view[3] - 0.5), min(room - at, first - view[1] + 0.5)
        screen = (last - self.height - 0.5, first + 0.5)
        assert pinned.style
        for above in (True, False):
            one, other = low, high
            if pinned.style["position"] == "absolute":  # the page moves it with the line
                one, other = (max(one, last - top - 0.5), other) if above else (one, min(other, first - bottom + 0.5))
                both = (max(one, screen[0]), min(other + travel, screen[1]))
            else:
                both = (max(one, screen[0]), min(other + travel, screen[1]))
                both = (max(both[0], last - top - 0.5), both[1]) if above else (both[0], min(both[1], first - bottom + 0.5))
            if one <= other and both[0] <= both[1]:
                return True
        return False

    def cleared(self, line: Line, cover: Node) -> bool:
        """Whether a box covers the line only until the page, or the box that scrolls the line, is scrolled."""
        if line.seen is None:
            return False
        own = None if self.printing else self.scroller(line.node)
        apart = [item for item in cover.chain() if item.style and item not in line.node.chain()]  # what holds no part of the line
        pinned = next((item for item in apart if item.style and item.style["position"] in ("fixed", "sticky")), None)
        if pinned is None and own:
            pinned = next((item for item in apart if item.style and item.style["position"] == "absolute"), None)
        if pinned is None or pinned.style is None:
            return False
        if self.parked(pinned, pinned.bounds):
            return True
        if self.printing:
            return False
        held = own is not None and any(item is own[0] for item, *_ in self.clips(pinned))
        top, bottom = pinned.bounds[1], pinned.bounds[3]
        # The page's travel clears nothing where the line and the box are both held to the viewport.
        held_both = self.fixed_root(line.node) is not None and self.fixed_root(pinned) is not None
        first, last, travel = 0.0, float(self.height), 0.0 if held_both else float(self.content[1] - self.height)
        if pinned.style["position"] == "sticky":
            port = next((item for item in pinned.chain() if item is not pinned and item.style and item not in self.propagated
                         and item.style["overflow-y"] != "visible"), None)
            if port is not None:
                first, last, travel = port.bounds[1], port.bounds[3], (port.scroll[3] - port.client[3]) * self.scale(port)
            tall = bottom - top
            if pinned.style["top"] != "auto":
                top = first + pixels(pinned.style["top"]) * self.unit(pinned)
                bottom = top + tall
            elif pinned.style["bottom"] != "auto":
                bottom = last - pixels(pinned.style["bottom"]) * self.unit(pinned)
                top = bottom - tall
        if own and not held and any(
                self.scrolls_clear(line, pinned, own[0], own[1], first_edge, last_edge)
                for first_edge, last_edge in self.docked(line, pinned, own, (pinned.bounds[0], top, pinned.bounds[2], bottom))):
            return True
        if pinned.style["position"] == "absolute":  # it moves with the page, so only the line's own box could clear it
            return False
        y0, y1 = line.seen[1], line.seen[3]
        above = max(0, y1 - top) <= min(travel, y0 - first)
        below = max(0, y1 - last) <= min(travel, y0 - bottom)
        return above or below

    @cached_property
    def fillers(self) -> list[Node]:
        """The boxes that can fill a gap below or above a bar: what paints or has words and is positioned or inside a
        `sticky` box."""
        return [node for node in self.nodes
                if node.style and (node.style["position"] in ("fixed", "absolute")
                                   or any(item.style and item.style["position"] == "sticky" for item in node.chain()))
                and not undisplayed(node) and (self.paints(node) or node.words)]

    def docked(self, line: Line, pinned: Node, own: tuple[Node, Box], box: Box) -> Iterator[tuple[float, float]]:
        """The top and bottom of each bar the box makes where it stands at the top or bottom of where a scroller shows the
        line, as a bar it is laid out to clear: itself and every bar it rests on, out to the outer side of the outermost.

        `own` is that scroller and where it shows the line. The gap to that edge is less than the box's own height and
        three of the line's glyph boxes. A box between the two, itself at that edge, fills its part of the gap when it
        paints or has words, keeps its place while the line scrolls clear of the box, and overlaps the box beside it
        within the scroller's width. It is positioned, or moves with a sticky box that keeps its place by the same rule.
        """
        assert pinned.style
        scroller, view = own
        beside = self.scroller(pinned, own=False)
        # A box that scrolls the covering box, and not the line's list, moves both it and what stands by it.
        carrier = beside[0] if beside and beside[0] is not scroller else None
        if pinned.style["position"] == "fixed":
            shown = meet(view, (0, 0, self.width, self.height))
            if shown is None:
                return
            view = shown
        others = [node for node in self.fillers
                  if pinned not in node.chain() and node not in pinned.chain() and node not in line.node.chain()]
        glyphs = 3 * (line.box[3] - line.box[1])
        size = self.scale(scroller)
        at, room = scroller.scroll[1] * size, (scroller.scroll[3] - scroller.client[3]) * size

        def rests(box: Box, down: bool, standing: list[tuple[Box, float]]) -> float | None:
            """How far towards the edge the bar reaches that `box` makes with what it rests on, when it stands there."""
            middle = (box[1] + box[3]) / 2
            low, high = (box[3], view[3]) if down else (view[1], box[1])
            # Only what lies further towards the edge, so that no two boxes hold each other there.
            spans = sorted((max(other[1], low), min(other[3], high), reach) for other, reach in standing
                           if min(other[2], box[2], view[2]) - max(other[0], box[0], view[0]) > 1
                           and (other[1] >= middle and other[3] > box[3] if down else other[3] <= middle and other[1] < box[1]))
            gap, filled = max(0.0, high - low), low
            reached = box[3] if down else box[1]
            for start, stop, reach in spans:
                gap -= max(0.0, stop - max(start, filled))
                filled = max(filled, stop)
                if stop > start:
                    reached = max(reached, reach) if down else min(reached, reach)
            return reached if gap < box[3] - box[1] and gap < glyphs else None

        def at_edge(down: bool) -> float | None:
            # The list scrolls the line out from the box: content up for a bar at the foot, down for one at the head.
            travel = (max(0.0, min(line.box[3] - box[1], room - at)) if down
                      else -max(0.0, min(box[3] - line.box[1], at)))
            # Judged from the edge inwards, so that what a box may rest on is judged before it, however many there are.
            standing: list[tuple[Box, float]] = []
            for other in sorted((other for other in others
                                 if (other.bounds[3] > box[3] if down else other.bounds[1] < box[1])),
                                key=lambda other: -other.bounds[3] if down else other.bounds[1]):
                if self.stays(other, carrier, scroller, travel):
                    reach = rests(other.bounds, down, standing)
                    if reach is not None:
                        standing.append((other.bounds, reach))
            return rests(box, down, standing)

        # The foot and the head are judged apart, each with its own stack.
        for down in (True, False):
            reach = at_edge(down)
            if reach is not None:
                yield (box[1], reach) if down else (reach, box[3])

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

    def ink_groups(self, meeting: list[tuple[Line, Line, Box]], lines: list[Line]) -> dict[Node, int]:
        """A group for each text of a meeting pair, such that no two whose boxes come within 2 px share one."""
        nodes = {line.node for under, over, _ in meeting for line in (under, over)}
        boxes = sorted(((line.seen, line.node) for line in lines if line.seen and line.node in nodes), key=lambda item: item[0][1])
        near: dict[Node, set[Node]] = {}
        for at, ((x0, y0, x1, y1), one) in enumerate(boxes):
            for box, other in boxes[at + 1:]:
                if box[1] >= y1 + 2:
                    break
                if one is not other and meet((x0 - 2, y0 - 2, x1 + 2, y1 + 2), box):
                    near.setdefault(one, set()).add(other)
                    near.setdefault(other, set()).add(one)
        groups: dict[Node, int] = {}
        for _, node in boxes:
            if node not in groups:
                taken = {groups[other] for other in near.get(node, ()) if other in groups}
                groups[node] = next(group for group in range(len(taken) + 1) if group not in taken)
        return groups

    def mark(self, node: Node, name: str, token: str) -> None:
        """Mark a node's element for the probe's style sheets; the probe takes every mark away when it is done."""
        element = node.parent if node.pseudo and node.parent else node
        handle = self.page.resolve(element.backend)
        self.page.call("Runtime.callFunctionOn", {
            "objectId": handle, "arguments": [{"value": f"data-ffh-{name}"}, {"value": token}],
            "functionDeclaration": "function (name, token) { window.__ffhProbe.tag(this, name, token); }",
        })

    def tag_ink(self, groups: dict[Node, int]) -> None:
        """Mark each grouped text's element for `one_ink_css`."""
        self.page.evaluate("window.__ffhProbe.untag('data-ffh-ink')")
        placeholders = {line.node for line in self.lines if line.control == "placeholder"}
        for node, group in groups.items():
            part = node.pseudo or ("placeholder" if node in placeholders else "element")
            self.mark(node, "ink", f"{part}{group}")

    def find_parked(self) -> None:
        """The boxes kept wholly past an edge of the page that no other box clips, and what still shows from inside them."""
        self.parked_nodes = set()
        for node in self.nodes:  # in document order, so that a box is taken before what it holds
            if (node.style and not undisplayed(node) and self.parked(node, node.bounds)
                    and (any(item in self.parked_nodes for item in node.chain())
                         or all(clipper is node for clipper, *_ in self.clips(node)))):
                self.parked_nodes.add(node)
        self.shown_inside = [node for node in self.nodes if node.style and not node.pseudo and node not in self.parked_nodes
                             and node.style["visibility"] == "visible" and any(item in self.parked_nodes for item in node.chain())]

    def out_of_sight(self, node: Node) -> bool:
        """Whether the renders leave the node out as part of a parked box."""
        for item in node.chain():
            if item in self.shown_inside:
                return False
            if item in self.parked_nodes:
                return True
        return False

    def mark_unread(self) -> None:
        """Mark what every render must leave out, and what fades or outlines the text that is left."""
        for node in self.unpainted:
            self.mark(node, "hide", node.pseudo or "text")
        for node in self.parked_nodes:
            if not any(item in self.parked_nodes for item in node.chain() if item is not node):
                self.mark(node, "hide", f"box-{node.pseudo}" if node.pseudo else "box")
        for node in self.shown_inside:
            self.mark(node, "hide", "show")
        marked: set[tuple[Node, str]] = set()
        for line in self.lines:
            effects: list[tuple[Node, str]] = []
            for item in line.node.chain():
                style = item.style
                if style is None:
                    continue
                found = (("opacity", float(style["opacity"]) < 1), ("filter", style["filter"] != "none"),
                         ("mask", style["mask-image"] != "none"), ("blend", style["mix-blend-mode"] != "normal"))
                effects += [(item, f"{kind}-{item.pseudo}" if item.pseudo else kind) for kind, fades in found if fades]
            if line.control == "placeholder" and float(line.style["opacity"] or 1) < 1:
                effects.append((line.node, "opacity-placeholder"))
            line.faded = bool(effects)
            for item, token in effects:
                if (item, token) not in marked:
                    marked.add((item, token))
                    self.mark(item, "fade", token)
            if line.outline and (line.node, "hollow") not in marked:
                marked.add((line.node, "hollow"))
                self.mark(line.node, "hollow", line.outline)

    def paints(self, node: Node) -> bool:
        """Whether the node's own box puts paint on the page."""
        style = node.style
        if style is None:
            return False
        solid = [style["background-color"]] + [style[f"border-{side}-color"] for side in ("top", "right", "bottom", "left")
                                               if pixels(style[f"border-{side}-width"])]
        return (style["background-image"] != "none" or any((rgba(value) or [1, 1, 1, 1])[3] > 0 for value in solid)
                or node.tag in ("img", "video", "canvas", "iframe", "object", "embed", "svg", "input", "textarea", "select",
                                "rect", "circle", "ellipse", "path", "polygon", "image"))

    def sunk(self, node: Node) -> bool:
        """Whether a negative `z-index` takes effect on the box: it positions the box, or the box is a flex or grid item."""
        style = node.style
        if style is None or not node.stacks or not style["z-index"].startswith("-"):
            return False
        outer = next((item.style for item in node.chain() if item is not node and item.style), None)
        return style["position"] != "static" or bool(outer and re.search("flex|grid", outer["display"]))

    def lies_over(self, node: Node, paint: int, line: Line) -> bool:
        """Whether what `node` paints, which the snapshot numbers `paint`, lies over the line.

        The snapshot numbers a box with a negative `z-index` after the text of its stacking context, though Chrome paints
        it before. Such a box lies under every line there, save one that itself lies in such a box within that context.
        """
        for box in node.chain():
            if not self.sunk(box):
                continue
            context = next((item for item in box.chain() if item is not box and item.stacks), None)
            if ((context is None or context in line.node.chain())
                    and not any(self.sunk(item) for item in takewhile(lambda item: item is not context, line.node.chain()))):
                return False
        return (paint, node.order) > (line.paint, line.node.order)

    def covering(self, line: Line, nodes: list[Node], touches: Callable[[Box], object]) -> list[Node]:
        """The boxes of `nodes` that paint over the line and whose bounds `touches`, topmost first."""
        above = [node for node in nodes
                 if touches(node.bounds) and self.lies_over(node, node.paint, line)
                 and node not in line.node.chain() and self.paints(node) and not undisplayed(node)
                 and not self.out_of_sight(node)]
        return sorted(above, key=lambda node: (node.paint, node.order), reverse=True)

    def at_point(self, line: Line, point: Point, nodes: list[Node], by: float = 0) -> list[Node]:
        """The boxes of `nodes`, set `by` px lower, painted above the line at a point, topmost first."""
        x, y = point
        return self.covering(line, nodes, lambda box: box[0] <= x < box[2] and box[1] + by <= y < box[3] + by)

    def covers(self, shot: Any, asked: list[tuple[Line, Point, list[Node]]], by: float = 0,
               css: str = "") -> list[Node | None]:
        """For each line, point, and boxes, set `by` px lower, the box named as covering the line there: the topmost that
        hides the point by itself, and where none does the one that hides it most, the topmost of equals.

        `css` puts the boxes where the renders in question have them.
        """
        found: list[list[Node]] = []
        wanted: dict[Node, set[tuple[int, int]]] = {}
        for line, (x, y), nodes in asked:
            above = self.at_point(line, (x, y), nodes, by)
            # None below the topmost opaque one can be named, and a single box is named without a look.
            above = above[:next((at + 1 for at, node in enumerate(above) if self.opaque(node)), len(above))]
            if len(above) > 1:
                for node in above:
                    if not self.opaque(node):
                        wanted.setdefault(node, set()).add((int(x), int(y)))
            found.append(above)
        differ = self.look(shot, wanted, css)
        named: list[Node | None] = []
        for (_, (x, y), _), above in zip(asked, found):
            if len(above) < 2:
                named.append(above[0] if above else None)
                continue
            apart = [0 if self.opaque(node) else differ[node][int(x), int(y)] for node in above]
            # Under 3 levels apart is what `ANALYSE_TILE` takes for covered ink.
            named.append(above[next((at for at, levels in enumerate(apart) if levels < 3), apart.index(min(apart)))])
        return named

    def look(self, shot: Any, wanted: dict[Node, set[tuple[int, int]]], css: str) -> dict[Node, dict[tuple[int, int], int]]:
        """How far apart each box's own paint leaves a black and a white ground at each point asked of it."""
        differ: dict[Node, dict[tuple[int, int], int]] = {}
        for node, asked in wanted.items():
            self.page.evaluate("window.__ffhProbe.untag('data-ffh-look')")
            self.mark(node, "look", node.pseudo or "self")
            rules = css + look_css(node.pseudo, node.tag == "svg" and not node.pseudo)
            self.page.evaluate(f"window.__ffhProbe.mode({json.dumps(rules)}, false)")
            points = sorted(asked)
            left, top = min(x for x, _ in points), min(y for _, y in points)
            width, height = max(x for x, _ in points) - left + 1, max(y for _, y in points) - top + 1
            pictures: dict[str, Any] = {}
            try:
                for name, level in (("black", 0), ("white", 255)):
                    self.page.call("Emulation.setDefaultBackgroundColorOverride",
                                   {"color": {"r": level, "g": level, "b": level, "a": 1}})
                    pictures[name] = shot(left, top, width, height)
            finally:
                self.restore("Emulation.setDefaultBackgroundColorOverride", {})
            asking = {**pictures, "points": [[x - left, y - top] for x, y in points]}
            differ[node] = dict(zip(points, self.page.evaluate(f"({LOOK_AT})({json.dumps(asking)})")))
        return differ

    def opaque(self, node: Node) -> bool:
        """Whether the box's ground colour is opaque and nothing on it or around it may fade it."""
        style = node.style
        if style is None or any(item.style and (float(item.style["opacity"]) < 1 or item.style["filter"] != "none"
                                                or item.style["mask-image"] != "none"
                                                or item.style["mix-blend-mode"] != "normal") for item in node.chain()):
            return False
        ground = style["background-color"]
        parts = rgba(ground)
        return parts[3] >= 1 if parts else ground != "transparent" and "/" not in ground

    def own_block(self, cover: Node, line: Line) -> bool:
        """Whether what covers a line is inline text of the same block, whose tight leading is a typographic choice."""
        return bool(cover.runs) and not cover.svg and self.block(cover) is self.block(line.node)

    def excused(self, line: Line, box: Node) -> bool:
        """Whether a box over the line is no fault there: scrolling clears it, or it is tight leading of the line's block."""
        return self.cleared(line, box) or self.own_block(box, line)

    def newly_shown(self, node: Node) -> bool:
        """Whether the node is, or lies in, a box that this state shows and the look does not."""
        return any(item in self.new_boxes for item in node.chain())

    @cached_property
    def fixed_boxes(self) -> list[Node]:
        """The boxes held to the viewport that the renders show; `find_parked` comes first."""
        return [node for node in self.nodes if node.style and self.fixed_root(node) is node and not undisplayed(node)
                and not self.out_of_sight(node)]

    @cached_property
    def page_stuck(self) -> list[Node]:
        """The boxes that stick to the page, which stand elsewhere once it has scrolled."""
        return [node for node in self.nodes if node.style and node.style["position"] == "sticky"
                and (node.style["top"], node.style["bottom"]) != ("auto", "auto") and self.fixed_root(node) is None
                and self.scroll_container(node) is None and not undisplayed(node)]

    def set_aside(self, line: Line, nodes: list[Node]) -> tuple[tuple[Node, ...], list[Node]]:
        """For a line found covered at rest where an excused box lies: the boxes to leave out of a second look at it, and
        the boxes over it that are still in question.

        Left out are the excused boxes over any part of it and, where `never_clear` can speak for them, every fixed box
        that the state does not newly show. It can where it judges the line and its renders leave out each of those
        excused boxes too, each being a fixed box or one that sticks to the page and does not hold the line.
        """
        seen = line.seen
        assert seen
        over = self.covering(line, nodes, lambda box: meet(box, seen))
        excused = [box for box in over if self.excused(line, box)]
        speaks = (self.fixed_root(line.node) is None and not self.under_new(line) and self.offsets(line) is not None
                  and all(self.fixed_root(box) is not None
                          or any(item in box.chain() and item not in line.node.chain() for item in self.page_stuck)
                          for box in excused))
        aside = set(excused)
        question = [box for box in over if box not in aside]
        if speaks:
            aside.update(box for box in self.fixed_boxes if not self.newly_shown(box))
            question = [box for box in question if self.fixed_root(box) is None or self.newly_shown(box)]
        return tuple(sorted(aside, key=lambda box: box.order)), question

    def under(self, shot: Any, covered: list[tuple[Line, Point]], texts: list[tuple[Line, tuple[int, int, int, int]]],
              nodes: list[Node], extra: str) -> list[str | None]:
        """What each line found covered at a point is named under, or None where it gets no entry.

        At rest, a line with an excused box at that point is judged on what else covers it, in renders without the boxes
        set aside. In print, only the box that is named is asked whether it is excused.
        """
        names: list[str | None] = [None] * len(covered)
        direct: list[int] = []
        again: dict[tuple[Node, ...], list[tuple[int, list[Node]]]] = {}  # by the boxes set aside
        for at, (line, point) in enumerate(covered):
            if self.printing or not any(self.excused(line, box) for box in self.at_point(line, point, nodes)):
                direct.append(at)
                continue
            aside, question = self.set_aside(line, nodes)
            if question:
                again.setdefault(aside, []).append((at, question))
        asked = [(covered[at][0], covered[at][1], nodes) for at in direct]
        for at, cover in zip(direct, self.covers(shot, asked, css=extra)):
            if not (self.printing and cover is not None and self.excused(covered[at][0], cover)):
                names[at] = self.path(cover) if cover else "another element"
        for aside, members in again.items():
            shown = {box for _, question in members for box in question if any(item in aside for item in box.chain())}
            rules = extra + self.aside_rules(aside, shown)
            lines = {covered[at][0] for at, _ in members}
            drawn = [item for item in texts
                     if next((node for node in item[0].node.chain() if node in aside or node in shown), None) not in aside]
            results, _ = self.analyse(shot, [item for item in texts if item[0] in lines], [], rules, ground=False,
                                      drawn=drawn)
            still = {line: (result["covered"][0] + origin[0], result["covered"][1] + origin[1])
                     for line, origin, result in results if result["covered"]}
            left = [(at, question) for at, question in members if covered[at][0] in still]
            asked = [(covered[at][0], still[covered[at][0]], question) for at, question in left]
            for (at, _), cover in zip(left, self.covers(shot, asked, css=rules)):
                names[at] = self.path(cover) if cover else "another element"
        return names

    def aside_rules(self, aside: tuple[Node, ...], shown: set[Node]) -> str:
        """Rules that take the boxes `aside` out of the renders, but none of the boxes `shown` that they hold."""
        def rule(box: Node, declarations: str) -> str:
            self.mark(box, "aside", str(box.order))
            return marked_rule("aside", str(box.order), declarations, f"::{box.pseudo}" if box.pseudo else "")

        rules = "".join(rule(box, "visibility:hidden" if any(box in item.chain() for item in shown) else "opacity:0")
                        for box in aside)
        return rules + "".join(rule(box, "visibility:visible") for box in sorted(shown, key=lambda box: box.order))

    def analyse(self, shot: Any, texts: list[tuple[Line, tuple[int, int, int, int]]], meeting: list[tuple[Line, Line, Box]],
                extra: str = "", ground: bool = True, drawn: list[tuple[Line, tuple[int, int, int, int]]] | None = None,
                sharp: str = "") -> tuple[list[tuple[Line, Point, dict[str, Any]]], set[tuple[Line, Line, Box]]]:
        """Render the areas the texts occupy, `extra` added to every render and `sharp` to those that find the ink, and
        judge each line and meeting pair.

        `drawn` holds every text the renders show where that is more than the texts judged. Returns each judged line
        with its tile's origin and result, and the pairs whose letters meet.
        """
        placed = [item for item in texts if not self.under_new(item[0])]
        tiles: list[list[tuple[Line, tuple[int, int, int, int]]]] = []
        for item in sorted(placed, key=lambda item: item[1][1]):
            if not tiles or item[1][3] - tiles[-1][0][1][1] > TILE_HEIGHT:
                tiles.append([])
            tiles[-1].append(item)
        results: list[tuple[Line, Point, dict[str, Any]]] = []
        struck: set[tuple[Line, Line, Box]] = set()
        if not tiles:
            return results, struck
        areas = []
        for tile in tiles:
            left, top = min(box[0] for _, box in tile), tile[0][1][1]
            areas.append((left, top, max(box[2] for _, box in tile) - left, max(box[3] for _, box in tile) - top))
        renders: list[dict[str, str]] = [{} for _ in tiles]

        def render(name: str, css: str, wanted: list[int], mark: bool = False) -> None:
            self.page.evaluate(f"window.__ffhProbe.mode({json.dumps(css + extra)}, {json.dumps(mark)})")
            for index in wanted:
                renders[index][name] = shot(*areas[index])

        every = list(range(len(tiles)))
        if ground:
            unfilled = [index for index, tile in enumerate(tiles) if any(line.colour is None for line, _ in tile)]
            if unfilled:
                render("page", "", unfilled)
        render("inkBlack", ink_css("#000") + sharp, every)
        render("inkWhite", ink_css("#fff") + sharp, every)
        render("black", thick_text("#000"), every)
        render("white", thick_text("#fff"), every)
        if ground:
            render("ground", GROUND_CSS, every, True)
        faded = [index for index, tile in enumerate(tiles) if any(line.faded for line, _ in tile)]
        if faded:
            render("inkFullBlack", ink_css("#000") + FADE_CSS + sharp, faded)
            render("inkFullWhite", ink_css("#fff") + FADE_CSS + sharp, faded)
            render("fullBlack", thick_text("#000") + FADE_CSS, faded)
            render("fullWhite", thick_text("#fff") + FADE_CSS, faded)
        tile_of = {line: index for index, tile in enumerate(tiles) for line, _ in tile}
        pairs: list[list[tuple[Line, Line, Box]]] = [[] for _ in tiles]
        for under, over, shared in meeting:
            if under in tile_of:
                pairs[tile_of[under]].append((under, over, shared))
        groups = self.ink_groups(meeting, [line for line, _ in texts])
        self.tag_ink(groups)
        for group in range(max(groups.values(), default=-1) + 1):
            wanted = [index for index, met in enumerate(pairs)
                      if any(groups[line.node] == group for under, over, _ in met for line in (under, over))]
            outlines = sorted({line.outline for line, _ in texts if line.outline and groups.get(line.node) == group})
            for shade, colour in (("Black", "#000"), ("White", "#fff")):
                render(f"ink{group}{shade}", ink_css(colour) + one_ink_css(group, colour, outlines) + FADE_CSS + sharp, wanted)
        near: dict[int, list[tuple[Line, tuple[int, int, int, int]]]] = {}  # texts by the 64 px bands they reach
        beside = [(line, (math.floor(line.seen[0]), math.floor(line.seen[1]), math.ceil(line.seen[2]), math.ceil(line.seen[3])))
                  for line in self.elsewhere if line.seen]
        for item in [*(drawn or texts), *beside]:
            for band in range(item[1][1] // 64, item[1][3] // 64 + 1):
                near.setdefault(band, []).append(item)
        judged: list[tuple[int, Line, dict[str, Any], dict[str, Any]]] = []  # tile, line, what was asked, the answer
        for index, (tile, area, images, met) in enumerate(zip(tiles, areas, renders, pairs)):
            def local(box: Box) -> list[float]:  # in the tile's own pixels
                return [box[0] - area[0], box[1] - area[1], box[2] - area[0], box[3] - area[1]]

            def reach(box: Box) -> Box:  # thickened glyphs reach 2 px past a text's box
                return (box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2)

            asked = []
            for line, box in tile:
                others = {other: rect for band in range((box[1] - 2) // 64, (box[3] + 2) // 64 + 1) for other, rect in near.get(band, [])
                          if other.node is not line.node and meet(reach(rect), box)}.items()
                rank = (line.paint, line.node.order)
                asked.append({
                    "box": local(box), "colour": line.colour, "stroke": line.stroke, "faded": line.faded,
                    "thin": line.node.pseudo == "marker", "step": max(8, line.box[3] - line.box[1]),
                    "below": [local(rect) for other, rect in others if (other.paint, other.node.order) < rank],
                    "above": [local(reach(rect)) for other, rect in others if (other.paint, other.node.order) > rank],
                })
            meets = []
            for under, over, (x0, y0, x1, y1) in met:
                meets.append({"box": local(reach((math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1)))),
                              "groups": [groups[line.node] for line in (under, over)]})
            asking = {"images": images, "lines": asked, "meets": meets}
            answer = self.page.evaluate(f"({ANALYSE_TILE})({json.dumps(asking)})")
            struck.update(pair for pair, letters in zip(met, answer["meets"]) if letters)
            judged.extend((index, line, one, result) for (line, _), one, result in zip(tile, asked, answer["lines"]))
        if ground:
            crossed = {line for under, over, _ in struck for line in (under, over)}
            blind = [item for item in judged if item[1].faded
                     and (item[3]["worst"] is None or item[1] in crossed and item[3]["worst"] >= 1.05)]
            if blind:
                self.read_alone(render, renders, blind)
        results.extend((line, (areas[index][0], areas[index][1]), result) for index, line, _, result in judged)
        return results, struck

    def read_alone(self, render: Callable[[str, str, list[int], bool], None], renders: list[dict[str, str]],
                   blind: list[tuple[int, Line, dict[str, Any], dict[str, Any]]]) -> None:
        """Read by its own painted glyphs, all other text taken away, each faded text that other text lies on or under.

        One that an effect fades to nothing is given that ratio. One that a box covers wholly shows none, as before.
        """
        lines = [line for _, line, _, _ in blind]
        groups = self.ink_groups([(line, line, line.box) for line in lines], lines)
        self.tag_ink(groups)
        batches: dict[tuple[int, int], list[tuple[dict[str, Any], dict[str, Any]]]] = {}
        for index, line, one, result in blind:
            batches.setdefault((index, groups[line.node]), []).append((one, result))
        for (index, group), batch in batches.items():
            for name, colour, unfaded in (("black", "#000", ""), ("white", "#fff", ""), ("fullBlack", "#000", FADE_CSS),
                                          ("fullWhite", "#fff", FADE_CSS)):
                render(f"alone {name}", alone_css(group, colour) + unfaded, [index], True)
            images = renders[index]
            asking = {
                "images": {**{name: images[name] for name in ("ground", "inkFullBlack", "inkFullWhite")},
                           **{name: images[f"alone {name}"] for name in ("black", "white", "fullBlack", "fullWhite")}},
                "lines": [{**one, "colour": one["colour"] or [0, 0, 0, 1], "above": [], "below": []} for one, _ in batch],
                "meets": [],
            }
            answers = self.page.evaluate(f"({ANALYSE_TILE})({json.dumps(asking)})")["lines"]
            for (_, result), own in zip(batch, answers):
                if own["worst"] is not None and own["worst"] < 1.05:
                    result["worst"] = own["worst"]

    def judge(self, shot: Any, texts: list[tuple[Line, tuple[int, int, int, int]]], meeting: list[tuple[Line, Line, Box]],
              nodes: list[Node], extra: str = "", drawn: list[tuple[Line, tuple[int, int, int, int]]] | None = None,
              painted: dict[Line, float] | None = None) -> None:
        """Record what is printed over, painted over, or too faint among these texts, `nodes` being what may cover them.

        `painted` gives the contrast of the lines whose ground these renders do not show.
        """
        results, struck = self.analyse(shot, texts, meeting, extra, drawn=drawn)
        faint: dict[Node, tuple[float, float]] = {}
        # Text an effect fades to nothing is too faint, and never printed over or under anything.
        nothing = {line for line, _, result in results if line.faded and result["worst"] is not None and result["worst"] < 1.05}
        self.vanished.update(line.node for line in nothing)
        hit: list[tuple[Line, Point]] = []  # each line something covers, and where
        for line, origin, result in results:
            if result["covered"] and line not in nothing:
                hit.append((line, (result["covered"][0] + origin[0], result["covered"][1] + origin[1])))
            self.weigh(faint, line, painted.get(line, result["worst"]) if painted else result["worst"])
        covered: list[tuple[str, Node, str, Node | None]] = [
            ("overlapped", line.node, f"under {by}", None)
            for (line, _), by in zip(hit, self.under(shot, hit, texts, nodes, extra)) if by]
        # A text's first overlap is the one named, so what another text prints over it comes before what covers it.
        self.found.extend(("overlapped", under.node, f"overlaps {self.path(over.node)}", None)
                          for under, over, shared in meeting
                          if (under, over, shared) in struck and under not in nothing and over not in nothing)
        self.found.extend(covered)
        self.too_faint(faint)

    def weigh(self, faint: dict[Node, tuple[float, float]], line: Line, worst: float | None) -> None:
        """Keep in `faint` each text read below the contrast it needs, at its lowest, with that need."""
        large = line.size >= 23.99 or line.size >= 18.65 and pixels(line.style["font-weight"]) >= 700
        need = 3 if large else 4.5
        if worst is None or worst >= need or disabled(line.node):
            return
        if line.node not in faint or worst < faint[line.node][0]:
            faint[line.node] = (worst, need)

    def too_faint(self, faint: dict[Node, tuple[float, float]]) -> None:
        for node, (worst, need) in faint.items():
            self.found.append(("contrast", node, f"{math.floor(worst * 10 + 1e-9) / 10:.1f}:1, needs {need:g}:1", None))

    def painted(self, shot: Any, restore: Callable[[str, dict[str, Any]], None]) -> None:
        """Find text printed over text, painted-over text and too-faint text from renders of the areas text occupies."""
        page = (0, 0, self.content[0], self.content[1])
        texts: list[tuple[Line, tuple[int, int, int, int]]] = []
        for line in self.lines:
            box = meet(line.seen, page) if line.seen else None
            if box:
                texts.append((line, (math.floor(box[0]), math.floor(box[1]), math.ceil(box[2]), math.ceil(box[3]))))
        if not texts:
            return
        self.restore = restore
        self.find_parked()
        self.page.evaluate(PROBE_SHEETS.replace("__HOLD__", json.dumps(HOLD_CSS + HIDE_CSS)))
        try:
            self.mark_unread()
            boxes = [node for node in self.nodes if node.style and self.fixed_root(node) is node and not undisplayed(node)
                     and not self.out_of_sight(node)] if self.printing else []
            if boxes:
                self.paged(shot, texts, boxes)
            else:
                self.judge(shot, texts, self.meeting, self.nodes)
            if not self.printing:
                self.never_clear(shot, texts, restore)
        finally:
            self.page.evaluate("window.__ffhProbe.done()")

    def never_clear(self, shot: Any, texts: list[tuple[Line, tuple[int, int, int, int]]],
                    restore: Callable[[str, dict[str, Any]], None]) -> None:
        """Judge each of the page's texts that no scroll position brings clear of the fixed boxes above it, where those
        hide it least. The page is never scrolled for this: the boxes are set against the text in its place.
        """
        boxes = [node for node in self.fixed_boxes if not self.newly_shown(node)]
        if not boxes:
            return
        # What a state newly shows is left out, with all it holds: the look is not judged with it.
        excused = [node for node in self.fixed_boxes if node not in boxes]
        excused += [node for node in self.new_boxes if node not in excused and self.fixed_root(node) is not None]
        flow = [item for item in texts if self.fixed_root(item[0].node) is None]
        sets: dict[tuple[int, ...], list[tuple[Line, tuple[int, int, int, int], tuple[int, int]]]] = {}
        for line, box in flow:
            above = tuple(index for index, node in enumerate(boxes) if self.lies_over(node, node.paint, line))
            span = self.offsets(line) if above and not self.under_new(line) else None
            if span:
                sets.setdefault(above, []).append((line, box, span))
        if not sets:
            return
        stuck = self.page_stuck
        for index, node in enumerate([*boxes, *excused, *stuck]):
            self.mark(node, "fixed", str(index))
        hidden = "".join(self.fixed_rule(len(boxes) + index, node, "opacity:0") for index, node in enumerate(excused))
        x, y = round(self.scrolled[0]), round(self.scrolled[1])
        # Lines in a box that sticks to the page are judged apart, with that box alone of those left in its place. Each is
        # listed by the number the page keeps it by.
        apart: dict[tuple[Node, ...], dict[int, tuple[Line, tuple[int, int, int, int]]]] = {}
        try:
            try:
                self.page.call("Emulation.setDefaultBackgroundColorOverride", {"color": {"r": 0, "g": 0, "b": 0, "a": 0}})
                for above, members in sets.items():
                    self.show_alone(boxes, above, hidden)
                    asked = [{"box": [box[0] - x, box[1] - y, box[2] - x, box[3] - y],
                              "step": max(8, line.box[3] - line.box[1]), "span": span} for line, box, span in members]
                    asking = {"picture": shot(x, y, self.width, self.height), "lines": asked}
                    numbers = self.page.evaluate(f"({FIND_HIDDEN})({json.dumps(asking)})")
                    for (line, box, _), number_kept in zip(members, numbers):
                        if number_kept is not None:
                            holders = tuple(item for item in stuck if item in line.node.chain())
                            apart.setdefault(holders, {})[number_kept] = (line, box)
            finally:
                restore("Emulation.setDefaultBackgroundColorOverride", {})
            chosen = self.page.evaluate(f"({CHOOSE_OFFSETS})({json.dumps([list(group) for group in apart.values()])})")
        finally:
            restore("Runtime.evaluate", {"expression": "delete window.__ffhHidden"})
        if apart:
            for node in self.nodes:
                if node.style and node.style["backdrop-filter"] != "none":
                    self.mark(node, "sharp", node.pseudo or "self")
        held = [node for node in self.nodes if node.style and self.fixed_root(node) in boxes and not self.newly_shown(node)]
        inside = set(held)
        own: list[tuple[Line, tuple[int, int, int, int]]] = []
        for line in self.lines:
            if line.seen and line.node in inside:
                left, right = max(0, math.floor(line.seen[0])), min(self.content[0], math.ceil(line.seen[2]))
                if right > left:
                    own.append((line, (left, math.floor(line.seen[1]), right, math.ceil(line.seen[3]))))
        faint: dict[Node, tuple[float, float]] = {}
        for (holders, waiting), rounds in zip(apart.items(), chosen):
            gone = [(index, box) for index, box in enumerate(stuck, len(boxes) + len(excused)) if box not in holders]
            left_out = hidden + "".join(self.leave_out(index, box, boxes) for index, box in gone)
            shown = [item for item in flow if not any(box in item[0].node.chain() for _, box in gone)]
            for offset, served in rounds:
                self.judge_at(shot, offset, [waiting[at] for at in served], shown, own, boxes, held, left_out, faint)
        self.too_faint(faint)

    def offsets(self, line: Line) -> tuple[int, int] | None:
        """The first and last offset at which the line is whole on the screen: how far down the fixed boxes then lie
        against it, once the page and the boxes around the line that scroll it have brought it there. None where no
        scroll position shows it whole.
        """
        top, bottom = line.box[1], line.box[3]
        if bottom - top > self.height:
            return None
        low = high = 0.0
        for item, view in self.scrollers(line.node):
            size = self.scale(item)
            done, room = item.scroll[1] * size, (item.scroll[3] - item.client[3]) * size
            low, high = max(low - done, bottom - view[3] - 0.5), min(high + room - done, top - view[1] + 0.5)
        if low > high:
            return None
        at = self.scrolled[1]
        # A lock that comes with what a state newly shows is that box's, not the page's.
        if not self.locked or self.new_boxes:
            stuck = [item for item in line.node.chain()
                     if item.style and item.style["position"] == "sticky" and self.scroll_container(item) is None]
            ends = []
            for end in (-at, max(0.0, self.content[1] - self.height) - at):
                held = max((self.shifted(item, end) for item in stuck), key=abs, default=0.0) if abs(end) > 1 else 0.0
                ends.append(end - held)
            low, high = low + ends[0], high + ends[1]
        first = math.ceil(max(low, bottom - self.height - at) - 0.5)
        last = math.floor(min(high, top - at) + 0.5)
        return (first, last) if first <= last else None

    def leave_out(self, index: int, box: Node, boxes: list[Node]) -> str:
        """Rules that take the box marked `index` out of the renders, but none of the fixed boxes it holds."""
        within = [at for at, item in enumerate(boxes) if box in item.chain()]
        if not within:
            return self.fixed_rule(index, box, "opacity:0")
        return (self.fixed_rule(index, box, "visibility:hidden")
                + "".join(self.fixed_rule(at, boxes[at], "visibility:visible") for at in within))

    def show_alone(self, boxes: list[Node], above: tuple[int, ...], hidden: str) -> None:
        """Leave on the page only the boxes `above` of the marked fixed ones, on no ground."""
        self.page.evaluate("window.__ffhProbe.untag('data-ffh-flow')")
        self.page.evaluate(f"({TAG_OUTSIDE})({json.dumps([str(index) for index in above if not boxes[index].pseudo])})")
        rules = (marked_rule("flow", "1", "visibility:hidden", "", "::before", "::after", "::marker")
                 + marked_rule("flow", "1", "background:transparent", ":is(html,body)")
                 + "".join(self.fixed_rule(index, boxes[index], "visibility:visible") for index in above))
        self.page.evaluate(f"window.__ffhProbe.mode({json.dumps(rules + hidden)}, false)")

    def judge_at(self, shot: Any, offset: int, met: list[tuple[Line, tuple[int, int, int, int]]],
                 flow: list[tuple[Line, tuple[int, int, int, int]]], own: list[tuple[Line, tuple[int, int, int, int]]],
                 boxes: list[Node], held: list[Node], hidden: str, faint: dict[Node, tuple[float, float]]) -> None:
        """Render the fixed boxes `offset` px lower and record what they then do to the texts `met`."""
        shifted = self.lowered(own, offset)
        pairs: list[tuple[Line, Line, Box]] = []
        for one, _ in met:
            for other, _ in shifted:
                shared = meet(one.seen, other.seen) if one.seen and other.seen else None
                if (shared and shared[2] - shared[0] > 2 and shared[3] - shared[1] > 2
                        and self.lies_over(other.node, other.paint, one)):
                    pairs.append((one, other, shared))
        results, struck = self.analyse(shot, met + shifted, pairs, self.moves(boxes, offset) + hidden,
                                       drawn=flow + shifted, sharp=SHARP_CSS)
        self.vanished.update(line.node for line, _, result in results
                             if line.faded and result["worst"] is not None and result["worst"] < 1.05)
        for under, over, shared in pairs:
            if (under, over, shared) in struck and under.node not in self.vanished and over.node not in self.vanished:
                self.found.append(("overlapped", under.node, f"overlaps {self.path(over.node)}", None))
        asked = {line for line, _ in met}
        covered: list[tuple[Line, Point]] = []
        for line, origin, result in results:
            if line not in asked:
                continue
            if result["covered"] and line.node not in self.vanished:
                covered.append((line, (result["covered"][0] + origin[0], result["covered"][1] + origin[1])))
            self.weigh(faint, line, result["worst"])
        if not covered:
            return
        # What covers a line with every fixed box taken away is the matter of the judgement at rest.
        rows = {line for line, _ in covered}
        bare = "".join(self.fixed_rule(index, box, "opacity:0") for index, box in enumerate(boxes)) + hidden
        rest, _ = self.analyse(shot, [item for item in met if item[0] in rows], [], bare, drawn=flow, sharp=SHARP_CSS)
        otherwise = {line for line, _, result in rest if result["covered"]}
        left = [(line, point, held) for line, point in covered if line not in otherwise]
        for (line, _, _), cover in zip(left, self.covers(shot, left, offset, self.moves(boxes, offset) + hidden)):
            if cover is not None:
                self.found.append(("overlapped", line.node, f"under {self.path(cover)}", None))

    def paged(self, shot: Any, texts: list[tuple[Line, tuple[int, int, int, int]]], boxes: list[Node]) -> None:
        """A fixed box prints on every page: judge the page's text without it, then against every page.

        What of a box lies below the page area prints at the top of every page after the document's first, and what
        lies above it at the foot of every page before the document's last.
        """
        for index, box in enumerate(boxes):
            self.mark(box, "fixed", str(index))
        own = [item for item in texts if self.fixed_root(item[0].node) is not None]
        flow = [item for item in texts if self.fixed_root(item[0].node) is None]
        moving: list[tuple[Line, tuple[int, int, int, int]]] = []  # a box's texts, what lies above the area included
        for line in self.lines:
            if line.seen and self.fixed_root(line.node) is not None:
                x0, x1 = max(0, math.floor(line.seen[0])), min(self.content[0], math.ceil(line.seen[2]))
                if x1 > x0:
                    moving.append((line, (x0, math.floor(line.seen[1]), x1, math.ceil(line.seen[3]))))
        in_place = {line for line, _ in own}
        held = [node for node in self.nodes if node.style and self.fixed_root(node) in boxes]
        extents = {box: around([corner for node in held if self.fixed_root(node) is box and not undisplayed(node)
                                for corner in corners(node.bounds)]) for box in boxes}
        pages = self.print_pages()
        self.judge(shot, flow, [pair for pair in self.meeting
                                if all(self.fixed_root(line.node) is None for line in pair[:2])],
                   [node for node in self.nodes if self.fixed_root(node) is None],
                   "".join(self.fixed_rule(index, box, "opacity:0") for index, box in enumerate(boxes)),
                   painted=self.in_place(shot, flow, moving, boxes, list(extents.values()), pages))
        self.judge(shot, own, [pair for pair in self.meeting if pair[0] in in_place and pair[1] in in_place], self.nodes,
                   drawn=texts)
        judged: list[tuple[int, Page]] = []  # the pages this pass judges text on
        for number, page in enumerate(pages):
            on_page = [item for item in flow if page.holds(item[1])]
            if on_page:
                judged.append((number, page))
                self.against(shot, on_page, page, page.top, self.elsewhere_on(number, page), flow, moving, boxes, held, extents)
        self.repeated(shot, judged, flow, moving, boxes, held, extents)

    def elsewhere_on(self, number: int, page: Page) -> tuple[bool, bool]:
        """Whether a box's part below the area, and its part above it, print on this page too."""
        return number > 0 or self.later_pass(), page.last < self.flow_end - 0.5

    def against(self, shot: Any, words: list[tuple[Line, tuple[int, int, int, int]]], page: Page, top: float,
                also: tuple[bool, bool], flow: list[tuple[Line, tuple[int, int, int, int]]],
                moving: list[tuple[Line, tuple[int, int, int, int]]], boxes: list[Node], held: list[Node],
                extents: dict[Node, Box], hidden: str = "") -> None:
        """Compare `words` with every part of each fixed box that prints on `page`, the page's top lying at `top`.

        `hidden` keeps the boxes that are not compared out of the render.
        """
        height = self.height
        for shift, here in ((0, True), (-height, also[0]), (height, also[1])):
            if not here:
                continue
            parts: dict[Node, Box] = {}  # what of each box prints there, in the page's own coordinates
            for box, (x0, y0, x1, y1) in extents.items():
                low, high = (y0, y1)
                if shift < 0:
                    low = max(y0, height)
                elif shift > 0:
                    low, high = max(y0, -height), min(y1, 0)
                else:
                    low, high = max(y0, 0), min(y1, height)
                if high > low:
                    parts[box] = lower((x0, low, x1, high), shift)
            met = [item for item in words if any(
                meet(item[1], lower(part, top)) and not self.reserved(item[0].node, part, page) for part in parts.values())]
            if met:
                self.over(shot, met, flow, moving, boxes, held, top + shift, parts, page, hidden)

    def repeated(self, shot: Any, judged: list[tuple[int, Page]], flow: list[tuple[Line, tuple[int, int, int, int]]],
                 moving: list[tuple[Line, tuple[int, int, int, int]]], boxes: list[Node], held: list[Node],
                 extents: dict[Node, Box]) -> None:
        """Compare the words of each table head and foot where the pages the table runs on to repeat them."""
        away = {box for box in boxes if self.misplaced(box)}
        hidden = "".join(self.fixed_rule(index, box, "opacity:0") for index, box in enumerate(boxes) if box in away)
        moving = [item for item in moving if self.fixed_root(item[0].node) not in away]
        held = [node for node in held if self.fixed_root(node) not in away]
        extents = {box: extent for box, extent in extents.items() if box not in away}
        words: dict[tuple[Node, Node], list[tuple[Line, tuple[int, int, int, int]]]] = {}
        for line in [*self.lines, *self.elsewhere]:  # a head first printed on page one is among those left out
            box = meet(line.seen, (0, 0, *self.content)) if line.seen and self.fixed_root(line.node) is None else None
            if not box:
                continue
            chain = list(line.node.chain())
            for part, table in zip(chain, chain[1:]):
                if table.tag == "table" and part in (self.repeating(table, "top"), self.repeating(table, "bottom")):
                    words.setdefault((table, part), []).append(
                        (line, (math.floor(box[0]), math.floor(box[1]), math.ceil(box[2]), math.ceil(box[3]))))
        for (table, part), lines in words.items():
            if part.bounds[3] - part.bounds[1] > self.height / 4 + 0.5:  # too deep to repeat
                continue
            places: dict[float, tuple[bool, bool, Page]] = {}  # one comparison serves the pages where the place is the same
            for number, page in judged:
                top = self.repeat_top(table, part, page)
                if top is not None:
                    below, above = self.elsewhere_on(number, page)
                    old = places.get(top, (False, False, page))
                    places[top] = (old[0] or below, old[1] or above, old[2])
            for top, (below, above, page) in places.items():
                self.against(shot, lines, page, top, (below, above), flow, moving, boxes, held, extents, hidden)

    def misplaced(self, box: Node) -> bool:
        """Whether Chrome prints a fixed box at another place than this layout puts it.

        Chrome places one by the first page's area, so at another height only a box that lies as far down the page as in
        that area's layout stands where this one shows it.
        """
        if self.pages is None or self.height == self.pages.first[1]:
            return False
        placed = self.pages.placed.get(box.backend)
        return placed is None or abs(box.bounds[1] - placed) > 1

    def repeat_top(self, table: Node, part: Node, page: Page) -> float | None:
        """Where down the document a page's top would lie for the table's head or foot to stand where `page` repeats it."""
        if table.bounds[1] >= page.last - 0.5 or table.parent is None:
            return None
        if part is self.repeating(table, "top"):  # repeated at the top of each page the table continues onto
            if not table.bounds[1] < page.first - 0.5 < table.bounds[3] - 1:
                return None
            return part.bounds[1] - self.head_room(table.parent, page.first)
        if not (table.bounds[3] > page.last + 0.5 and page.first < table.bounds[3]):  # the table goes on after
            return None
        rows = [row for row in self.nodes if row.tag == "tr" and row.style and not undisplayed(row)
                and next((item for item in row.chain() if item.tag == "table"), None) is table
                and not self.in_repeat(row, table)]
        if any(row.bounds[1] < page.last - 0.5 and row.bounds[3] > page.last + 0.5 for row in rows):  # inside a row
            foot = self.end - self.foot_room(table.parent) - (part.bounds[3] - part.bounds[1])
        else:
            ends = [row.bounds[3] for row in rows if page.first - 0.5 < row.bounds[3] <= page.last + 0.5]
            if not ends:
                return None
            foot = max(ends) - page.top
        return part.bounds[1] - foot

    def print_pages(self) -> list[Page]:
        """The pages this pass judges, a stretch between two forced breaks at a time, each stretch starting a page.

        A stretch after a forced break starts below what the boxes it cuts repeat. In a later pass the first stretch's
        page two starts at the first line or box left over from page one.
        """
        atoms = self.atoms()
        starts = [0.0, *self.breaks, self.flow_end]
        pages: list[Page] = []
        for at, (start, end) in enumerate(zip(starts, starts[1:])):
            # A box that holds a margin ending the flow reaches past where the last page ends.
            inside = [replace(atom, bottom=min(atom.bottom, self.flow_end)) for atom in atoms if start - 0.5 <= atom.top < end - 0.5]
            top = first = start
            if not at and self.later_pass():
                left = [atom for atom in inside if atom.left_over]
                if not left:
                    continue
                opening = min(left, key=lambda atom: atom.top)
                first = opening.top
                top = first - self.head_room(opening.node, first)
            elif at and inside:
                top = first - self.head_room(min(inside, key=lambda atom: atom.top).node, first)
            found = self.page_starts(top, first, end, inside)
            lasts = [*(following for _, following in found[1:]), end]
            pages.extend(Page(top, first, last) for (top, first), last in zip(found, lasts))
        return pages

    def atoms(self) -> list[Atom]:
        """Everything in the flow that a page break does not cut in two."""
        taken: dict[int, int] = self.pages.taken if self.pages else {}
        whole: set[int] = self.pages.whole if self.pages else set()
        atoms: list[Atom] = []
        rows: dict[Node, list[int]] = {}
        below = self.below_glyphs()
        for line in self.readable:
            node = line.node
            if line.control or line.seen is None or out_of_flow(node):
                continue
            block = self.block(node)
            heights = [pixels(item.style["line-height"]) * self.scale(item) for item in (node, block)
                       if item.style and item.style["line-height"] != "normal"]
            top, bottom = line.box[1], line.box[3]
            if heights and not node.svg:  # the page breaks between line boxes, not between the glyphs in them
                tall = max(heights)  # Chrome sets a whole number of px of the leading above the glyph box
                top -= math.floor((tall - (bottom - top)) / 2 + LAYOUT_NOISE)
                bottom = top + tall
            elif not node.svg:
                bottom += below.get(self.font_of(line), 0.0) * self.scale(node)
            row = next((item for item in node.chain() if item.tag == "tr"), None)
            if row:
                rows.setdefault(row, []).append(len(atoms))
            atoms.append(Atom(node, top, bottom, block, line.end > taken.get(line.source or node.backend, 0)))
        for row, inside in rows.items():  # a row moves whole with its first line, and ends with its last
            highest, lowest = min(atoms[at].top for at in inside), max(atoms[at].bottom for at in inside)
            for at in inside:
                atom = atoms[at]
                atoms[at] = replace(atom, top=min(row.bounds[1], atom.top) if atom.top <= highest + 1 else atom.top,
                                    bottom=max(row.bounds[3], atom.bottom) if atom.bottom >= lowest - 1 else atom.bottom)
        for node in self.nodes:
            if node.style is None or node.pseudo or undisplayed(node) or out_of_flow(node):
                continue
            replaced = node.tag in REPLACED and not (node.svg and node.parent and node.parent.svg)
            avoids = not node.svg and node.style["break-inside"].startswith("avoid")
            top, bottom = node.bounds[1], node.bounds[3]
            if (replaced or avoids) and 0 < bottom - top <= self.end + LAYOUT_NOISE:
                atoms.append(Atom(node, top, bottom, left_over=node.backend not in whole))
        return atoms

    def font_of(self, line: Line) -> tuple[str, ...]:
        return tuple(line.style[name] for name in ("font-family", "font-weight", "font-style", "font-size"))

    def below_glyphs(self) -> dict[tuple[str, ...], float]:
        """What a `normal` line adds below its glyph box, in its own px, for each font, weight, style, and size.

        Read from the page's own layout where two such lines follow each other in a block, or else where one is alone in
        its block.
        """
        blocks: dict[Node, list[Line]] = {}
        for line in self.readable:
            if not line.control and not line.node.svg and not out_of_flow(line.node):
                blocks.setdefault(self.block(line.node), []).append(line)
        followed: dict[tuple[str, ...], float] = {}
        alone: dict[tuple[str, ...], float] = {}

        def keep(found: dict[tuple[str, ...], float], font: tuple[str, ...], extra: float, glyphs: float) -> None:
            extra = round(extra * 64) / 64
            if 0 <= extra < glyphs / 2:  # more than that is room something else takes
                found[font] = min(extra, found.get(font, extra))

        for block, lines in blocks.items():
            rows: list[list[Line]] = []
            for line in sorted(lines, key=lambda item: item.box[1]):
                if rows and line.box[1] < max(other.box[3] for other in rows[-1]) - 1:
                    rows[-1].append(line)
                else:
                    rows.append([line])
            fonts: list[tuple[str, ...] | None] = []  # the one font a row of `normal` lines is set in
            for row in rows:
                normal = all(item.style and item.style["line-height"] == "normal"
                             for line in row for item in (line.node, block))
                one = {self.font_of(line) for line in row}
                fonts.append(one.pop() if normal and len(one) == 1 else None)
            for row, following, font, other in zip(rows, rows[1:], fonts, fonts[1:]):
                if font and font == other:
                    size, box = self.scale(row[0].node), row[0].box
                    glyphs = (box[3] - box[1]) / size
                    keep(followed, font, (following[0].box[1] - box[1]) / size - glyphs, glyphs)
            if len(rows) == 1 and fonts[0] and block.style:
                size, box = self.scale(rows[0][0].node), rows[0][0].box
                style = block.style
                top = block.bounds[1] + (pixels(style["padding-top"]) + pixels(style["border-top-width"])) * size
                bottom = block.bounds[3] - (pixels(style["padding-bottom"]) + pixels(style["border-bottom-width"])) * size
                if abs(box[1] - top) < 0.5:
                    keep(alone, fonts[0], (bottom - box[3]) / size, (box[3] - box[1]) / size)
        return {**alone, **followed}

    def page_starts(self, top: float, first: float, end: float, atoms: list[Atom]) -> list[tuple[float, float]]:
        """The top and the first content of each page of a stretch, from the page that `top` and `first` begin.

        A page holds what ends within its height rounded up, less the heads, feet, and cloned edges that each page of a
        box it cuts repeats. The next page starts at the first line, picture, or box avoiding a break that does not fit,
        moved back as Chrome keeps lines and headings together. An estimate, which floats, grids, and columns can miss.
        """
        found = [(top, first)]
        while True:
            top, first = found[-1]
            limit = top + self.end
            unfit = [atom for atom in atoms
                     if atom.top > first + 0.5 and atom.bottom > limit - self.foot_room(atom.node) + LAYOUT_NOISE]
            atom = min(unfit, key=lambda item: item.top, default=None)
            if atom is None and end <= limit + 0.5 or limit <= first + 0.5:
                return found
            if atom is None or atom.top - self.margin_above(atom) > limit + 0.5:  # the page ends inside an empty box
                found.append((limit, limit))
            else:
                cut = self.kept_together(atom, first, atoms)
                found.append((cut - self.head_room(atom.node, cut), cut))

    def margin_above(self, atom: Atom) -> float:
        """The margin over what starts where the atom does, which a page starting there drops."""
        return max((pixels(item.style["margin-top"]) for item in atom.node.chain()
                    if item.style and abs(item.bounds[1] - atom.top) <= 2), default=0.0)

    def kept_together(self, atom: Atom, first: float, atoms: list[Atom]) -> float:
        """Where the next page starts when `atom` is the first that does not fit: moved back to what Chrome moves with it."""
        cut = atom.top
        block = atom.block
        if block is not None and block.style:
            rows: list[float] = []
            for top in sorted(item.top for item in atoms if item.block is block):
                if not rows or top - rows[-1] > 4:
                    rows.append(top)
            here = [top for top in rows if top >= first - 0.5]
            fit = sum(top < atom.top - 4 for top in here)
            orphans, widows = int(block.style["orphans"] or 2), int(block.style["widows"] or 2)
            if fit < orphans and len(here) == len(rows):  # the whole paragraph moves
                cut = block.bounds[1] if first + 0.5 < block.bounds[1] < cut else here[0]
            elif len(here) - fit < widows and len(here) - widows >= orphans:
                cut = here[len(here) - widows]
            if cut <= first + 0.5:  # already at the top of its page, so it is cut where it stops fitting
                cut = atom.top
        for item in atom.node.chain():  # a table or cloned box whose first content does not fit moves whole
            if ((item.tag == "table" or cloned(item)) and first + 0.5 < item.bounds[1] < cut and not any(
                    other.top < cut - 0.5 and item in other.node.chain() and not self.in_repeat(other.node, item, "top")
                    for other in atoms)):
                cut = item.bounds[1]
        kept = [node for node in self.nodes if node.style and not node.pseudo and not node.svg and not undisplayed(node)
                and (node.style["break-after"].startswith("avoid") or node.style["break-before"].startswith("avoid"))
                and not out_of_flow(node)]
        while True:
            above = [item for item in atoms if first - 0.5 <= item.top < cut - 0.5]
            back = cut
            for node in kept:
                assert node.style
                top, bottom = node.bounds[1], node.bounds[3]
                if (node.style["break-after"].startswith("avoid") and first + 0.5 < top < back - 0.5 and bottom <= back + 0.5
                        and not any(bottom - 0.5 <= item.top < back - 0.5 for item in above)):
                    back = top
                elif node.style["break-before"].startswith("avoid") and abs(top - back) <= 1 and above:
                    previous = max(item.top for item in above)
                    back = previous if previous > first + 0.5 else back
            if back >= cut - 0.5:
                return cut
            cut = back

    def repeating(self, table: Node, side: str) -> Node | None:
        """The head (`top`) or foot (`bottom`) that each page of a table repeats: the first of its children laid out as
        one, whatever its tag, where it avoids a break inside it."""
        group = "table-header-group" if side == "top" else "table-footer-group"
        part = next((child for child in table.children if child.style and child.style["display"] == group), None)
        return part if part and part.style and part.style["break-inside"] in ("avoid", "avoid-page") else None

    def in_repeat(self, node: Node, table: Node, *sides: str) -> bool:
        """Whether the node is in a part of the table that each page repeats, at one of `sides` or else at either."""
        chain = set(node.chain())
        return any(self.repeating(table, side) in chain for side in sides or ("top", "bottom"))

    def repeat_depth(self, table: Node, side: str) -> float:
        """How deep the head or foot is that each page of a table repeats: none where it is over a quarter of a page."""
        part = self.repeating(table, side)
        height = part.bounds[3] - part.bounds[1] if part else 0.0
        return height if height <= self.height / 4 + 0.5 else 0.0

    def clone_depth(self, node: Node, side: str) -> float:
        assert node.style
        return (pixels(node.style[f"padding-{side}"]) + pixels(node.style[f"border-{side}-width"])) * self.scale(node)

    def head_room(self, node: Node, cut: float) -> float:
        """How much of a page's top is taken by what the boxes around `node` repeat when they are cut at `cut`."""
        room = 0.0
        for item in node.chain():
            if item.bounds[1] >= cut - 0.5:
                continue
            if item.tag == "table" and not self.in_repeat(node, item):
                room += self.repeat_depth(item, "top")
            elif cloned(item):
                room += self.clone_depth(item, "top")
        return room

    def foot_room(self, node: Node) -> float:
        """How much of a page's foot is taken by what the boxes around `node` repeat on each page they are on."""
        room = 0.0
        for item in node.chain():
            if item.tag == "table" and not self.in_repeat(node, item):
                room += self.repeat_depth(item, "bottom")
            elif cloned(item):
                room += self.clone_depth(item, "bottom")
        return room

    def reserved(self, node: Node, part: Box, page: Page) -> bool:
        """Whether room that the page reserves keeps the node clear of `part` of a fixed box, at least as deep as the box
        reaches from that edge: a table's repeated head after its first page or foot before its last, or a cloned edge.

        A table's own head or foot reserves no room for what is in it.
        """
        bottom = (part[1] + part[3]) / 2 > self.height / 2
        reach = self.height - part[1] if bottom else part[3]
        side = "bottom" if bottom else "top"
        for item in node.chain():
            if cloned(item) and self.clone_depth(item, side) >= reach - 0.5:
                return True
            if (item.tag == "table" and not self.in_repeat(node, item)
                    and (item.bounds[3] > page.last + 0.5 if bottom else item.bounds[1] < page.first - 0.5)
                    and self.repeat_depth(item, side) >= reach - 0.5):
                return True
        return False

    def in_place(self, shot: Any, flow: list[tuple[Line, tuple[int, int, int, int]]],
                 own: list[tuple[Line, tuple[int, int, int, int]]], boxes: list[Node], extents: list[Box],
                 pages: list[Page]) -> dict[Line, float]:
        """Each line's contrast where a fixed box lies behind or over it on the line's own page, as it prints there.

        A box that the room a table or a cloned edge reserves keeps clear of the line is left out of its reading.
        """
        read: dict[tuple[float, tuple[int, ...]], list[tuple[Line, tuple[int, int, int, int]]]] = {}
        for item in flow:
            page = next((one for one in pages if one.holds(item[1])), None)
            if page is None:
                continue
            met, spared = [], []
            for index, (x0, y0, x1, y1) in enumerate(extents):
                if y0 >= self.height:
                    continue
                part = (x0, y0, x1, min(y1, self.height))
                if self.reserved(item[0].node, part, page):
                    spared.append(index)
                elif meet(item[1], lower(part, page.top)):
                    met.append(index)
            if met:
                read.setdefault((page.top, tuple(spared)), []).append(item)
        worst: dict[Line, float] = {}
        for (offset, left_out), lines in read.items():
            hidden = "".join(self.fixed_rule(index, boxes[index], "opacity:0") for index in left_out)
            gone = [boxes[index] for index in left_out]
            shown = [item for item in own if self.fixed_root(item[0].node) not in gone]
            results, _ = self.analyse(shot, lines, [], self.moves(boxes, offset) + hidden,
                                      drawn=[*flow, *self.lowered(shown, offset)])
            # A line wholly covered shows no ratio here and keeps the one read without the boxes.
            worst.update((line, result["worst"]) for line, _, result in results if result["worst"] is not None)
        return worst

    def fixed_rule(self, index: int, box: Node, declarations: str) -> str:
        """A rule for the fixed box marked `index`: for the pseudo-element itself where the box is one."""
        return marked_rule("fixed", str(index), declarations, f"::{box.pseudo}" if box.pseudo else "")

    def moves(self, boxes: list[Node], offset: float) -> str:
        """Rules that set the marked fixed boxes `offset` px down the page."""
        rules = ""
        for index, node in enumerate(boxes):
            assert node.style
            moved_by = node.style["translate"]  # the box's own translation, which the move adds to
            x, y = [*(split_outside(moved_by, " ") if moved_by != "none" else []), "0px", "0px"][:2]
            # A fixed box moved out of the viewport can paint over text it lies under. An absolute one at the same
            # place does not, and lies at the same place where no ancestor is positioned.
            positioned = any(item.style and item.style["position"] != "static" for item in node.chain() if item is not node)
            position = "" if positioned else "position:absolute;"
            # On screen, a box made absolute stays behind where the page has scrolled itself.
            down = offset if positioned or self.printing else offset + self.scrolled[1]
            # The move is in the box's own px, which every zoom on it and around it paints larger or smaller.
            rules += self.fixed_rule(index, node, f"{position}translate:{x} calc({y} + {down / self.unit(node)}px)")
        return rules

    def lowered(self, texts: list[tuple[Line, tuple[int, int, int, int]]], offset: float,
                ) -> list[tuple[Line, tuple[int, int, int, int]]]:
        """Copies of the texts set `offset` px down, as much of each as stays on the page."""
        result = []
        for line, (x0, y0, x1, y1) in texts:
            if line.seen:
                box = (x0, max(0, math.floor(y0 + offset)), x1, min(self.content[1], math.ceil(y1 + offset)))
                if box[3] > box[1]:
                    result.append((replace(line, box=lower(line.box, offset), seen=lower(line.seen, offset)), box))
        return result

    def over(self, shot: Any, met: list[tuple[Line, tuple[int, int, int, int]]], flow: list[tuple[Line, tuple[int, int, int, int]]],
             own: list[tuple[Line, tuple[int, int, int, int]]], boxes: list[Node], held: list[Node], offset: float,
             parts: dict[Node, Box], page: Page, hidden: str = "") -> None:
        """Render the fixed boxes `offset` px lower and record what they then cover of one page."""
        shifted = self.lowered(own, offset)
        pairs: list[tuple[Line, Line, Box]] = []
        for one, _ in met:
            for other, _ in shifted:
                shared = meet(one.seen, other.seen) if one.seen and other.seen else None
                if shared and shared[2] - shared[0] > 2 and shared[3] - shared[1] > 2:
                    under, above = sorted((one, other), key=lambda line: (line.paint, line.node.order))
                    pairs.append((under, above, shared))

        def spared(line: Line, box: Node | None) -> bool:
            return box is not None and box in parts and self.reserved(line.node, parts[box], page)

        results, struck = self.analyse(shot, met + shifted, pairs, self.moves(boxes, offset) + hidden, ground=False,
                                       drawn=flow + shifted)
        content = {line for line, _ in met}
        for under, above, shared in pairs:
            beneath, pinned = (under, above) if under in content else (above, under)
            if ((under, above, shared) in struck and not spared(beneath, self.fixed_root(pinned.node))
                    and under.node not in self.vanished and above.node not in self.vanished):
                self.found.append(("overlapped", under.node, f"overlaps {self.path(above.node)}", None))
        hit = [(line, (result["covered"][0] + origin[0], result["covered"][1] + origin[1]), held)
               for line, origin, result in results
               if line in content and result["covered"] and line.node not in self.vanished]
        for (line, _, _), cover in zip(hit, self.covers(shot, hit, offset, self.moves(boxes, offset) + hidden)):
            if cover is not None and not spared(line, self.fixed_root(cover)):
                self.found.append(("overlapped", line.node, f"under {self.path(cover)}", None))

    def faults(self) -> list[Fault]:
        result = []
        for kind, node, detail, clipper in self.found:
            parents = tuple(item.tag for item in node.chain() if item is not node)
            like = (kind, node.tag, node.pseudo, tuple(sorted(node.attrs.get("class", "").split())), parents, detail)
            words = " ".join(run[0] for run in node.runs) or "".join(node.words)
            result.append(Fault(node.order, kind, detail, self.path(node), like, " ".join(words.split())[:60],
                                self.path(clipper) if clipper is not None else None))
        return result


class CanvasLayout(Layout):
    """A layout that also places each canvas a closed shadow root holds, under the element that hosts the root, and
    notes those roots and what the browser drew for each `use`."""

    def __init__(self, page: Connection, width: int, height: int) -> None:
        self.closed: dict[Node, Node] = {}  # each canvas of a closed shadow root, and the element that hosts the root
        self.closed_roots: list[int] = []  # each closed shadow root, by backend id
        self.drawn: dict[int, str] = {}  # each `use`, by backend id, and the `id` of what the browser drew for it
        super().__init__(page, width, height, False)

    def add(self, raw: dict[str, Any], parent: Node | None, tree: int) -> None:
        at = len(self.nodes)
        super().add(raw, parent, tree)
        host = self.nodes[at]
        self.note_drawn(raw)
        for root in raw.get("shadowRoots", []):
            if root.get("shadowRootType") == "closed":
                self.closed_roots.append(root["backendNodeId"])
                for child in root.get("children", []):
                    self.add_closed(child, host, host)

    def note_drawn(self, raw: dict[str, Any]) -> None:
        """Note a `use`'s copy, which the browser draws in a shadow root of its own, by the `id` it was found by."""
        if raw.get("localName") != "use":
            return
        for root in raw.get("shadowRoots", []):
            for copy in root.get("children", []):
                flat = copy.get("attributes", [])
                ident = dict(zip(flat[::2], flat[1::2])).get("id")
                if ident:
                    self.drawn[raw["backendNodeId"]] = ident

    def add_closed(self, raw: dict[str, Any], parent: Node, host: Node) -> None:
        """Take in an element no selector reaches; it is kept out of the nodes the layout names."""
        if raw.get("nodeType") != 1:
            return
        flat = raw.get("attributes", [])
        node = Node(parent, str(raw.get("localName") or ""), dict(zip(flat[::2], flat[1::2])),
                    backend=raw["backendNodeId"], tree=-1, order=host.order)
        self.by_backend[node.backend] = node
        self.note_drawn(raw)
        if node.tag == "canvas":
            self.closed[node] = host
        roots = raw.get("shadowRoots", [])
        self.closed_roots += [root["backendNodeId"] for root in roots if root.get("shadowRootType") == "closed"]
        inner = [child for root in roots for child in root.get("children", [])]
        for child in [*inner, *raw.get("children", [])]:
            self.add_closed(child, node, host)

    def canvases(self, area: Box, blank: list[str]) -> list[tuple[int, str, Node, tuple[int, int, int, int]]]:
        """Each canvas an image of `area` shows at least 2 px of each way, but for those `blank` names: its place in the
        document, its name, its node, and the box of it the image shows."""
        found: list[tuple[int, str, Node, tuple[int, int, int, int]]] = []
        for node in [*self.nodes, *self.closed]:
            if node.tag != "canvas" or node.svg or node.pseudo or node.style is None or undisplayed(node):
                continue
            host = self.closed.get(node)
            name = self.path(host or node)
            box = None if name in blank else self.shown_box(node, area)
            if box:
                found.append(((host or node).order, name, node, box))
        return sorted(found, key=lambda item: item[0])

    def shown_box(self, node: Node, area: Box) -> tuple[int, int, int, int] | None:
        """The whole pixels around what of the node's content box lies in `area` once every clip has cut it."""
        style = node.style
        if style is None:
            return None
        frame = self.frame(node)
        left, top, width, height = node.client
        inner: Box = (0, 0, frame.width, frame.height)
        if width or height:
            inner = (left + pixels(style["padding-left"]), top + pixels(style["padding-top"]),
                     left + width - pixels(style["padding-right"]), top + height - pixels(style["padding-bottom"]))
        seen = meet(around(frame.corners(inner)), area)
        for _, cut, across, down, _, _ in self.clips(node):
            if seen is None:
                break
            seen = meet(seen, (cut[0] if across != "visible" else seen[0], cut[1] if down != "visible" else seen[1],
                               cut[2] if across != "visible" else seen[2], cut[3] if down != "visible" else seen[3]))
        if seen is None or seen[2] - seen[0] < 2 or seen[3] - seen[1] < 2:
            return None
        return math.floor(seen[0]), math.floor(seen[1]), math.ceil(seen[2]), math.ceil(seen[3])


def entries(ident: str, context: str, faults: list[Fault]) -> list[dict[str, Any]]:
    """One entry per fault, in document order; an element faulted in more than one layout counts once."""
    result: list[dict[str, Any]] = []
    groups: dict[tuple[Any, ...], dict[str, Any]] = {}
    counted: set[tuple[str, str]] = set()
    for fault in sorted(faults, key=lambda item: (item.order, KINDS.index(item.kind))):
        if (fault.kind, fault.path) in counted:
            continue
        counted.add((fault.kind, fault.path))
        keys: list[tuple[Any, ...]] = [fault.like]
        if fault.clipper is not None:
            keys.append((fault.kind, fault.clipper))
        group = next((groups[key] for key in keys if key in groups), None)
        if group is None:
            group = {"id": ident, "context": context, "kind": fault.kind, "element": fault.path,
                     "text": fault.words, "count": 1, "detail": fault.detail}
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
        self.window = (0, 0)  # the size the page is set to while its canvases are pictured
        self.disturbed = 0  # pictures of a page with a canvas after which it had heard another size
        self.places: dict[int, int] = {}  # each canvas of the last load, by backend id, and its place among them all
        self.sights: dict[int, tuple[bool, str]] = {}  # by place: whether the image being made shows or hides a canvas
        self.shown: set[int] = set()  # the places of the canvases some image of the entry shows
        self.hidden: dict[int, str] = {}  # each canvas an image of the entry hides, named with the first such image

    def ready(self) -> None:
        self.page.evaluate(
            "document.fonts.ready.then(() => new Promise((resolve) =>"
            " requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)))))")

    def load(self, entry: Entry) -> None:
        self.page.call("Emulation.setDeviceMetricsOverride",
                       {"width": entry.width, "height": entry.height, "deviceScaleFactor": 1, "mobile": False})
        self.window = (entry.width, entry.height)
        self.emulate(entry, "")  # before the page loads, since a page may read it only once
        self.page.helpers = PAGE_HELPERS
        try:
            self.page.navigate(entry.page.as_uri())
            self.page.evaluate(PAGE_HELPERS)
            self.ready()
            # A canvas is known across loads by its place among them all, taken before a state, a seek, or print media.
            self.places = {backend: at for at, backend in enumerate(self.canvas_backends())}
        finally:
            self.page.helpers = None

    def emulate(self, entry: Entry, media: str, undo: bool = False) -> None:
        """Emulate the media, "" for the screen, together with the entry's motion preference, since each such call drops
        what the last one set. With `undo`, a failure does not replace the error being reported."""
        preference = "reduce" if entry.reduced_motion else "no-preference"
        params = {"media": media, "features": [{"name": "prefers-reduced-motion", "value": preference}]}
        if undo:
            self.restore("Emulation.setEmulatedMedia", params)
        else:
            self.page.call("Emulation.setEmulatedMedia", params)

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

    def art_shot(self, entry: Entry, file: str, x: int, y: int, width: int, height: int, beyond: bool = True) -> bytes:
        """A shot of a page with a canvas, counted in `disturbed` when the page heard a size other than its own."""
        data = self.shot(entry, file, x, y, width, height, beyond)
        if any(tuple(size) != self.window for size in self.page.evaluate(HEARD_SIZES)):
            self.disturbed += 1
        return data

    def whole(self) -> Box:
        width, height = self.content_size()
        return (0, 0, width, height)

    def canvas_backends(self) -> list[int]:
        root = self.page.call("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
        return [node["backendNodeId"] for node in walk(root) if node.get("localName") == "canvas"]

    def has_canvas(self) -> bool:
        return bool(self.canvas_backends())

    def judges_canvas(self, entry: Entry) -> bool:
        """Whether the page's own document or its shadow roots hold a canvas, shown or not, that `blank` does not name."""
        layout = CanvasLayout(self.page, entry.width, entry.height)
        return any(node.tag == "canvas" and not node.svg and not node.pseudo
                   and layout.path(layout.closed.get(node, node)) not in entry.blank
                   for node in [*layout.nodes, *layout.closed])

    def skipped_canvases(self, entry: Entry, layout: CanvasLayout, area: Box) -> list[tuple[int, str]]:
        """Each canvas of the page's own document or shadow roots, but for those `blank` names, that the browser skips under
        `content-visibility: auto` and whose page box meets `area` by at least 2 px each way: its place and its name."""
        found: list[tuple[int, str]] = []
        for node in [*layout.nodes, *layout.closed]:
            if node.tag != "canvas" or node.svg or node.pseudo:
                continue
            host = layout.closed.get(node, node)
            name = layout.path(host)
            if name in entry.blank:
                continue
            try:
                handle = self.page.resolve(node.backend)
                reply = self.page.call("Runtime.callFunctionOn", {"objectId": handle, "functionDeclaration": SKIPPED_BOX,
                                                                  "returnByValue": True})
            except ProtocolReply:
                continue
            values = reply.get("result", {}).get("value")
            if not values:
                continue
            held = meet((values[0], values[1], values[2], values[3]), area)
            if held and held[2] - held[0] >= 2 and held[3] - held[1] >= 2:
                found.append((host.order, name))
        return found

    def wait_for_art(self, entry: Entry, where: str, file: str, area: Callable[[], Box], beyond: bool = True,
                     forms: tuple[Callable[[], Any], ...] = (lambda: None,), look: bool = False, quiet: bool = False) -> bool:
        """Before an image of `area`, give each canvas it shows time to show art and then to hold still, in each form of
        the page the image takes, and refuse those that show none. A covered canvas is waited for as long, and refused
        only in the `look`: in any other image something else is drawn over it. In the `quiet` try, no picture is taken
        for `ART_WAIT` after the page reaches each form, and what is found wanting then is refused once confirmed. Say
        whether the image showed any canvas."""
        if not quiet and not self.has_canvas():
            return False
        self.page.evaluate(HEAR_SIZES)
        waited = False
        empty: set[tuple[int, str]] = set()
        for form in forms:
            form()
            if quiet:
                time.sleep(ART_WAIT)
            skipped = self.skipped_canvases(entry, CanvasLayout(self.page, entry.width, entry.height), area())
            if skipped:
                raise EntryProblem(f"{entry.ident}{where}: canvas {canvas_names(skipped)} is in a content-visibility: auto "
                                   "section that the browser skips off screen, so an image would show its area empty; give "
                                   "that section content-visibility: visible, or, only if it is meant to be empty, name it in "
                                   'the entry\'s "blank"')
            start = time.monotonic()
            while True:
                judged = time.monotonic()
                before = self.disturbed
                layout = CanvasLayout(self.page, entry.width, entry.height)
                found = layout.canvases(area(), entry.blank)
                if not found:
                    break
                sights: dict[int, tuple[bool, str]] = {}
                shown, refused, covered = self.without_art(entry, file, layout, found, beyond, sights=sights)
                waited = waited or bool(shown)
                if look:
                    refused, covered = refused + covered, []
                if quiet and refused:
                    refused = self.confirm(entry, where, refused, self.disturbed != before,
                                           lambda only: self.judge_round(entry, file, area, beyond, only, look=look,
                                                                         sights=sights))
                late = quiet or judged - start >= ART_WAIT
                if not refused and (late or not covered):
                    self.note(sights)
                    if shown:
                        self.hold_still(entry, file, shown, beyond)
                        if self.disturbed != before:
                            self.make_sure(entry, file, where, area, beyond)
                    break
                if late:
                    empty.update(refused)
                    break
                time.sleep(ART_AGAIN)
        if empty:
            raise ArtRefused(f"{entry.ident}{where}: canvas {canvas_names(empty)} shows nothing, shows one flat colour, or "
                             f"is covered, {ART_WAIT} s after loading; draw it as the page loads, without a module file or "
                             'fetched data, or, only if it is meant to be empty, name it in the entry\'s "blank"')
        return waited

    def without_art(self, entry: Entry, file: str, layout: CanvasLayout,
                    found: list[tuple[int, str, Node, tuple[int, int, int, int]]], beyond: bool, sure: bool = False,
                    sights: dict[int, tuple[bool, str]] | None = None
                    ) -> tuple[list[tuple[int, int, int, int]], list[tuple[int, str]], list[tuple[int, str]]]:
        """The boxes of the canvases that would show in the image, those of them that show no art now, and those that are
        covered. `sights` takes, by place, whether the image shows or hides each canvas."""
        shown: list[tuple[int, int, int, int]] = []
        empty: list[tuple[int, str]] = []
        covered: list[tuple[int, str]] = []
        for root in layout.closed_roots:  # none of an iframe's, whose document takes no sheet of this one
            self.call_on(root, "function () { if (this.ownerDocument === document) "
                               "(window.__ffhClosed ||= []).push(this); }")
        self.page.evaluate(PROBE_SHEETS.replace("__HOLD__", json.dumps(ART_HOLD_CSS)))
        try:
            for use, ident in layout.drawn.items():
                self.call_on(use, "function (id) { window.__ffhProbe.drawn.set(this, id); }", ident)
            for order, name, node, box in found:
                verdict, shows = self.judge_art(entry, file, layout, node, box, beyond, sure)
                if verdict is None:
                    continue
                if sights is not None and shows is not None and node.backend in self.places:
                    sights[self.places[node.backend]] = (shows, name)
                shown.append(box)
                if verdict == "plain":
                    empty.append((order, name))
                elif verdict == "covered":
                    covered.append((order, name))
        finally:
            self.restore("Runtime.evaluate", {"expression": "window.__ffhProbe.done()", "awaitPromise": True})
        return shown, empty, covered

    def call_on(self, backend: int, function: str, *values: str) -> None:
        """Call `function` on a node of the page, passing over one that has left the page since it was read."""
        try:
            handle = self.page.resolve(backend)
            self.page.call("Runtime.callFunctionOn", {"objectId": handle, "functionDeclaration": function,
                                                      "arguments": [{"value": value} for value in values]})
        except ProtocolReply:
            pass

    def judge_art(self, entry: Entry, file: str, layout: CanvasLayout, node: Node, box: tuple[int, int, int, int],
                  beyond: bool, sure: bool = False) -> tuple[str | None, bool | None]:
        """The verdict: "art" when the canvas's own drawing has two colours or more and taking it away changes the page's
        picture, else "plain" or "covered"; None when the image, which shows `box` of it, would show no pixel of it even
        painted solid. Where that part settles neither, all the page
        shows of the canvas is judged. With `sure`, for a canvas judged already, two colours are art. Then whether the
        image shows the canvas, True, or hides it under something, False, or neither can be said, None: that goes by
        `box` alone, and by a "covered" verdict."""

        def picture(css: str, piece: tuple[int, int, int, int], outside: bool) -> str:
            self.page.evaluate(f"window.__ffhProbe.mode({json.dumps(css)}, false)")
            return base64.b64encode(self.art_shot(entry, file, *piece, outside)).decode("ascii")

        def alone(part: tuple[int, int, int, int], outside: bool) -> list[dict[str, list[str]]]:
            """The colours of the canvas alone in each piece of `part` that shows any of it."""
            colours: list[dict[str, list[str]]] = []
            try:
                self.page.call("Emulation.setDefaultBackgroundColorOverride", {"color": {"r": 0, "g": 0, "b": 0, "a": 0}})
                for piece in pieces(part):
                    pictures = {"own": picture(ART_ALONE_CSS, piece, outside), "shape": picture(shape, piece, outside)}
                    held = self.page.evaluate(f"({ART_COLOURS})({json.dumps(pictures)})")
                    if held:
                        colours.append(held)
            finally:
                self.restore("Emulation.setDefaultBackgroundColorOverride", {})
            return colours

        def taken_away(part: tuple[int, int, int, int], outside: bool) -> bool:
            """Whether taking the canvas's drawing away changes the page's picture of `part`."""
            return any(picture("", piece, outside) != picture(ART_GONE_CSS, piece, outside) for piece in pieces(part))

        try:
            handle = self.page.resolve(node.backend)
        except ProtocolReply:
            if node not in layout.closed:
                raise
            return None, None  # its closed shadow root has left the page since it was read
        footprint = self.page.call("Runtime.callFunctionOn", {
            "objectId": handle, "functionDeclaration": ART_MARK, "returnByValue": True,
            "arguments": [{"value": list(ART_DRESS)}, {"value": list(ART_EFFECTS)}, {"value": list(ART_HELD)}],
        })["result"]["value"]
        shape = art_shape_css(*footprint)
        try:
            seen = alone(box, beyond)
            if not seen:
                return None, None
            whole = layout.shown_box(node, self.whole()) or box
            two = two_colours(seen)
            if not two and (whole == box or not two_colours(alone(whole, True))):
                return "plain", None
            if sure:
                return "art", None
            changed = taken_away(box, beyond)
            if changed or whole != box and taken_away(whole, True):
                return "art", changed if two else None
            return "covered", False
        finally:
            # The rules go before the marks, so that no element they spare is hidden in between.
            unmark = ("window.__ffhProbe.mode('', false).then(() => {"
                      " window.__ffhProbe.untag('data-ffh-art'); window.__ffhProbe.untag('data-ffh-keep'); })")
            self.restore("Runtime.evaluate", {"expression": unmark, "awaitPromise": True})

    def hold_still(self, entry: Entry, file: str, boxes: list[tuple[int, int, int, int]], beyond: bool) -> None:
        """Wait until two rounds of shots, one of each canvas, are the same, for art often paints in parts; moving art
        never does."""
        since = time.monotonic()
        previous: list[bytes] = []
        while True:
            taken = time.monotonic()
            shots = [self.art_shot(entry, file, *piece, beyond) for box in boxes for piece in pieces(box)]
            if shots == previous or taken - since >= ART_STILL:
                return
            previous = shots
            time.sleep(ART_APART)

    def note(self, sights: dict[int, tuple[bool, str]]) -> None:
        """Add one judgment's sights to those of the image being made; what any of its judgments shows, it shows."""
        for place, sight in sights.items():
            if sight[0] or place not in self.sights:
                self.sights[place] = sight

    def judge_round(self, entry: Entry, file: str, area: Callable[[], Box], beyond: bool, only: set[str] | None = None,
                    sure: bool = False, look: bool = False, sights: dict[int, tuple[bool, str]] | None = None
                    ) -> tuple[list[tuple[int, str]], bool]:
        """Judge once each canvas the image shows, or those of them `only` names: give the ones that show no art, covered
        ones among them in the `look`, and whether a picture disturbed the page."""
        before = self.disturbed
        layout = CanvasLayout(self.page, entry.width, entry.height)
        found = [item for item in layout.canvases(area(), entry.blank) if only is None or item[1] in only]
        if sights is not None and only is not None:
            for place in [place for place, (_, name) in sights.items() if name in only]:
                del sights[place]
        _, empty, covered = self.without_art(entry, file, layout, found, beyond, sure, sights)
        return empty + covered if look else empty, self.disturbed != before

    def confirm(self, entry: Entry, where: str, empty: list[tuple[int, str]], disturbed: bool,
                judge: Callable[[set[str]], tuple[list[tuple[int, str]], bool]]) -> list[tuple[int, str]]:
        """The canvases confirmed empty, starting with a round that found `empty` and `disturbed` the page or not: a
        picture can clear a canvas, so only a round whose pictures left the page be confirms one. A disturbed round is
        followed by a wait without pictures and, where it found some empty, a round over those."""
        for taken in range(1, ART_PICTURES + 1):
            if not empty or not disturbed:
                break
            if taken == ART_PICTURES:
                raise self.unsettled(entry, where)
            time.sleep(ART_WAIT)
            empty, disturbed = judge({name for _, name in empty})
        if disturbed:
            time.sleep(ART_WAIT)
        return empty

    def make_sure(self, entry: Entry, file: str, where: str, area: Callable[[], Box], beyond: bool) -> None:
        """After a picture disturbed the page, picture each judged canvas the image still shows alone again, until one
        round over all of them leaves the page be and finds art in each. Where none does in time, take no picture for as
        long as a canvas has to show art, since only a picture disturbs the page, and refuse those then confirmed empty."""

        def judge(only: set[str] | None = None) -> tuple[list[tuple[int, str]], bool]:
            return self.judge_round(entry, file, area, beyond, only, sure=True)

        start = time.monotonic()
        empty: list[tuple[int, str]] = []
        while time.monotonic() - start < ART_WAIT:
            empty, disturbed = judge()
            if not empty and not disturbed:
                return
            time.sleep(ART_AGAIN)
        time.sleep(ART_WAIT)
        if not empty:
            return
        empty, disturbed = judge({name for _, name in empty})
        empty = self.confirm(entry, where, empty, disturbed, judge)
        if empty:
            raise ArtRefused(f"{entry.ident}{where}: canvas {canvas_names(empty)} is cleared when the browser resizes the "
                             "page for a picture; draw it again on resize, or capture the page again")

    def judge_between(self, entry: Entry, file: str, where: str, area: Callable[[], Box],
                      forms: tuple[Callable[[], Any], ...], moments: list[Callable[[], Any]]) -> None:
        """A canvas that the first or last frame of a strip hides, that neither shows, and that no earlier image showed is
        judged at the `moments` between too, without waiting for it."""
        wanted = {place for place, (shows, _) in self.sights.items() if not shows and place not in self.shown}
        before = self.disturbed
        for moment in moments:
            if not wanted:
                break
            moment()
            layout = CanvasLayout(self.page, entry.width, entry.height)
            found = [item for item in layout.canvases(area(), entry.blank)
                     if self.places.get(item[2].backend) in wanted]
            sights: dict[int, tuple[bool, str]] = {}
            self.without_art(entry, file, layout, found, True, sights=sights)
            self.note(sights)
            wanted -= {place for place, (shows, _) in sights.items() if shows}
        if self.disturbed != before:
            for form in forms:
                form()
                self.make_sure(entry, file, where, area, True)

    def unsettled(self, entry: Entry, where: str) -> EntryProblem:
        return EntryProblem(f"{entry.ident}{where}: the browser resized the page during each of {ART_PICTURES} pictures; "
                            "capture it again")

    def keep(self, entry: Entry, file: str, where: str, piece: tuple[int, int, int, int], area: Callable[[], Box],
             forms: tuple[Callable[[], Any], ...] = (lambda: None,), back: Callable[[], Any] = lambda: None,
             beyond: bool = True) -> bytes:
        """The picture to keep of a page with a judged canvas. One that disturbed the page is thrown away: the canvases
        are made sure of again in each of the `forms`, `back` puts the page as it was, and it is taken again."""
        for taken in range(1, ART_PICTURES + 1):
            back()
            before = self.disturbed
            data = self.art_shot(entry, file, *piece, beyond)
            if self.disturbed == before:
                return data
            if taken < ART_PICTURES:
                for form in forms:
                    form()
                    self.make_sure(entry, file, where, area, beyond)
        raise self.unsettled(entry, where)

    def check_fonts(self, label: str) -> None:
        found = find_fallback(self.page)
        if found is not None:
            raise EntryProblem(f'{label}: text "{found[0]}" renders in fallback face {found[1]}')

    def restore(self, method: str, params: dict[str, Any]) -> None:
        """Undo an emulation setting without letting a failure here replace the error being reported."""
        try:
            if method == "Runtime.evaluate":
                self.page.script(params)
            else:
                self.page.call(method, params)
        except (CaptureError, OSError):
            pass

    def write(self, name: str, data: bytes) -> str:
        (self.staging / name).write_bytes(data)
        return name

    def check_defects(self, entry: Entry, where: str, width: int, printing: bool = False, height: int = 0,
                      pages: Areas | None = None, end: int = 0) -> list[Fault]:
        """The page's faults as it is now laid out; `where` follows the entry's size in their context."""
        context = f"{entry.width}x{entry.height}{where}"

        def shot(x: int, y: int, w: int, h: int) -> str:
            data = self.shot(entry, f"{entry.ident}'s defect check", x, y, w, h)
            return base64.b64encode(data).decode("ascii")

        try:
            layout = Layout(self.page, width, height or entry.height, printing, pages, end)
            floating = layout.floating()
            if where.startswith(" in state "):
                layout.new_boxes = [node for path, node in floating.items() if path not in self.floating]
            elif not printing:
                self.floating = set(floating)
            layout.read_lines()
            layout.overflows()
            layout.boxes()
            layout.text_over_text()
            layout.painted(shot, self.restore)
            return layout.faults()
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

    def report(self, entry: Entry, where: str, faults: list[Fault]) -> None:
        self.defects.extend(entries(entry.ident, f"{entry.width}x{entry.height}{where}", faults))

    def check_print(self, entry: Entry, width: int, height: int) -> None:
        """Check the page as it prints: a fresh load, then each page area the document prints on, at that area's size."""
        self.load(entry)
        self.settle()
        self.page.evaluate(LOAD_FACES)
        self.ready()
        try:
            self.emulate(entry, "print")
            self.page.call("Emulation.setDeviceMetricsOverride",
                           {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
            self.ready()
            areas = self.page.evaluate(f"({PAGE_AREAS})({json.dumps(self.style_sheets())})")
            read = [areas["first"], *areas["named"].values()]  # each a width, a height, and where its pages end
            ends: dict[tuple[int, int], int] = {(area[0], area[1]): area[2] for area in reversed(read)}
            first: tuple[int, int] = (areas["first"][0], areas["first"][1])
            named: dict[str, tuple[int, int]] = {name: (area[0], area[1]) for name, area in areas["named"].items()}
            passes = list(dict.fromkeys([first, *named.values()]))
            areas_of = Areas(first, named) if len(passes) > 1 else None  # the first pass fills in what page one took
            faults: list[Fault] = []
            for area in passes:
                self.page.call("Emulation.setDeviceMetricsOverride",
                               {"width": area[0], "height": area[1], "deviceScaleFactor": 1, "mobile": False})
                self.ready()
                self.settle()
                faults += self.check_defects(entry, " in print", area[0], printing=True, height=area[1], pages=areas_of,
                                             end=ends[area])
            self.report(entry, " in print", faults)
        finally:
            self.emulate(entry, "", undo=True)

    def image(self, where: str, make: Callable[[bool], None]) -> None:
        """Make one image; where a canvas of it is refused, make it once more, from a fresh load and with a quiet start.
        Then take note of the canvases the try that was kept shows and hides."""
        try:
            self.sights = {}
            make(False)
        except ArtRefused:
            self.sights = {}
            make(True)
        for place, (shows, name) in self.sights.items():
            if shows:
                self.shown.add(place)
            else:
                self.hidden.setdefault(place, f"{name}{where}")

    def look(self, entry: Entry, again: bool) -> None:
        self.load(entry)
        self.settle()
        file = f"{entry.ident}.png"
        judged = self.wait_for_art(entry, "", file, self.whole, look=True, quiet=again)
        if judged:
            self.settle()
        self.check_fonts(entry.ident)
        width, height = self.content_size()
        data = (self.keep(entry, file, "", (0, 0, width, height), self.whole) if judged
                else self.shot(entry, file, 0, 0, width, height))
        name = self.write(file, data)
        self.captures.append({"id": entry.ident, "kind": "look", "file": name})
        self.report(entry, "", self.check_defects(entry, "", entry.width))

    def scroll_up(self) -> None:
        self.page.evaluate("window.scrollTo(0, 0)")
        self.ready()

    def fold(self, entry: Entry, again: bool) -> None:
        self.load(entry)
        self.settle()
        self.scroll_up()
        file = f"{entry.ident}--fold.png"
        if self.wait_for_art(entry, " in the first screen", file, lambda: (0, 0, entry.width, entry.height), beyond=False,
                             quiet=again):
            self.settle()
        name = self.write(file, self.shot(entry, file, 0, 0, entry.width, entry.height, beyond=False))
        self.captures.append({"id": entry.ident, "kind": "fold", "file": name})

    def set_state(self, entry: Entry, state: str) -> None:
        self.page.evaluate(f"window.__ffhCapture.setState({json.dumps(state)})")
        # An image the state adds is a new request: its picture waits for it, and a broken image counts as done.
        left = self.page.evaluate(
            "(async (limit) => {"
            " const shown = Array.from(document.images).filter((image) => image.loading !== 'lazy');"
            " let timer = 0;"
            " const late = new Promise((resolve) => { timer = setTimeout(resolve, limit); });"
            " await Promise.race([Promise.all(shown.map((image) => image.decode().catch(() => null))), late]);"
            " clearTimeout(timer);"
            " return shown.filter((image) => !image.complete).map((image) => image.currentSrc || image.src);"
            f"}})({IMAGE_WAIT * 1000})")
        if left:
            raise EntryProblem(f"{entry.ident} in state {state}: image {left[0]} did not load within {IMAGE_WAIT} s")
        self.ready()
        self.settle()

    def state(self, entry: Entry, state: str, again: bool) -> None:
        if again:  # a fresh load, brought to the state as the first time
            self.load(entry)
            self.settle()
            if entry.fold:
                self.scroll_up()
            for earlier in entry.states[:entry.states.index(state)]:
                self.set_state(entry, earlier)
        self.set_state(entry, state)
        file = f"{entry.ident}--{state}.png"
        judged = self.wait_for_art(entry, f" in state {state}", file, self.whole, quiet=again)
        if judged:
            self.settle()
        self.check_fonts(f"{entry.ident} in state {state}")
        width, height = self.content_size()
        data = (self.keep(entry, file, f" in state {state}", (0, 0, width, height), self.whole) if judged
                else self.shot(entry, file, 0, 0, width, height))
        name = self.write(file, data)
        self.captures.append({"id": entry.ident, "kind": "state", "file": name, "state": state})
        self.report(entry, f" in state {state}", self.check_defects(entry, f" in state {state}", entry.width))

    def motion(self, entry: Entry, motion: Motion) -> None:
        self.page.call("Animation.setPlaybackRate", {"playbackRate": 0})
        try:
            self.image(f" in motion {motion.name}", partial(self.capture_motion, entry, motion))
        finally:
            self.restore("Animation.setPlaybackRate", {"playbackRate": 1})

    def capture_motion(self, entry: Entry, motion: Motion, again: bool) -> None:
        self.load(entry)
        if motion.state is not None:
            self.page.evaluate(f"window.__ffhCapture.setState({json.dumps(motion.state)})")
        self.frames()
        found = self.page.evaluate(f"window.__ffhCapture.match({json.dumps(motion.animation)})")
        if not found:
            raise EntryProblem(f"{entry.ident}: motion {motion.name} matches no running animation named {motion.animation}")
        if any(item["scrolled"] for item in found):
            if not all(item["scrolled"] for item in found):
                raise EntryProblem(f"{entry.ident}: motion {motion.name} matches both timed and scroll-driven animations")
            self.capture_scroll(entry, motion, [item["easing"] for item in found], again)
            return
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

        def seek(moment: float) -> list[float] | None:
            box: list[float] | None = self.page.evaluate(f"window.__ffhCapture.seek({json.dumps(moment)})")
            return box

        def framed() -> tuple[int, int, int, int]:
            """The strip's area: around every place the moving elements take."""
            union: list[float] | None = None
            for moment in times:
                box = seek(moment)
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
            return left, top, max(1, right - left), max(1, bottom - top)

        left, top, width, height = framed()
        file = f"{entry.ident}--{motion.name}.png"
        where = f" in motion {motion.name}"
        forms = (lambda: seek(times[0]), lambda: seek(times[-1]))

        def area() -> Box:
            return (left, top, left + width, top + height)

        judged = self.wait_for_art(entry, where, file, area, forms=forms, quiet=again)
        if judged:
            left, top, width, height = framed()
            self.judge_between(entry, file, where, area, forms, [partial(seek, moment) for moment in times[1:-1]])
        frames: list[bytes] = []
        for moment in times:
            if judged:
                frames.append(self.keep(entry, file, where, (left, top, width, height), area, forms,
                                        back=lambda: seek(moment)))
            else:
                seek(moment)
                frames.append(self.shot(entry, file, left, top, width, height))
        easing = str(first["easing"])
        header = f"{motion.name} · duration {number(duration)} ms · delay {number(delay)} ms · easing {easing}"
        strip = self.strip(entry, file, header, frames, [f"{moment} ms" for moment in frames_ms], width, height)
        name = self.write(file, strip)
        self.captures.append({"id": entry.ident, "kind": "motion", "file": name, "motion": motion.name,
                              "frames_ms": frames_ms, "duration_ms": number(duration), "delay_ms": number(delay),
                              "easing": easing})

    def capture_scroll(self, entry: Entry, motion: Motion, easings: list[str | None], again: bool) -> None:
        """The strip of a motion whose animations are all on scroll timelines, made by scrolling its scroller."""
        label = f"{entry.ident}: motion {motion.name}"
        if None in easings:
            raise EntryProblem(f"{label} has differing keyframe easings in one animation")
        ranges: list[str] = []
        spans: list[tuple[float, float]] = []  # each match's range in px of scroll
        measured = self.page.evaluate("window.__ffhCapture.measure()")
        for item in measured:
            if item["delayed"]:
                raise EntryProblem(f"{label} has a delay or end delay, which a scroll range cannot carry; "
                                   "state it in animation-range")
            if None in item["range"]:
                raise EntryProblem(f"{label} has a range offset that is not a sum of a percentage and px")
            if item["time"] is None or item["offsets"] is None or item["max"] <= 0:
                raise EntryProblem(f"{label} has a timeline with nothing to scroll")
            if item["start"] is None:
                raise EntryProblem(f"{label} is paused, so it does not follow the scroll")
            if item["inset"] is not None and any(round(side) != 0 for side in item["inset"]):
                above, below = (round(side) for side in item["inset"])
                raise EntryProblem(f"{label} has a view timeline inset of {above} px at the start and {below} px at the end, "
                                   "from view(), view-timeline-inset, or its scroller's scroll-padding, which a scroll "
                                   "range cannot carry; set the inset to 0 and state the offset in animation-range")
            low, high = item["offsets"]
            start, end = (low + share / 100 * (high - low) for share in (item["start"], item["start"] + item["length"]))
            if not number(end) > number(start):
                raise EntryProblem(f"{label} has a scroll range of no length")
            ranges.append(canonical_range(item["range"], item["view"]))
            spans.append((start, end))
        if len(set(zip(ranges, easings))) > 1:
            raise EntryProblem(f"{label} matches animations that differ in scroll range or easing")

        def reachable(index: int) -> float:
            start, end = spans[index]
            return max(0.0, min(end, measured[index]["max"]) - max(start, 0.0))

        whole = (index for index, (start, end) in enumerate(spans)
                 if number(start) >= 0 and number(end) <= measured[index]["max"])
        chosen = next(whole, None)
        if chosen is None:
            chosen = max(range(len(spans)), key=reachable)
        start, end = spans[chosen]
        first, last = (min(max(edge, 0.0), float(measured[chosen]["max"])) for edge in (start, end))
        positions = [round(first + (last - first) * index / FRAME_COUNT) for index in range(FRAME_COUNT + 1)]
        if any(later <= earlier for earlier, later in zip(positions, positions[1:])):
            raise EntryProblem(f"{label} can scroll through too little of its range for six distinct positions")
        low, high = measured[chosen]["offsets"]
        self.page.evaluate(f"window.__ffhCapture.take({chosen})")
        shown: dict[int, bool] = {}  # by position, whether a matched element shows there

        def go(position: int) -> tuple[int, int]:
            at = self.page.evaluate(f"window.__ffhCapture.go({position})")
            stands = None if at["time"] is None else low + at["time"] / 100 * (high - low)
            if stands is None or abs(stands - position) > 1:
                raise EntryProblem(f"{label} asked for {position} px of scroll and its timeline does not stand there; "
                                   "the page moves its own scroll or lays itself out anew")
            shown[position] = at["shows"]
            return round(at["x"]), round(at["y"])

        def area() -> Box:
            x, y = self.page.evaluate("[Math.round(window.scrollX), Math.round(window.scrollY)]")
            return (x, y, x + entry.width, y + entry.height)

        file = f"{entry.ident}--{motion.name}.png"
        where = f" in motion {motion.name}"
        # Every position is a form: a canvas may show only in the middle ones.
        forms = tuple(partial(go, position) for position in positions)
        judged = self.wait_for_art(entry, where, file, area, beyond=False, forms=forms, quiet=again)
        frames: list[bytes] = []
        for position in positions:
            piece = (*go(position), entry.width, entry.height)
            if judged:
                frames.append(self.keep(entry, file, where, piece, area, forms, back=partial(go, position), beyond=False))
            else:
                frames.append(self.shot(entry, file, *piece, beyond=False))
        if not any(shown.values()):
            raise EntryProblem(f"{label} shows no part of a matched element in any frame")
        easing, written = str(easings[0]), ranges[0]
        header = f"{motion.name} · scroll range {written} · {number(start)} px to {number(end)} px · easing {easing}"
        captions = [f"{position} px" for position in positions]
        strip = self.strip(entry, file, header, frames, captions, entry.width, entry.height, wrap=True)
        name = self.write(file, strip)
        self.captures.append({"id": entry.ident, "kind": "motion", "file": name, "motion": motion.name,
                              "frames_px": positions, "scroll_range": written, "easing": easing})

    def strip(self, entry: Entry, file: str, header: str, frames: list[bytes], captions: list[str],
              width: int, height: int, wrap: bool = False) -> bytes:
        """The frames in order in one row; with `wrap`, in rows of as many as fit where one row would be too wide."""
        self.strips += 1
        folder = self.temp / f"strip-{self.strips}"
        folder.mkdir()
        figures = []
        for index, (frame, caption) in enumerate(zip(frames, captions)):
            (folder / f"frame-{index}.png").write_bytes(frame)
            figures.append(f'<figure><img src="frame-{index}.png" alt=""><figcaption>{caption}</figcaption></figure>')
        across = max(1, min(len(frames), (MAX_IMAGE - GAP) // (width + GAP))) if wrap else len(frames)
        row = across * width + (across - 1) * GAP
        rows = "".join(f'<div class="row">{"".join(figures[at:at + across])}</div>' for at in range(0, len(figures), across))
        page = (
            '<!doctype html><html><head><meta charset="utf-8"><style>'
            "html,body{margin:0;background:#fff;color:#000}"
            f'body{{box-sizing:content-box;width:max-content;min-width:{row}px;padding:{GAP}px;font:16px/24px "Segoe UI",Arial,sans-serif}}'
            f"h1{{font:inherit;font-weight:600;margin:0 0 {GAP}px;white-space:nowrap}}"
            f".row{{display:flex;gap:{GAP}px}}.row+.row{{margin-top:{GAP}px}}"
            f"figure{{margin:0;width:{width}px}}"
            f"img{{display:block;width:{width}px;height:{height}px}}"
            "figcaption{margin-top:8px;height:24px}"
            f'</style></head><body><h1>{html.escape(header)}</h1>{rows}</body></html>'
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

    def pdf(self, entry: Entry, again: bool) -> None:
        # A fresh load, so the PDF shows the page's own look and not the last state or motion seek.
        self.load(entry)
        self.settle()
        # Text only in a page margin never loads its face on its own, so it would print in a fallback face.
        self.page.evaluate(LOAD_FACES)
        self.ready()
        try:
            # A canvas to judge leaves the page in the judged print form, and the PDF kept is printed in it: going back
            # first can lose art for good.
            if again or self.has_canvas() and self.judges_canvas(entry):
                self.wait_for_print_art(entry, again)
            data = self.print_pdf()
            # Check the fonts at the PDF's page, in print media.
            width, height = self.page_size(entry, data)
            self.page.call("Emulation.setDeviceMetricsOverride",
                           {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
            self.emulate(entry, "print")
            self.ready()
            self.check_fonts(f"{entry.ident} in print")
            self.check_pdf_faces(entry, data)
        finally:
            self.emulate(entry, "", undo=True)
            self.restore("Emulation.setDeviceMetricsOverride",
                         {"width": entry.width, "height": entry.height, "deviceScaleFactor": 1, "mobile": False})
        name = self.write(f"{entry.ident}.pdf", data)
        self.captures.append({"id": entry.ident, "kind": "pdf", "file": name})
        self.check_print(entry, width, height)

    def print_pdf(self) -> bytes:
        return base64.b64decode(self.page.call("Page.printToPDF", {
            "preferCSSPageSize": True, "printBackground": True, "scale": 1,
            "marginTop": 0, "marginBottom": 0, "marginLeft": 0, "marginRight": 0,
        }, timeout=60)["data"])

    def page_size(self, entry: Entry, data: bytes) -> tuple[int, int]:
        """The PDF's page in CSS px; a PDF gives it in points, and a CSS px is 3/4 pt."""
        box = re.search(rb"/MediaBox\s*\[([^\]]*)\]", data)
        points = [float(item) for item in re.findall(rb"-?\d+(?:\.\d+)?", box.group(1))] if box else []
        if len(points) != 4:
            raise EntryProblem(f"{entry.ident}: the PDF names no page size")
        return round((points[2] - points[0]) * 4 / 3), round((points[3] - points[1]) * 4 / 3)

    def wait_for_print_art(self, entry: Entry, quiet: bool) -> None:
        """Print once to learn the page's size, then wait for art in print media at that size, and stay in that form."""
        width, height = self.page_size(entry, self.print_pdf())
        # The media first, so that a canvas only print shows has a width when the page hears of the new size.
        self.emulate(entry, "print")
        self.page.call("Emulation.setDeviceMetricsOverride",
                       {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        self.window = (width, height)
        self.ready()
        self.settle()
        self.wait_for_art(entry, " in print", f"{entry.ident}.pdf", self.whole, quiet=quiet)
        self.settle()
        # Print media can unload faces, and text only in a page margin never loads its own again.
        self.page.evaluate(LOAD_FACES)
        self.ready()

    def entry(self, entry: Entry) -> None:
        self.shown, self.hidden = set(), {}
        earlier = len(self.captures)
        self.image("", partial(self.look, entry))
        if entry.fold:
            self.image(" in the first screen", partial(self.fold, entry))
        for state in entry.states:
            self.image(f" in state {state}", partial(self.state, entry, state))
        for motion in entry.motions:
            self.motion(entry, motion)
        if entry.pdf:
            self.image(" in print", partial(self.pdf, entry))
        if entry.reduced_motion:
            for item in self.captures[earlier:]:
                item["reduced_motion"] = True
        covered = dict.fromkeys(name for place, name in sorted(self.hidden.items()) if place not in self.shown)
        if covered:
            raise EntryProblem(f"{entry.ident}: canvas {', '.join(covered)} is covered in every image that should show it; "
                               'uncover it, or, only if it is meant to be hidden, name it in the entry\'s "blank"')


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
