# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Starts Stickerbox inside Home Assistant's app container.

What install.sh and systemd do on a server, in small: prepare the data
folders, make the secret the two services share, run the printer service and
the web app as two users without root, start them again when they end, and
stop them cleanly. It also gives the Stickerbox integration its key, through
Home Assistant's discovery.

The printer is always reached through Home Assistant's Bluetooth (the
integration's bridge), so the container needs no Bluetooth or USB access.
"""
from __future__ import annotations

import json
import os
import pwd
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "app"))

import auth  # noqa: E402

DATA = Path(os.environ.get("STICKERBOX_APP_DATA", "/data"))
RUN = Path("/run/stickerbox")
PORT, INGRESS_PORT = 8098, 8099
KEY_NAME = "Home Assistant integration"
KEY_FILE = DATA / "integration-key"        # root only
DISCOVERY_URL = os.environ.get("STICKERBOX_DISCOVERY_URL", "http://supervisor/discovery")
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
STOP = threading.Event()


def say(text: str) -> None:
    print(f"[app] {text}", flush=True)


def private_dir(path: Path, user: str) -> None:
    """A folder only `user` can use. Not followed if it's a link."""
    pw = pwd.getpwnam(user)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchown(fd, pw.pw_uid, pw.pw_gid)
        os.fchmod(fd, 0o700)
    finally:
        os.close(fd)


def adopt(path: Path, user: str) -> None:
    """Give a service its files back after a restore or an image whose users
    got other numbers. Only when the owner differs; links aren't followed."""
    uid, gid = pwd.getpwnam(user)[2:4]
    for root, dirs, files in os.walk(path):
        for name in dirs + files:
            p = os.path.join(root, name)
            if os.lstat(p).st_uid != uid:
                os.chown(p, uid, gid, follow_symlinks=False)


def shared_secret() -> dict[str, str]:
    """A new secret each start, one copy per service. Returns their paths."""
    secret = secrets.token_urlsafe(36)
    paths = {}
    for user in ("stickerbox", "supvan"):
        private_dir(RUN / user, user)
        path = RUN / user / "config-key"
        pw = pwd.getpwnam(user)
        auth.write_private(path, secret.encode(), (pw.pw_uid, pw.pw_gid))
        paths[user] = str(path)
    return paths


def integration_key(store: auth.Store) -> str:
    """The key the integration uses, made on the first start and again if it
    was revoked."""
    try:
        key = KEY_FILE.read_text().strip()
        if store.find_key(key):
            return key
    except (OSError, UnicodeDecodeError):
        pass
    _entry, key = store.create_key(KEY_NAME)
    auth.write_private(KEY_FILE, key.encode())
    return key


def announce(key: str) -> None:
    """Tell Home Assistant where Stickerbox is, so the integration offers to
    set itself up. Tried for a while: Home Assistant may still be starting."""
    say(f"For the Stickerbox integration: the address is http://{socket.gethostname()}:{PORT}")
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        say("No Supervisor here; not announcing Stickerbox to Home Assistant.")
        return
    body = json.dumps({"service": "stickerbox",
                       "config": {"host": socket.gethostname(), "port": PORT, "api_key": key}}).encode()
    wait, error = 5, ""
    for _ in range(8):
        req = urllib.request.Request(DISCOVERY_URL, data=body, method="POST", headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with LOCAL_HTTP.open(req, timeout=30):
                say("Announced to Home Assistant. With the Stickerbox integration installed, it appears "
                    "under Settings > Devices & services.")
                return
        except urllib.error.HTTPError as e:
            error = f"HTTP {e.code}"
        except OSError as e:
            error = str(e)
        if STOP.wait(wait):
            return
        wait = min(wait * 2, 120)
    say(f"Couldn't announce Stickerbox to Home Assistant ({error}). The integration can be set up by "
        f"hand with the address http://{socket.gethostname()}:{PORT} and a key from Settings > Access.")


class Service(threading.Thread):
    """Runs a program as `user` and starts it again when it ends."""

    def __init__(self, name: str, cmd: list[str], user: str, env: dict[str, str]):
        super().__init__(name=name, daemon=True)
        self.cmd, self.user = cmd, user
        # Not the whole environment: it holds the Supervisor's token.
        self.env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/nonexistent",
                    "TZ": os.environ.get("TZ", "UTC"),
                    # As in the systemd units: give big buffers back to the system.
                    "MALLOC_ARENA_MAX": "2", "MALLOC_MMAP_THRESHOLD_": "131072", **env}
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def run(self) -> None:
        pw = pwd.getpwnam(self.user)
        while True:
            with self.lock:
                if STOP.is_set():
                    return
                try:
                    self.proc = subprocess.Popen(self.cmd, env=self.env, user=pw.pw_uid, group=pw.pw_gid,
                                                 extra_groups=[], umask=0o077, cwd="/",
                                                 stdin=subprocess.DEVNULL, start_new_session=True)
                except OSError as e:
                    self.proc = None
                    say(f"{self.name} can't start: {e}")
            code = self.proc.wait() if self.proc else None
            if STOP.is_set():
                return
            # 75: supvan-cups asks for a restart to apply new settings.
            pause = 1 if code == 75 else 5
            say(f"{self.name} ended (code {code}); starting it again in {pause} s")
            if STOP.wait(pause):
                return

    def stop(self) -> None:
        with self.lock:
            proc = self.proc
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()


def main() -> None:
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: STOP.set())
    state, printer_state = DATA / "stickerbox", DATA / "supvan"
    for path, user in ((state, "stickerbox"), (printer_state, "supvan")):
        private_dir(path, user)
        adopt(path, user)
    RUN.mkdir(mode=0o755, parents=True, exist_ok=True)
    secret = shared_secret()
    key = integration_key(auth.Store(state))

    services = [
        Service("supvan-printer-app", ["/usr/bin/supvan-printer-app"], "supvan", {
            "XDG_STATE_HOME": str(printer_state),
            "SUPVAN_CONFIG_KEY_FILE": secret["supvan"],
            "SUPVAN_TRANSPORT": "ha",         # only through Home Assistant's Bluetooth
            "SUPVAN_HOST": "127.0.0.1",       # only Stickerbox prints through it
            "RUST_LOG": "info",
            **{k: v for k, v in os.environ.items() if k.startswith("SUPVAN_MOCK")},   # tests
        }),
        Service("stickerbox", ["/usr/bin/python3", "-u", str(HERE / "app" / "stickerbox.py")], "stickerbox", {
            "STICKERBOX_STATE": str(state),
            "STICKERBOX_PORT": str(PORT),
            "STICKERBOX_INGRESS_PORT": str(INGRESS_PORT),
            "STICKERBOX_SUPVAN_CONFIG_KEY_FILE": secret["stickerbox"],
            "PYTHONDONTWRITEBYTECODE": "1",
            **{k: v for k, v in os.environ.items() if k == "STICKERBOX_INGRESS_PROXY"},   # tests
        }),
    ]
    for s in services:
        s.start()
    threading.Thread(target=announce, args=(key,), daemon=True).start()
    STOP.wait()
    say("Stopping")
    for s in reversed(services):
        s.stop()


if __name__ == "__main__":
    main()
