# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""The web app without a server or printer: what it makes of supvan-cups'
printer details, and what the log says about changed settings."""
import os, sys, tempfile, time
from pathlib import Path

os.environ["STICKERBOX_STATE"] = tempfile.mkdtemp(prefix="sb-app.")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import stickerbox as sb   # noqa: E402

ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("ok " if cond else "BAD"), name, extra, flush=True)


# --- printer details ---------------------------------------------------------
def details(printers, name, count):
    sb._details_cache.update(at=time.time() + 60, data={"printers": printers})
    return sb.fetch_printer_details(name, count)


A = {"online": True, "updated": 1000, "parked": True,
     "roll": {"width_mm": 40, "height_mm": 30, "uuid": "AB12"}, "status": {}}
d = details({"a": A}, "a", 1)
check("a printer not linked right now is passed on as parked", d["parked"] is True and d["updated"] == 1000)
check("... others aren't", details({"a": {**A, "parked": False}}, "a", 1)["parked"] is False
      and details({"a": {"online": True}}, "a", 1)["parked"] is False)
check("several printers: one without details doesn't get another's", details({"a": A}, "b", 2) is None)
check("a single printer's details count whatever its name", details({"a": A}, "b", 1)["roll"]["width_mm"] == 40)

# --- settings in the log -----------------------------------------------------
sb.AUTH.set_password("x" * 10)
_, key = sb.AUTH.create_key("test")
client, head = sb.app.test_client(), {"Authorization": "Bearer " + key}


def put(body):
    _, last = sb.EVENTS.since(0)
    status = client.put("/api/settings", json=body, headers=head).status_code
    return status, [line["message"] if "message" in line else str(line) for line in sb.EVENTS.since(last)[0]]


status, lines = put({"sizes": ["40x30"]})
check("changed label sizes are logged", status == 200 and len(lines) == 1 and "label sizes 40x30" in lines[0],
      f"{status} {lines}")
status, lines = put({"sizes": ["40x30"]})
check("... unchanged ones aren't", status == 200 and not lines, f"{status} {lines}")

print(f"{sum(ok)}/{len(ok)} ok")
sys.exit(0 if all(ok) else 1)
