"""Printing through Home Assistant's Bluetooth: the bridge settings.

The printer service (supvan-cups) can reach the printer through Home
Assistant's Bluetooth (an ESPHome Bluetooth proxy near the printer). For that
it needs Home Assistant's address and a bridge key, which the Stickerbox
integration for Home Assistant makes. The key opens the printer bridge and
nothing else in Home Assistant.

Stickerbox runs without root and can't write supvan-cups' settings, so it
hands them over through supvan-cups' local settings endpoint
(127.0.0.1:8632/ha-bridge), which answers only to a secret the installer made
(/etc/credstore/supvan-printer-app.config-key, given to Stickerbox as a
systemd credential). The key is checked here, passed on, and never stored,
returned or logged by Stickerbox.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

KEY_RE = re.compile(r"^sbb_[A-Za-z0-9_-]{30,100}$")
HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]+$")
TRANSPORTS = ("ha", "both")
SET_BY = ("integration", "settings")
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class BridgeError(Exception):
    """Something to tell the person, with an HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _secret() -> str | None:
    path = os.environ.get("STICKERBOX_SUPVAN_CONFIG_KEY_FILE")
    if not path and os.environ.get("CREDENTIALS_DIRECTORY"):
        path = str(Path(os.environ["CREDENTIALS_DIRECTORY"]) / "supvan-config-key")
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            s = f.read(300).decode("ascii", "strict").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return s if 32 <= len(s) <= 256 and s.isprintable() and " " not in s else None


def check_url(url) -> str:
    """Home Assistant's address: http://host[:port], nothing else."""
    if not isinstance(url, str):
        raise BridgeError("Home Assistant's address is missing.")
    url = url.strip().rstrip("/")
    if "<" in url or ">" in url:
        raise BridgeError("Replace the placeholder with Home Assistant's real address, "
                          "e.g. http://homeassistant.local:8123.")
    if url.startswith("https://"):
        raise BridgeError("https isn't supported yet: use Home Assistant's http:// address on your network, "
                          "e.g. http://homeassistant.local:8123.")
    if not url.startswith("http://") or len(url) > 200:
        raise BridgeError("Home Assistant's address starts with http://, e.g. http://homeassistant.local:8123.")
    host, _, path = url[len("http://"):].partition("/")
    if not host or not HOST_RE.match(host) or any(c in url for c in " \t\r\n?#@\"'\\`{}|^"):
        raise BridgeError("That isn't a valid address, e.g. http://homeassistant.local:8123.")
    if path and not re.match(r"^[A-Za-z0-9._~/-]*$", path):
        raise BridgeError("That isn't a valid address, e.g. http://homeassistant.local:8123.")
    return url


def check_key(key) -> str:
    if not isinstance(key, str) or not KEY_RE.match(key.strip()):
        raise BridgeError("That isn't a bridge key. It starts with sbb_ and is shown by the "
                          "Stickerbox integration in Home Assistant.")
    return key.strip()


def _call(method: str, body: dict | None = None, info_url: str = "") -> dict:
    secret = _secret()
    if not secret:
        raise BridgeError("This installation can't change the printer service's settings yet. "
                          "Run install.sh once more to update it.", 503)
    url = info_url.rsplit("/", 1)[0] + "/ha-bridge"
    data = json.dumps(body).encode() if body is not None else (b"" if method != "GET" else None)
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {secret}",
        "Content-Type": "application/json",
    })
    try:
        with _LOCAL.open(req, timeout=5) as resp:
            out = json.loads(resp.read(16384))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read(4096)).get("error") or ""
        except (ValueError, AttributeError, OSError):
            msg = ""
        if e.code == 404:
            raise BridgeError("The printer service is too old for this: run install.sh to update it.", 503)
        if e.code == 409:
            raise BridgeError("Set in the server's settings file (/etc/default/supvan-printer-app, "
                              "SUPVAN_HA_URL): change it there, or remove it there to manage it here.", 409)
        if e.code in (401, 403):
            raise BridgeError("The printer service refused the change. Run install.sh once more "
                              "to renew the secret the two services share.", 503)
        raise BridgeError(f"The printer service refused: {str(msg)[:200] or e.code}", 400 if e.code == 400 else 502)
    except (OSError, ValueError, RecursionError):
        raise BridgeError("The printer service isn't answering.", 503)
    if not isinstance(out, dict):
        raise BridgeError("The printer service sent something unexpected.", 502)
    return out


def status(info_url: str) -> dict:
    """What the printer service has, for the settings page (never the key)."""
    if not _secret():
        return {"available": False, "reason": "update"}
    try:
        st = _call("GET", info_url=info_url)
    except BridgeError as e:
        return {"available": False, "reason": str(e)}
    def text(k, n=300):
        v = st.get(k)
        return v[:n] if isinstance(v, str) else None
    last_ok = st.get("last_ok")
    return {
        "available": True,
        "configured": st.get("configured") is True,
        "source": text("source", 20),
        "url": text("url", 200),
        "set_by": text("set_by", 20),
        "uses_bridge_key": st.get("uses_bridge_key") is True,
        "transport": text("transport", 10),
        "running_transport": text("running_transport", 10),
        "restart_pending": st.get("restart_pending") is True,
        "last_error": text("last_error"),
        "last_ok": last_ok if isinstance(last_ok, int) and not isinstance(last_ok, bool) else None,
    }


def set_bridge(info_url: str, url, key, transport, set_by) -> dict:
    url, key = check_url(url), check_key(key)
    if transport not in TRANSPORTS:
        raise BridgeError("How to reach the printer: through Home Assistant only (ha), "
                          "or this machine first, then Home Assistant (both).")
    if set_by not in SET_BY:
        set_by = "settings"
    out = _call("PUT", {"url": url, "key": key, "transport": transport, "set_by": set_by}, info_url)
    return {"ok": True, "restart": out.get("restart") is True}


def remove_bridge(info_url: str) -> dict:
    out = _call("DELETE", info_url=info_url)
    return {"ok": True, "restart": out.get("restart") is True}
