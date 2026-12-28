# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Who may use the API: keys for programs, sessions for browsers.

Every API request needs one of:

- a key (``Authorization: Bearer sb_…``; keys made under the earlier names
  start with ``lw_`` (Labelwerk) or ``ls_`` (Label Studio) and keep working) — for programs such as Home
  Assistant; created in Settings → Access or with ``stickerbox-admin``;
- a session cookie (``sb_session``) — what a browser gets by logging in with
  the password, or, with login switched off, simply by opening the app (an
  "open" session, allowed by the passwordless-access key (kind "app") that
  install.sh enrolls; revoking that key or switching login on ends them).

Secrets are never stored: keys and session tokens only as SHA-256, the
password as scrypt. Everything lives in ``auth.json`` in the state folder,
written atomically under a lock (the terminal tool writes it too) and handed
to the folder's owner, so the sandboxed service and root can both use it.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import stat
import threading
import time
from collections import deque
from pathlib import Path

KEY_PREFIX = "sb_"
OLD_KEY_PREFIXES = ("lw_", "ls_")   # keys made when this was called Labelwerk / Label Studio
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,120}$")
NAME_RE = re.compile(r"[^\w .,:()@/+\u00b7-]", re.UNICODE)
MAX_KEYS = 50
MAX_SESSIONS = 200
SESSION_DAYS = 400                 # browsers keep a cookie at most ~400 days
PASSWORD_MIN, PASSWORD_MAX = 8, 200
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}   # ~16 MB, a few dozen ms
FLUSH_SECONDS = 300                # how often "last used" times are saved


class AuthError(Exception):
    """A refused auth change, with a message worth showing."""


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> float:
    return round(time.time(), 1)


def clean_name(name, limit: int = 60) -> str:
    """A label someone typed (key name, device): printable, short."""
    if not isinstance(name, str):
        return ""
    name = NAME_RE.sub("", name.strip())
    return re.sub(r"\s+", " ", name)[:limit].strip()


def device_name(user_agent: str | None) -> str:
    """'iPhone · Safari' from a User-Agent, for the list of logged-in devices."""
    ua = (user_agent or "")[:400]
    system = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                  ("Windows", "Windows"), ("Macintosh", "Mac"), ("CrOS", "ChromeOS"),
                                  ("Linux", "Linux")) if k in ua), "Device")
    browser = next((n for k, n in (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                                   ("Safari/", "Safari")) if k in ua), "")
    return f"{system} · {browser}" if browser else system


def hash_password(password: str) -> dict:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, maxmem=64 * 1024 * 1024, **SCRYPT)
    return {"salt": salt.hex(), "hash": digest.hex(), **SCRYPT}


def check_password_strength(password) -> str:
    if not isinstance(password, str) or not (PASSWORD_MIN <= len(password) <= PASSWORD_MAX):
        raise AuthError(f"The password needs {PASSWORD_MIN} to {PASSWORD_MAX} characters.")
    return password


# Checking a password is deliberately slow (scrypt); at most two at a time, so
# a burst of login attempts can't tie up the CPU.
_SCRYPT_SLOTS = threading.BoundedSemaphore(2)


def verify_password(stored, password) -> bool:
    if not isinstance(stored, dict) or not isinstance(password, str) or len(password) > PASSWORD_MAX:
        return False
    if not _SCRYPT_SLOTS.acquire(timeout=10):
        return False
    try:
        return _verify(stored, password)
    finally:
        _SCRYPT_SLOTS.release()


def _verify(stored: dict, password: str) -> bool:
    try:
        salt = bytes.fromhex(stored["salt"])
        n, r, p = int(stored["n"]), int(stored["r"]), int(stored["p"])
        if not (2 ** 10 <= n <= 2 ** 17 and 1 <= r <= 16 and 1 <= p <= 4):
            return False
        digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32,
                                maxmem=256 * 1024 * 1024)
        return hmac.compare_digest(digest.hex(), str(stored["hash"]))
    except (KeyError, ValueError, TypeError):
        return False


def new_token(prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(32)


def empty_store() -> dict:
    return {"version": 1, "login": True, "password": None, "keys": [], "sessions": []}


def _num(v) -> float:
    """A time stamp from the file; anything odd counts as 0 (never an error,
    so one bad field can't throw the whole store away)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
        return 0.0
    return float(v)


def _valid_password(pw) -> bool:
    return (isinstance(pw, dict) and isinstance(pw.get("salt"), str) and isinstance(pw.get("hash"), str)
            and all(isinstance(pw.get(k), int) and not isinstance(pw.get(k), bool) and 0 < pw[k] <= 1 << 20
                    for k in ("n", "r", "p")))


def _valid_entry(e, kinds) -> bool:
    return (isinstance(e, dict) and isinstance(e.get("id"), str) and re.fullmatch(r"[ks]_[0-9a-f]{12}", e["id"])
            and isinstance(e.get("hash"), str) and re.fullmatch(r"[0-9a-f]{64}", e["hash"])
            and e.get("kind") in kinds)


def sanitize(data) -> dict:
    """auth.json as read from disk, with anything malformed dropped."""
    out = empty_store()
    if not isinstance(data, dict):
        return out
    out["login"] = data.get("login") is not False
    pw = data.get("password")
    out["password"] = pw if _valid_password(pw) else None
    for e in data.get("keys", [])[:MAX_KEYS] if isinstance(data.get("keys"), list) else []:
        if _valid_entry(e, ("app", "client")):
            out["keys"].append({"id": e["id"], "hash": e["hash"], "kind": e["kind"],
                                "name": clean_name(e.get("name")) or "Key",
                                "prefix": str(e.get("prefix", ""))[:12],
                                "created": _num(e.get("created")),
                                "last_used": _num(e["last_used"]) if isinstance(e.get("last_used"), (int, float))
                                and not isinstance(e.get("last_used"), bool) else None,
                                "without_login": e.get("without_login") is True})
    for e in data.get("sessions", [])[:MAX_SESSIONS] if isinstance(data.get("sessions"), list) else []:
        if _valid_entry(e, ("login", "open")):
            out["sessions"].append({"id": e["id"], "hash": e["hash"], "kind": e["kind"],
                                    "device": clean_name(e.get("device")) or "Device",
                                    "created": _num(e.get("created")),
                                    "last_used": _num(e.get("last_used"))})
    return out


def open_lock(path: Path, owner=None):
    """Open (or create) a lock file without following a link planted in the
    folder; a lock that isn't a plain file of its own is replaced."""
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            os.unlink(path)
    except FileNotFoundError:
        pass
    fd = os.open(path, flags, 0o600)
    if owner and os.geteuid() == 0:       # keep the lock usable for the service
        os.fchown(fd, *owner)
    return os.fdopen(fd, "r+")


def write_private(path: Path, data: bytes, owner=None) -> None:
    """Write a file atomically through a new temp file of its own (never one
    a link points to), mode 0600, on disk before it replaces the old one."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            if owner and os.geteuid() == 0:   # the terminal tool runs as root
                os.fchown(f.fileno(), *owner)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Store:
    """auth.json in `state_dir`: cached, reloaded when the file changes,
    changed only under an exclusive file lock (read, modify, write)."""

    def __init__(self, state_dir: Path):
        self.dir = Path(state_dir)
        self.path = self.dir / "auth.json"
        self.lock_path = self.dir / "auth.lock"
        self._lock = threading.Lock()
        self._data = empty_store()
        self._mtime = None
        self._used: dict[str, float] = {}      # id -> last use, saved every FLUSH_SECONDS
        self._flushed = time.time()

    # -- file ---------------------------------------------------------------
    def _read(self) -> dict:
        """The store; empty (closed: login on, no password) when the file is
        missing or can't be read. `self.unreadable` tells the two apart, so a
        write can set an unreadable file aside instead of overwriting it."""
        self.unreadable = False
        try:
            raw = self.path.read_text()
        except FileNotFoundError:
            return empty_store()
        except OSError:
            self.unreadable = True
            return empty_store()
        try:
            return sanitize(json.loads(raw))
        except (ValueError, RecursionError):
            self.unreadable = True
            return empty_store()

    def _owner(self):
        try:
            st = self.dir.stat()
            return st.st_uid, st.st_gid
        except OSError:
            return None

    def _write(self, data: dict) -> None:
        if getattr(self, "unreadable", False) and self.path.exists():
            # Keep what can't be read (keys, password) for a look by hand.
            aside = self.path.with_name(f"auth.json.damaged-{int(time.time())}")
            os.replace(self.path, aside)
            self.unreadable = False
        write_private(self.path, json.dumps(data, indent=1).encode(), self._owner())
        self._mtime = self.path.stat().st_mtime_ns
        self._data = data

    def exists(self) -> bool:
        return self.path.exists()

    def current(self) -> dict:
        """The data, reloaded if another process changed the file."""
        try:
            m = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            m = None
        if m != self._mtime:
            with self._lock:
                self._data = self._read()
                self._mtime = m
        return self._data

    def change(self, fn):
        """Run fn(data) on fresh data under the file lock and save the result."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._lock, open_lock(self.lock_path, self._owner()) as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                data = self._read()
                self._apply_used(data)
                result = fn(data)
                self._write(data)
                return result
            finally:
                fcntl.flock(lk, fcntl.LOCK_UN)

    # -- last use -------------------------------------------------------------
    def _apply_used(self, data: dict) -> None:
        for coll in ("keys", "sessions"):
            for e in data[coll]:
                if e["id"] in self._used:
                    e["last_used"] = max(e.get("last_used") or 0, self._used[e["id"]])
        self._used.clear()
        self._flushed = time.time()

    def touch(self, entry_id: str) -> None:
        self._used[entry_id] = _now()
        if time.time() - self._flushed > FLUSH_SECONDS and self.exists():
            try:
                self.change(lambda d: None)
            except OSError:
                pass

    # -- checks ---------------------------------------------------------------
    def find_key(self, token) -> dict | None:
        if not isinstance(token, str) or not token.startswith((KEY_PREFIX,) + OLD_KEY_PREFIXES) or not TOKEN_RE.match(token[3:]):
            return None
        h = _sha(token)
        return next((k for k in self.current()["keys"] if hmac.compare_digest(k["hash"], h)), None)

    def find_session(self, token) -> dict | None:
        if not isinstance(token, str) or not TOKEN_RE.match(token):
            return None
        data = self.current()
        h = _sha(token)
        s = next((s for s in data["sessions"] if hmac.compare_digest(s["hash"], h)), None)
        if s is None:
            return None
        if s["kind"] == "open" and (data["login"] or not any(k["kind"] == "app" for k in data["keys"])):
            return None          # open sessions end when login is on or the app key is gone
        if time.time() - max(s["last_used"], s["created"]) > SESSION_DAYS * 86400:
            return None
        return s

    # -- changes --------------------------------------------------------------
    def _add_session(self, data: dict, kind: str, device: str) -> str:
        token = new_token()
        data["sessions"].append({"id": "s_" + secrets.token_hex(6), "hash": _sha(token), "kind": kind,
                                 "device": clean_name(device) or "Device", "created": _now(), "last_used": _now()})
        data["sessions"].sort(key=lambda s: s["last_used"])
        del data["sessions"][:-MAX_SESSIONS]
        return token

    def login(self, password, device: str) -> str | None:
        """A new login session for the right password, else None."""
        data = self.current()
        if not data["login"] or not verify_password(data["password"], password):
            return None
        return self.change(lambda d: self._add_session(d, "login", device))

    def open_session(self, device: str) -> str | None:
        """With login off: a session through the app key, no password."""
        data = self.current()
        if data["login"] or not any(k["kind"] == "app" for k in data["keys"]):
            return None
        return self.change(lambda d: self._add_session(d, "open", device))

    def end_session(self, session_id: str) -> bool:
        def fn(d):
            before = len(d["sessions"])
            d["sessions"] = [s for s in d["sessions"] if s["id"] != session_id]
            return len(d["sessions"]) < before
        return self.change(fn)

    def end_sessions(self, keep: str | None = None) -> int:
        def fn(d):
            before = len(d["sessions"])
            d["sessions"] = [s for s in d["sessions"] if s["id"] == keep]
            return before - len(d["sessions"])
        return self.change(fn)

    def create_key(self, name, kind: str = "client", without_login: bool = False) -> tuple[dict, str]:
        """A new key. `without_login`: made from a browser that got in with the
        login off - any device on the network could have done that, so such
        keys are revoked when the login is switched on (unless kept on
        purpose; see set_login)."""
        name = clean_name(name)
        if not name:
            raise AuthError("Give the key a name (letters, digits, spaces).")
        token = new_token(KEY_PREFIX)

        def fn(d):
            if len(d["keys"]) >= MAX_KEYS:
                raise AuthError(f"There are already {MAX_KEYS} keys; revoke one first.")
            if kind == "app":
                d["keys"] = [k for k in d["keys"] if k["kind"] != "app"]
            entry = {"id": "k_" + secrets.token_hex(6), "hash": _sha(token), "kind": kind, "name": name,
                     "prefix": token[:7], "created": _now(), "last_used": None,
                     "without_login": bool(without_login) and kind == "client"}
            d["keys"].append(entry)
            return entry
        return self.change(fn), token

    def revoke_key(self, key_id: str, allow_app: bool = False) -> dict:
        def fn(d):
            k = next((k for k in d["keys"] if k["id"] == key_id), None)
            if k is None:
                raise AuthError("No such key.")
            if k["kind"] == "app" and not allow_app:
                raise AuthError("The passwordless-access key can only be changed in the terminal (stickerbox-admin).")
            d["keys"].remove(k)
            return k
        return self.change(fn)

    def set_password(self, password) -> None:
        stored = hash_password(check_password_strength(password))

        def fn(d):
            d["password"] = stored
            d["sessions"] = [s for s in d["sessions"] if s["kind"] != "login"]   # everyone logs in again
        self.change(fn)

    def change_password(self, current, new, keep_session: str) -> None:
        if not verify_password(self.current()["password"], current):
            raise AuthError("The current password is wrong.")
        stored = hash_password(check_password_strength(new))

        def fn(d):
            d["password"] = stored
            d["sessions"] = [s for s in d["sessions"] if s["kind"] != "login" or s["id"] == keep_session]
        self.change(fn)

    def set_login(self, on: bool, keep_keys: bool = False) -> list[dict]:
        """Switch the login on or off. Switching it on ends the open sessions
        and revokes the keys made without a login - unless `keep_keys`, which
        turns them into ordinary keys. Returns the keys revoked."""
        def fn(d):
            if on and not d["password"]:
                raise AuthError("Set a password first.")
            d["login"] = bool(on)
            d["sessions"] = [s for s in d["sessions"] if s["kind"] == ("login" if on else "open") or not on]
            gone = []
            if on:
                gone = [k for k in d["keys"] if k.get("without_login")]
                if keep_keys:
                    for k in gone:
                        k["without_login"] = False
                    gone = []
                else:
                    d["keys"] = [k for k in d["keys"] if not k.get("without_login")]
            return gone
        return self.change(fn)

    def keys_without_login(self) -> list[dict]:
        return [k for k in self.current()["keys"] if k.get("without_login")]

    # -- views ----------------------------------------------------------------
    @staticmethod
    def public_key(k: dict) -> dict:
        return {"id": k["id"], "name": k["name"], "kind": k["kind"], "prefix": k["prefix"],
                "created": k["created"], "last_used": k["last_used"],
                "without_login": bool(k.get("without_login"))}

    @staticmethod
    def public_session(s: dict, current: str | None = None) -> dict:
        return {"id": s["id"], "device": s["device"], "kind": s["kind"], "created": s["created"],
                "last_used": s["last_used"], "current": s["id"] == current}


def address_group(addr: str) -> str:
    """What one device controls: an IPv4 address, or a whole IPv6 /64 (a
    device can pick any address in its /64, so counting single IPv6
    addresses would be easy to dodge)."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return addr[:64]
    if ip.version == 6 and ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


class Limiter:
    """Failed attempts per address group (see address_group): after `limit`
    within `window` seconds the group is refused until the oldest of them is
    older than `window`. All failures together also count against
    `global_limit` (spread over many addresses). Past it, attempts are slowed,
    not refused: one attempt every `slow` seconds for the whole server, so
    one device with many addresses can't lock everyone out. Devices that are
    logged in and valid keys are never held up by it."""

    GLOBAL = "*"

    def __init__(self, limit: int = 10, window: int = 600, max_addresses: int = 1000, global_limit: int = 50,
                 slow: float = 2.0):
        self.limit, self.window, self.max, self.global_limit = limit, window, max_addresses, global_limit
        self.slow = slow
        self._slot = 0.0          # when the last attempt past the global cap was let through
        self._fails: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _recent(self, addr: str) -> deque:
        q = self._fails.get(addr)
        if q is None:
            return deque()
        cutoff = time.time() - self.window
        while q and q[0] < cutoff:
            q.popleft()
        if not q:
            self._fails.pop(addr, None)
        return q

    def _wait(self, key: str, limit: int) -> int:
        q = self._recent(key)
        if len(q) < limit:
            return 0
        return max(1, int(q[-limit] + self.window - time.time()) + 1)

    def _global_wait(self) -> int:
        """Past the global cap: 0 and the slot is taken, or seconds to wait."""
        if len(self._recent(self.GLOBAL)) < self.global_limit:
            return 0
        now = time.time()
        if now - self._slot >= self.slow:
            self._slot = now
            return 0
        return max(1, math.ceil(self._slot + self.slow - now))

    def blocked_for(self, addr: str, include_global: bool = True) -> int:
        """Seconds until `addr` may try again (0 = now). include_global=False:
        only this address's own failures count (for valid keys, which the
        server-wide slowdown must not hold up)."""
        with self._lock:
            own = self._wait(address_group(addr), self.limit)
            if own or not include_global:
                return own
            return self._global_wait()

    def fail(self, addr: str) -> None:
        group = address_group(addr)
        with self._lock:
            if group not in self._fails and len(self._fails) >= self.max:
                self._fails.pop(next(k for k in self._fails if k != self.GLOBAL))
            self._fails.setdefault(group, deque(maxlen=self.limit * 2)).append(time.time())
            self._fails.setdefault(self.GLOBAL, deque(maxlen=self.global_limit * 2)).append(time.time())

    def clear(self, addr: str) -> None:
        with self._lock:
            self._fails.pop(address_group(addr), None)
