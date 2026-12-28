# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Template export and import in the web app: Export all downloads a file;
importing it unchanged finds nothing new; importing it with a changed design
asks what to do with the name clash, and Keep both adds a renamed copy."""
from common import BASE, HOST, PORT, SHOTS, key
import asyncio, json, http.client, tempfile, os
from playwright.async_api import async_playwright


def api(m, path, body=None):
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    c.request(m, path, body=json.dumps(body).encode() if body is not None else None,
              headers={"Host": HOST, "Authorization": "Bearer " + key(), "Content-Type": "application/json"})
    r = c.getresponse(); d = json.loads(r.read() or b"null"); c.close(); return d


def check(name, cond, extra=""):
    print(("ok " if cond else "BAD"), name, extra, flush=True)


async def main():
    errors = []
    for t in api("GET", "/api/templates"):
        api("DELETE", f"/api/templates/{t['id']}")
    api("POST", "/api/templates", {"name": "Shelf label", "size": "40x30",
                                   "elements": [{"type": "text", "x": 5, "y": 5, "w": 200, "h": 60, "text": "Shelf"}]})
    work = tempfile.mkdtemp()
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": 1280, "height": 900}, accept_downloads=True)
        pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
        pg.on("pageerror", lambda e: errors.append(str(e)))
        await pg.goto(BASE + "/", wait_until="domcontentloaded"); await pg.wait_for_timeout(1500)
        await pg.click("#tpl-open"); await pg.wait_for_timeout(500)
        check("templates dialog has Import and Export all", await pg.locator("#dlg-actions button:has-text('Import')").count() == 1
              and await pg.locator("#dlg-actions button:has-text('Export all')").count() == 1)
        await pg.screenshot(path=SHOTS / "templates-dialog.png")
        async with pg.expect_download() as dl:
            await pg.click("#dlg-actions button:has-text('Export all')")
        d = await dl.value
        path = os.path.join(work, d.suggested_filename); await d.save_as(path)
        data = json.load(open(path))
        check("Export all downloads a template file", d.suggested_filename.startswith("stickerbox-templates-")
              and data["format"] == "stickerbox-templates" and data["templates"][0]["name"] == "Shelf label", d.suggested_filename)
        async with pg.expect_download() as dl:
            await pg.click("#tpl-open"); await pg.wait_for_timeout(400)
            await pg.click(".tpl button:has-text('Export')")
        one = await dl.value
        check("a single template exports with its name in the file name", "shelf-label" in one.suggested_filename.lower(),
              one.suggested_filename)
        await pg.keyboard.press("Escape")
        # unchanged: nothing to import
        await pg.set_input_files("input[type=file][accept*=json]", path); await pg.wait_for_timeout(800)
        txt = await pg.text_content("#dlg-body")
        check("importing the unchanged file: nothing new", "already here" in txt, txt[:80])
        await pg.click("#dlg-actions button")
        # changed design: asks
        data["templates"][0]["elements"][0]["text"] = "Changed"
        changed = os.path.join(work, "changed.json"); json.dump(data, open(changed, "w"))
        await pg.set_input_files("input[type=file][accept*=json]", changed); await pg.wait_for_timeout(800)
        txt = await pg.text_content("#dlg-body")
        labels = await pg.locator("#dlg-actions button").all_text_contents()
        check("a changed design with the same name: asks Keep both / Replace / Skip",
              "name of an existing one" in txt and {"Keep both", "Replace existing", "Skip those"} <= set(labels), str(labels))
        await pg.screenshot(path=SHOTS / "templates-import-clash.png")
        await pg.click("#dlg-actions button:has-text('Keep both')"); await pg.wait_for_timeout(800)
        names = sorted(t["name"] for t in api("GET", "/api/templates"))
        check("Keep both: the imported one is added as “Shelf label (2)”", names == ["Shelf label", "Shelf label (2)"], str(names))
        # not a template file
        bad = os.path.join(work, "bad.json"); open(bad, "w").write("{not json")
        await pg.set_input_files("input[type=file][accept*=json]", bad); await pg.wait_for_timeout(500)
        txt = await pg.text_content("#dlg-body")
        check("a file that isn't a template file: says so", "isn't a Stickerbox template file" in txt, txt[:80])
        await pg.click("#dlg-actions button")
        await b.close()
    for t in api("GET", "/api/templates"):
        api("DELETE", f"/api/templates/{t['id']}")
    print("errors:", errors)

asyncio.run(main())
