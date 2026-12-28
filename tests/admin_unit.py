# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""stickerbox-admin and the data folder (needs root; skipped otherwise).

The data folder belongs to the web app's service user. If the web app were
taken over, the attacker could plant links there (auth.lock -> /etc/shadow);
the root tool must never follow them. Also: an access file that can't be
read is set aside, not overwritten, and one bad field drops only its entry."""
import json, os, pwd, shutil, stat, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADMIN = [sys.executable, str(HERE.parent / "tools" / "stickerbox-admin")]
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("ok " if cond else "BAD"), name, extra, flush=True)


if os.geteuid() != 0:
    print("skipped: needs root")
    print("0/0 ok")
    sys.exit(0)

nobody = pwd.getpwnam("nobody")
work = Path(tempfile.mkdtemp(prefix="sb-admin."))
os.chmod(work, 0o755)
private = work / "private"            # like /var/lib/private: root only
private.mkdir(mode=0o700)
state = private / "stickerbox"
state.mkdir()
os.chown(state, nobody.pw_uid, nobody.pw_gid)
victims = {}
for n in ("shadow", "sudoers", "other"):
    v = work / n
    v.write_text(f"root secret {n}\n")
    os.chmod(v, 0o600)
    victims[n] = v


def as_nobody(fn):
    pid = os.fork()
    if pid == 0:
        try:
            os.chdir(state)        # the service sees its folder directly (its own mount)
            os.setgroups([]); os.setgid(nobody.pw_gid); os.setuid(nobody.pw_uid)
            fn(); os._exit(0)
        except BaseException as e:
            print("child:", e); os._exit(1)
    os.waitpid(pid, 0)


def plant():
    for link, target in (("auth.lock", "shadow"), ("printers.lock", "sudoers"), ("auth.tmp", "other"),
                         ("printers.tmp", "other")):
        try:
            os.symlink(victims[target], link)
        except FileExistsError:
            pass


as_nobody(plant)
planted = sorted(p.name for p in state.iterdir() if p.is_symlink())
check("(the links are really there)", planted == ["auth.lock", "auth.tmp", "printers.lock", "printers.tmp"],
      str(planted))
r1 = subprocess.run(ADMIN + ["--state", str(state), "key", "create", "HA"], capture_output=True, text=True)
r2 = subprocess.run(ADMIN + ["--state", str(state), "printer", "rename", "supvan_x", "Office"],
                    capture_output=True, text=True)
untouched = all(v.read_text().startswith("root secret") and v.stat().st_uid == 0
                and stat.S_IMODE(v.stat().st_mode) == 0o600 for v in victims.values())
check("links planted in the data folder: the root tool leaves the files they point to alone",
      untouched, " ".join(f"{n}:{v.stat().st_uid}" for n, v in victims.items()))
aj = state / "auth.json"
check("... and still does its job (as the folder's owner, through the root-only parent folder)",
      r1.returncode == 0 and r1.stdout.strip().splitlines()[-1].startswith("sb_") and aj.is_file()
      and not aj.is_symlink() and aj.stat().st_uid == nobody.pw_uid and r2.returncode == 0,
      (r1.stderr + r2.stderr).strip()[-120:])

# an access file that can't be read is set aside
aj.write_text("{ not json")
os.chown(aj, nobody.pw_uid, nobody.pw_gid)
r = subprocess.run(ADMIN + ["--state", str(state), "key", "create", "second"], capture_output=True, text=True)
aside = list(state.glob("auth.json.damaged-*"))
check("an access file that can't be read is kept as auth.json.damaged-…, not overwritten",
      r.returncode == 0 and aside and aside[0].read_text() == "{ not json", str([a.name for a in aside]))

# one bad field drops only its entry
data = json.loads(aj.read_text())
data["keys"].append(dict(data["keys"][0], id="k_0123456789ab", created="yesterday"))
data["keys"][0]["last_used"] = "soon"
aj.write_text(json.dumps(data))
r = subprocess.run(ADMIN + ["--state", str(state), "status", "--short"], capture_output=True, text=True)
check("bad time stamps in the access file don't throw the keys away", "keys=2" in r.stdout, r.stdout.strip())

shutil.rmtree(work, ignore_errors=True)
print(f"{sum(ok)}/{len(ok)} ok")
sys.exit(0 if all(ok) else 1)
