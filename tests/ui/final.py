# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key, check, finish  # noqa: F401
import asyncio
from playwright.async_api import async_playwright
URL=BASE + "/"
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        errs=[]
        for name, vp, mob in (("desktop",{"width":1400,"height":900},False),("phone",{"width":390,"height":844},True)):
            ctx = await b.new_context(viewport=vp, device_scale_factor=2 if mob else 1, is_mobile=mob, has_touch=mob)
            page = await ctx.new_page()
            page.on("console", lambda m: errs.append(f"{name} {m.type}: {m.text}") if m.type=="error" else None)
            page.on("pageerror", lambda e: errs.append(f"{name} pageerror: {e}"))
            await page.goto(URL); await page.wait_for_timeout(600)
            await page.evaluate("localStorage.clear()"); await page.reload(); await page.wait_for_timeout(600)
            # build a label, save as template, new, reopen
            await page.click('[data-add="text"]'); await page.fill("#props-body textarea", "Filament #{N:2}")
            await page.click('[data-add="rect"]')
            await page.click("#tpl-save"); await page.fill("#dlg-body input", f"Test {name}"); await page.click('#dlg-actions button[value="save"]')
            await page.wait_for_timeout(500)
            await page.click("#tpl-new"); await page.click('#dlg-actions button[value="ok"]') if await page.is_visible("#dialog") else None
            await page.click("#tpl-open"); await page.wait_for_timeout(500)
            await page.screenshot(path=SHOTS / f"{name}-tpl-open.png")
            await page.click(".tpl"); await page.wait_for_timeout(500)
            n = await page.evaluate("document.querySelectorAll('#layers li').length")
            check(f"{name}: a saved template reopens with its 2 layers", n == 2, str(n))
            # undo/redo
            await page.click("#undo"); await page.click("#redo")
            # help
            await page.click("#help-btn"); await page.wait_for_timeout(700)
            await page.screenshot(path=SHOTS / f"{name}-help.png")
            await page.click('#help-tabs button:nth-child(2)'); await page.wait_for_timeout(600)
            check(f"{name}: help switches to the technical reference",
                  "technical reference" in (await page.text_content("#help-body") or "").lower())
            await page.screenshot(path=SHOTS / f"{name}-help-tech.png")
            await page.click("#help-close")
            # settings, 50x80 size switch in design
            await page.select_option("#size-select", "50x80"); await page.wait_for_timeout(500)
            check(f"{name}: switching to 50 × 80 mm", await page.input_value("#size-select") == "50x80")
            await page.click('[data-tab="design"]'); await page.wait_for_timeout(400)
            await page.evaluate("window.scrollTo(0,0)")
            await page.screenshot(path=SHOTS / f"{name}-50x80.png")
            await ctx.close()
        await b.close()
        finish(errs)
asyncio.run(main())
