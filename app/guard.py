# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Input checks for Stickerbox: everything a request carries is untrusted.

Each helper either returns a clean value or raises ``Invalid`` with a message
fit to show the person; the app turns that into HTTP 400. Nothing here trusts
types: JSON can carry a list where a number belongs, a 10 MB string where a
name belongs, or NaN.
"""
from __future__ import annotations

import ipaddress
import math
import os
import re
import socket


class Invalid(ValueError):
    """Malformed input; the message is shown to the person."""


# --------------------------------------------------------------------------
# Scalars


def whole(value, what: str, lo: int, hi: int, default: int | None = None) -> int:
    """A whole number in [lo, hi]. Strings of digits are accepted (form fields)."""
    if value is None or value == "":
        if default is not None:
            return default
        raise Invalid(f"{what} is missing.")
    if isinstance(value, bool):
        raise Invalid(f"{what} must be a whole number.")
    try:
        if isinstance(value, float):
            if not math.isfinite(value) or value != int(value):
                raise ValueError
            n = int(value)
        else:
            n = int(str(value).strip(), 10)
    except (TypeError, ValueError, OverflowError):
        raise Invalid(f"{what} must be a whole number.")
    if not lo <= n <= hi:
        raise Invalid(f"{what} must be between {lo} and {hi}.")
    return n


def clamp_whole(value, lo: int, hi: int, default: int) -> int:
    """Like ``whole`` but out-of-range values are clamped (copy counts)."""
    n = whole(value, "A count", -(2**31), 2**31, default)
    return max(lo, min(hi, n))


def number(value, what: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Invalid(f"{what} must be a number.")
    if not math.isfinite(value) or not lo <= value <= hi:
        raise Invalid(f"{what} is out of range.")
    return value


def text(value, what: str, max_len: int, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise Invalid(f"{what} must be text.")
    s = str(value)
    # Control characters have no business in names; keep newlines/tabs for label text.
    s = "".join(ch for ch in s if ch in "\n\t" or ch >= " ")
    return s[:max_len]


def items(value, what: str, max_len: int) -> list:
    """A JSON list of at most max_len entries (None = empty)."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise Invalid(f"{what} must be a list.")
    if len(value) > max_len:
        raise Invalid(f"Too many {what.lower()} (at most {max_len}).")
    return value


def mapping(value, what: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise Invalid(f"{what} is malformed.")
    return value


# --------------------------------------------------------------------------
# Design templates. Only known element types and fields are kept, every
# number is bounded, and images must be inline PNG/JPEG/GIF/WebP data — an
# outside URL would leak to that site and taint the canvas so nothing prints.

MAX_ELEMENTS = 200
MAX_TEMPLATE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_SRC = 6 * 1024 * 1024
MAX_THUMBNAIL = 300 * 1024
COORD = 100_000  # dots; far beyond any label, but finite

IMAGE_SRC_RE = re.compile(r"^data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=\s]+$")
ELEMENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_COMMON = {"x": "coord", "y": "coord", "w": "size", "h": "size", "rot": "rot"}
_FIELDS = {
    "text": {**_COMMON, "text": ("text", 5000), "font": ("enum", {"sans", "serif", "mono"}),
             "size": ("num", 1, 1000), "bold": "bool", "italic": "bool",
             "align": ("enum", {"left", "center", "right"}),
             "valign": ("enum", {"top", "middle", "bottom"}), "shrink": "bool",
             "lineHeight": ("num", 0.5, 5)},
    "qr": {**_COMMON, "data": ("text", 3000)},
    "rect": {**_COMMON, "stroke": ("num", 0, 10_000), "fill": "bool",
             "radius": ("num", 0, 100_000), "line": "bool"},
    "image": {**_COMMON, "src": "src", "render": ("enum", {"dither", "sharp"}),
              "keepAspect": "bool"},
}


def element(raw) -> dict:
    if not isinstance(raw, dict):
        raise Invalid("A template element is malformed.")
    kind = raw.get("type")
    fields = _FIELDS.get(kind)
    if fields is None:
        raise Invalid(f"Unknown element type {str(kind)[:20]!r}.")
    out = {"type": kind}
    eid = raw.get("id")
    if isinstance(eid, str) and ELEMENT_ID_RE.match(eid):
        out["id"] = eid
    for name, spec in fields.items():
        if name not in raw or raw[name] is None:
            continue
        v = raw[name]
        if spec == "coord":
            out[name] = number(v, name, -COORD, COORD)
        elif spec == "size":
            out[name] = number(v, name, 0, COORD)
        elif spec == "rot":
            out[name] = whole(v, "Rotation", 0, 270)
            if out[name] % 90:
                raise Invalid("Rotation must be 0, 90, 180 or 270.")
        elif spec == "bool":
            if not isinstance(v, bool):
                raise Invalid(f"{name} must be true or false.")
            out[name] = v
        elif spec == "src":
            if not isinstance(v, str) or len(v) > MAX_IMAGE_SRC or not IMAGE_SRC_RE.match(v):
                raise Invalid("Images in templates must be embedded PNG, JPEG, GIF or WebP data.")
            out[name] = v
        elif spec[0] == "text":
            out[name] = text(v, name, spec[1])
        elif spec[0] == "enum":
            if v not in spec[1]:
                raise Invalid(f"{name} has an unknown value.")
            out[name] = v
        elif spec[0] == "num":
            out[name] = number(v, name, spec[1], spec[2])
    return out


def elements(raw) -> list[dict]:
    return [element(e) for e in items(raw, "Elements", MAX_ELEMENTS)]


def thumbnail(raw) -> str:
    s = raw if isinstance(raw, str) else ""
    if len(s) > MAX_THUMBNAIL or not re.match(r"^data:image/png;base64,[A-Za-z0-9+/=]+$", s):
        return ""
    return s


# --------------------------------------------------------------------------
# DNS rebinding. A web page on another site can point its own domain at this
# server's address; the browser then treats the app as that site's origin and
# lets the page read it and send any header. Such requests carry the
# attacker's domain in Host, so only names that can't be bought on the public
# internet are served: IP addresses, single-label names, .local/.lan/.home.arpa/
# .internal/.localdomain, this machine's own name, and STICKERBOX_ALLOWED_HOSTS.

PRIVATE_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal", ".localdomain")


def _own_names() -> set[str]:
    names = {"localhost"}
    for n in (socket.gethostname(), socket.getfqdn()):
        if n:
            names.add(n.lower().rstrip("."))
    extra = next((os.environ[k] for k in ("STICKERBOX_ALLOWED_HOSTS", "LABELWERK_ALLOWED_HOSTS", "LABELSTUDIO_ALLOWED_HOSTS")
                  if k in os.environ), "")
    names.update(h.strip().lower().rstrip(".") for h in extra.split(",") if h.strip())
    return names


OWN_NAMES = _own_names()


def host_allowed(host_header: str | None) -> bool:
    host = (host_header or "").strip().lower()
    if not host or len(host) > 255:
        return False
    if host.startswith("["):  # [v6]:port
        end = host.find("]")
        if end < 0:
            return False
        name = host[1:end]
    elif host.count(":") == 1:
        name = host.split(":", 1)[0]
    else:
        name = host
    name = name.rstrip(".")
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    if not re.match(r"^[a-z0-9.-]+$", name):
        return False
    return "." not in name or name.endswith(PRIVATE_SUFFIXES) or name in OWN_NAMES
