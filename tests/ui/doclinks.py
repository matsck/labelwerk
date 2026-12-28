# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key  # noqa: F401
import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        import sys; b = await (p.firefox if "ff" in sys.argv else p.chromium).launch()
        pg = await b.new_page(viewport={"width": 1280, "height": 900})
        await pg.goto(BASE + "/"); await pg.wait_for_timeout(600)
        await pg.click("#help-btn"); await pg.wait_for_timeout(400)
        await pg.click("#help-tabs button:nth-child(2)"); await pg.wait_for_timeout(600)
        links = await pg.eval_on_selector_all("#help-body a[href^='#']", "a => a.map(x => x.getAttribute('href'))")
        print("anchor links:", len(links))
        await pg.click("#help-body a[href='#security']"); await pg.wait_for_timeout(500)
        still_open = await pg.eval_on_selector("#help", "d => d.open")
        scrolled = await pg.eval_on_selector("#help-body", "e => e.scrollTop")
        print(("ok " if still_open and scrolled > 0 and "#" not in pg.url else "BAD")
              + f" a docs link scrolls inside the docs (open={still_open}, scrollTop={scrolled}, url={pg.url})")
        await b.close()
asyncio.run(main())
