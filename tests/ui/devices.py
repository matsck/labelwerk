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
        phone = await b.new_context(viewport={"width":390,"height":844}, device_scale_factor=2, is_mobile=True, has_touch=True, color_scheme="light")
        pc = await b.new_context(viewport={"width":1400,"height":900}, color_scheme="light")
        pp = await phone.new_page(); cp = await pc.new_page()
        for pg in (pp, cp):
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: errs.append(m.text) if m.type=="error" else None)
            await pg.goto(URL); await pg.wait_for_timeout(500)
            await pg.evaluate("localStorage.clear()"); await pg.reload(); await pg.wait_for_timeout(500)
        # phone: settings -> dark
        await pp.click('[data-tab="settings"]'); await pp.click('[data-theme-choice="dark"]'); await pp.wait_for_timeout(300)
        await pp.screenshot(path=f"{SHOTS}/phone-dark-settings.png")
        await pp.reload(); await pp.wait_for_timeout(600)
        t_phone = await pp.evaluate("document.documentElement.dataset.theme || 'system'")
        t_pc = await cp.evaluate("document.documentElement.dataset.theme || 'system'")
        bg_phone = await pp.evaluate("getComputedStyle(document.body).backgroundColor")
        bg_pc = await cp.evaluate("getComputedStyle(document.body).backgroundColor")
        check("each device keeps its own theme: the phone dark, the PC still 'system' (light)",
              t_phone == "dark" and bg_phone == "rgb(18, 21, 20)" and t_pc == "system" and bg_pc == "rgb(244, 245, 243)",
              f"phone={t_phone} {bg_phone} pc={t_pc} {bg_pc}")
        # pc: system on a dark OS => dark ; then force light
        pc2 = await b.new_context(viewport={"width":1400,"height":900}, color_scheme="dark")
        p2 = await pc2.new_page(); await p2.goto(URL); await p2.wait_for_timeout(500)
        check("'system' follows a dark OS", await p2.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(18, 21, 20)")
        await p2.click('[data-tab="settings"]'); await p2.click('[data-theme-choice="light"]'); await p2.wait_for_timeout(200)
        check("'light' wins over a dark OS", await p2.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(244, 245, 243)")
        # A browser that used Labelwerk or Label Studio keeps its settings (lw.* / ls.* -> sb.*).
        for old in ("lw", "ls"):
            p3 = await pc2.new_page(); await p3.goto(URL); await p3.wait_for_timeout(300)
            await p3.evaluate(f"""localStorage.clear(); localStorage.setItem('{old}.device', JSON.stringify({{theme: 'dark'}}));
                                 localStorage.setItem('{old}.tab', JSON.stringify('settings'))""")
            await p3.reload(); await p3.wait_for_timeout(600)
            moved = await p3.evaluate(f"[localStorage.getItem('sb.device'), localStorage.getItem('{old}.device'), document.documentElement.dataset.theme]")
            check(f"settings saved under {old}.* are moved to sb.* and used", moved[0] and moved[1] is None and moved[2] == "dark", str(moved))
            await p3.close()
        # snap remembered
        await cp.click('[data-tab="design"]'); await cp.uncheck("#snap"); await cp.reload(); await cp.wait_for_timeout(500)
        check("snap off is remembered after a reload, in the designer and in Settings",
              not await cp.is_checked("#snap") and not await cp.is_checked("#pref-snap"))
        # dark design screenshot on phone
        await pp.click('[data-tab="design"]'); await pp.click('[data-add="text"]'); await pp.fill("#props-body textarea", "Onyx Black #{N}")
        await pp.evaluate("window.scrollTo(0,0)"); await pp.wait_for_timeout(300)
        await pp.screenshot(path=f"{SHOTS}/phone-dark-design.png")
        await b.close()
        finish(errs)
asyncio.run(main())
