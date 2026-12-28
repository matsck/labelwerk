# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""What Stickerbox keeps per printer: a friendly name, and a roll size
confirmed by hand for a roll that doesn't report its size.

The printers themselves come from supvan-cups (one per printer it found);
this file only adds to them. It lives in ``printers.json`` in the state
folder, written atomically under a file lock — ``stickerbox-admin`` (as
root) writes it too — and handed to the folder's owner.

A size confirmed by hand stands for the roll that was in the printer then.
Whenever the roll could have been changed — the lid seen open, the roll seen
empty or missing, the printer seen off — it is forgotten, and the printer
gets no prints routed by size until it is confirmed again (see `stale`).
"""
from __future__ import annotations

import fcntl
import json
import re
import threading
import time
from pathlib import Path

import auth

NAME_RE = re.compile(r"^[a-z0-9_]{1,64}$")
SIZE_RE = re.compile(r"^\d{1,3}x\d{1,3}$")
LABEL_RE = re.compile(r"[^\w .,:()#/+-]", re.UNICODE)
MAX_PRINTERS = 32
LABEL_MAX = 40


def clean_label(label) -> str:
    """A friendly printer name someone typed: printable and short."""
    if not isinstance(label, str):
        return ""
    label = LABEL_RE.sub("", label.strip())
    return re.sub(r"\s+", " ", label)[:LABEL_MAX].strip()


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def sanitize(data) -> dict:
    out = {}
    printers = data.get("printers") if isinstance(data, dict) else None
    if not isinstance(printers, dict):
        return out
    for name, e in list(printers.items())[:MAX_PRINTERS]:
        if not (isinstance(name, str) and NAME_RE.match(name) and isinstance(e, dict)):
            continue
        size = e.get("size") if isinstance(e.get("size"), str) and SIZE_RE.match(e["size"]) else None
        out[name] = {"label": clean_label(e.get("label")) or None,
                     "size": size,
                     "size_at": e.get("size_at") if size and _num(e.get("size_at")) else None}
    return out


def stale(details: dict | None) -> str | None:
    """Why a size confirmed by hand no longer counts, from the printer's
    details (None = still good, or nothing known)."""
    if not isinstance(details, dict):
        return None
    flags = details.get("flags") if isinstance(details.get("flags"), dict) else {}
    if flags.get("cover_open"):
        return "the lid was opened"
    if flags.get("no_roll") or flags.get("roll_end"):
        return "the roll ran out or was taken out"
    if details.get("online") is False:
        return "the printer was off"
    return None


class Book:
    """printers.json: cached, reloaded when the file changes, changed only
    under an exclusive file lock (read, modify, write)."""

    def __init__(self, state_dir: Path):
        self.dir = Path(state_dir)
        self.path = self.dir / "printers.json"
        self.lock_path = self.dir / "printers.lock"
        self._lock = threading.Lock()
        self._data: dict = {}
        self._mtime = None

    def _read(self) -> dict:
        try:
            return sanitize(json.loads(self.path.read_text()))
        except (OSError, ValueError, RecursionError):
            return {}

    def _owner(self):
        try:
            st = self.dir.stat()
            return st.st_uid, st.st_gid
        except OSError:
            return None

    def current(self) -> dict:
        try:
            m = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            m = None
        if m != self._mtime:
            with self._lock:
                self._data = self._read()
                self._mtime = m
        return self._data

    def get(self, name: str) -> dict:
        return self.current().get(name) or {"label": None, "size": None, "size_at": None}

    def change(self, fn):
        """Run fn(printers) on fresh data under the file lock and save."""
        self.dir.mkdir(parents=True, exist_ok=True)
        owner = self._owner()
        with self._lock, auth.open_lock(self.lock_path, owner) as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                data = self._read()
                result = fn(data)
                for name in [n for n, e in data.items() if not e.get("label") and not e.get("size")]:
                    del data[name]          # nothing left to remember
                auth.write_private(self.path, json.dumps({"version": 1, "printers": data}, indent=1).encode(),
                                   owner)
                self._mtime = self.path.stat().st_mtime_ns
                self._data = data
                return result
            finally:
                fcntl.flock(lk, fcntl.LOCK_UN)

    def _entry(self, data: dict, name: str) -> dict:
        if not NAME_RE.match(name or ""):
            raise ValueError("No such printer.")
        if name not in data and len(data) >= MAX_PRINTERS:
            raise ValueError("Too many printers.")
        return data.setdefault(name, {"label": None, "size": None, "size_at": None})

    def set_label(self, name: str, label) -> str | None:
        label = clean_label(label) or None
        def fn(data):
            self._entry(data, name)["label"] = label
        self.change(fn)
        return label

    def set_size(self, name: str, size: str | None) -> None:
        if size is not None and not SIZE_RE.match(size):
            raise ValueError("Unknown label size.")
        def fn(data):
            e = self._entry(data, name)
            e["size"], e["size_at"] = size, (round(time.time(), 1) if size else None)
        self.change(fn)

    def clear_size(self, name: str) -> bool:
        """Forget a confirmed size; True if there was one."""
        if not (self.get(name) or {}).get("size"):
            return False
        def fn(data):
            e = data.get(name)
            had = bool(e and e.get("size"))
            if e:
                e["size"], e["size_at"] = None, None
            return had
        return self.change(fn)
