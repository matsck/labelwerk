# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key, check, finish  # noqa: F401
import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        errs = []
        for name, vp, mob in (("desktop", {"width": 1400, "height": 900}, False), ("phone", {"width": 390, "height": 844}, True)):
            ctx = await b.new_context(viewport=vp, device_scale_factor=2 if mob else 1, is_mobile=mob, has_touch=mob)
            pg = await ctx.new_page()
            pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            await pg.goto(BASE + "/"); await pg.wait_for_timeout(500)
            await pg.click('[data-tab="batch"]')
            await pg.set_input_files("#batch-input", [fixture("label.pdf"), fixture("a4.pdf"), fixture("label.pdf")])
            await pg.wait_for_selector("#dialog[open]", timeout=15000)
            await pg.click('#dlg-actions button[value="ok"]')
            await pg.wait_for_timeout(2500)
            n_files = await pg.evaluate("document.querySelectorAll('.file').length")
            await pg.click('.file:nth-child(3) .file-head button[title="Print earlier"]')  # move file 3 up
            await pg.wait_for_timeout(300)
            order = await pg.evaluate("[...document.querySelectorAll('.file .fn')].map(e=>e.textContent)")
            summary = await pg.text_content("#batch-summary")
            check(f"{name}: three PDFs added (the A4 one after the fit question)", n_files == 3, str(n_files))
            check(f"{name}: 'Print earlier' moves a file up", order[1:] == ["label.pdf", "a4.pdf"], str(order))
            check(f"{name}: the summary counts the labels", "label" in (summary or ""), summary)
            await pg.evaluate("window.scrollTo(0,0)")
            await pg.screenshot(path=f"{SHOTS}/{name}-multi.png", full_page=False)
            if name == "desktop":
                await pg.click("#print-batch"); await pg.wait_for_timeout(4000)
                toast = await pg.text_content("#toast-text")
                check("desktop: printing the batch queues it", "queue" in (toast or "").lower() or "print" in (toast or "").lower(), toast)
            await ctx.close()
        await b.close()
        finish(errs)
asyncio.run(main())
