# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key, check, finish  # noqa: F401
import asyncio
import http.client
import json


def api(path):
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    c.request("GET", path, headers={"Host": HOST, "Authorization": "Bearer " + key()})
    d = json.loads(c.getresponse().read()); c.close(); return d
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        errs=[]
        for name, vp, mob in (("desktop",{"width":1400,"height":900},False),("phone",{"width":390,"height":844},True)):
            ctx = await b.new_context(viewport=vp, device_scale_factor=2 if mob else 1, is_mobile=mob, has_touch=mob)
            pg = await ctx.new_page()
            pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: errs.append(m.text) if m.type=="error" else None)
            await pg.goto(BASE + "/"); await pg.wait_for_timeout(600)
            await pg.click('[data-tab="settings"]'); await pg.wait_for_timeout(600)
            if name == "desktop":
                default = api("/api/settings")["default_darkness"]
                await pg.uncheck("#dark-default"); await pg.click("#dark-plus"); await pg.click("#dark-plus"); await pg.wait_for_timeout(800)
                check("desktop: two steps darker are saved for everyone", api("/api/settings")["darkness"] == default + 2,
                      str(api("/api/settings")["darkness"]))
                await pg.click("#dark-test"); await pg.wait_for_timeout(3000)
                q = api("/api/queue")
                check("desktop: the darkness test is queued",
                      any(i["name"].startswith("Darkness test") for i in q["pending"] + q["finished"]))
            check(f"{name}: the darkness setting is shown", await pg.locator(".dark-pick").count() == 1)
            el = await pg.query_selector(".dark-pick")
            await el.scroll_into_view_if_needed()
            await pg.screenshot(path=f"{SHOTS}/{name}-darkness.png")
            await ctx.close()
        await b.close()
        finish(errs)
asyncio.run(main())
