# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key  # noqa: F401
import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        page = await ctx.new_page()
        await page.goto(BASE + "/")
        await page.wait_for_timeout(800)
        r = await page.evaluate("""() => {
          const vw = document.documentElement.clientWidth;
          const out = [document.documentElement.scrollWidth, vw];
          for (const e of document.querySelectorAll('body *')) {
            const b = e.getBoundingClientRect();
            if (b.right > vw + 1 && e.offsetParent !== null) out.push(`${e.tagName}.${e.className}#${e.id} right=${Math.round(b.right)} w=${Math.round(b.width)}`);
          }
          return out.slice(0, 25);
        }""")
        wide, vw = r[0], r[1]
        print(("ok " if wide <= vw and len(r) == 2 else "BAD") + f" phone layout fits: page {wide}px for a {vw}px screen")
        for line in r[2:]:
            print("     too wide:", line)
        await b.close()
asyncio.run(main())
