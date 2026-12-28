# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Several printers in the web app (run with three simulated printers:
40x30, 50x80 and an untagged roll). The printer choice at the top, the
Printers card (queue mode, run size, confirming a roll size), the warnings
before printing, the queue saying which printer a print is on."""
from common import BASE, HOST, PORT, SHOTS, key
import asyncio, json, http.client
from playwright.async_api import async_playwright


def api(m, path, body=None):
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    c.request(m, path, body=json.dumps(body).encode() if body is not None else None,
              headers={"Host": HOST, "Authorization": "Bearer " + key(), "Content-Type": "application/json"})
    r = c.getresponse(); d = json.loads(r.read() or b"null"); c.close(); return d


def check(name, cond, extra=""):
    print(("ok " if cond else "BAD"), name, extra, flush=True)


async def dialog_text(pg):
    await pg.wait_for_timeout(400)
    dlg = pg.locator("dialog[open]")
    return (await dlg.text_content()) if await dlg.count() else ""


async def main():
    errors = []
    api("PUT", "/api/settings", {"queue_mode": "printer", "run_labels": 5})
    for _ in range(40):
        ps = api("GET", "/api/printers")["printers"]
        if len(ps) == 3 and ps[0]["size"]:
            break
        await asyncio.sleep(0.5)
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for name, vp in [("desktop", {"width": 1280, "height": 900}), ("phone", {"width": 390, "height": 844})]:
            api("PUT", "/api/settings", {"queue_mode": "printer"})
            api("PUT", "/api/printers/supvan_mock_3/roll", {"size": None})
            pg = await b.new_page(viewport=vp, device_scale_factor=2 if name == "phone" else 1)
            pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
            pg.on("pageerror", lambda e: errors.append(str(e)))
            await pg.goto(BASE + "/", timeout=20000, wait_until="domcontentloaded")
            await pg.wait_for_timeout(1800)
            opts = await pg.locator("#printer-select option").all_text_contents()
            check(f"{name}: printer choice at the top lists the three printers", len(opts) == 3
                  and await pg.locator("#printer-pick").is_visible(), str(opts))
            await pg.select_option("#printer-select", "supvan_mock_2")
            await pg.wait_for_timeout(800)
            pill = await pg.text_content("#status .status-text")
            check(f"{name}: the status shows the chosen printer", "Supvan Mock 2" in pill, pill)
            await pg.reload(wait_until="domcontentloaded"); await pg.wait_for_timeout(1500)
            check(f"{name}: ... and the device remembers it",
                  await pg.input_value("#printer-select") == "supvan_mock_2")
            # Printing a 40x30 label on the 50x80 printer: warned.
            await pg.evaluate("() => { confirmRoll('40x30', 1).then(r => window.__a = r); }")
            text = await dialog_text(pg)
            check(f"{name}: a label that doesn't fit the chosen printer's roll: warned",
                  "Supvan Mock 2" in text and "50 × 80" in text, text[:100])
            await pg.keyboard.press("Escape")
            await pg.select_option("#printer-select", "supvan_mock_3"); await pg.wait_for_timeout(800)
            await pg.evaluate("() => { confirmRoll('40x30', 1).then(r => window.__a = r); }")
            text = await dialog_text(pg)
            check(f"{name}: the untagged printer: asked whether the roll is right", "doesn't report its size" in text,
                  text[:100])
            await pg.keyboard.press("Escape")
            # Settings: Printers card
            await pg.click("[data-tab=settings]"); await pg.wait_for_timeout(900)
            card = pg.locator("#printers-card")
            rows = await pg.locator("#printer-list .printer-row").count()
            check(f"{name}: Printers card with a row per printer", await card.is_visible() and rows == 3, str(rows))
            if name == "desktop":
                await pg.click("#printer-list .printer-row:nth-child(3) button:has-text('40 × 30')")
                await pg.wait_for_timeout(1200)
                row3 = await pg.text_content("#printer-list .printer-row:nth-child(3)")
                check("confirming the untagged printer's roll in the card", "confirmed by hand" in row3, row3[:90])
                await pg.click("[data-queue-mode=shared]"); await pg.wait_for_timeout(1200)
                check("switching to the shared queue shows the run size and hides the printer choice",
                      await pg.locator("#run-row").is_visible() and not await pg.locator("#printer-pick").is_visible())
                await pg.select_option("#run-labels", "3"); await pg.wait_for_timeout(600)
                check("run size saved", api("GET", "/api/settings")["run_labels"] == 3)
            await card.screenshot(path=SHOTS / f"{name}-printers-card.png")
            if name == "desktop":
                # Printer details card: choose another printer
                if await pg.locator("#printer-info-pick").is_visible():
                    await pg.select_option("#printer-info-pick", "supvan_mock_2"); await pg.wait_for_timeout(300)
                    info = await pg.text_content("#printer-info")
                    check(f"{name}: printer details for the printer picked in the card", "supvan_mock_2" in info
                          and "reported by the roll" in info, "")
                else:
                    check(f"{name}: printer details card has a printer choice", False)
                pill = await pg.text_content("#status .status-text")
                check(f"{name}: in the shared queue the status sums up the printers", "Shared queue" in pill, pill)
                # Shared: a size no printer has
                await pg.evaluate("() => { confirmRoll('50x80', 1).then(r => window.__a = r); }")
                text = await dialog_text(pg)
                check(f"{name}: shared, a size one printer has: no question", text == "", text[:80])
                await pg.keyboard.press("Escape")
            # Queue shows where a print is
            q = api("POST", "/api/print", {"size": "40x30", "name": "shared run", "labels": [
                {"png": "data:image/png;base64," + __import__("base64").b64encode(
                    (lambda b: (__import__("PIL.Image", fromlist=["Image"]).new("L", (320, 240), 255).save(b, "PNG"), b.getvalue())[1])(
                        __import__("io").BytesIO())).decode(), "copies": 6}]})["queued"]["id"]
            await pg.click("[data-tab=queue]")
            seen = ""
            for _ in range(30):
                await pg.wait_for_timeout(400)
                txt = await pg.text_content("#tab-queue")
                if "on Supvan Mock" in txt:
                    seen = txt; break
            check(f"{name}: the queue says which printer a print is on", "on Supvan Mock" in seen)
            await pg.screenshot(path=SHOTS / f"{name}-queue-printers.png", full_page=name == "phone")
            for _ in range(60):
                if api("GET", f"/api/queue/{q}")["state"] == "done": break
                await asyncio.sleep(0.5)
            await pg.close()
        await b.close()
    api("PUT", "/api/settings", {"queue_mode": "printer"})
    print("errors:", errors)

asyncio.run(main())
