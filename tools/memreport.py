#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Where the memory of this VM goes, and how far each part is from its floor.

Run as root on the VM:  python3 /opt/stickerbox/tools/memreport.py
Changes nothing; only reads /proc and /sys.
"""
import os
import re
from pathlib import Path

MB = 1024 * 1024

# Measured floors for this project's services (MB, resident, idle; also what
# they return to after heavy work with the allocator settings in the units).
OWN = {
    "stickerbox.service": (45, "Python 11 + Flask 19 + Pillow/app 15"),
    "supvan-printer-app.service": (12, "Rust binary, Bluetooth, IPP server"),
}
# Services that often come with a Debian install but this VM doesn't need.
OPTIONAL = {
    "unattended-upgrades.service": "automatic updates (a Python process, ~25 MB)",
    "packagekit.service": "software-center backend",
    "ModemManager.service": "mobile modems",
    "cups.service": "CUPS — not used: supvan-cups is the printer server",
    "cups-browsed.service": "CUPS network printer discovery — not used",
    "exim4.service": "local mail server",
    "postfix.service": "local mail server",
    "rsyslog.service": "second log daemon next to the journal",
    "cron.service": "scheduled jobs (only if you have none)",
    "polkit.service": "privilege prompts for desktop tools",
    "udisks2.service": "desktop disk mounting",
    "accounts-daemon.service": "desktop user accounts",
    "NetworkManager.service": "desktop network manager (ifupdown/networkd is enough)",
    "wpa_supplicant.service": "Wi-Fi",
    "colord.service": "colour management",
    "fwupd.service": "firmware updates",
}


def meminfo():
    out = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        out[k] = int(v.split()[0]) * 1024
    return out


def cgroup_services():
    root = Path("/sys/fs/cgroup/system.slice")
    rows = []
    if not root.is_dir():
        return rows
    for d in root.iterdir():
        cur = d / "memory.current"
        if not d.name.endswith(".service") or not cur.exists():
            continue
        try:
            total = int(cur.read_text())
            stat = dict(l.split() for l in (d / "memory.stat").read_text().splitlines())
        except (OSError, ValueError):
            continue
        anon = int(stat.get("anon", 0))
        file = int(stat.get("file", 0))
        kernel = int(stat.get("kernel", stat.get("kernel_stack", 0)))
        rows.append((d.name, total, anon, file, kernel))
    return sorted(rows, key=lambda r: -r[2])


def processes():
    rows = []
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            roll = (p / "smaps_rollup").read_text()
            comm = (p / "comm").read_text().strip()
        except OSError:
            continue
        pss = re.search(r"^Pss:\s+(\d+)", roll, re.M)
        anon = re.search(r"^Pss_Anon:\s+(\d+)", roll, re.M)
        if pss:
            rows.append((comm, int(p.name), int(pss.group(1)) * 1024, int(anon.group(1)) * 1024 if anon else 0))
    return sorted(rows, key=lambda r: -r[2])


def tmpfs_usage():
    rows = []
    for line in Path("/proc/mounts").read_text().splitlines():
        dev, mnt, fs = line.split()[:3]
        if fs == "tmpfs":
            try:
                st = os.statvfs(mnt)
            except OSError:
                continue
            used = (st.f_blocks - st.f_bfree) * st.f_frsize
            if used > 1 * MB:
                rows.append((mnt, used))
    return rows


def mb(n):
    return f"{n / MB:7.1f} MB"


def main():
    m = meminfo()
    total = m["MemTotal"]
    free = m["MemFree"]
    avail = m["MemAvailable"]
    cache = m.get("Cached", 0) + m.get("Buffers", 0) - m.get("Shmem", 0)
    slab_rec = m.get("SReclaimable", 0)
    kernel = (m.get("SUnreclaim", 0) + m.get("KernelStack", 0) + m.get("PageTables", 0)
              + m.get("Percpu", 0) + m.get("VmallocUsed", 0))
    shmem = m.get("Shmem", 0)
    anon = m.get("AnonPages", 0)
    # What can't be handed out without taking it from someone: programs,
    # kernel, and files kept in RAM (tmpfs). Cache is not part of it.
    used_real = anon + kernel + shmem

    print("== The VM as a whole " + "=" * 50)
    print(f"RAM given to the VM        {mb(total)}")
    print(f"Untouched (free)           {mb(free)}")
    print(f"'Used' incl. cache         {mb(total - free)}   <- what Proxmox shows without a working balloon driver")
    print(f"Really in use              {mb(used_real)}   <- programs + kernel + tmpfs (cache excluded)")
    print(f"Available to programs      {mb(avail)}")
    print()
    print("== Breakdown " + "=" * 58)
    print(f"Programs (anonymous)       {mb(anon)}")
    print(f"Kernel (slab, stacks, page tables, vmalloc) {mb(kernel)}")
    print(f"tmpfs / shared memory      {mb(shmem)}   (files in RAM, e.g. /tmp on Debian 13)")
    print(f"File cache                 {mb(cache)}   (freed automatically when programs need it)")
    print(f"Reclaimable kernel caches  {mb(slab_rec)}")
    if m.get("SwapTotal"):
        print(f"Swap used                  {mb(m['SwapTotal'] - m['SwapFree'])}")
    for mnt, used in tmpfs_usage():
        print(f"  tmpfs {mnt:20s} {mb(used)}")
    print()

    services = cgroup_services()
    if services:
        print("== Services (memory charged to each; programs + their cache) " + "=" * 9)
        print(f"{'service':36s} {'programs':>10s} {'cache':>10s} {'total':>10s}  note")
        for name, cur, a, f, k in services:
            if cur < 1 * MB:
                continue
            note = ""
            if name in OWN:
                floor, why = OWN[name]
                verdict = "at floor" if a / MB <= floor * 1.15 else f"above floor ({floor} MB)"
                note = f"this project — {verdict}: {why}"
            elif name in OPTIONAL:
                note = "probably not needed: " + OPTIONAL[name]
            print(f"{name[:36]:36s} {mb(a)} {mb(f)} {mb(cur)}  {note}")
        print()

    print("== Biggest processes (PSS: shared memory split fairly) " + "=" * 15)
    for comm, pid, pss, a in processes()[:15]:
        print(f"{comm[:24]:24s} pid {pid:<7d} {mb(pss)}  (private {mb(a).strip()})")
    print()

    print("== How Proxmox sees it " + "=" * 48)
    balloon = Path("/sys/bus/virtio/drivers/virtio_balloon").is_dir() and any(
        Path("/sys/bus/virtio/drivers/virtio_balloon").glob("virtio*"))
    print(f"Balloon device + driver    {'yes' if balloon else 'NO'}"
          + ("" if balloon else "  -> Proxmox can't see inside: it shows everything the VM ever touched"))
    agent = any(r[0] == "qemu-guest-agent.service" for r in services)
    print(f"QEMU guest agent running   {'yes' if agent else 'no'}")
    uptime = float(Path("/proc/uptime").read_text().split()[0])
    print(f"Up for                     {uptime / 3600:.1f} h  (a compile since boot, e.g. supvan-cups, "
          "inflates the host's view until a reboot)")
    print()

    own = sum(a for n, _, a, _, _ in services if n in OWN)
    floor_own = sum(f for f, _ in OWN.values()) * MB
    print("== Against the floor " + "=" * 50)
    print(f"This project's services    {mb(own)}   floor {mb(floor_own)}")
    print(f"Everything really in use   {mb(used_real)}")
    print("Floor for this VM: kernel ~40-60 MB + systemd/journald/udevd/dbus/logind ~30-40 MB +")
    print("sshd/bluetoothd/avahi/guest agent ~15 MB + this project ~57 MB  =  about 140-170 MB in use.")


if __name__ == "__main__":
    main()
