# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key, check, finish  # noqa: F401
import asyncio
import json
import http.client
import ipp, raster
from PIL import Image
from playwright.async_api import async_playwright
URL = BASE + "/"

def api(m, path, body=None):
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    c.request(m, path, body=json.dumps(body).encode() if body is not None else None,
              headers={"Host": HOST, "X-Stickerbox": "1", "Authorization": "Bearer " + key(), "Content-Type": "application/json"})
    r = c.getresponse(); d = json.loads(r.read() or b"null"); c.close(); return d

def windows_job():
    # A print from "another computer": different requesting-user-name.
    body = ipp._request(ipp.PRINT_JOB, IPP,
                        [(ipp.NAME, "requesting-user-name", "anna"), (ipp.NAME, "job-name", "doc"),
                         (ipp.MIME, "document-format", "image/pwg-raster")])
    page = raster.to_printer_layout(Image.new("L", raster.canvas_dots("40x30"), 255), 0)
    ipp._post(IPP, body + raster.pwg_document([page]), 10)

async def main():
    errors = []
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for name, vp in [("desktop", {"width": 1280, "height": 900}), ("phone", {"width": 390, "height": 844})]:
            pg = await b.new_page(viewport=vp, device_scale_factor=2 if name == "phone" else 1)
            pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
            pg.on("pageerror", lambda e: errors.append(str(e)))
            await pg.goto(URL); await pg.wait_for_timeout(500)
            api("PUT", "/api/queue-paused", {"paused": True})
            for n in ["Filament spool labels", "Shelf A", "Test"]:
                api("POST", "/api/test-print", {"size": "40x30"})
            windows_job()
            await pg.click("[data-tab=queue]"); await pg.wait_for_timeout(2500)
            await pg.screenshot(path=SHOTS / f"{name}-queue-paused.png", full_page=True)
            badge = await pg.text_content("#queue-badge")
            pend = await pg.locator("#q-pending .q-item").count()
            others = await pg.locator("#q-others .q-item").count()
            check(f"{name}: paused queue shows its 3 prints and the other computer's job, with a badge",
                  pend == 3 and others == 1 and badge.strip() == "3", f"badge={badge} pending={pend} others={others}")
            # Move the last one to the front, then resume.
            await pg.locator("#q-pending .q-item").nth(2).get_by_text("Print next").click(); await pg.wait_for_timeout(600)
            await pg.click("#q-pause"); await pg.wait_for_timeout(1200)
            await pg.screenshot(path=SHOTS / f"{name}-queue-running.png", full_page=True)
            # Cancel the next waiting one.
            await pg.locator("#q-pending .q-item").last.get_by_text("Cancel").click(); await pg.wait_for_timeout(800)
            check(f"{name}: Cancel asks first", await pg.locator("#dialog[open]").count() == 1)
            await pg.click('#dlg-actions button[value="ok"]'); await pg.wait_for_timeout(800)
            for _ in range(40):
                d = api("GET", "/api/queue")
                if not d["pending"] and not d["others"]: break
                await pg.wait_for_timeout(1000)
            await pg.wait_for_timeout(2500)
            await pg.screenshot(path=SHOTS / f"{name}-queue-finished.png", full_page=True)
            states = [i["state"] for i in api("GET", "/api/queue")["finished"]]
            check(f"{name}: after resuming: two printed, one cancelled, badge gone",
                  sorted(states).count("done") >= 2 and "canceled" in states and await pg.locator("#queue-badge").is_hidden(),
                  str(states))
            api("POST", "/api/queue-clear")
            await pg.close()
        await b.close()
    finish(errors)
asyncio.run(main())
