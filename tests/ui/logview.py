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
    api("POST", "/api/test-print", {"size": "40x30"}); api("PUT", "/api/settings", {"darkness": 99})
    await asyncio.sleep(3)
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for name, vp in [("desktop", {"width": 1280, "height": 900}), ("phone", {"width": 390, "height": 844})]:
            ctx = await b.new_context(viewport=vp, device_scale_factor=2 if name == "phone" else 1, accept_downloads=True)
            pg = await ctx.new_page()
            pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
            pg.on("pageerror", lambda e: errors.append(str(e)))
            await pg.goto(BASE + "/", wait_until="domcontentloaded"); await pg.wait_for_timeout(1000)
            await pg.click("[data-tab=queue]"); await pg.wait_for_timeout(500)
            await pg.click("#tab-queue [data-open-log]"); await pg.wait_for_timeout(1500)
            n_all = await pg.locator("#log-body .log-line").count()
            await pg.screenshot(path=SHOTS / f"{name}-log.png")
            # A new event shows up live.
            api("POST", "/api/test-print", {"size": "40x30"}); await pg.wait_for_timeout(4500)
            n_after = await pg.locator("#log-body .log-line").count()
            await pg.click("#log-filter [data-filter=problems]"); await pg.wait_for_timeout(300)
            problems = await pg.locator("#log-body .log-line").all_text_contents()
            await pg.screenshot(path=SHOTS / f"{name}-log-problems.png")
            await pg.click("#log-filter [data-filter=all]")
            await pg.click("#log-copy"); await pg.wait_for_timeout(300)
            copy_text = await pg.text_content("#log-copy")
            async with pg.expect_download() as dl:
                await pg.click("#log-download")
            d = await dl.value; path = await d.path(); content = open(path).read()
            check(f"{name}: the log shows lines, and a new event appears by itself", n_all > 0 and n_after > n_all,
                  f"{n_all} -> {n_after}")
            check(f"{name}: 'Problems' shows only warnings and errors", len(problems) <= n_after)
            check(f"{name}: Copy says it copied", copy_text and copy_text.strip() != "Copy", repr(copy_text))
            check(f"{name}: Download gives the log as a file", d.suggested_filename.startswith("stickerbox-log-")
                  and len(content.splitlines()) >= n_all, d.suggested_filename)
            await pg.click("#log-close"); await ctx.close()
        await b.close()
    finish(errors)
asyncio.run(main())
