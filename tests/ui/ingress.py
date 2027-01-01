# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""The app inside Home Assistant's page: in a frame, under a longer address.

Starts its own Stickerbox with an ingress port and a small proxy in front
that, like Home Assistant, serves it under /api/hassio_ingress/TOKEN/ and
knows nothing about any other address.
"""
from common import APP, BASE, SHOTS, check, finish, fixture  # noqa: F401
import http.client
import http.server
import os
import subprocess
import sys
import tempfile
import threading
import time
from playwright.sync_api import sync_playwright

PORT, INGRESS, PROXY = 18091, 18092, 18093
PREFIX = "/api/hassio_ingress/tok-123_abc/"
OUTER = (f'<!doctype html><title>Home Assistant</title><link rel="icon" href="data:,">'
         f'<iframe src="{PREFIX}" style="border:0;width:100%;height:95vh"></iframe>').encode()
strays = []


class Proxy(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle_any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/":
            status, headers, data = 200, [("Content-Type", "text/html")], OUTER
        elif not self.path.startswith(PREFIX):
            strays.append(f"{self.command} {self.path}")
            status, headers, data = 404, [], b""
        else:
            c = http.client.HTTPConnection("127.0.0.1", INGRESS, timeout=30)
            head = {k: v for k, v in self.headers.items() if k.lower() not in ("connection", "content-length")}
            head["Host"] = "abc.ui.nabu.casa"
            c.request(self.command, "/" + self.path[len(PREFIX):], body or None, head)
            r = c.getresponse()
            status, data = r.status, r.read()
            headers = [(k, v) for k, v in r.getheaders() if k.lower() not in ("connection", "content-length", "transfer-encoding")]
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def log_message(self, *_):
        pass


errors = []
with tempfile.TemporaryDirectory() as state:
    env = dict(os.environ, STICKERBOX_STATE=state, STICKERBOX_PORT=str(PORT), STICKERBOX_INGRESS_PORT=str(INGRESS),
               STICKERBOX_INGRESS_PROXY="127.0.0.1", STICKERBOX_SUPVAN_URL="http://localhost:18631")
    sb = subprocess.Popen([sys.executable, "stickerbox.py"], cwd=APP, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proxy = http.server.ThreadingHTTPServer(("127.0.0.1", PROXY), Proxy)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    try:
        time.sleep(2)
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 1280, "height": 900})
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
            pg.goto(f"http://127.0.0.1:{PROXY}/")
            f = pg.frame_locator("iframe")
            f.locator("main").wait_for(timeout=10000)
            pg.wait_for_timeout(1500)
            check("the app opens in the frame, without a login", not f.locator("#login-screen").is_visible())
            fonts = pg.frames[1].evaluate("document.fonts.load('16px \"SB Sans\"').then(l => l.length)")
            check("fonts load", fonts > 0)
            pg.screenshot(path=f"{SHOTS}/ingress-designer.png")

            f.locator("[data-tab=settings]").click()
            f.locator("#access").get_by_text("takes care of the login").wait_for(timeout=5000)
            check("Settings says Home Assistant does the login", not f.get_by_text("Sign out this device").is_visible())
            f.get_by_role("button", name="Set a password").click()
            f.locator("dialog[open] input[type=password]").nth(0).fill("correct horse")
            f.locator("dialog[open] input[type=password]").nth(1).fill("correct horse")
            f.locator("#dlg-actions button[value=ok]").click()
            f.get_by_role("button", name="Set a new password").wait_for(timeout=5000)
            check("a password can be set there", True)
            f.locator("#access").scroll_into_view_if_needed()
            pg.screenshot(path=f"{SHOTS}/ingress-settings.png")

            f.locator("[data-tab=batch]").click()
            f.locator("#batch-input").set_input_files(fixture("label.pdf"), timeout=5000)
            pg.wait_for_timeout(3000)
            shown = pg.frames[1].evaluate("[...document.images].filter(i => i.src.includes('/uploads/')).map(i => i.naturalWidth)")
            check("an uploaded PDF shows its preview", shown and all(shown), str(shown))
            check("nothing is asked from outside the app's address", not strays, str(strays[:5]))

            # The app's own port: a login of its own.
            pg2 = b.new_page()
            pg2.goto(f"http://127.0.0.1:{PORT}/")
            pg2.locator("#login-password").wait_for(timeout=5000)
            pg2.fill("#login-password", "correct horse")
            pg2.click("#login-submit")
            pg2.locator("main").wait_for(timeout=5000)
            check("the password opens the app's own port", True)
            b.close()
    finally:
        sb.terminate()
        proxy.shutdown()
finish(errors)
