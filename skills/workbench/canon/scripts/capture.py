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


class Capturer:
    """Captures one spec entry at a time into the staging folder."""

    def __init__(self, page: Connection, staging: Path, temp: Path) -> None:
        self.page = page
        self.staging = staging
        self.temp = temp
        self.captures: list[dict[str, Any]] = []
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

    def look(self, entry: Entry) -> None:
        self.load(entry)
        self.settle()
        self.check_fonts(entry.ident)
        width, height = self.content_size()
        file = f"{entry.ident}.png"
        name = self.write(file, self.shot(entry, file, 0, 0, width, height))
        self.captures.append({"id": entry.ident, "kind": "look", "file": name})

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
