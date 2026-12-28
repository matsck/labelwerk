# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
from common import ADMIN, BASE, HOST, IPP, PORT, SHOTS, fixture, key  # noqa: F401
import os, subprocess
from playwright.sync_api import sync_playwright
import os
B = BASE; S = os.environ.get("SB_STATE", "/tmp/ls-ui-auth"); A = str(ADMIN)
errors = []; out = []
def ok(name, cond): out.append(("ok  " if cond else "BAD ") + name)
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, vp in (("desk", {"width": 1280, "height": 900}), ("phone", {"width": 390, "height": 844})):
        ctx = b.new_context(viewport=vp); pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: m.type == "error" and "401" not in m.text and errors.append(m.text))
        pg.goto(BASE + "/"); pg.wait_for_timeout(1200)
        ok(f"{name}: login screen shown", pg.locator("#login-screen").is_visible())
        ok(f"{name}: app hidden", not pg.locator("main").is_visible())
        pg.screenshot(path=f"{SHOTS}/login-{name}.png")
        pg.fill("#login-password", "wrong-password"); pg.click("#login-submit"); pg.wait_for_timeout(600)
        ok(f"{name}: wrong password message", "Wrong password" in (pg.locator("#login-error").text_content() or ""))
        pg.fill("#login-password", "test-password-1"); pg.click("#login-submit"); pg.wait_for_timeout(2000)
        ok(f"{name}: logged in, app visible", pg.locator("main").is_visible() and not pg.locator("#login-screen").is_visible())
        pg.click("[data-tab=settings]"); pg.wait_for_timeout(1200)
        acc = pg.locator("#access")
        acc.scroll_into_view_if_needed()
        ok(f"{name}: access section lists this device", "this device" in acc.text_content())
        if name == "desk":
            pg.fill(".add-key input", "Home Assistant"); pg.click(".add-key button"); pg.wait_for_timeout(900)
            key = pg.locator(".key-box").input_value()
            ok("key shown once in dialog", key.startswith("sb_") and len(key) > 30)
            pg.screenshot(path=f"{SHOTS}/access-key.png")
            pg.click("#dlg-actions button[value=ok]"); pg.wait_for_timeout(600)
            ok("key listed", "Home Assistant" in acc.text_content())
            acc.screenshot(path=f"{SHOTS}/access-card.png")
            r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-H", f"Authorization: Bearer {key}", BASE + "/api/status"], capture_output=True, text=True)
            ok("the new key works", r.stdout == "200")
            pg.locator("button[aria-label='Revoke key Home Assistant']").click(); pg.wait_for_timeout(400)
            pg.click("#dlg-actions button[value=ok]"); pg.wait_for_timeout(800)
            r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-H", f"Authorization: Bearer {key}", BASE + "/api/status"], capture_output=True, text=True)
            ok("revoked key refused", r.stdout == "401")
        pg.click("text=Sign out this device"); pg.wait_for_timeout(1500)
        ok(f"{name}: signed out -> login screen", pg.locator("#login-screen").is_visible())
        ctx.close()
    # login off: straight into the app
    subprocess.run(["python3", A, "--state", S, "login", "off"], check=True, capture_output=True)
    ctx = b.new_context(); pg = ctx.new_page(); pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/"); pg.wait_for_timeout(2000)
    ok("login off: app opens without password", pg.locator("main").is_visible() and not pg.locator("#login-screen").is_visible())
    pg.click("[data-tab=settings]"); pg.wait_for_timeout(1200)
    ok("login off: warning shown", "Login is off" in pg.locator("#access").text_content())
    # revoked from another place while open: the open app returns to the login screen
    subprocess.run(["python3", A, "--state", S, "login", "on"], check=True, capture_output=True)
    pg.wait_for_timeout(6500)
    ok("login switched on: open browser drops to the login screen", pg.locator("#login-screen").is_visible())
    b.close()
print("\n".join(out)); print("errors:", errors)
