# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key, check, finish  # noqa: F401
import asyncio, json, http.client
from playwright.async_api import async_playwright
def api(m, path, body=None):
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    c.request(m, path, body=json.dumps(body).encode() if body is not None else None,
              headers={"Host": HOST, "X-Stickerbox": "1", "Authorization": "Bearer " + key(), "Content-Type": "application/json"})
    r = c.getresponse(); d = json.loads(r.read() or b"null"); c.close(); return d
async def main():
    errors = []
    # One print so supvan records the details right away (instead of after the 30 s poll).
    q = api("POST", "/api/test-print", {"size": "40x30"})["queued"]["id"]
    for _ in range(30):
        if api("GET", f"/api/queue/{q}")["state"] == "done": break
        await asyncio.sleep(0.5)
    d = api("GET", "/api/status").get("details")
    check("printer details from the printer server: labels left, battery, firmware",
          d and isinstance(d.get("remaining"), int) and d.get("battery") and d.get("firmware"),
          str({k: d.get(k) for k in ("remaining", "roll_max", "battery", "firmware")} if d else d))
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for name, vp in [("desktop", {"width": 1280, "height": 900}), ("phone", {"width": 390, "height": 844})]:
            pg = await b.new_page(viewport=vp, device_scale_factor=2 if name == "phone" else 1)
            pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
            pg.on("pageerror", lambda e: errors.append(str(e)))
            print(name, "opening", flush=True); await pg.goto(BASE + "/", timeout=20000, wait_until="domcontentloaded"); await pg.wait_for_timeout(1500)
            pill = await pg.text_content("#status .status-text")
            check(f"{name}: the status shows the roll and labels left", "loaded" in pill and "left" in pill, pill)
            await pg.click("[data-tab=settings]"); await pg.wait_for_timeout(800)
            card = pg.locator("#printer-info").locator("xpath=..")
            await card.screenshot(path=SHOTS / f"{name}-printer-card.png")
            # A print needing more labels than are left.
            info = await pg.text_content("#printer-info")
            check(f"{name}: Settings → Printer shows labels left and battery", "Labels left" in info and "Battery" in info)
            await pg.evaluate("() => { confirmRoll(state.size, 5000).then(r => window.__answer = r); }")
            await pg.wait_for_timeout(400)
            dlg = pg.locator("dialog[open]")
            text = (await dlg.text_content()) if await dlg.count() else ""
            check(f"{name}: a print needing more labels than are left asks first", "Not enough labels" in text, text[:80])
            await pg.screenshot(path=SHOTS / f"{name}-low-roll-dialog.png")
            await pg.keyboard.press("Escape")

            # Reached through Home Assistant and not linked right now.
            async def parked(route):
                resp = await route.fetch()
                s = await resp.json()
                s.update(online=True, attention=[], state="idle")
                s["details"].update(parked=True, updated=1767225600)
                await route.fulfill(response=resp, json=s)
            await pg.route("**/api/status*", parked)
            await pg.evaluate("() => refreshStatus().then(() => renderSettings())")
            await pg.wait_for_timeout(500)
            pill = await pg.text_content("#status .status-text")
            green = await pg.evaluate("() => document.querySelector('#status').classList.contains('ok')")
            info = await pg.text_content("#printer-info")
            check(f"{name}: a printer that isn't linked right now: last seen, not Ready",
                  "last seen" in pill and not green and "Not connected right now" in info, f"{pill} | {info[:90]}")
            await pg.screenshot(path=SHOTS / f"{name}-parked.png")
            await pg.unroute_all(behavior="ignoreErrors")
            await pg.close()
        await b.close()
    finish(errors)
asyncio.run(main())
