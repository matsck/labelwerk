# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Stickerbox — a small web app for the Supvan/Katasymbol T50M Pro.

Designs and PDF batches are turned into exactly label-sized, 1-bit PWG raster
pages and sent to supvan-cups (the IPP printer server on the same machine),
which prints them unchanged. See docs/technical.md for the full picture.
"""

from __future__ import annotations

import base64
import ctypes
import gc
import binascii
import io
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from flask import Flask, Response, abort, g, jsonify, request, send_file, send_from_directory
from PIL import Image, UnidentifiedImageError

import auth
import eventlog
import guard
import habridge
import ipp
import printers as printerbook
import printqueue
import raster

APP_DIR = Path(__file__).resolve().parent


OLD_ENV_PREFIXES = ("LABELWERK_", "LABELSTUDIO_")   # the earlier names of this project


def env(name: str, default: str = "") -> str:
    """Setting STICKERBOX_<name> from the environment; the same setting under
    an earlier name (LABELWERK_, LABELSTUDIO_) still counts when the new one
    isn't set."""
    for prefix in ("STICKERBOX_",) + OLD_ENV_PREFIXES:
        v = os.environ.get(prefix + name)
        if v is not None:
            return v
    return default


try:   # VERSION sits next to app/ in the package and in /opt/stickerbox
    APP_VERSION = (APP_DIR.parent / "VERSION").read_text().strip()[:40] or "unknown"
except OSError:
    APP_VERSION = "unknown"
STATIC_DIR = APP_DIR / "static"
DOCS_DIR = APP_DIR / "docs"
STATE_DIR = Path(os.environ.get("STATE_DIRECTORY") or env("STATE") or APP_DIR / "state")
SUPVAN_URL = env("SUPVAN_URL", "http://localhost:8631").rstrip("/")
# Headless: no web interface, only the API (for use through Home Assistant).
HEADLESS = env("HEADLESS").strip().lower() in ("1", "yes", "true", "on")
HEADLESS_TEXT = ("Stickerbox runs in headless mode: the web interface is switched off and only\n"
                 "the API answers (STICKERBOX_HEADLESS=1 in /etc/default/stickerbox).\n")
# As a Home Assistant app: a second port that only Home Assistant's ingress
# proxy may use (see via_ingress). 0 = off, the normal case on a server.
INGRESS_PORT = int(env("INGRESS_PORT", "0") or 0)
INGRESS_PROXY = env("INGRESS_PROXY", "172.30.32.2")   # the Supervisor, fixed by Home Assistant
PRINTER_URI_OVERRIDE = env("PRINTER_URI").strip()
# Printer details supvan-cups serves on the loopback interface (patch 9).
SUPVAN_INFO_URL = env("SUPVAN_INFO_URL", "http://127.0.0.1:8632/status.json")
# Requests to supvan-cups on this machine never go through an HTTP proxy.
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SUPVAN_LOG_URL = env("SUPVAN_LOG_URL",
                                SUPVAN_INFO_URL.rsplit("/", 1)[0] + "/log.json")
ROLLS_FILE_NAME = "rolls.json"
MAX_ROLLS_KEPT = 50

TEMPLATES_DIR = STATE_DIR / "templates"
UPLOADS_DIR = STATE_DIR / "uploads"
SETTINGS_FILE = STATE_DIR / "settings.json"

MAX_UPLOAD_MB = 25          # one uploaded file
MAX_REQUEST_MB = 80         # any request: a 300-label print of dithered 50x80 PNGs fits
MAX_PDF_PAGES = 100
MAX_PAGE_MM = 1000          # longest page side accepted
MAX_PAGE_AREA_MM2 = 600_000  # ≈ A1; at 203 dpi that's ~38 MP, under the image limit
MAX_TOTAL_AREA_MM2 = 6_500_000  # all pages of one PDF together: about 100 A4 pages
MAX_UPLOADS_KEPT = 300      # oldest uploads are deleted beyond this
MAX_UPLOAD_STORE_MB = 1500  # ... and beyond this much disk in total
MIN_FREE_MB = 300           # refuse uploads when the disk is this full
MAX_LABELS_PER_JOB = 300
MAX_BATCH_FILES = 50
MAX_TEMPLATES = 500
MAX_TEMPLATE_FILE_MB = 32   # an export file (and so an import) holds at most this much
TEMPLATE_FORMAT = "stickerbox-templates"
OLD_TEMPLATE_FORMATS = ("labelwerk-templates", "labelstudio-templates")   # files exported under the earlier names
MAX_SIZES = 12
IPP_PART_BYTES = 1_900_000  # supvan-cups refuses IPP requests over 2 MB; bigger prints are split
UPLOAD_TTL_S = 24 * 3600
# Limits for the PDF tools (poppler) — a hostile PDF can't take the machine down.
# Below the service's MemoryMax (1536M), so a PDF tool hits its own limit
# first and fails cleanly instead of getting the whole service killed.
PDF_LIMITS = ["--as=1073741824", "--cpu=120", "--fsize=268435456", "--nofile=256"]
_PDF_RENDER = threading.BoundedSemaphore(1)   # one PDF renders at a time
ID_RE = re.compile(r"^[0-9a-f]{32}$")
MEDIA_RE = re.compile(r"_(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm$")
FONT_FILES = {
    "DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf",
    "DejaVuSans-BoldOblique.ttf", "DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf",
    "DejaVuSansMono.ttf", "DejaVuSansMono-Bold.ttf",
}
DEFAULT_SETTINGS = {"sizes": ["40x30", "50x80"], "rotation": {}, "darkness": None,
                    "queue_mode": "printer", "run_labels": 5}
QUEUE_MODES = ("printer", "shared")
MAX_PRINTERS = 32
DEFAULT_DARKNESS = 8  # the printer's own default (darkness 50 of 100)
ATTENTION = {
    "media-empty": "Out of labels",
    "media-needed": "Load a label roll",
    "media-jam": "Labels jammed",
    "cover-open": "Lid open",
    "door-open": "Lid open",
    "other": "Printer reports a problem",
}
# A held job with "other" + "offline-report" is a pause the printer recovers
# from by itself — in practice an overheated printhead (supvan-cups patch 5).
PAUSED = "Printer paused — printhead cooling down"

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_MB * 1024 * 1024
# Refuse decompression bombs: a 50-megapixel image is already far bigger than any label.
Image.MAX_IMAGE_PIXELS = 25_000_000  # Pillow refuses images over twice this (50 MP)
_lock = threading.Lock()

for d in (TEMPLATES_DIR, UPLOADS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def via_ingress() -> bool:
    """Whether the request came in on the port for Home Assistant's ingress
    (the app's page inside Home Assistant). SERVER_PORT is the listening
    socket's port, not something the client sends."""
    return bool(INGRESS_PORT) and request.environ.get("SERVER_PORT") == str(INGRESS_PORT)


@app.before_request
def _check_host():
    """Refuse requests addressed to a name other than this machine's (DNS
    rebinding — see guard.host_allowed). On the ingress port the sender counts
    instead: Home Assistant has checked who is logged in, and passes on
    whatever name it was opened under."""
    if via_ingress():
        if request.remote_addr != INGRESS_PROXY:
            return Response("This port is for Home Assistant only.\n", status=403, mimetype="text/plain")
        return None
    if not guard.host_allowed(request.host):
        return Response(f"Stickerbox doesn't answer to the name {request.host[:100]!r}. Open it by "
                        "its IP address or labels.local, or add the name to "
                        "STICKERBOX_ALLOWED_HOSTS.\n", status=421, mimetype="text/plain")
    return None


# ---- who may use the API (auth.py) ----------------------------------------
AUTH = auth.Store(STATE_DIR)
LIMITER = auth.Limiter(limit=10, window=600)
COOKIE = "sb_session"
OLD_COOKIES = ("lw_session", "ls_session")   # set under the earlier names; still read
PUBLIC_API = {"/api/auth/status", "/api/auth/login"}
# Who a request through Home Assistant's ingress is: Home Assistant did the
# login, so there is no session of our own (nothing stored, nothing to end).
INGRESS_SESSION = {"id": "ingress", "kind": "ingress", "device": "Home Assistant", "created": None, "last_used": None}
ID_PARAM_RE = re.compile(r"^[ks]_[0-9a-f]{12}$")


def _client() -> str:
    return (request.remote_addr or "?")[:64]


def _identify():
    """(kind, entry, bad): who sent the request — ("key", key) for a valid
    Bearer key, ("session", session) for a valid cookie — and whether a
    credential was presented that didn't check out."""
    header = request.headers.get("Authorization")
    if header is not None:
        if header.startswith("Bearer "):
            key = AUTH.find_key(header[7:].strip())
            if key:
                return "key", key, False
        return None, None, True
    token = request.cookies.get(COOKIE) or next((request.cookies[c] for c in OLD_COOKIES if request.cookies.get(c)), None)
    if token and not HEADLESS:            # headless: keys only
        session = AUTH.find_session(token)
        if session:
            return "session", session, False
        return None, None, "cookie"
    return None, None, False


def _too_many(wait: int):
    resp = jsonify(error=f"Too many failed attempts from this device. Try again in {max(1, round(wait / 60))} min.")
    resp.status_code = 429
    resp.headers["Retry-After"] = str(wait)
    return resp


@app.before_request
def _require_auth():
    """Every API request needs a key or a session (see auth.py); the app's
    page, its icons and fonts are public, so the login screen can load."""
    g.auth = None
    path = request.path
    if not (path.startswith("/api/") or path.startswith("/docs/")):
        return None
    if via_ingress():
        g.auth = ("session", INGRESS_SESSION)
        return None
    kind, entry, bad = _identify()
    if entry is not None:
        wait = LIMITER.blocked_for(_client(), include_global=False)
        if wait and kind == "key":    # this address guessed keys: it waits too
            return _too_many(wait)
        g.auth = (kind, entry)
        AUTH.touch(entry["id"])
        return None
    if path in PUBLIC_API:
        return None
    wait = LIMITER.blocked_for(_client())
    if wait:
        return _too_many(wait)
    if bad is True:   # a wrong key counts; a stale cookie is only cleared
        LIMITER.fail(_client())
        EVENTS.add("warn", "auth", f"Rejected an invalid key from {_client()}")
    resp = jsonify(error="Not logged in." if not HEADLESS else "This API needs a key (Authorization: Bearer ...).",
                   login=not HEADLESS)
    resp.status_code = 401
    if bad == "cookie":
        resp.delete_cookie(COOKIE, path="/")
    for c in OLD_COOKIES:
        resp.delete_cookie(c, path="/")
    return resp


try:
    _LIBC = ctypes.CDLL("libc.so.6")
    _LIBC.malloc_trim.argtypes = [ctypes.c_size_t]
except (OSError, AttributeError):
    _LIBC = None
_trim_lock = threading.Lock()


def release_memory() -> None:
    """Hand memory freed after a heavy request back to the system.

    Decoding label images, rendering PDF pages and building print documents
    briefly needs tens to hundreds of MB; glibc keeps freed memory in its
    pools, so without this the process would stay at its peak forever."""
    if _LIBC is not None and _trim_lock.acquire(blocking=False):
        try:
            gc.collect()
            _LIBC.malloc_trim(0)
        finally:
            _trim_lock.release()


@app.teardown_request
def _trim_after_heavy_request(exc):
    if request.method != "GET" or "/pages/" in request.path:
        release_memory()


@app.after_request
def _security_headers(resp: Response):
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    # Home Assistant shows the app in a frame of its own page (same origin).
    framed = via_ingress()
    h.setdefault("X-Frame-Options", "SAMEORIGIN" if framed else "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    h.setdefault("Content-Security-Policy",
                 "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                 "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
                 "frame-ancestors " + ("'self'" if framed else "'none'") + "; form-action 'self'")
    return resp


class UserError(Exception):
    """An error worth showing to the person, with an HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@app.before_request
def _require_app_header():
    """Block cross-site requests. A web page on another site can make a
    browser send simple POSTs (forms, text/plain) to this server, which would
    let it print or change settings. Every state-changing API call from the
    app carries X-Stickerbox; a custom header can't be sent cross-site
    without a CORS preflight, which this server never approves."""
    if request.method in ("GET", "HEAD", "OPTIONS") or not request.path.startswith("/api/"):
        return None
    if g.get("auth") and g.auth[0] == "key":
        return None   # a key isn't sent by browsers on their own: no cross-site risk
    if "1" not in (request.headers.get("X-Stickerbox"), request.headers.get("X-Labelwerk"), request.headers.get("X-Label-Studio")):
        return jsonify(error="Request blocked: missing X-Stickerbox header."), 403
    return None


def log_refusal(message: str) -> None:
    """Note a refused change (not reads) in the event log."""
    if request.method != "GET":
        EVENTS.add("warn", "app", f"Refused {request.method} {request.path[:80]}: {message}")


@app.errorhandler(UserError)
def _user_error(e: UserError):
    log_refusal(str(e))
    return jsonify(error=str(e)), e.status


@app.errorhandler(auth.AuthError)
def _auth_error(e: auth.AuthError):
    log_refusal(str(e))
    return jsonify(error=str(e)), 400


@app.errorhandler(guard.Invalid)
def _invalid(e: guard.Invalid):
    log_refusal(str(e))
    return jsonify(error=str(e)), 400


@app.errorhandler(printqueue.QueueError)
def _queue_error(e: printqueue.QueueError):
    return jsonify(error=str(e)), e.status


@app.errorhandler(ipp.IppError)
def _ipp_error(e: ipp.IppError):
    return jsonify(error=str(e)), 502


@app.errorhandler(404)
@app.errorhandler(405)
def _not_found(e):
    if request.path.startswith("/api/"):
        return jsonify(error="Not found." if e.code == 404 else "Method not allowed."), e.code
    return e


@app.errorhandler(413)
def _too_large(_e):
    return jsonify(error=f"That's more than {MAX_REQUEST_MB} MB in one go — print fewer labels at once."), 413


@app.errorhandler(500)
def _server_error(e):
    original = getattr(e, "original_exception", None) or e
    app.logger.exception("unhandled error: %s", original)
    EVENTS.add("error", "app", f"Unexpected error on {request.method} {request.path[:80]}: "
                               f"{type(original).__name__}: {original}")
    if request.path.startswith("/api/"):
        return jsonify(error=f"Unexpected server error ({type(original).__name__}). "
                             "Details: journalctl -u stickerbox"), 500
    return "Internal server error", 500


# --------------------------------------------------------------------------
# Settings


def load_settings() -> dict:
    """Settings from disk, every field checked — a damaged or hand-edited
    file falls back to defaults field by field instead of breaking the app."""
    try:
        data = json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError, RecursionError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    settings = json.loads(json.dumps(DEFAULT_SETTINGS))
    sizes = []
    for key in data.get("sizes") if isinstance(data.get("sizes"), list) else []:
        try:
            key = check_size(str(key))
        except UserError:
            continue
        if key not in sizes and len(sizes) < MAX_SIZES:
            sizes.append(key)
    if sizes:
        settings["sizes"] = sizes
    rotation = data.get("rotation") if isinstance(data.get("rotation"), dict) else {}
    for key, rot in rotation.items():
        try:
            key = check_size(str(key))
            rot = guard.whole(rot, "Rotation", 0, 270)
        except (UserError, guard.Invalid):
            continue
        if rot in raster.allowed_rotations(key):
            settings["rotation"][key] = rot
    dark = data.get("darkness")
    if isinstance(dark, int) and not isinstance(dark, bool) and dark in raster.DARKNESS_LEVELS:
        settings["darkness"] = dark
    if data.get("queue_mode") in QUEUE_MODES:
        settings["queue_mode"] = data["queue_mode"]
    run = data.get("run_labels")
    if isinstance(run, int) and not isinstance(run, bool) and 0 <= run <= printqueue.MAX_RUN:
        settings["run_labels"] = run
    return settings


def save_settings(settings: dict) -> None:
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, indent=2))
    tmp.replace(SETTINGS_FILE)


def rotation_for(key: str, settings: dict | None = None) -> int:
    settings = settings or load_settings()
    rot = settings["rotation"].get(key, 0)
    allowed = raster.allowed_rotations(key)
    return rot if rot in allowed else allowed[0]


def check_size(key: str) -> str:
    key = str(key)[:20]
    try:
        w, h = raster.parse_size(key)
    except (ValueError, TypeError, OverflowError):
        raise UserError(f"Unknown label size {key!r}.")
    if not raster.allowed_rotations(f"{w}x{h}"):
        raise UserError(f"{w}×{h} mm doesn't fit this printer: one side must be at most "
                        f"{raster.MAX_ACROSS_MM} mm (across the printhead), the other at most "
                        f"{raster.MAX_FEED_MM} mm.")
    return f"{w}x{h}"


def json_body() -> dict:
    """The request's JSON object; anything else (a list, a number) is refused."""
    try:
        body = request.get_json(force=True, silent=True)
    except RecursionError:  # absurdly nested JSON
        raise UserError("Malformed request.")
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise UserError("Malformed request.")
    return body


def rotation_arg(value, key: str) -> int:
    """A rotation from a request, or this size's setting when absent."""
    if value is None or value == "":
        return rotation_for(key)
    rot = guard.whole(value, "Rotation", 0, 270)
    if rot not in raster.allowed_rotations(key):
        raise UserError(f"{rot}° isn't possible for {key}.")
    return rot


# --------------------------------------------------------------------------
# Printer


PRINTERS = printerbook.Book(STATE_DIR)
_names_cache: dict = {"names": None, "at": 0.0}
_list_cache: dict = {"list": None, "at": 0.0}
_list_lock = threading.Lock()
PRINTER_NAME_RE = re.compile(r"^[a-z0-9_]{1,64}$")


def printer_names(refresh: bool = False) -> list[str]:
    """The printers supvan-cups offers (one per printer it found), in its
    order; the first is the default. Asked again every 30 s."""
    if PRINTER_URI_OVERRIDE:
        name = PRINTER_URI_OVERRIDE.rstrip("/").rsplit("/", 1)[-1]
        return [name if PRINTER_NAME_RE.match(name) else "printer"]
    now = time.time()
    if not refresh and _names_cache["names"] and now - _names_cache["at"] < 30:
        return list(_names_cache["names"])
    try:
        with LOCAL_HTTP.open(SUPVAN_URL + "/", timeout=3) as resp:
            page = resp.read(512 * 1024).decode("utf-8", "replace")
    except OSError as e:
        raise ipp.IppError(f"supvan-cups is not reachable at {SUPVAN_URL} ({e}).")
    names = []
    for n in re.findall(r"/ipp/print/([a-z0-9_]{1,64})\b", page):
        if n not in names and len(names) < MAX_PRINTERS:
            names.append(n)
    if not names:
        raise ipp.IppError("No printer found yet. Turn it on: through Home Assistant it shows up by itself "
                           "within half a minute, otherwise restart supvan-printer-app.")
    _names_cache.update(names=names, at=now)
    return list(names)


def uri_for(name: str) -> str:
    if PRINTER_URI_OVERRIDE:
        return PRINTER_URI_OVERRIDE
    return f"{SUPVAN_URL.replace('http://', 'ipp://', 1)}/ipp/print/{name}"


def printer_uri(refresh: bool = False) -> str:
    """The default (first) printer — also good for anything by job id: job
    ids are unique across the printer server."""
    return uri_for(printer_names(refresh)[0])


def _condition(attrs: dict) -> tuple[bool, list[str], bool]:
    reasons = [r for r in attrs.get("printer-state-reasons", []) if r != "none"]
    accepting = bool((attrs.get("printer-is-accepting-jobs") or [False])[0])
    paused = "other" in reasons and "offline-report" in reasons
    online = accepting and ("offline-report" not in reasons or paused)
    attention = [PAUSED] if paused else [ATTENTION[r] for r in reasons if r in ATTENTION]
    return online, attention, paused


PRINTER_ATTRS = ["printer-state", "printer-state-reasons", "printer-state-message",
                 "printer-is-accepting-jobs", "media-ready", "printer-make-and-model",
                 "printer-name", "printer-info"]


def printer_list(refresh: bool = False) -> list[dict]:
    """Every printer, as the queue and the web app need it: its IPP state,
    its details, its friendly name and its confirmed roll size. Cached for
    1.5 s; raises ipp.IppError when the printer server can't be reached."""
    with _list_lock:
        now = time.time()
        if not refresh and _list_cache["list"] is not None and now - _list_cache["at"] < 1.5:
            return _list_cache["list"]
        names = printer_names(refresh)
        out, errors = [], []
        for name in names:
            try:
                attrs = ipp.get_printer_attributes(uri_for(name), PRINTER_ATTRS)
            except ipp.IppError as e:
                errors.append(e)
                attrs = None
            out.append(_describe(name, attrs, len(names)))
        if errors and len(errors) == len(names):
            _names_cache["names"] = None     # look again next time
            raise errors[0]
        _list_cache.update(list=out, at=now)
        return out


def _describe(name: str, attrs: dict | None, count: int) -> dict:
    book = PRINTERS.get(name)
    details = fetch_printer_details(name, count)
    if attrs is None:
        online, attention, paused, reasons = False, [], False, []
        state, message, accepting, loaded, model, info = "unknown", "", False, None, "", ""
    else:
        online, attention, paused = _condition(attrs)
        reasons = [r for r in attrs.get("printer-state-reasons", []) if r != "none"]
        state = ipp.PRINTER_STATES.get((attrs.get("printer-state") or [0])[0], "unknown")
        message = (attrs.get("printer-state-message") or [""])[0]
        accepting = bool((attrs.get("printer-is-accepting-jobs") or [False])[0])
        loaded = media_key((attrs.get("media-ready") or [None])[0])
        model = (attrs.get("printer-make-and-model") or [""])[0]
        info = (attrs.get("printer-info") or [""])[0]
    label = book.get("label") or printerbook.clean_label(info) or name
    roll = (details or {}).get("roll") or {}
    reported = (f"{roll['width_mm']}x{roll['height_mm']}"
                if roll.get("width_mm") and roll.get("height_mm") else None)
    manual = book.get("size")
    if manual and reported:
        PRINTERS.clear_size(name)        # its roll tells its size now
        manual = None
    elif manual:
        updated = (details or {}).get("updated")
        why = printerbook.stale(details)
        if why and isinstance(updated, (int, float)) and updated > (book.get("size_at") or 0):
            if PRINTERS.clear_size(name):
                EVENTS.add("warn", "printer", f"Roll size of “{label}” forgotten: {why} (a new roll may be in) "
                                              "— confirm it again in Settings")
            manual = None
    if attrs is None:
        wait = why_text = "the printer server doesn't answer for this printer"
    else:
        specific = [a for a in attention if a != ATTENTION["other"]]
        wait = None if online and not specific else ("printer off or out of range" if not online else specific[0])
        why_text = attention[0] if attention else ("Printer off or out of range" if not online else "Printer not ready")
    return {"name": name, "label": label, "uri": uri_for(name), "online": online, "attention": attention,
            "reasons": reasons, "state": state, "message": message, "accepting": accepting, "loaded": loaded, "model": model,
            "details": details, "reported_size": reported, "manual_size": manual,
            "size": reported or manual, "size_source": "roll" if reported else "manual" if manual else None,
            "wait": wait, "why": why_text}


def find_printer(name: str | None) -> dict:
    """A printer of the list by name (None: the default); UserError if none."""
    plist = printer_list()
    if name in (None, ""):
        return plist[0]
    for p in plist:
        if p["name"] == name:
            return p
    raise UserError("No such printer.", 404)


def queue_config() -> dict:
    s = load_settings()
    return {"mode": s["queue_mode"], "run": s["run_labels"]}


def print_target(body: dict, test: bool = False) -> tuple[str | None, bool]:
    """(printer, pinned) for a print request: the printer it names, checked
    against the printers there are. In shared mode only test prints keep
    theirs (they test that printer); others go where their roll fits."""
    name = body.get("printer")
    if name in (None, ""):
        return None, False
    if not isinstance(name, str) or not PRINTER_NAME_RE.match(name):
        raise UserError("No such printer.")
    try:
        names = printer_names()
    except ipp.IppError:
        names = None              # can't check now: the queue waits for it
    if names is not None and name not in names:
        raise UserError("No such printer.", 404)
    if test:
        return name, True
    return name, False


def _bool(v) -> bool:
    return v is True


def _small_int(v, hi: int = 10**7):
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= hi else None


def _short_text(v, n: int = 64):
    return guard.text(v, "text", n) if isinstance(v, str) else None


_details_cache: dict = {"at": 0.0, "data": None}
_last_roll: dict = {}       # printer -> roll tag ID last seen
HEX_RE = re.compile(r"^[0-9A-F]{2,32}$")


def _hex(v) -> str | None:
    return v if isinstance(v, str) and HEX_RE.match(v) else None
_rolls_lock = threading.Lock()


def fetch_printer_details(printer_name: str | None, count: int = 1) -> dict | None:
    """The printer's details from supvan-cups (labels left, battery flags,
    roll, firmware), checked field by field; None when unavailable (older
    supvan-cups without patch 9, or not running). Cached for 2 s."""
    now = time.time()
    if now - _details_cache["at"] < 2:
        raw = _details_cache["data"]
    else:
        try:
            with LOCAL_HTTP.open(SUPVAN_INFO_URL, timeout=2) as resp:
                raw = json.loads(resp.read(256 * 1024))
        except (OSError, ValueError, RecursionError):
            raw = None
        # Only a useful answer is reused; a failure or an empty list is
        # asked again next time.
        if isinstance(raw, dict) and raw.get("printers"):
            _details_cache.update(at=now, data=raw)
    printers = raw.get("printers") if isinstance(raw, dict) else None
    if not isinstance(printers, dict) or not printers:
        return None
    entry = printers.get(printer_name) if printer_name else None
    if entry is None and count == 1 and len(printers) == 1:
        entry = next(iter(printers.values()))
    if not isinstance(entry, dict):
        return None
    roll = entry.get("roll") if isinstance(entry.get("roll"), dict) else {}
    st = entry.get("status") if isinstance(entry.get("status"), dict) else {}
    dev = entry.get("device") if isinstance(entry.get("device"), dict) else {}
    remaining = _small_int(roll.get("remaining"))
    uuid = _hex(roll.get("uuid")) or ""
    out = {
        "online": _bool(entry.get("online")),
        # Reached through Home Assistant and not linked right now: the rest is
        # as last seen ("updated"), and whether it's still on isn't known.
        "parked": _bool(entry.get("parked")),
        "updated": _small_int(entry.get("updated"), 2**40),
        "remaining": remaining,
        "roll": {"width_mm": _small_int(roll.get("width_mm"), 255),
                 "height_mm": _small_int(roll.get("height_mm"), 255),
                 "gap_mm": _small_int(roll.get("gap_mm"), 255),
                 # From the roll's RFID tag: the vendor's product number, the
                 # label type code, the tag's ID and its code/signature.
                 "product": _small_int(roll.get("sn"), 65535),
                 "type": _small_int(roll.get("label_type"), 255),
                 "tag_id": uuid or None,
                 "tag_code": _hex(roll.get("code"))} if roll else None,
        "battery": "low" if _bool(st.get("low_battery")) else "usb" if _bool(st.get("usb_power"))
                   else "ok" if st else None,
        "flags": {k: _bool(st.get(k)) for k in ("cover_open", "head_hot", "no_roll", "roll_end", "printing")},
        "regs": _short_text(st.get("regs"), 32),
        "unknown_bits": _short_text(st.get("unknown_bits"), 32),
        "name": _short_text(dev.get("name")),
        "firmware": _small_int(dev.get("firmware"), 255),
        "version": _short_text(dev.get("version")),
        "mock": _bool(entry.get("mock")),
    }
    if remaining is not None and uuid:
        out["roll_max"] = remember_roll(uuid, remaining)
    key = printer_name or ""
    if uuid and uuid != _last_roll.get(key):
        r = out["roll"]
        what = (f"{r['width_mm']} × {r['height_mm']} mm" if r["width_mm"] else "unknown size") \
            + (f", product {r['product']}" if r["product"] is not None else "") \
            + (f", {remaining} labels left" if remaining is not None else "") + f" (roll {uuid})"
        where = f" of {printer_name}" if count > 1 and printer_name else ""
        EVENTS.add("info", "printer", (f"Roll changed{where}: " if _last_roll.get(key)
                                       else f"Roll in the printer{where}: ") + what)
        if len(_last_roll) < MAX_PRINTERS:
            _last_roll[key] = uuid
    return out


def remember_roll(uuid: str, remaining: int) -> int:
    """Highest label count seen for this roll — the tag says what's left, not
    how many the roll started with, so this is the best "full" mark there is."""
    path = STATE_DIR / ROLLS_FILE_NAME
    with _rolls_lock:
        try:
            rolls = json.loads(path.read_text())
            if not isinstance(rolls, dict):
                rolls = {}
        except (OSError, ValueError, RecursionError):
            rolls = {}
        prev = rolls.get(uuid) if isinstance(rolls.get(uuid), dict) else {}
        best = max(remaining, _small_int(prev.get("max")) or 0)
        if best != prev.get("max"):
            rolls[uuid] = {"max": best, "seen": time.time()}
            if len(rolls) > MAX_ROLLS_KEPT:  # forget the rolls not seen longest
                for k in sorted(rolls, key=lambda k: (rolls[k] or {}).get("seen", 0) if isinstance(rolls[k], dict) else 0)[:len(rolls) - MAX_ROLLS_KEPT]:
                    rolls.pop(k, None)
            try:
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(rolls))
                tmp.replace(path)
            except OSError:
                pass
        return best


def fetch_job_info(job: int) -> dict | None:
    """What supvan-cups knows about a printer job (patches 11, 17): labels
    printed (or None), and its boot id — which run of the service answers,
    so a job id from before a restart isn't mistaken for a new one. None when
    it can't be asked."""
    url = SUPVAN_INFO_URL.rsplit("/", 1)[0] + f"/job.json?id={int(job)}"
    try:
        with LOCAL_HTTP.open(url, timeout=3) as resp:
            data = json.loads(resp.read(4096))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    num = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None
    return {"printed": num(data.get("printed")), "boot": num(data.get("boot"))}


def fetch_job_progress(job: int) -> int | None:
    """Labels of a printer job that came out; None when it can't say."""
    info = fetch_job_info(job)
    return info["printed"] if info else None


def request_skip_labels(job: int, first: int, count: int) -> dict | None:
    """Ask supvan-cups to leave labels first..first+count of a running job out
    (patch 12); None when it can't (older supvan-cups, not reachable)."""
    url = (SUPVAN_INFO_URL.rsplit("/", 1)[0]
           + f"/job/skip?id={int(job)}&from={int(first)}&count={int(count)}")
    try:
        req = urllib.request.Request(url, data=b"", method="POST")
        with LOCAL_HTTP.open(req, timeout=3) as resp:
            data = json.loads(resp.read(4096))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    printed = data.get("printed")
    printed = printed if isinstance(printed, int) and not isinstance(printed, bool) and printed >= 0 else None
    if data.get("ok") is not True:
        # The run had already ended: nothing can be left out, but its count
        # says whether those labels came out (patch 17).
        if data.get("ended") is True and printed is not None:
            return {"ok": False, "ended": True, "printed": printed}
        return None
    return {"ok": True, "printed": printed, "running": data.get("running") is True}


EVENTS = eventlog.EventLog(STATE_DIR / "events.log")
QUEUE = printqueue.PrintQueue(STATE_DIR / "queue", printer_list, queue_config,
                              log=lambda level, msg: EVENTS.add(level, "queue", msg),
                              on_idle=lambda: release_memory(),
                              join_bytes=IPP_PART_BYTES, job_progress=fetch_job_progress,
                              job_info=fetch_job_info,
                              skip_labels=request_skip_labels,
                              watch=lambda: any(e.get("size") for e in PRINTERS.current().values()))


def media_key(media: str | None) -> str | None:
    m = MEDIA_RE.search(media or "")
    if not m:
        return None
    return f"{int(float(m.group(1)))}x{int(float(m.group(2)))}"


def check_label_count(n: int) -> None:
    if n > MAX_LABELS_PER_JOB:
        raise UserError(f"That's {n} labels; the limit per print is "
                        f"{MAX_LABELS_PER_JOB}. Print in smaller batches.")


def encode_parts(pages: list[Image.Image], vendor: list[str | None] | None = None) -> list[tuple[bytes, int, list[int]]]:
    """Printer-layout bilevel pages -> PWG documents at the global darkness,
    each ≤ IPP_PART_BYTES (supvan-cups takes at most 2 MB per request), with
    their label counts and where each label starts (so the shared queue can
    hand out runs of a few labels). Copies share one Image object and are
    encoded once."""
    if not pages:
        raise UserError("Nothing to print — all copy counts are 0.")
    check_label_count(len(pages))
    darkness = load_settings().get("darkness")
    encoded: dict[int, bytes] = {}
    parts: list[list[bytes]] = [[]]
    size = 0
    for i, page in enumerate(pages):
        v = vendor[i] if vendor and i < len(vendor) else None
        key = id(page) if v is None else -1 - i
        if key not in encoded:
            encoded[key] = raster.pwg_document([page], darkness=darkness, vendor=[v])[4:]
        data = encoded[key]
        if parts[-1] and size + len(data) > IPP_PART_BYTES:
            parts.append([])
            size = 0
        parts[-1].append(data)
        size += len(data)
    out = []
    for part in parts:
        index, at = [], 4
        for data in part:
            index.append(at)
            at += len(data)
        out.append((b"RaS2" + b"".join(part), len(part), index))
    return out


def preview_pngs(pages: list[Image.Image], rotation: int) -> list[bytes]:
    """1-bit PNGs of the first different labels of a print (copies share one
    Image object), turned back to reading orientation — exactly the dots that
    print, for the queue view."""
    out, seen = [], set()
    for page in pages:
        if id(page) in seen:
            continue
        seen.add(id(page))
        img = page.rotate(rotation, expand=True) if rotation else page
        buf = io.BytesIO()
        img.convert("1", dither=Image.Dither.NONE).save(buf, "PNG")
        out.append(buf.getvalue())
        if len(out) >= printqueue.MAX_PREVIEWS:
            break
    return out


def enqueue(pages: list[Image.Image], name: str, size: str, source: str,
            vendor: list[str | None] | None = None, rotation: int | None = None,
            target: tuple[str | None, bool] = (None, False), **extra):
    """Put a print into the queue and answer with its queue entry.
    `rotation` = how the pages were turned for the printer (default: the
    size's print direction), to show them upright in the queue."""
    ensure_disk_space()
    name = guard.text(name, "Name", 200) or "Label"
    previews = preview_pngs(pages, rotation_for(size) if rotation is None else rotation)
    item = QUEUE.add(name, size, encode_parts(pages, vendor), source, load_settings().get("darkness"), previews,
                     printer=target[0], pin=target[1])
    return jsonify(queued=item, labels=len(pages), **extra)


# ---- access: login, sessions, keys ---------------------------------------------
def _session_only():
    """Managing access needs a logged-in browser, not a key: a key that leaks
    (e.g. from a Home Assistant backup) can't make more keys."""
    if not g.get("auth") or g.auth[0] != "session":
        raise UserError("Only a logged-in browser can manage access.", 403)
    return g.auth[1]


def _set_session_cookie(resp, token: str):
    resp.set_cookie(COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="Strict",
                    secure=request.is_secure, path="/")
    return resp


def _auth_status() -> dict:
    data = AUTH.current()
    who = g.get("auth")
    return {"login": data["login"], "headless": HEADLESS, "password_set": bool(data["password"]),
            "configured": AUTH.exists(), "ha_app": bool(INGRESS_PORT), "logged_in": bool(who), "via": who[0] if who else None,
            "session": AUTH.public_session(who[1], who[1]["id"]) if who and who[0] == "session" else None,
            "key": AUTH.public_key(who[1]) if who and who[0] == "key" else None}


@app.get("/api/auth/status")
def api_auth_status():
    return jsonify(_auth_status())


@app.post("/api/auth/login")
def api_auth_login():
    if HEADLESS:
        raise UserError("Headless mode has no browser logins; use a key.", 404)
    wait = LIMITER.blocked_for(_client())
    if wait:
        return _too_many(wait)
    try:
        body = json_body()
    except UserError:
        LIMITER.fail(_client())     # junk counts like a wrong password: limited the same way
        raise
    device = auth.device_name(request.headers.get("User-Agent"))
    if not AUTH.exists():
        raise UserError("Access isn't set up yet: run install.sh (or stickerbox-admin setup) on the server.", 503)
    if not AUTH.current()["login"]:
        token = AUTH.open_session(device)
        if not token:
            raise UserError("Login is off, but the passwordless-access key is missing. Run stickerbox-admin setup.", 403)
    else:
        token = AUTH.login(body.get("password") if isinstance(body, dict) else None, device)
        if not token:
            LIMITER.fail(_client())
            EVENTS.add("warn", "auth", f"Wrong password from {_client()} ({device})")
            raise UserError("Wrong password.", 401)
        EVENTS.add("info", "auth", f"Logged in: {device} ({_client()})")
    LIMITER.clear(_client())
    g.auth = ("session", AUTH.find_session(token))
    return _set_session_cookie(jsonify(_auth_status()), token)


@app.post("/api/auth/logout")
def api_auth_logout():
    session = _session_only()
    AUTH.end_session(session["id"])
    resp = jsonify(ok=True)
    resp.delete_cookie(COOKIE, path="/")
    for c in OLD_COOKIES:
        resp.delete_cookie(c, path="/")
    return resp


@app.get("/api/auth/sessions")
def api_auth_sessions():
    me = _session_only()
    data = AUTH.current()
    return jsonify([AUTH.public_session(s, me["id"])
                    for s in sorted(data["sessions"], key=lambda s: -s["last_used"])])


@app.delete("/api/auth/sessions/<sid>")
def api_auth_session_end(sid: str):
    _session_only()
    if not ID_PARAM_RE.match(sid) or not AUTH.end_session(sid):
        raise UserError("No such device.", 404)
    EVENTS.add("info", "auth", "Signed a device out")
    return jsonify(ok=True)


@app.post("/api/auth/sessions/end-others")
def api_auth_sessions_end_others():
    me = _session_only()
    n = AUTH.end_sessions(keep=me["id"])
    EVENTS.add("info", "auth", f"Signed out {n} other device(s)")
    return jsonify(ended=n)


@app.get("/api/auth/keys")
def api_auth_keys():
    _session_only()
    return jsonify([AUTH.public_key(k) for k in AUTH.current()["keys"]])


@app.post("/api/auth/keys")
def api_auth_key_create():
    session = _session_only()
    body = request.get_json(silent=True)
    name = body.get("name") if isinstance(body, dict) else None
    without_login = session["kind"] == "open"
    entry, token = AUTH.create_key(name, without_login=without_login)
    EVENTS.add("info", "auth", f"Key created: {entry['name']} ({entry['prefix']}...)"
               + (" without a login - revoked when the login is switched on" if without_login else ""))
    return jsonify(key=token, entry=AUTH.public_key(entry))


@app.delete("/api/auth/keys/<kid>")
def api_auth_key_revoke(kid: str):
    _session_only()
    if not ID_PARAM_RE.match(kid):
        raise UserError("No such key.", 404)
    k = AUTH.revoke_key(kid)
    EVENTS.add("info", "auth", f"Key revoked: {k['name']} ({k['prefix']}...)")
    return jsonify(ok=True)


@app.post("/api/auth/password")
def api_auth_password():
    me = _session_only()
    if me["kind"] == "ingress":
        # Home Assistant vouches for the person: set the password for the
        # app's own port without knowing the old one.
        body = json_body()
        AUTH.set_password(body.get("new"))
        EVENTS.add("info", "auth", "Password set from Home Assistant; devices logged in with the old one were signed out")
        return jsonify(ok=True)
    if not AUTH.current()["login"] or me["kind"] != "login":
        raise UserError("Change the password while logged in with it (login is off: use stickerbox-admin).", 403)
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        raise UserError("Expected the current and the new password.")
    wait = LIMITER.blocked_for(_client())
    if wait:
        return _too_many(wait)
    try:
        AUTH.change_password(body.get("current"), body.get("new"), keep_session=me["id"])
    except auth.AuthError as e:
        if "current password" in str(e):
            LIMITER.fail(_client())
        raise
    EVENTS.add("info", "auth", "Password changed; other devices were signed out")
    return jsonify(ok=True)


def _public_printer(p: dict) -> dict:
    return {k: p[k] for k in ("name", "label", "online", "attention", "reasons", "state", "message", "accepting",
                              "loaded", "model", "details", "reported_size", "manual_size", "size",
                              "size_source", "wait")}


@app.get("/api/status")
def api_status():
    """The printer server and one printer (?printer=name, default: the
    first) at the top level — plus every printer, and the queue mode."""
    settings = load_settings()
    out = {"online": False, "server": False, "headless": HEADLESS, "sizes": settings["sizes"], "queue": QUEUE.counts(),
           "rotation": {k: rotation_for(k, settings) for k in settings["sizes"]},
           "allowed_rotations": {k: raster.allowed_rotations(k) for k in settings["sizes"]},
           "printers": [], "queue_mode": settings["queue_mode"], "run_labels": settings["run_labels"],
           "shared": False}
    wanted = request.args.get("printer") or None
    try:
        plist = printer_list()
    except ipp.IppError as e:
        out["error"] = str(e)
        return jsonify(out)
    p = next((x for x in plist if x["name"] == wanted), plist[0])
    out.update(
        server=True,
        printers=[_public_printer(x) for x in plist],
        shared=settings["queue_mode"] == "shared" and len(plist) >= 2,
        printer=p["name"], label=p["label"], model=p["model"], state=p["state"],
        reasons=p["reasons"], message=p["message"], accepting=p["accepting"], loaded=p["loaded"],
        details=p["details"], online=p["online"], attention=p["attention"],
    )
    for x in plist:
        loaded = x["loaded"]
        if loaded and loaded not in out["sizes"]:
            out["sizes"] = out["sizes"] + [loaded]
            out["rotation"][loaded] = rotation_for(loaded, settings)
            out["allowed_rotations"][loaded] = raster.allowed_rotations(loaded)
    return jsonify(out)


@app.get("/api/printers")
def api_printers():
    try:
        plist = printer_list()
    except ipp.IppError as e:
        return jsonify(printers=[], error=str(e))
    return jsonify(printers=[_public_printer(x) for x in plist])


@app.put("/api/printers/<name>/roll")
def api_printer_roll(name: str):
    """Confirm by hand which roll is in a printer whose roll doesn't report
    its size ({"size": "40x30"}), or take that back ({"size": null})."""
    if not PRINTER_NAME_RE.match(name):
        raise UserError("No such printer.", 404)
    p = find_printer(name)
    size = json_body().get("size")
    if size not in (None, ""):
        size = check_size(str(size))
        if size not in load_settings()["sizes"]:
            raise UserError(f"{size} isn't one of the label sizes in Settings.")
        if p["reported_size"]:
            raise UserError("This printer's roll reports its size itself.", 409)
    else:
        size = None
    try:
        PRINTERS.set_size(name, size)
    except ValueError as e:
        raise UserError(str(e))
    _list_cache["list"] = None
    EVENTS.add("info", "printer", f"Roll in “{p['label']}” confirmed as {size.replace('x', ' × ')} mm" if size
               else f"Roll size of “{p['label']}” cleared")
    QUEUE.wake.set()
    return jsonify(printer=_public_printer(find_printer(name)))


def _job_id(job_id: int) -> int:
    if not 0 < job_id < 2 ** 31:          # IPP job ids are 32-bit signed
        raise UserError("No such job.", 404)
    return job_id


@app.get("/api/jobs/<int:job_id>")
def api_job(job_id: int):
    return jsonify(ipp.get_job(printer_uri(), _job_id(job_id)))


@app.post("/api/jobs/<int:job_id>/cancel")
def api_cancel(job_id: int):
    ipp.cancel_job(printer_uri(), _job_id(job_id))
    return jsonify(ok=True)


# --------------------------------------------------------------------------
# Queue API


def queue_id(qid: str) -> str:
    if not ID_RE.match(qid):
        abort(404)
    return qid


@app.get("/api/queue")
def api_queue():
    out = QUEUE.listing()
    # Prints sent straight to the printer from other computers (Windows'
    # print dialog etc.): not ours to reorder, but visible and cancellable.
    out["others"] = []
    try:
        plist = printer_list()
    except ipp.IppError:
        plist = []
    for p in plist:
        try:
            for j in ipp.get_jobs(p["uri"]):
                if j["owner"] not in printqueue.OUR_OWNERS and j["state"] in ("pending", "held", "processing", "stopped"):
                    out["others"].append({**{k: j[k] for k in ("id", "state", "message", "created", "owner")},
                                          "printer": p["name"], "printer_label": p["label"]})
        except ipp.IppError:
            pass
    return jsonify(out)


@app.get("/api/queue/<qid>")
def api_queue_item(qid: str):
    return jsonify(QUEUE.view(queue_id(qid)))


@app.post("/api/queue/<qid>/<action>")
def api_queue_action(qid: str, action: str):
    qid = queue_id(qid)
    if action == "cancel":
        return jsonify(QUEUE.cancel(qid))
    if action == "retry":
        return jsonify(QUEUE.retry(qid))
    if action == "reprint":
        return jsonify(QUEUE.reprint(qid))
    if action == "move":
        where = json_body().get("where")
        if where not in ("up", "down", "top", "bottom"):
            raise UserError("Move where? (up, down, top or bottom)")
        return jsonify(QUEUE.move(qid, where))
    abort(404)


@app.get("/api/queue/<qid>/preview/<int:n>")
def api_queue_preview(qid: str, n: int):
    resp = send_file(QUEUE.preview(queue_id(qid), n), mimetype="image/png", max_age=3600)
    resp.headers["Cache-Control"] = "private, max-age=3600, immutable"
    return resp


@app.delete("/api/queue/<qid>")
def api_queue_remove(qid: str):
    QUEUE.remove(queue_id(qid))
    return jsonify(ok=True)


@app.post("/api/queue-clear")
def api_queue_clear():
    return jsonify(removed=QUEUE.clear_finished())


@app.put("/api/queue-paused")
def api_queue_paused():
    paused = json_body().get("paused")
    if not isinstance(paused, bool):
        raise UserError("paused must be true or false.")
    QUEUE.set_paused(paused)
    return jsonify(QUEUE.counts())


# --------------------------------------------------------------------------
# Log API

LOG_LEVELS = ("error", "warn", "info", "debug", "trace")


def fetch_printer_log(after: int) -> dict:
    """New lines from supvan-cups' log buffer (patch 10), checked line by line."""
    try:
        with LOCAL_HTTP.open(f"{SUPVAN_LOG_URL}?after={after}", timeout=3) as resp:
            raw = json.loads(resp.read(4 * 1024 * 1024))
    except (OSError, ValueError, RecursionError) as e:
        return {"available": False, "lines": [], "last": after, "boot": None,
                "error": "The printer service's log isn't available (supvan-cups without patch 10, "
                         f"or not running): {type(e).__name__}"}
    if not isinstance(raw, dict) or not isinstance(raw.get("lines"), list):
        return {"available": False, "lines": [], "last": after, "boot": None, "error": "Malformed log reply."}
    lines = []
    for l in raw["lines"][-eventlog.CAPACITY:]:
        if not (isinstance(l, dict) and isinstance(l.get("seq"), int) and isinstance(l.get("time"), (int, float))
                and l.get("level") in LOG_LEVELS and isinstance(l.get("message"), str)):
            continue
        target = l.get("target") if isinstance(l.get("target"), str) else ""
        lines.append({"seq": l["seq"], "time": float(l["time"]), "level": l["level"],
                      "topic": target.split("::")[-1][:40],
                      "message": guard.text(l["message"], "message", 2000)})
    last = raw.get("last")
    boot = raw.get("boot")
    return {"available": True, "lines": lines,
            "last": last if isinstance(last, int) and last >= 0 else after,
            "boot": boot if isinstance(boot, int) else None}


@app.get("/api/log")
def api_log():
    """Both logs, incrementally: `app_after` / `printer_after` are the last
    seq the caller has; `printer_boot` the boot id it saw (a different one
    means supvan-cups restarted, so its lines start over)."""
    app_after = guard.whole(request.args.get("app_after"), "app_after", 0, 2**53, 0)
    printer_after = guard.whole(request.args.get("printer_after"), "printer_after", 0, 2**53, 0)
    printer_boot = guard.whole(request.args.get("printer_boot"), "printer_boot", 0, 2**53, 0)
    lines, last = EVENTS.since(app_after)
    app_log = {"lines": lines, "last": last}
    if app_after > last:      # the caller is ahead: Stickerbox restarted, its numbering started over
        app_log = dict(zip(("lines", "last"), EVENTS.since(0)), restarted=True)
    printer = fetch_printer_log(printer_after)
    if printer["available"] and printer_boot and printer["boot"] != printer_boot:
        printer = fetch_printer_log(0)  # restarted: send everything it has
        printer["restarted"] = True
    return jsonify(app=app_log, printer=printer)


# --------------------------------------------------------------------------
# Settings API


@app.get("/api/settings")
def api_settings():
    s = load_settings()
    return jsonify(sizes=s["sizes"], rotation={k: rotation_for(k, s) for k in s["sizes"]},
                   allowed_rotations={k: raster.allowed_rotations(k) for k in s["sizes"]},
                   canvas={k: raster.canvas_dots(k) for k in s["sizes"]},
                   darkness=s.get("darkness"), default_darkness=DEFAULT_DARKNESS,
                   queue_mode=s["queue_mode"], run_labels=s["run_labels"], max_run=printqueue.MAX_RUN)


@app.put("/api/settings")
def api_put_settings():
    body = json_body()
    with _lock:
        s = load_settings()
        before = json.loads(json.dumps(s))
        if "sizes" in body:
            sizes = []
            for key in guard.items(body["sizes"], "Label sizes", MAX_SIZES):
                key = check_size(str(key))
                if key not in sizes:
                    sizes.append(key)
            if not sizes:
                raise UserError("Keep at least one label size.")
            s["sizes"] = sizes
        if "darkness" in body:
            level = body["darkness"]
            if level in (None, "", 0, "default"):
                s["darkness"] = None
            else:
                s["darkness"] = guard.whole(level, "Darkness", 1, 15)
        if "queue_mode" in body:
            if body["queue_mode"] not in QUEUE_MODES:
                raise UserError("Queue mode: per printer or shared.")
            s["queue_mode"] = body["queue_mode"]
        if "run_labels" in body:
            s["run_labels"] = guard.whole(body["run_labels"], "Labels per run", 0, printqueue.MAX_RUN)
        for key, rot in guard.mapping(body.get("rotation"), "Rotation").items():
            key = check_size(key)
            rot = guard.whole(rot, "Rotation", 0, 270)
            if rot not in raster.allowed_rotations(key):
                raise UserError(f"{rot}° isn't possible for {key} — too wide for the printhead.")
            s["rotation"][key] = rot
        save_settings(s)
    changes = []
    if s["darkness"] != before["darkness"]:
        changes.append(f"darkness {before['darkness'] or 'printer default'} → {s['darkness'] or 'printer default'}")
    if s["sizes"] != before["sizes"]:
        changes.append("label sizes " + ", ".join(s["sizes"]))
    if s["queue_mode"] != before["queue_mode"]:
        changes.append("queue " + ("shared by the printers" if s["queue_mode"] == "shared" else "per printer"))
    if s["run_labels"] != before["run_labels"]:
        changes.append("shared queue runs " + (f"of up to {s['run_labels']} labels" if s["run_labels"]
                                               else "never split a print"))
    for k, r in s["rotation"].items():
        if before["rotation"].get(k, 0) != r:
            changes.append(f"print direction {k} → {r}°")
    if changes:
        EVENTS.add("info", "settings", "Changed " + "; ".join(changes))
        QUEUE.wake.set()
    return api_settings()


# --------------------------------------------------------------------------
# Home Assistant: printing through its Bluetooth (habridge.py)


@app.get("/api/homeassistant")
def api_homeassistant():
    return jsonify(habridge.status(SUPVAN_INFO_URL))


@app.put("/api/homeassistant")
def api_put_homeassistant():
    body = json_body()
    set_by = body.get("set_by")
    try:
        out = habridge.set_bridge(SUPVAN_INFO_URL, body.get("url"), body.get("key"),
                                  body.get("transport", "ha"), set_by)
    except habridge.BridgeError as e:
        raise UserError(str(e), e.status)
    who = "the Home Assistant integration" if set_by == "integration" else "the settings page"
    how = "through Home Assistant only" if body.get("transport", "ha") == "ha" else "this machine first, then Home Assistant"
    EVENTS.add("info", "settings", f"Printing through Home Assistant's Bluetooth set up by {who} "
               f"(Home Assistant at {habridge.check_url(body.get('url'))}, {how})")
    return jsonify(out)


@app.delete("/api/homeassistant")
def api_delete_homeassistant():
    try:
        out = habridge.remove_bridge(SUPVAN_INFO_URL)
    except habridge.BridgeError as e:
        raise UserError(str(e), e.status)
    EVENTS.add("info", "settings", "Printing through Home Assistant's Bluetooth removed")
    return jsonify(out)


@app.get("/api/geometry/<size>")
def api_geometry(size: str):
    key = check_size(size)
    rot = rotation_arg(request.args.get("rotation"), key)
    cw, ch = raster.canvas_dots(key)
    margin = raster.unprintable_margin_dots(key, rot)
    return jsonify(size=key, width=cw, height=ch, rotation=rot,
                   allowed_rotations=raster.allowed_rotations(key),
                   # Which canvas sides lose `margin` dots: across the head.
                   margin=margin, margin_sides="lr" if rot in (0, 180) else "tb")


@app.post("/api/test-print")
def api_test_print():
    body = json_body()
    key = check_size(str(body.get("size", "")))
    rot = rotation_arg(body.get("rotation"), key)
    design = raster.test_pattern(key, rot)
    return enqueue([raster.to_printer_layout(design, rot)], f"Test print {key} {rot}°", key, "test", rotation=rot,
                   target=print_target(body, test=True))


@app.post("/api/darkness-test")
def api_darkness_test():
    body = json_body()
    key = check_size(str(body.get("size", "")))
    rot = rotation_for(key)
    center = load_settings().get("darkness") or DEFAULT_DARKNESS
    page, vendor, levels = raster.darkness_test(key, rot, int(center))
    return enqueue([page], f"Darkness test {key}", key, "test", vendor=[vendor], levels=levels, center=center,
                   target=print_target(body, test=True))


# --------------------------------------------------------------------------
# Printing designs (rendered in the browser)


MAX_LABEL_PNG = 4 * 1024 * 1024  # one rendered label; real ones are a few KB


def decode_png(data_url, canvas: tuple[int, int]) -> Image.Image:
    """A label PNG rendered by the browser. Its size is checked against the
    label before any pixel is decoded (a tiny PNG can claim gigapixels)."""
    if not isinstance(data_url, str) or len(data_url) > MAX_LABEL_PNG * 4 // 3 + 100:
        raise UserError("A label image is missing or far too large.")
    try:
        b64 = data_url.split(",", 1)[1] if data_url.startswith("data:") else data_url
        img = Image.open(io.BytesIO(base64.b64decode(b64)), formats=["PNG"])
        w, h = img.size
        if w > canvas[0] * 2 or h > canvas[1] * 2:
            raise UserError("A label image is much bigger than the label.")
        img.load()
        return img
    except (binascii.Error, UnidentifiedImageError, IndexError, ValueError, OSError, SyntaxError,
            Image.DecompressionBombError):
        raise UserError("A label image could not be read.")


@app.post("/api/print")
def api_print():
    body = json_body()
    key = check_size(str(body.get("size", "")))
    rot = rotation_for(key)
    cw, ch = raster.canvas_dots(key)
    labels = guard.items(body.get("labels"), "Labels", MAX_LABELS_PER_JOB)
    wanted = []
    for item in labels:
        item = guard.mapping(item, "A label")
        wanted.append((item, guard.clamp_whole(item.get("copies"), 0, 100, 1)))
    # Refuse an oversized print before decoding a single image.
    check_label_count(sum(c for _, c in wanted))
    pages = []
    for item, copies in wanted:
        if not copies:
            continue
        img = raster.flatten(decode_png(item.get("png"), (cw, ch)))
        if img.size != (cw, ch):
            img = img.resize((cw, ch), Image.LANCZOS)
        page = raster.to_printer_layout(raster.to_bilevel(img, "sharp"), rot)
        pages += [page] * copies
    return enqueue(pages, body.get("name") or "Label", key, "design", target=print_target(body))


# --------------------------------------------------------------------------
# Uploads (PDF / images)


def cleanup_uploads() -> None:
    """Drop uploads older than a day, and the oldest beyond MAX_UPLOADS_KEPT."""
    cutoff = time.time() - UPLOAD_TTL_S
    dirs = []
    for d in UPLOADS_DIR.iterdir():
        try:
            if not d.is_dir():
                continue
            mtime = d.stat().st_mtime
            if mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
            else:
                dirs.append((mtime, d))
        except OSError:
            pass
    dirs.sort()
    excess = max(0, len(dirs) - MAX_UPLOADS_KEPT)
    for _, d in dirs[:excess]:
        shutil.rmtree(d, ignore_errors=True)
    dirs = dirs[excess:]
    sizes = [dir_bytes(d) for _, d in dirs]
    total = sum(sizes)
    for (_, d), size in zip(dirs, sizes):
        if total <= MAX_UPLOAD_STORE_MB * 1024 * 1024:
            break
        shutil.rmtree(d, ignore_errors=True)
        total -= size


def dir_bytes(d: Path) -> int:
    total = 0
    for f in d.rglob("*"):
        try:
            total += f.stat().st_size
        except OSError:
            pass
    return total


def ensure_disk_space() -> None:
    try:
        free = shutil.disk_usage(STATE_DIR).free
    except OSError:
        return
    if free < MIN_FREE_MB * 1024 * 1024:
        raise UserError("The server's disk is almost full — uploads are paused. "
                        "Free some space on the VM.", 507)


def limited(cmd: list[str]) -> list[str]:
    """Run a PDF tool under memory/CPU/file-size limits when prlimit exists."""
    return ["prlimit", *PDF_LIMITS, "--", *cmd] if shutil.which("prlimit") else cmd


def upload_dir(upload_id: str) -> Path:
    if not ID_RE.match(upload_id):
        abort(404)
    d = UPLOADS_DIR / upload_id
    if not (d / "meta.json").exists():
        raise UserError("That upload has expired — please upload the file again.", 404)
    return d


def read_meta(d: Path) -> dict:
    try:
        meta = json.loads((d / "meta.json").read_text())
        if not isinstance(meta, dict) or not isinstance(meta.get("pages"), list):
            raise ValueError
        return meta
    except (OSError, ValueError, RecursionError):
        raise UserError("That upload is damaged — please upload the file again.", 404)


def page_image(d: Path, n: int) -> Image.Image:
    meta = read_meta(d)
    if not 1 <= n <= len(meta["pages"]):
        abort(404)
    try:
        return Image.open(d / f"page-{n}.png").convert("L")
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError):
        raise UserError("That upload is damaged — please upload the file again.", 404)


def pdf_pages(src: Path) -> list[tuple[float, float]]:
    """Page sizes in mm (pdfinfo), to refuse absurd pages before rendering."""
    try:
        res = subprocess.run(limited(["pdfinfo", "-box", "-f", "1", "-l", str(MAX_PDF_PAGES), str(src)]),
                             capture_output=True, timeout=30, check=True)
    except FileNotFoundError:
        raise UserError("pdfinfo is missing — install poppler-utils.", 500)
    except subprocess.CalledProcessError as e:
        msg = e.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["unknown"]
        raise UserError(f"This PDF could not be read ({msg[0]}).")
    except subprocess.TimeoutExpired:
        raise UserError("This PDF took too long to read.")
    text = res.stdout.decode("utf-8", "replace")
    sizes = [(float(w) * 25.4 / 72, float(h) * 25.4 / 72)
             for w, h in re.findall(r"^Page\s+\d+\s+size:\s+([\d.]+)\s+x\s+([\d.]+)", text, re.M)]
    if not sizes:  # single-page form of the output
        m = re.search(r"^Page size:\s+([\d.]+)\s+x\s+([\d.]+)", text, re.M)
        if m:
            sizes = [(float(m.group(1)) * 25.4 / 72, float(m.group(2)) * 25.4 / 72)]
    # Every page box counts, not just the one shown as the page size: a page
    # can claim to be small while its MediaBox is metres wide. (Rendering
    # uses the crop box, the size shown, so what is checked is what renders.)
    for x1, y1, x2, y2 in re.findall(
            r"^Page\s+\d+\s+(?:Media|Crop|Bleed|Trim|Art)Box:\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)",
            text, re.M) or re.findall(
            r"^(?:Media|Crop|Bleed|Trim|Art)Box:\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)", text, re.M):
        bw = abs(float(x2) - float(x1)) * 25.4 / 72
        bh = abs(float(y2) - float(y1)) * 25.4 / 72
        if bw > MAX_PAGE_MM or bh > MAX_PAGE_MM or bw * bh > MAX_PAGE_AREA_MM2:
            raise UserError(f"A page box of this PDF is {round(bw)} × {round(bh)} mm — too big to use "
                            "for labels (the limit is about A1).")
    total = re.search(r"^Pages:\s+(\d+)", text, re.M)
    if total and int(total.group(1)) == 0:
        raise UserError("This PDF has no pages.")
    for i, (w, h) in enumerate(sizes, 1):
        if w > MAX_PAGE_MM or h > MAX_PAGE_MM or w * h > MAX_PAGE_AREA_MM2:
            raise UserError(f"Page {i} is {round(w)} × {round(h)} mm — too big to use for labels "
                            "(the limit is about A1).")
    if sum(w * h for w, h in sizes) > MAX_TOTAL_AREA_MM2:
        raise UserError("This PDF has too much page area to turn into labels "
                        "(more than about 100 A4 pages).")
    return sizes


def pdf_page_count(src: Path) -> int:
    try:
        res = subprocess.run(limited(["pdfinfo", str(src)]), capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError):
        return 0
    m = re.search(rb"^Pages:\s+(\d+)", res.stdout, re.M)
    return int(m.group(1)) if m else 0


def render_pdf(src: Path, out: Path) -> int:
    pdf_pages(src)
    if not _PDF_RENDER.acquire(timeout=90):
        raise UserError("Another PDF is being turned into labels — try again in a moment.", 503)
    try:
        return _render_pdf(src, out)
    finally:
        _PDF_RENDER.release()


def _render_pdf(src: Path, out: Path) -> int:
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        try:
            subprocess.run(
                limited(["pdftoppm", "-cropbox", "-r", str(raster.DPI), "-gray", "-png",
                         "-l", str(MAX_PDF_PAGES), str(src), f"{tmp}/p"]),
                check=True, capture_output=True, timeout=120,
            )
        except FileNotFoundError:
            raise UserError("pdftoppm is missing — install poppler-utils.", 500)
        except subprocess.CalledProcessError as e:
            msg = e.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["unknown"]
            raise UserError(f"This PDF could not be read ({msg[0]}).")
        except subprocess.TimeoutExpired:
            raise UserError("This PDF took too long to render.")
        files = sorted(Path(tmp).glob("p-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        for i, f in enumerate(files, 1):
            f.replace(out / f"page-{i}.png")
    return len(files)


def describe_upload(d: Path, key: str) -> dict:
    meta = read_meta(d)
    pages = []
    for n in range(1, len(meta["pages"]) + 1):
        img = page_image(d, n)
        w_mm, h_mm = raster.page_mm(img)
        exact = meta["kind"] == "pdf" and raster.matches_label(img, key)
        pages.append({
            "n": n, "width_mm": round(w_mm, 1), "height_mm": round(h_mm, 1),
            "width_px": img.width, "height_px": img.height, "matches": exact,
            "turned": meta["kind"] == "pdf" and not exact and raster.matches_label(
                img.rotate(90, expand=True), key),
        })
    return {"id": d.name, "name": meta["name"], "kind": meta["kind"], "size": key,
            "pages": pages, "all_match": all(p["matches"] for p in pages),
            "total_pages": meta.get("total_pages", len(pages))}


@app.post("/api/uploads")
def api_upload():
    # Refused from the declared length, before the body is read and spooled.
    if request.content_length and request.content_length > (MAX_UPLOAD_MB + 1) * 1024 * 1024:
        raise UserError(f"File is larger than {MAX_UPLOAD_MB} MB.", 413)
    cleanup_uploads()
    ensure_disk_space()
    f = request.files.get("file")
    key = check_size(request.form.get("size", ""))
    if not f or not f.filename:
        raise UserError("No file received.")
    head = f.stream.read(8)
    f.stream.seek(0)
    upload_id = uuid.uuid4().hex
    d = UPLOADS_DIR / upload_id
    d.mkdir()
    try:
        if head.startswith(b"%PDF"):
            src = d / "source.pdf"
            f.save(src)
            count = render_pdf(src, d)
            if not count:
                raise UserError("This PDF has no pages.")
            kind = "pdf"
            total = pdf_page_count(src)
        else:
            try:
                # Only plain bitmap formats: Pillow can open others (EPS, for
                # one, runs Ghostscript) that have no place here.
                img = Image.open(f.stream, formats=["PNG", "JPEG", "GIF", "WEBP", "BMP"])
                if img.width * img.height > Image.MAX_IMAGE_PIXELS:
                    raise Image.DecompressionBombError("too many pixels")
                img.load()
            except Image.DecompressionBombError:
                raise UserError(f"This image is too large (over {Image.MAX_IMAGE_PIXELS // 1_000_000} megapixels).")
            except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
                raise UserError("Please upload a PDF, PNG or JPG file.")
            raster.flatten(img).save(d / "page-1.png")
            count, kind, total = 1, "image", 1
        meta = {"name": guard.text(os.path.basename(f.filename), "File name", 120) or "upload", "kind": kind,
                "pages": [{} for _ in range(count)], "created": time.time(),
                "total_pages": max(total, count)}
        (d / "meta.json").write_text(json.dumps(meta))
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    EVENTS.add("info", "upload", f"Uploaded “{meta['name']}” — {count} page{'s' if count != 1 else ''}"
               + (f" (of {total})" if total > count else ""))
    return jsonify(describe_upload(d, key))


@app.get("/api/uploads/<upload_id>")
def api_upload_info(upload_id: str):
    return jsonify(describe_upload(upload_dir(upload_id), check_size(request.args.get("size", ""))))


def processed(d: Path, n: int, key: str, args) -> Image.Image:
    mode = args.get("mode", "exact")
    if mode not in raster.FIT_MODES:
        raise UserError(f"Unknown fit mode {str(mode)[:20]!r}.")
    rotate = args.get("rotate", "auto")
    if rotate != "auto":
        rotate = guard.whole(rotate, "Rotation", 0, 270)
        if rotate not in (0, 90, 180, 270):
            raise UserError("Rotation must be 0, 90, 180 or 270.")
    render = "dither" if args.get("render") == "dither" else "sharp"
    design = raster.fit_page(page_image(d, n), key, mode, rotate)
    return raster.to_bilevel(design, render)


@app.get("/api/uploads/<upload_id>/pages/<int:n>.png")
def api_page_preview(upload_id: str, n: int):
    d = upload_dir(upload_id)
    if request.args.get("mode") == "original":
        img = page_image(d, n)
        img.thumbnail((480, 480))
        return Response(raster.preview_png(img), mimetype="image/png")
    key = check_size(request.args.get("size", ""))
    return Response(raster.preview_png(processed(d, n, key, request.args)),
                    mimetype="image/png", headers={"Cache-Control": "max-age=600"})


def upload_labels(d: Path, key: str, body: dict, already: int = 0) -> list[Image.Image]:
    """One upload's pages in printer layout, each repeated by its copy count."""
    rot = rotation_for(key)
    copies = guard.items(body.get("copies"), "Copy counts", MAX_PDF_PAGES)
    overrides = guard.items(body.get("pages"), "Pages", MAX_PDF_PAGES)  # optional per-page {mode, rotate}
    meta = read_meta(d)
    counts = [guard.clamp_whole(copies[i] if i < len(copies) else 1, 0, 100, 1)
              for i in range(len(meta["pages"]))]
    # Refuse an oversized print before rendering a single page.
    check_label_count(sum(counts) + already)
    pages = []
    for n, count in enumerate(counts, 1):
        if count:
            args = dict(body)
            if n - 1 < len(overrides) and isinstance(overrides[n - 1], dict):
                args.update({k: v for k, v in overrides[n - 1].items() if k in ("mode", "rotate")})
            page = raster.to_printer_layout(processed(d, n, key, args), rot)
            pages += [page] * count
    return pages


@app.post("/api/uploads/<upload_id>/print")
def api_upload_print(upload_id: str):
    d = upload_dir(upload_id)
    body = json_body()
    key = check_size(str(body.get("size", "")))
    pages = upload_labels(d, key, body)
    return enqueue(pages, read_meta(d).get("name") or "upload", key, "upload", target=print_target(body))


@app.post("/api/batch/print")
def api_batch_print():
    """Several uploads, in the given order, as ONE print job — supvan-cups
    prints a job as one continuous run (patch 3), so the files come out as one
    unbroken strip of labels."""
    body = json_body()
    key = check_size(str(body.get("size", "")))
    items = guard.items(body.get("items"), "Files", MAX_BATCH_FILES)
    if not items:
        raise UserError("No files to print.")
    render = "dither" if body.get("render") == "dither" else "sharp"
    pages, names = [], []
    for item in items:
        if not isinstance(item, dict):
            raise UserError("Malformed batch.")
        d = upload_dir(str(item.get("id", "")))
        args = {"mode": "exact", "rotate": 0, "render": render,
                "copies": item.get("copies"), "pages": item.get("pages")}
        pages += upload_labels(d, key, args, already=len(pages))
        names.append(read_meta(d).get("name") or "upload")
    name = names[0] if len(names) == 1 else f"{names[0]} + {len(names) - 1} more"
    return enqueue(pages, name, key, "batch", files=len(names), target=print_target(body))


# --------------------------------------------------------------------------
# Templates


def template_path(tid: str) -> Path:
    if not ID_RE.match(tid):
        abort(404)
    return TEMPLATES_DIR / f"{tid}.json"


@app.get("/api/templates")
def api_templates():
    out = []
    for t in _read_templates(elements=False):    # one file at a time; damaged ones left out
        out.append({k: t[k] for k in ("id", "name", "size", "updated", "thumbnail")})
    out.sort(key=lambda t: t["updated"], reverse=True)
    return jsonify(out)


@app.get("/api/templates/<tid>")
def api_template(tid: str):
    p = template_path(tid)
    try:
        t = json.loads(p.read_text())
        if not isinstance(t, dict):
            raise ValueError
        t["elements"] = guard.elements(t.get("elements"))
    except FileNotFoundError:
        abort(404)
    except (OSError, ValueError, RecursionError):
        raise UserError("This template file is damaged.", 422)
    return jsonify(t)


def _template_count() -> int:
    return sum(1 for _ in TEMPLATES_DIR.glob("*.json"))


def _write_template(t: dict) -> None:
    data = json.dumps(t)
    if len(data) > guard.MAX_TEMPLATE_BYTES:
        raise UserError("This template is too large to save (big images?).")
    ensure_disk_space()
    p = template_path(t["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(data)
    tmp.replace(p)


def _elements_key(elements: list) -> str:
    """A fingerprint of a design, to tell identical templates apart without
    keeping every design in memory."""
    return hashlib.sha256(json.dumps(elements, sort_keys=True).encode()).hexdigest()


def _read_templates(elements: bool = True, ids: set | None = None):
    """Every stored template that is intact, checked like a new one — read
    one file at a time (a generator). elements=False keeps only a fingerprint
    of each design (`key`), not the design itself. A damaged file is left out."""
    for p in TEMPLATES_DIR.glob("*.json"):
        if ids is not None and p.stem not in ids:
            continue
        try:
            if p.stat().st_size > guard.MAX_TEMPLATE_BYTES + 1024:
                continue
            t = json.loads(p.read_text())
            if not isinstance(t, dict) or not ID_RE.match(str(t.get("id"))) or p.stem != t["id"]:
                continue
            els = guard.elements(t.get("elements"))
            out = {"id": t["id"], "name": template_name(t.get("name")) or "Template",
                   "size": check_size(str(t.get("size", ""))),
                   "thumbnail": guard.thumbnail(t.get("thumbnail")),
                   "updated": t["updated"] if isinstance(t.get("updated"), (int, float))
                   and not isinstance(t.get("updated"), bool) else 0,
                   "key": _elements_key(els)}
            if elements:
                out["elements"] = els
            yield out
        except (OSError, ValueError, TypeError, RecursionError, UserError):
            continue


BIDI_RE = re.compile("[\u202a-\u202e\u2066-\u2069\u200e\u200f]")


def template_name(value) -> str:
    """A template name: text, no direction-override characters (they make a
    name display differently from what it is), at most 80 characters."""
    return BIDI_RE.sub("", guard.text(value, "Name", 80)).strip()


def _same(name: str) -> str:
    return " ".join(name.split()).casefold()


@app.get("/api/templates/export")
def api_export_templates():
    """Templates as one file to keep or move to another Stickerbox:
    ?ids=a,b (default: all). Ids aren't kept — an import makes its own."""
    wanted = request.args.get("ids")
    ids = None
    if wanted:
        ids = [i for i in wanted.split(",")[:MAX_TEMPLATES] if ID_RE.match(i)]
        if not ids:
            raise UserError("No such templates.", 404)
    paths = [p for p in TEMPLATES_DIR.glob("*.json") if ids is None or p.stem in ids]
    try:
        total = sum(p.stat().st_size for p in paths)
    except OSError:
        total = 0
    if total > MAX_TEMPLATE_FILE_MB * 1024 * 1024:     # refused before anything is read
        raise UserError(f"Together these templates are more than {MAX_TEMPLATE_FILE_MB} MB "
                        "(big images?) — export fewer at a time.", 413)
    found = list(_read_templates(ids=set(ids) if ids is not None else None))
    if not found:
        raise UserError("No templates to export." if ids is None else "No such templates.", 404)
    found.sort(key=lambda t: t["updated"], reverse=True)
    out = {"format": TEMPLATE_FORMAT, "version": 1, "app": APP_VERSION,
           "exported": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "templates": [{k: t[k] for k in ("name", "size", "elements", "thumbnail", "updated")} for t in found]}
    data = json.dumps(out)
    if len(data) > MAX_TEMPLATE_FILE_MB * 1024 * 1024:
        raise UserError(f"Together these templates are more than {MAX_TEMPLATE_FILE_MB} MB "
                        "(big images?) — export fewer at a time.", 413)
    stamp = time.strftime("%Y-%m-%d")
    filename = (f"stickerbox-templates-{stamp}.json" if len(found) != 1 else
                "stickerbox-template-" + (re.sub(r"[^A-Za-z0-9_-]+", "-", found[0]["name"]).strip("-")[:40] or "label")
                + f"-{stamp}.json")
    EVENTS.add("info", "template", f"Exported {len(found)} template{'s' if len(found) != 1 else ''}")
    return Response(data, mimetype="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.post("/api/templates/import")
def api_import_templates():
    """Templates from an export file: {"data": <the file>, "check": true}
    only looks — what's new, what has the name of an existing template,
    what can't be used — and changes nothing; then the same with
    "conflict": "keep" (both, the imported one renamed), "replace" or
    "skip". Every template is checked like a newly saved one; one identical
    to an existing template is left out."""
    if (request.content_length or 0) > (MAX_TEMPLATE_FILE_MB + 1) * 1024 * 1024:
        raise UserError(f"That file is more than {MAX_TEMPLATE_FILE_MB} MB.", 413)
    body = json_body()
    data = body.get("data")
    if not isinstance(data, dict) or data.get("format") not in (TEMPLATE_FORMAT,) + OLD_TEMPLATE_FORMATS:
        raise UserError("That isn't a Stickerbox template file.")
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise UserError("That template file is damaged (no version).")
    if version > 1:
        raise UserError("That file was made by a newer Stickerbox — update this one first.")
    items = data.get("templates")
    if not isinstance(items, list) or not items:
        raise UserError("That file holds no templates.")
    if len(items) > MAX_TEMPLATES:
        raise UserError(f"That file holds more than {MAX_TEMPLATES} templates.")
    check = body.get("check") is True
    conflict = body.get("conflict", "ask")
    if conflict not in ("ask", "keep", "replace", "skip"):
        raise UserError("What to do with templates of the same name: keep, replace or skip.")

    existing = list(_read_templates(elements=False))     # fingerprints only
    by_name = {(_same(t["name"]), t["size"]): t for t in existing}
    names = {_same(t["name"]) for t in existing}
    new, clashes, same, bad = [], [], [], []
    for n, item in enumerate(items, 1):
        label = f"#{n}"
        try:
            if not isinstance(item, dict):
                raise UserError("not a template")
            name = template_name(item.get("name"))
            label = f"“{name}”" if name else label
            if not name:
                raise UserError("no name")
            t = {"name": name, "size": check_size(str(item.get("size", ""))),
                 "elements": guard.elements(item.get("elements")),
                 "thumbnail": guard.thumbnail(item.get("thumbnail"))}
            if len(json.dumps(t)) > guard.MAX_TEMPLATE_BYTES:
                raise UserError("too large")
        except (UserError, ValueError, TypeError, RecursionError) as e:
            bad.append(f"{label}: {e}")
            continue
        old = by_name.get((_same(name), t["size"]))
        if old is not None and old["key"] == _elements_key(t["elements"]):
            same.append(name)
        elif old is not None:
            clashes.append((t, old))
        else:
            new.append(t)
    summary = {"new": [t["name"] for t in new], "conflicts": [t["name"] for t, _ in clashes],
               "same": same, "invalid": bad[:20], "invalid_count": len(bad)}
    if check or (conflict == "ask" and clashes):
        return jsonify({**summary, "imported": 0, "replaced": 0, "checked": True})

    adds = list(new) + ([t for t, _ in clashes] if conflict == "keep" else [])
    if _template_count() + len(adds) > MAX_TEMPLATES:
        raise UserError(f"That would make more than {MAX_TEMPLATES} templates — delete some first.")
    now = time.time()
    replaced = 0
    for t in adds:
        if _same(t["name"]) in names:      # keep both: the imported one gets a number
            base, k = t["name"][:74], 2
            while _same(f"{base} ({k})") in names:
                k += 1
            t["name"] = f"{base} ({k})"
        names.add(_same(t["name"]))
        _write_template({"id": uuid.uuid4().hex, **t, "updated": now})
    if conflict == "replace":
        for t, old in clashes:
            _write_template({"id": old["id"], **t, "name": old["name"], "updated": now})
            replaced += 1
    imported = len(adds) + replaced
    if imported:
        EVENTS.add("info", "template", f"Imported {imported} template{'s' if imported != 1 else ''}"
                   + (f" ({replaced} replaced)" if replaced else "") + (f", {len(bad)} unusable left out" if bad else ""))
    return jsonify({**summary, "imported": len(adds), "replaced": replaced, "checked": False})


@app.post("/api/templates")
def api_save_template():
    body = json_body()
    name = template_name(body.get("name"))
    if not name:
        raise UserError("Give the template a name.")
    key = check_size(str(body.get("size", "")))
    if not isinstance(body.get("elements"), list):
        raise UserError("Template has no elements.")
    elements = guard.elements(body["elements"])
    tid = body.get("id") if ID_RE.match(str(body.get("id") or "")) else uuid.uuid4().hex
    p = template_path(tid)
    if not p.exists() and _template_count() >= MAX_TEMPLATES:
        raise UserError(f"There are already {MAX_TEMPLATES} templates — delete some first.")
    t = {"id": tid, "name": name, "size": key, "elements": elements,
         "updated": time.time(), "thumbnail": guard.thumbnail(body.get("thumbnail"))}
    _write_template(t)
    EVENTS.add("info", "template", f"Saved template “{t['name']}” ({len(elements)} elements)")
    return jsonify({k: t[k] for k in ("id", "name", "size", "updated")})


@app.delete("/api/templates/<tid>")
def api_delete_template(tid: str):
    p = template_path(tid)
    try:
        name = json.loads(p.read_text()).get("name")
    except (OSError, ValueError, AttributeError, RecursionError):
        name = None
    p.unlink(missing_ok=True)
    if name is not None:
        EVENTS.add("info", "template", f"Deleted template “{guard.text(name, 'Name', 80)}”")
    return jsonify(ok=True)


# --------------------------------------------------------------------------
# Docs, fonts, static


DOCS = {"user-guide": "User guide", "technical": "Technical reference"}


@app.get("/api/docs")
def api_docs():
    return jsonify([{"id": k, "title": v} for k, v in DOCS.items()])


@app.get("/api/docs/<doc>")
def api_doc(doc: str):
    if doc not in DOCS:
        abort(404)
    text = (DOCS_DIR / f"{doc}.md").read_text()
    try:
        
        import markdown  # only when docs are opened: saves memory the rest of the time
        html = markdown.markdown(text, extensions=["tables", "fenced_code", "toc", "sane_lists"])
    except ImportError:
        from html import escape

        html = f"<pre>{escape(text)}</pre>"
    return jsonify(id=doc, title=DOCS[doc], html=html)


@app.get("/docs/<doc>.md")
def raw_doc(doc: str):
    if doc not in DOCS:
        abort(404)
    return send_from_directory(DOCS_DIR, f"{doc}.md", mimetype="text/markdown")


@app.get("/fonts/<name>")
def font(name: str):
    if name not in FONT_FILES or not (Path(raster.FONT_DIR) / name).exists():
        abort(404)
    resp = send_from_directory(raster.FONT_DIR, name, mimetype="font/ttf")
    resp.headers["Cache-Control"] = "max-age=604800"
    return resp


@app.get("/")
def index():
    if HEADLESS:
        return Response(HEADLESS_TEXT, status=404, mimetype="text/plain")
    return send_from_directory(STATIC_DIR, "index.html")


# Names iOS and other browsers request on their own, whatever the page links.
ICON_ALIASES = {"apple-touch-icon-precomposed.png": "apple-touch-icon.png",
                "apple-touch-icon-180x180.png": "apple-touch-icon.png",
                "apple-touch-icon-180x180-precomposed.png": "apple-touch-icon.png"}
ICON_FILES = {"favicon.ico", "icon.svg", "icon-32.png", "icon-192.png", "icon-512.png",
              "icon-maskable-512.png", "apple-touch-icon.png", "manifest.webmanifest"}


@app.get("/<path:name>")
def static_file(name: str):
    if name.startswith("api/"):
        abort(404)
    if HEADLESS:
        return Response(HEADLESS_TEXT, status=404, mimetype="text/plain")
    name = ICON_ALIASES.get(name, name)
    resp = send_from_directory(STATIC_DIR, name)
    if name in ICON_FILES:
        # Icons are fetched by the system (home screen, start pages) outside
        # the page; they're public pictures, so no same-origin restriction.
        resp.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
    return resp


def main() -> None:
    if HEADLESS:
        EVENTS.add("info", "app", "Headless mode: the web interface is off; only the API answers")
    QUEUE.start()
    host = env("HOST", "0.0.0.0")
    port = int(env("PORT", "80"))
    try:
        from waitress import serve

        # 60 connections: a browser holds about 6 while it loads the app.
        # Request bodies (up to 80 MB) are read before the login check; a
        # flood of them can make the service restart, no more - an accepted
        # risk (technical reference, Security).
        listen = f"{host}:{port}" + (f" {host}:{INGRESS_PORT}" if INGRESS_PORT else "")
        serve(app, listen=listen, threads=6, connection_limit=60,
              max_request_body_size=app.config["MAX_CONTENT_LENGTH"], channel_timeout=60)
    except ImportError:
        app.run(host=host, port=port, threaded=True)


if __name__ == "__main__":
    main()
