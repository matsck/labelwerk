# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key, check, finish  # noqa: F401
import base64, io, json, urllib.request
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright
B = BASE
def post(path, body):
    r = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
        headers={"Host": HOST, "X-Stickerbox": "1", "Authorization": "Bearer " + key(), "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r).read())
def png(text, w=320, h=240):
    im = Image.new("L", (w, h), 255); d = ImageDraw.Draw(im)
    f = ImageFont.load_default(size=44)
    d.rectangle((6, 6, w - 7, h - 7), outline=0, width=4); d.text((w // 2, h // 2), text, fill=0, font=f, anchor="mm")
    b = io.BytesIO(); im.save(b, "PNG"); return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()
r = urllib.request.Request(BASE + "/api/queue-paused", data=b'{"paused": true}', method="PUT",
    headers={"X-Stickerbox": "1", "Authorization": "Bearer " + key(), "Content-Type": "application/json"}); urllib.request.urlopen(r)
post("/api/test-print", {"size": "40x30", "rotation": 0})
post("/api/darkness-test", {"size": "50x80"})
post("/api/print", {"size": "40x30", "name": "Spice jars", "labels": [{"png": png(t), "copies": c} for t, c in (("Cumin", 2), ("Paprika", 1), ("Oregano", 3))]})
post("/api/print", {"size": "40x30", "name": "Box 7", "labels": [{"png": png("Box 7"), "copies": 4}]})
errors = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, vp in (("desk", {"width": 1280, "height": 900}), ("phone", {"width": 390, "height": 844})):
        pg = b.new_page(viewport=vp)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
        pg.goto(BASE + "/"); pg.wait_for_timeout(1500)
        tab = pg.locator("[data-tab=queue]").first
        tab.click(); pg.wait_for_timeout(1500)
        pg.screenshot(path=f"{SHOTS}/q-{name}.png", full_page=True)
        check(f"{name}: queued prints show pictures of their labels", pg.locator(".q-thumb").count() >= 3)
        pg.locator(".q-thumb").nth(2).click(); pg.wait_for_timeout(800)
        check(f"{name}: tapping a picture opens the gallery", pg.locator("dialog[open] img").count() >= 1)
        pg.screenshot(path=f"{SHOTS}/q-{name}-gallery.png")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        pg.locator(".q-item .btn.danger").nth(3).click(); pg.wait_for_timeout(800)
        check(f"{name}: Cancel asks first, with the pictures", pg.locator("dialog[open] img").count() >= 1
              and "Cancel" in (pg.locator("dialog[open]").text_content() or ""))
        pg.screenshot(path=f"{SHOTS}/q-{name}-cancel.png")
        pg.keyboard.press("Escape")
        if name == "desk":
            pg.locator("[data-tab=settings]").first.click(); pg.wait_for_timeout(1200)
            pg.locator("#printer-info").scroll_into_view_if_needed()
            pg.locator("#printer-info").locator("..").screenshot(path=f"{SHOTS}/settings-printer.png")
    b.close()
finish(errors)
