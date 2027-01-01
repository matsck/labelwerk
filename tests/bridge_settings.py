"""The Home Assistant bridge settings: supvan-cups' local endpoint
(127.0.0.1:.../ha-bridge) and Stickerbox's /api/homeassistant on top of it.

Runs its own simulated printer service and Stickerbox on spare ports.
Needs SUPVAN_BIN (a built supvan-printer-app) and PKG (the package folder).
"""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

SUP = os.environ["SUPVAN_BIN"]
PKG = os.environ.get("PKG") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INFO_PORT, IPP_PORT, SB_PORT = 18752, 18751, 18090
KEY = "sbb_" + "Ab3-_" * 8 + "xyz"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
ok = 0


def check(cond, what):
    global ok
    if not cond:
        print(f"FAIL: {what}")
        sys.exit(1)
    print(f"  ok  {what}")
    ok += 1


def raw(method, path, headers=None, body=b"", host="127.0.0.1", port=INFO_PORT):
    """A hand-made request (to send what urllib won't)."""
    head = f"{method} {path} HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n"
    for k, v in (headers or {}).items():
        head += f"{k}: {v}\r\n"
    if body or method in ("PUT", "POST"):
        head += f"Content-Length: {len(body)}\r\n"
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(head.encode() + b"\r\n" + body)
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    status = int(data.split(b" ", 2)[1])
    payload = data.split(b"\r\n\r\n", 1)[1]
    try:
        return status, json.loads(payload)
    except ValueError:
        return status, payload


def sb(method, path, body=None, key=None):
    req = urllib.request.Request(f"http://localhost:{SB_PORT}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with OPENER.open(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def wait_port(port, proc, what):
    for _ in range(100):
        if proc.poll() is not None:
            raise SystemExit(f"{what} exited early ({proc.returncode})")
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return
        except OSError:
            time.sleep(0.1)
    raise SystemExit(f"{what} didn't start")


def start_supvan(work, env_extra=None):
    env = dict(os.environ, SUPVAN_MOCK="1", SUPVAN_PORT=str(IPP_PORT), SUPVAN_INFO_PORT=str(INFO_PORT),
               SUPVAN_HOST="127.0.0.1", XDG_STATE_HOME=f"{work}/xdg", RUST_LOG="info")
    for k in ("SUPVAN_TRANSPORT", "SUPVAN_HA_URL", "SUPVAN_HA_TOKEN", "SUPVAN_CONFIG_KEY_FILE"):
        env.pop(k, None)
    env.update(env_extra or {})
    os.makedirs(f"{work}/xdg", exist_ok=True)
    log = open(f"{work}/supvan.log", "ab")
    p = subprocess.Popen([SUP], cwd=work, env=env, stdout=log, stderr=log)
    wait_port(INFO_PORT, p, "supvan-printer-app")
    return p


def stop(p):
    if p and p.poll() is None:
        p.terminate()
        p.wait(10)


def main():
    work = tempfile.mkdtemp(prefix="sb-bridge-")
    secret_file = f"{work}/config.key"
    secret = "s3cret-" + "x" * 40
    with open(secret_file, "w") as f:
        f.write(secret + "\n")
    bridge_file = f"{work}/xdg/supvan-printer-app.ha-bridge.json"
    auth = {"Authorization": f"Bearer {secret}"}
    good = {"url": "http://homeassistant.local:8123", "key": KEY, "transport": "both", "set_by": "settings"}

    # ---- supvan-cups' endpoint, directly
    sup = start_supvan(work, {"SUPVAN_CONFIG_KEY_FILE": secret_file})
    state = f"{work}/sb-state"
    sbp = None
    try:
        st, _ = raw("GET", "/ha-bridge")
        check(st == 401, "no key: 401")
        st, _ = raw("GET", "/ha-bridge", {"Authorization": "Bearer nope"})
        check(st == 401, "wrong key: 401")
        st, _ = raw("GET", "/ha-bridge", {"Authorization": f"Bearer {secret}x"})
        check(st == 401, "key plus one character: 401")
        st, _ = raw("GET", "/ha-bridge", {**auth, "Origin": "http://evil.example"})
        check(st == 403, "from a browser: 403")
        st, _ = raw("GET", "/ha-bridge", auth, host="evil.example")
        check(st == 403, "a rebound host name: 403")
        st, body = raw("GET", "/ha-bridge", auth)
        check(st == 200 and body["configured"] is False, "status: nothing set")
        st, _ = raw("POST", "/ha-bridge", auth)
        check(st == 405, "other methods: 405")

        for bad in (b"not json", b"[]", b'{"url": 1}',
                    json.dumps({**good, "url": "http://<home-assistant-ip>:8123"}).encode(),
                    json.dumps({**good, "url": "https://ha.example"}).encode(),
                    json.dumps({**good, "key": "eyJ.token"}).encode(),
                    json.dumps({**good, "key": "sbb_short"}).encode(),
                    json.dumps({**good, "transport": "ble"}).encode(),
                    json.dumps({**good, "set_by": "attacker"}).encode()):
            st, _ = raw("PUT", "/ha-bridge", auth, bad)
            check(st == 400, f"refused: {bad[:60]!r}")
        check(not os.path.exists(bridge_file), "nothing saved from bad requests")
        st, _ = raw("PUT", "/ha-bridge", {**auth, "Content-Length": "5000"}, b"")
        check(st == 413, "oversized body: 413")
        # A body that never arrives is dropped without an answer, and the
        # server keeps answering others.
        with socket.create_connection(("127.0.0.1", INFO_PORT), timeout=5) as s:
            s.sendall(b"PUT /ha-bridge HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 100\r\n\r\n{")
            s.settimeout(4)
            try:
                check(s.recv(100) == b"", "an unfinished body gets no answer")
            except socket.timeout:
                check(False, "an unfinished body is dropped within 4 s")
        st, _ = raw("GET", "/status.json")
        check(st == 200, "still serving after the unfinished body")

        st, body = raw("PUT", "/ha-bridge", auth, json.dumps(good).encode())
        check(st == 200 and body == {"ok": True, "restart": False}, f"saved, no restart (auto stays auto): {body}")
        mode = stat.S_IMODE(os.stat(bridge_file).st_mode)
        check(mode == 0o600, f"settings file is private ({oct(mode)})")
        with open(bridge_file) as f:
            check(json.load(f) == good, "file holds what was sent")
        st, body = raw("GET", "/ha-bridge", auth)
        check(body["configured"] and body["source"] == "settings" and body["set_by"] == "settings"
              and body["uses_bridge_key"] is True and body["transport"] == "both", f"status after saving: {body}")
        check(KEY not in json.dumps(body), "the key never comes back")

        # ---- Stickerbox on top
        subprocess.run([sys.executable, f"{PKG}/tools/stickerbox-admin", "--state", state, "setup", "--login", "off"],
                       check=True, capture_output=True)
        key = subprocess.run([sys.executable, f"{PKG}/tools/stickerbox-admin", "--state", state, "key", "create", "ha"],
                             check=True, capture_output=True, text=True).stdout.strip().splitlines()[-1]
        sbenv = dict(os.environ, STICKERBOX_STATE=state, STICKERBOX_PORT=str(SB_PORT),
                     STICKERBOX_SUPVAN_URL=f"http://localhost:{IPP_PORT}",
                     STICKERBOX_SUPVAN_INFO_URL=f"http://127.0.0.1:{INFO_PORT}/status.json",
                     STICKERBOX_SUPVAN_CONFIG_KEY_FILE=secret_file)
        sblog = open(f"{work}/stickerbox.log", "ab")
        sbp = subprocess.Popen([sys.executable, "stickerbox.py"], cwd=f"{PKG}/app", env=sbenv, stdout=sblog, stderr=sblog)
        wait_port(SB_PORT, sbp, "Stickerbox")
        time.sleep(0.5)

        st, body = sb("GET", "/api/homeassistant", key=key)
        check(st == 200 and body["available"] and body["configured"] and body["url"] == good["url"], f"Stickerbox shows it: {body}")
        st, _ = sb("GET", "/api/homeassistant", key="sb_wrong")
        check(st == 401, "Stickerbox needs a key or a login")
        for bad, why in (({**good, "key": "sbb_short"}, "bridge key"),
                         ({**good, "url": "http://<home-assistant-ip>:8123"}, "placeholder"),
                         ({**good, "url": "http://a b"}, "valid address"),
                         ({**good, "transport": "usb"}, "How to reach")):
            st, body = sb("PUT", "/api/homeassistant", bad, key=key)
            check(st == 400 and why in body.get("error", ""), f"Stickerbox refuses ({why}): {body}")
        st, body = sb("PUT", "/api/homeassistant", {**good, "set_by": "integration", "url": "http://10.0.0.5:8123"}, key=key)
        check(st == 200 and body["ok"], f"replaced through Stickerbox: {body}")
        st, body = sb("GET", "/api/homeassistant", key=key)
        check(body["set_by"] == "integration" and body["url"] == "http://10.0.0.5:8123", "status shows who set it")
        st, body = sb("GET", "/api/log?limit=200", key=key)
        check(KEY not in json.dumps(body), "the key is not in Stickerbox's log")
        check(KEY not in open(f"{work}/supvan.log", errors="replace").read(), "the key is not in supvan-cups' log")
        st, body = sb("DELETE", "/api/homeassistant", key=key)
        check(st == 200 and body["ok"], "turned off through Stickerbox")
        check(not os.path.exists(bridge_file), "file removed")
        st, body = sb("GET", "/api/homeassistant", key=key)
        check(body["configured"] is False, "status: off")

        # Switching to "Home Assistant only" restarts supvan-cups (exit 75).
        st, body = sb("PUT", "/api/homeassistant", {**good, "transport": "ha"}, key=key)
        check(st == 200 and body["restart"] is True, f"transport change asks for a restart: {body}")
        try:
            code = sup.wait(10)
        except subprocess.TimeoutExpired:
            code = None
        check(code == 75, f"supvan-cups exits to be restarted (got {code})")

        # After the restart it reads the file: Home Assistant only.
        sup = start_supvan(work, {"SUPVAN_CONFIG_KEY_FILE": secret_file})
        st, body = raw("GET", "/ha-bridge", auth)
        check(body["running_transport"] == "ha" and body["configured"], f"restarted with the new transport: {body}")
        st, body = raw("DELETE", "/ha-bridge", auth)
        check(body["restart"] is True, "turning it off asks for a restart back to auto")
        sup.wait(10)

        # No secret file: the endpoint is off, Stickerbox says so.
        sup = start_supvan(work)
        st, body = raw("GET", "/ha-bridge", auth)
        check(st == 403 and "off" in body.get("error", ""), f"no secret: endpoint off: {body}")
        stop(sup)

        # The server's settings file wins: no changes from outside.
        sup = start_supvan(work, {"SUPVAN_CONFIG_KEY_FILE": secret_file,
                                  "SUPVAN_HA_URL": "http://ha:8123", "SUPVAN_HA_TOKEN": "eyJ-some-token"})
        st, body = raw("GET", "/ha-bridge", auth)
        check(body["source"] == "env" and body["uses_bridge_key"] is False, f"env settings shown: {body}")
        st, _ = raw("PUT", "/ha-bridge", auth, json.dumps(good).encode())
        check(st == 409, "env settings can't be overwritten")
        st, body = sb("PUT", "/api/homeassistant", good, key=key)
        check(st == 409 and "settings file" in body.get("error", ""), f"Stickerbox explains: {body}")
    finally:
        stop(sup)
        stop(sbp)
    print(f"{ok} bridge checks ok")


if __name__ == "__main__":
    main()
