"""The Home Assistant app: its image, run the way the Supervisor runs it.

Starts the image (HA_APP_IMAGE) on a Docker network with the Supervisor's
addresses, next to a stand-in for the Supervisor (172.30.32.2), which takes
the discovery message and passes requests on like Home Assistant's ingress.
The printer is supvan-cups' simulated one. Needs Docker.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMAGE = os.environ["HA_APP_IMAGE"]
NET, APP, SUP, OTHER, VOL = "sbtest-net", "sbtest-stickerbox", "sbtest-supervisor", "sbtest-other", "sbtest-data"
ok = 0

SUPERVISOR = r'''
import http.server, json
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        good = self.path == "/discovery" and self.headers["Authorization"] == "Bearer test-token"
        open("/tmp/discovery", "ab").write(body + b"\n") if good else None
        self.send_response(200 if good else 403); self.end_headers(); self.wfile.write(b"{}")
http.server.HTTPServer(("", 80), H).serve_forever()
'''
# One request from inside a container: method, url, headers, body size or JSON.
REQUEST = r'''
import http.client, json, sys
m, host, port, path, headers, body = json.loads(sys.argv[1])
c = http.client.HTTPConnection(host, port, timeout=20)
data = None
if isinstance(body, dict):
    data = json.dumps(body).encode(); headers["Content-Type"] = "application/json"
if body == "upload":           # a streamed (chunked) 20 MB upload, like ingress_stream
    from PIL import Image; import io, os
    b = io.BytesIO(); Image.frombytes("RGB", (2600, 2600), os.urandom(2600 * 2600 * 3)).save(b, "PNG", compress_level=0)
    png = b.getvalue()
    headers["Content-Type"] = "multipart/form-data; boundary=x"
    def parts():
        yield b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.png"\r\n\r\n'
        for i in range(0, len(png), 65536): yield png[i:i + 65536]
        yield b"\r\n--x\r\nContent-Disposition: form-data; name=\"size\"\r\n\r\n40x30\r\n--x--\r\n"
    c.request(m, path, parts(), headers, encode_chunked=True)
else:
    c.request(m, path, data, headers)
r = c.getresponse()
print(json.dumps([r.status, dict(r.getheaders()), r.read().decode("utf-8", "replace")]))
'''

ENVIRON = r'''
import os, pwd, sys
for p in filter(str.isdigit, os.listdir("/proc")):
    if int(p) != os.getpid() and os.stat("/proc/" + p).st_uid == pwd.getpwnam(sys.argv[1]).pw_uid:
        print(open(f"/proc/{p}/environ").read().replace("\0", "\n"))
'''


def check(cond, what, detail=""):
    global ok
    if not cond:
        print(f"FAIL: {what} {detail}")
        print(docker("logs", "--tail", "40", APP, check=False))
        raise SystemExit(1)
    print(f"  ok  {what}")
    ok += 1


def docker(*args, check=True):
    r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120)
    if check and r.returncode:
        raise SystemExit(f"docker {' '.join(args)[:200]}: {r.stderr}")
    return r.stdout + r.stderr


def cleanup():
    docker("rm", "-f", APP, SUP, OTHER, check=False)
    docker("network", "rm", NET, check=False)
    docker("volume", "rm", VOL, check=False)


def req(method, path, body=None, headers=None, port=8099, sender=SUP, json_out=True):
    head = {"Host": "abc.ui.nabu.casa", **(headers or {})} if port == 8099 else dict(headers or {})
    out = docker("exec", sender, "python3", "-c", REQUEST, json.dumps([method, APP, port, path, head, body]))
    status, h, text = json.loads(out.strip().splitlines()[-1])
    return status, h, (json.loads(text) if json_out and text[:1] in "{[" else text)


def wait(what, fn, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if v := fn():
                return v
        except (SystemExit, ValueError, IndexError):
            pass
        time.sleep(0.5)
    check(False, what)


def start():
    docker("run", "-d", "--init", "--name", APP, "--hostname", APP, "--network", NET, "-v", f"{VOL}:/data",
           "-e", "SUPERVISOR_TOKEN=test-token", "-e", "SUPVAN_MOCK=1", IMAGE)
    wait("the app starts", lambda: req("GET", "/api/status")[0] == 200)


def main():
    conf = (ROOT / "homeassistant/stickerbox/config.yaml").read_text()
    base = re.search(r"SUPVAN_BASE:-([0-9a-f]{40})", (ROOT / "install.sh").read_text())[1]
    check(f"SUPVAN_BASE={base}" in (ROOT / "homeassistant/Dockerfile").read_text(),
          "the image builds the same supvan-cups commit as install.sh")
    docker("network", "create", "--subnet", "172.30.32.0/23", NET)
    docker("run", "-d", "--name", SUP, "--network", NET, "--ip", "172.30.32.2", "--network-alias", "supervisor",
           IMAGE, "python3", "-c", SUPERVISOR)
    docker("run", "-d", "--name", OTHER, "--network", NET, IMAGE, "sleep", "600")
    start()
    app_js = {"X-Stickerbox": "1"}

    # Ingress
    s, h, body = req("GET", "/", json_out=False)
    check(s == 200 and "app.js" in body, "the page opens through ingress, under Home Assistant's outside name")
    check(h.get("X-Frame-Options") == "SAMEORIGIN" and "frame-ancestors 'self'" in h["Content-Security-Policy"],
          "Home Assistant may show it in its own page")
    s, _, st = req("GET", "/api/auth/status")
    check(st["logged_in"] and st["ha_app"] and st["session"]["kind"] == "ingress", "ingress needs no second login")
    s, _, _ = req("POST", "/api/queue-clear")
    check(s == 403, "a request without the app's header is still refused (cross-site)")
    s, _, b = req("GET", "/api/status", sender=OTHER, json_out=False)
    check(s == 403, "another container can't use the ingress port", b)
    s, _, b = req("GET", "/api/status", sender=OTHER, headers={"X-Forwarded-For": "172.30.32.2", "X-Ingress-Path": "/x"}, json_out=False)
    check(s == 403, "... not with forged headers either", b)
    s, _, b = req("POST", "/api/uploads", "upload", app_js)
    check(s == 200, "a streamed 20 MB upload gets through", str(b)[:300])

    # The direct port
    s, h, _ = req("GET", "/api/status", port=8098)
    check(s == 401, "the direct port asks for a login, also from the Supervisor's address")
    check(req("GET", "/", port=8098, json_out=False)[1]["X-Frame-Options"] == "DENY", "... and can't be framed")
    s, _, _ = req("POST", "/api/auth/login", {"password": ""}, app_js, port=8098)
    check(s == 401, "no password set: nobody gets in")
    s, _, _ = req("POST", "/api/auth/password", {"new": "correct horse"}, app_js)
    check(s == 200, "the password can be set through ingress")
    s, _, _ = req("POST", "/api/auth/login", {"password": "correct horse"}, app_js, port=8098)
    check(s == 200, "... and opens the direct port")

    # Discovery and the integration's key
    msg = wait("the discovery message arrives", lambda: json.loads(docker("exec", SUP, "cat", "/tmp/discovery").splitlines()[0]))
    check(msg["service"] == "stickerbox" and msg["config"]["host"] == APP and msg["config"]["port"] == 8098,
          "the integration is told the app's address")
    auth = {"Authorization": f"Bearer {msg['config']['api_key']}"}
    check(req("GET", "/api/status", headers=auth, port=8098, sender=OTHER)[0] == 200, "... and a key that works")
    check(req("GET", "/api/auth/keys", headers=auth, port=8098)[0] == 403, "... but can't manage access")

    # The Bluetooth bridge settings reach the printer service
    s, _, b = req("PUT", "/api/homeassistant", {"url": "http://homeassistant:8123", "key": "sbb_" + "a" * 43,
                                                "transport": "ha", "set_by": "integration"}, auth, port=8098)
    check(s == 200, "the integration can hand over its bridge key", str(b))
    s, _, b = req("GET", "/api/homeassistant")
    check(b.get("configured") and b["running_transport"] == "ha", "the printer service uses Home Assistant's Bluetooth", str(b))

    # Printing (simulated printer)
    wait("the printer is found", lambda: req("GET", "/api/status")[2].get("online"), 60)
    s, _, b = req("POST", "/api/test-print", {"size": "40x30"}, app_js)
    check(s == 200, "a test label is queued", str(b))
    qid = b["queued"]["id"]
    wait("the label prints", lambda: req("GET", f"/api/queue/{qid}")[2]["state"] == "done", 60)
    check(True, "a label prints from start to end")

    # Users, files, restarts
    ps = docker("exec", APP, "sh", "-c", "for p in /proc/[0-9]*; do echo $(stat -c %U $p) $(tr '\\0' ' ' <$p/cmdline); done")
    check(re.search(r"^supvan /usr/bin/supvan-printer-app", ps, re.M) and
          re.search(r"^stickerbox .*stickerbox\.py", ps, re.M), "both services run without root", ps)
    # Read as the service's own user (root in the container may not). The
    # reading process itself has the container's environment: leave it out.
    env = "".join(docker("exec", "-u", u, APP, "python3", "-c", ENVIRON, u) for u in ("stickerbox", "supvan"))
    check("XDG_STATE_HOME" in env and "STICKERBOX_PORT" in env and "test-token" not in env, "the services don't get the Supervisor's token")
    r = docker("exec", "-u", "stickerbox", APP, "sh", "-c", "cat /data/supvan/* /data/integration-key /run/stickerbox/supvan/*", check=False)
    check(r.count("Permission denied") >= 2 and "sbb_" not in r, "the web app can't read the printer service's files", r)
    docker("exec", APP, "python3", "-c", "import os,signal;[os.kill(int(p),signal.SIGKILL) for p in os.listdir('/proc') "
           "if p.isdigit() and b'printer-app' in open(f'/proc/{p}/cmdline','rb').read()[:30]]")
    wait("the printer service comes back after a crash", lambda: req("GET", "/api/homeassistant")[2].get("available"), 30)
    check(True, "a crashed printer service is started again")
    t = time.time()
    docker("stop", "-t", "20", APP)
    check(time.time() - t < 10, "the app stops promptly")
    code = docker("inspect", "-f", "{{.State.ExitCode}}", APP).strip()
    check(code == "0", "... and cleanly", code)
    docker("rm", APP)
    start()
    check(req("GET", "/api/status", headers=auth, port=8098)[0] == 200, "the key survives an update (new container, same data)")
    check(req("GET", "/api/homeassistant")[2].get("configured"), "so does the bridge")
    version = re.search(r"^version: (\S+)", conf, re.M)[1]
    check(re.fullmatch(r"\d+\.\d+\.\d+(-beta\.\d+)?", version), "the app's version is a version")
    print(f"OK: {ok} checks")


if __name__ == "__main__":
    cleanup()
    try:
        main()
    finally:
        cleanup()
    sys.exit(0)
