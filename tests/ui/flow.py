# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key, check, finish  # noqa: F401
import asyncio
from playwright.async_api import async_playwright
URL = BASE + "/"
PDF = fixture("label.pdf")   # a label-sized page: prints 1:1
ERRS = []


def _queue():
    import http.client, json
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    c.request("GET", "/api/queue", headers={"Host": HOST, "Authorization": "Bearer " + key()})
    d = json.loads(c.getresponse().read()); c.close(); return d


def api_labels():
    d = _queue(); return sum(i["labels"] for i in d["pending"] + d["finished"])


def api_done():
    return len(_queue()["finished"])
async def run(b, name, vp, mobile):
    ctx = await b.new_context(viewport=vp, device_scale_factor=2 if mobile else 1, is_mobile=mobile, has_touch=mobile)
    page = await ctx.new_page()
    errs = []
    page.on("console", lambda m: errs.append(f"{m.type}: {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
    await page.goto(URL); await page.wait_for_timeout(700)
    await page.evaluate("localStorage.clear()"); await page.reload(); await page.wait_for_timeout(700)
    # design: text with counter, then deselect
    await page.click('[data-add="text"]')
    await page.fill("#props-body textarea", "Spool #{N:3}")
    await page.click('[data-add="qr"]')
    await page.fill("#props-body textarea", "spool-{N}")
    await page.keyboard.press("Escape") if not mobile else None
    await page.evaluate("window.scrollTo(0,0)")
    await page.fill("#n-from", "7"); await page.fill("#n-to", "9")
    await page.wait_for_timeout(300)
    check(f"{name}: text and QR code added as two layers", await page.locator("#layers li").count() == 2)
    summary = await page.text_content("#pb-summary")
    check(f"{name}: numbers 7 to 9 make 3 labels", "3 labels" in summary, summary)
    # Adding a QR code puts the cursor in its text box a moment later - but
    # not if the user went on to another field before that (slow devices:
    # their typing would land in the QR code; seen on GitHub's runners).
    focus = "document.activeElement && (document.activeElement.id || document.activeElement.tagName)"
    await page.evaluate("document.querySelector('[data-add=\"qr\"]').click(); document.querySelector('#n-to').focus()")
    await page.wait_for_timeout(200)
    raced = await page.evaluate(focus)
    await page.click('[data-add="qr"]'); await page.wait_for_timeout(200)
    normal = await page.evaluate(focus)
    check(f"{name}: a new QR code doesn't take the cursor from a field the user moved to; otherwise it gets it",
          raced == "n-to" and normal == "TEXTAREA", f"{raced} / {normal}")
    for _ in range(2):      # take the two extra QR codes back
        await page.click("#undo")
    layers = await page.locator("#layers li").all_inner_texts()
    check(f"{name}: ... and undo takes them back, and only them (the QR code keeps its text)",
          len(layers) == 2 and any("spool-{N}" in t for t in layers), str(layers))
    await page.locator("#layers li", has_text="QR").first.click()       # select the QR code again for the picture
    await page.wait_for_timeout(200)
    await page.screenshot(path=SHOTS / f"{name}-1-design.png", full_page=mobile)
    if name == "desktop":
        before = api_labels()
        await page.click("#print-design"); await page.wait_for_timeout(2500)
        check("desktop: Print queues the 3 labels", api_labels() >= before + 3 or api_done() > 0, f"{before} -> {api_labels()}")
        await page.screenshot(path=SHOTS / f"{name}-2-printed.png")
    # batch: exact PDF
    await page.click('[data-tab="batch"]')
    await page.set_input_files("#batch-input", PDF); await page.wait_for_timeout(1500)
    check(f"{name}: a label-sized PDF is added without a question",
          await page.locator(".file").count() == 1 and not await page.locator("#dialog[open]").count())
    await page.screenshot(path=SHOTS / f"{name}-3-batch.png", full_page=mobile)
    # batch: A4 PDF -> dialog
    await page.click("#batch-clear")
    await page.set_input_files("#batch-input", fixture("a4.pdf")); await page.wait_for_timeout(1800)
    check(f"{name}: an A4 PDF brings up the fit question", await page.locator("#dialog[open]").count() == 1)
    await page.screenshot(path=SHOTS / f"{name}-4-fitdialog.png")
    await page.click('#dlg-actions button[value="ok"]'); await page.wait_for_timeout(1000)
    check(f"{name}: ... and is added after answering", await page.locator(".file").count() == 1)
    await page.screenshot(path=SHOTS / f"{name}-5-batch-a4.png")
    # settings + help
    await page.click('[data-tab="settings"]'); await page.wait_for_timeout(600)
    await page.screenshot(path=SHOTS / f"{name}-6-settings.png", full_page=mobile)
    await page.click("#help-btn"); await page.wait_for_timeout(600)
    check(f"{name}: help opens with the user guide", "Stickerbox" in (await page.text_content("#help-body") or ""))
    await page.screenshot(path=SHOTS / f"{name}-7-help.png")
    ERRS.extend(errs)
    await ctx.close()
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        await run(b, "desktop", {"width": 1400, "height": 900}, False)
        await run(b, "phone", {"width": 390, "height": 844}, True)
        await b.close()
    finish(ERRS)
asyncio.run(main())
