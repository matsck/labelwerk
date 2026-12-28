# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Access rules that need no server: keys made while the login is off, setup
staying closed until a decision is made, and the failed-attempt limits."""
import json, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app"))
import auth  # noqa: E402

ADMIN = [sys.executable, str(HERE.parent / "tools" / "stickerbox-admin")]
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("ok " if cond else "BAD"), name, extra, flush=True)


def admin(state, *args, stdin=None):
    return subprocess.run(ADMIN + ["--state", str(state), *args], capture_output=True, text=True,
                          input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL)


# ---- setup stays closed --------------------------------------------------------
d = Path(tempfile.mkdtemp(prefix="sb-auth."))
r = admin(d, "setup")
st = auth.Store(d)
data = st.current()
check("setup without a password: login stays on (nobody gets in)", r.returncode == 0 and data["login"] and not data["password"])
check("... and no session without a password", st.open_session("x") is None and st.login("", "x") is None)
check("... the passwordless-access key is enrolled", any(k["kind"] == "app" for k in data["keys"]))
r = admin(d, "login", "on")
check("login on without a password is refused", r.returncode != 0 and "password" in (r.stderr + r.stdout).lower())

# ---- keys made without a login -------------------------------------------------
admin(d, "login", "off")
st.set_password("a-good-password-1")
loose, _ = st.create_key("From a browser", without_login=True)
mine, _ = st.create_key("Mine")
check("a key from an open session is marked", loose["without_login"] is True and mine["without_login"] is False)
check("the mark is shown in the API view", auth.Store.public_key(loose)["without_login"] is True)
raw = json.loads((d / "auth.json").read_text())
check("the mark survives a reload", any(k.get("without_login") is True for k in auth.sanitize(raw)["keys"]))
raw["keys"][-1]["without_login"] = "yes"
check("a mark that isn't exactly true counts as false", auth.sanitize(raw)["keys"][-1]["without_login"] is False)
check("status --short counts them", "openkeys=1" in admin(d, "status", "--short").stdout)
check("key list marks them", "(made without a login)" in admin(d, "key", "list").stdout)
r = admin(d, "login", "on")          # no terminal: revoked
names = [k["name"] for k in st.current()["keys"]]
check("login on (no terminal): the marked key is revoked", "From a browser" not in names and "Mine" in names
      and "Revoked 1 key" in r.stdout, r.stdout.strip().replace("\n", " | "))
check("... the passwordless-access key stays", any(k["kind"] == "app" for k in st.current()["keys"]))

admin(d, "login", "off")
st.create_key("Home Assistant", without_login=True)
r = admin(d, "login", "on", "--keep-keys")
ha = [k for k in st.current()["keys"] if k["name"] == "Home Assistant"]
check("login on --keep-keys keeps it, as an ordinary key", ha and ha[0]["without_login"] is False and "Kept" in r.stdout)
admin(d, "login", "off")
admin(d, "login", "on")
check("... and isn't asked about again", any(k["name"] == "Home Assistant" for k in st.current()["keys"]))
admin(d, "login", "off")
st.create_key("Stranger", without_login=True)
gone = st.set_login(True)
check("set_login(True) itself revokes (no way around it)", [k["name"] for k in gone] == ["Stranger"])
st.set_login(False)
st.create_key("Stranger 2", without_login=True)
st.set_login(False)
check("switching off again keeps them (only 'on' revokes)", any(k["name"] == "Stranger 2" for k in st.current()["keys"]))

# On a terminal it asks; Enter = no (revoke), y = keep.
import shlex
for answer, kept in (("", False), ("y", True)):
    admin(d, "login", "off")
    st.create_key("Asked about", without_login=True)
    cmd = " ".join(shlex.quote(a) for a in ADMIN + ["--state", str(d), "login", "on"])
    r = subprocess.run(["script", "-qec", cmd, "/dev/null"], input=answer + "\n", capture_output=True, text=True, timeout=30)
    has = any(k["name"] == "Asked about" for k in st.current()["keys"])
    check(f"on a terminal it asks; answer {answer or 'Enter'!r} -> {'kept' if kept else 'revoked'}",
          "Keep them?" in r.stdout and has == kept)
    if has:
        st.revoke_key(next(k["id"] for k in st.current()["keys"] if k["name"] == "Asked about"))

# ---- failed attempts -------------------------------------------------------------
L = auth.Limiter(limit=3, window=600, global_limit=5, slow=0.4)
for i in range(3):
    L.fail("10.0.0.1")
check("one address: blocked after its limit", L.blocked_for("10.0.0.1") > 0)
check("other addresses: not affected below the global cap", L.blocked_for("10.0.0.2") == 0)
for i in range(2, 6):
    L.fail(f"10.0.0.{i + 10}")
first = L.blocked_for("10.0.0.50")
second = L.blocked_for("10.0.0.51")
check("past the global cap: one attempt goes through, the next waits briefly", first == 0 and 0 < second <= 1, f"{first} {second}")
check("... valid keys are never held up", L.blocked_for("10.0.0.51", include_global=False) == 0)
time.sleep(0.45)
check("... and a moment later the next attempt goes through", L.blocked_for("10.0.0.52") == 0)
check("the blocked address stays blocked for the full window", L.blocked_for("10.0.0.1") > 500)

print(f"{sum(ok)}/{len(ok)} ok")
sys.exit(0 if all(ok) else 1)
