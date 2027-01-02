# Stickerbox — technical reference

For whoever maintains an installation: how the parts fit together, where everything lives, which rules must not be broken, and how to
fix known problems. Placeholders: `<vm>` = the server's address,
`<printer-mac>` = the printer's Bluetooth address, `<name>` = the printer's
IPP name (see [Useful commands](#useful-commands)).

**Contents:** [Overview](#overview) · [Printer facts](#printer-facts) ·
[Server requirements](#server-requirements) · [Installing and updating](#installing-and-updating) · [supvan-cups](#supvan-cups) ·
[Local patches](#local-supvan-cups-patches) · [Updating supvan-cups](#updating-supvan-cups-git) ·
[Stickerbox](#stickerbox) · [Print queue](#print-queue) · [Several printers](#several-printers) ·
[Rules](#rules-that-must-hold) · [Access](#access-login-and-keys) · [API](#http-api) ·
[Scripts and Home Assistant](#printing-from-scripts-and-home-assistant) ·
[Home Assistant's Bluetooth](#printing-through-home-assistants-bluetooth-experimental) ·
[Home Assistant app](#as-a-home-assistant-app-experimental) · [Browser side](#browser-side) · [Security](#security) · [Memory](#memory) · [mDNS](#network-names-avahi-mdns) ·
[Printing from computers](#printing-from-computers) · [What happens when…](#what-happens-when) · [Troubleshooting](#troubleshooting) ·
[Commands](#useful-commands) · [Testing](#development-and-testing)

## Overview

```
 Browser (any device) ──HTTP :80──► Stickerbox   (Python/Flask, /opt/stickerbox)
                                       │  print queue (one print per printer at a time)
                                       │  PWG raster, 1-bit, exactly label-sized
                                       │  IPP Print-Job → localhost:8631
 OS print dialogs ──IPP :8631 (deprecated)──► supvan-cups    (Rust, /usr/bin/supvan-printer-app)
                                       │  Supvan protocol over Bluetooth RFCOMM or USB HID
                                       ▼
                                    label printer   (RFID tag on the roll → label size)
```

- **supvan-cups** (<https://github.com/heeen/supvan-cups>, plus twenty-seven local
  patches) is the printer driver: protocol, roll detection, holding jobs while
  the printer is off, and an IPP Everywhere printer any OS can use.
- **Stickerbox** never talks to the printer. It renders labels at the
  printer's resolution, keeps them in its **print queue**, and hands them to
  supvan-cups one print per printer at a time; supvan-cups prints them unchanged.
- **Avahi** announces the server as `labels.local`; supvan-cups announces the
  printer itself.

## Printer facts

Katasymbol T50M Pro (Supvan T50 series).

| Fact | Value | Consequence |
|---|---|---|
| Resolution | 203 dpi = 8 dots/mm | All geometry is `mm × 8` |
| Printhead | 384 dots = 48 mm | Pages ≤ 384 dots wide; 50 mm rolls lose 1 mm per side |
| Roll size | From the roll's RFID tag | Reported as `media-ready`, e.g. `om_40x30mm_40x30mm` |
| Darkness | Density 0–15 per print buffer (default 8) | Global setting; strips possible within one label (patch 4) |
| Heat time | Stored on the roll's tag; no command to change it on this model | Not adjustable — don't rewrite genuine tags |
| Bluetooth name | Starts with `T0` | Filter scans with `supvan-cli discover` |
| USB ID | `1820:2076` (HID) | For USB instead of Bluetooth |
| Data flow | LZMA blocks with printer-side buffer flow control | A page longer than the label stalls ("buffer to drain") |
| Power | Battery, auto power-off | Printer "disappears" when idle; jobs are held |
| Mirroring | The printhead needs each line mirrored | Done by supvan-cups for every page (patch 2) |
| Roll tag | Size, gap, labels left, product number, label type, tag ID and code | Shown in Settings → Printer (patch 9); a roll change is logged |
| Commands it ignores | Paper feed (`PAPER_SKIP`, tested: no acknowledgement), heat time, auto-off timer, beeper, backfeed, calibration | A spoiled label is pushed out by printing a blank one (patch 7) |

Size convention: a label `WxH` is **W wide and H tall as you read it**. Which
side runs across the printhead is the per-size **rotation** calibration.

## Server requirements

- Debian 12/13 (VM or bare metal), always on, within Bluetooth range of the
  printer — or the printer on USB.
- Bluetooth adapter (or the printer's USB device) available to the OS. In a VM
  that means USB passthrough of the adapter; the VM is then tied to that host.
- Fixed IP (DHCP reservation) so bookmarks keep working.
- Ports: TCP 80 (Stickerbox), TCP 8631 (IPP), UDP 5353 (mDNS) open on the LAN.

## Installing and updating

One script for both: `install.sh` (in the package, and copied to
`/opt/stickerbox/`). Run as root on the server:

```bash
git clone <this repository> stickerbox && cd stickerbox   # or unpack the package
./install.sh            # new server or update: shows what's there and asks per step
./install.sh --check    # only the overview and the plan; changes nothing
```

Update later: `git pull` (or unpack the new package) and `./install.sh` again.

**What it does.** It first only *looks* and prints an overview — system
(Debian version, Bluetooth adapter, memory, packages), supvan-cups (source,
which patches it has, build, installed program, service, settings, printer
registered), Stickerbox (installed version vs. the package's `VERSION`,
service), network name — then a numbered plan of only what is missing or
outdated, and asks before each step (`--yes`: without asking).

| Situation | Step it plans |
|---|---|
| Install under an earlier name: Labelwerk (until 1.0.2) or Label Studio | Moved over first (asks): the old service (`labelwerk` / `labelstudio`) stopped and removed, data to `/var/lib/stickerbox`, `/etc/default/<old>` → `stickerbox` with `STICKERBOX_` names (old file kept as `.bak`), `/opt/<old>` → `/opt/stickerbox`, supvan-cups branch renamed, `labelwerk-admin` / `labelstudio-admin` kept as links to `stickerbox-admin`. Old keys (`lw_…`, `ls_…`), an open browser's old cookie and header, its saved settings, `LABELWERK_*` / `LABELSTUDIO_*` settings and old template files keep working. Labelwerk 1.0.2's patches carried the old name, so supvan-cups is rebuilt once |
| Packages missing | `apt-get install` of just those (build tools only if supvan-cups must be built) |
| No supvan-cups source | Clone upstream into `/opt/supvan-cups`, branch `stickerbox` at the base commit the patches are made for (`SUPVAN_BASE` in the script), apply all patches |
| Source has the first N patches | Apply the rest (`git am`) |
| A patch was revised in a newer package | Save the current state as branch `stickerbox-backup-<date>`, start the branch again at the base, apply all patches |
| Commits the package doesn't know (your own) | Keep them; apply only the patches missing (by subject) on top. A patch revised in a newer package is **not** updated then (patches are matched by subject, and rebuilding would mean redoing your commits) — compare with `patches/` and rebase by hand (see [Updating supvan-cups](#updating-supvan-cups-git)) |
| Uncommitted changes, or a `git am`/rebase in progress | Leave the source alone and say so |
| Source newer than the build, or the installed program differs | Build (`make build`), stop the service, install, start it again |
| Less than 1.5 GB RAM + swap for the build | A temporary 2 GB swap file, removed afterwards (one compiler job if that's impossible) |
| Rust missing or older than 1.88 | Install / update it with rustup, minimal profile. rustup comes from Debian's package where there is one (Debian 13, signed like every package), else from Rust's installer script (sh.rustup.rs, over HTTPS) |
| Service file differs from the package | Install it, restart |
| Settings file missing | Write it from the template; **an existing one is kept** — settings new in the template are appended *commented out* (old file kept as `.bak`); asks to turn `RUST_LOG=info` on if it's off; old drop-ins removed after asking |
| Stickerbox files differ | Copy the new app (the previous one stays in `/opt/stickerbox/app.old`; offers to go back if the new one doesn't start), restart. Data in `/var/lib/stickerbox` is never touched |
| Network name not set / `--hostname` given | Avahi `host-name`, announcement file |

Patches are recognised by their content (`git patch-id`), so a patch applied
by hand counts as applied. A patch that a newer package renamed or dropped is
listed by its old subject in `patches/RETIRED`, so its commit still counts as
ours and the branch is rebuilt (rather than treated as your own work) —
**add the old subject there whenever a patch is renamed or removed**. A patch that doesn't apply stops the run with the
source exactly as before (`git am --abort`). Afterwards it checks the
services, that Stickerbox answers, and that a printer is registered — if
not, it asks you to switch the printer on and looks again (the printer server
only searches when it starts). Every run is appended to
`/var/log/stickerbox-install.log`; only one run at a time.

While a step runs you see its command and latest output (the compile as a
percentage); a step that worked shrinks to one line, one that failed stays
visible with the command's last lines. `--plain` prints everything.

| Option | Does |
|---|---|
| `--check` | Overview and the steps it would do; changes nothing |
| `--yes` | Every step without asking |
| `--login on\|off` | Security: browsers need the password once (default; a first install asks and sets the password — empty = generated, shown once, never logged) / no password. See [Access](#access-login-and-keys) |
| `--printing local\|network` | Security: port 8631 for this machine only (`SUPVAN_HOST=127.0.0.1`; default for new installs) / any device may print there, no login (the Windows/macOS print dialog — deprecated). Existing installs keep their setting |
| `--headless` / `--web-ui` | `STICKERBOX_HEADLESS=1`: only the API answers (keys only), the web interface isn't announced / back |
| `--hostname NAME` | `NAME.local` instead of `labels.local` |
| `--rebuild` | Build again even if nothing changed (cargo recompiles only what needs it) |
| `--clean-build` | Delete the compiled files (`target/` only) and build from scratch: several minutes |
| `--add-printer [NAME]` / `--remove-printer NAME` | `stickerbox-admin printer add\|remove`: see [Several printers](#several-printers) |
| `--uninstall [--purge]` | Remove services, programs, `/opt/stickerbox`; `--purge` also data, settings and the source |
| `--plain` | All output, no live view |

`SUPVAN_REPO` / `SUPVAN_BASE` in the environment override the upstream URL
and base commit.

## supvan-cups

| Item | Location |
|---|---|
| Source (git) | `/opt/supvan-cups` |
| Binaries | `/usr/bin/supvan-printer-app`, `/usr/bin/supvan-cli` |
| Service | `/etc/systemd/system/supvan-printer-app.service` (system unit, root, sandboxed — see [Security](#security)) |
| Settings | `/etc/default/supvan-printer-app` |
| State (registered printer) | `/var/lib/supvan-printer-app/supvan-printer-app.state.json` |
| Web / IPP | `http://<vm>:8631/` (index); `ipp://<vm>:8631/ipp/print/<name>` |
| Logs | `journalctl -u supvan-printer-app` |

Upstream's `make install` also drops a *user* unit in `/usr/lib/systemd/user`;
it is not used.

Behaviour:

- **Printers are discovered once, at service start.** Printer off at that
  moment → nothing registered. Once registered it persists across restarts.
- **Status is polled every ~30 s.** Unreachable → `printer-state-reasons =
  offline-report` and the mDNS advert is withdrawn until it's back.
- **Jobs are held, not failed**, while the device is unavailable
  (`processing-stopped`, retried with backoff ≤ 30 s). A held job **resumes**
  after the labels that already printed (patches 5, 7); after an open lid or
  a jam it first feeds out the spoiled label with a blank one (patch 7).
- **Cancel stops a print in progress** within a block (patch 8).
- **Printer details** (labels left on the roll, battery flags, roll tag,
  firmware) are served as JSON on `127.0.0.1:8632` (patch 9), next to the
  last 1000 log lines (patch 10), job progress (11) and one action: leave
  labels out of a running job (12) — loopback only; only Stickerbox uses
  them.
- **One job at a time** on the printer; at most 32 unfinished jobs, further
  ones are refused (patch 6).
- Accepts `image/pwg-raster`, `application/vnd.cups-raster`, `image/jpeg`
  (JPEG is fitted onto the label and dithered).
- Its own mDNS responder shares UDP 5353 with Avahi (`SO_REUSEPORT`); Avahi
  logs a harmless "another mDNS stack" warning.

### Settings (`/etc/default/supvan-printer-app`, then restart the service)

| Variable | Default | Effect |
|---|---|---|
| `SUPVAN_ROTATE` | `0` | *(patch 1)* Rotate sheet-sized pages (wider than the head, e.g. Windows' A4) before fitting. 0/90/180/270. Never applies to label-sized pages. |
| `SUPVAN_FIT` | `auto` | *(patch 1)* Trim-and-fit pages wider than the head: `auto`, `always`, `off`. |
| `SUPVAN_INVERT` | `0` | *(patch 1)* `1` flips black/white after the colour-space logic. |
| `SUPVAN_CONTINUOUS` | `1` | *(patch 3)* All labels of a job in one printer run; `0` = one printer job per label. |
| `SUPVAN_RESUME` | `1` | *(patch 5)* A held job skips the labels that printed before the interruption; `0` = reprint from the first label. |
| `SUPVAN_RESUME_FEED` | `1` | *(patch 7)* After an open lid or a jam, the retry starts with one blank label that pushes the half-printed one out; `0` = off. |
| `SUPVAN_INFO_PORT` | `8632` | *(patch 9)* Port of the printer-details JSON on 127.0.0.1; `0` = off. |
| `IPP_PRINTER_APP_POLL_SECS` | `30` | How often the printer's status is checked (framework setting). Lower = the queue notices a switched-on printer sooner, at the cost of more Bluetooth traffic. |
| `SUPVAN_MAX_LABELS` | `2000` | *(patch 6)* Labels (pages × copies) one job may print; larger jobs are refused. |
| `SUPVAN_DARKNESS` | `50` | Darkness 0–100 for jobs that don't set their own (≈ density × 6.7). Stickerbox always sets its own. |
| `RUST_LOG` | `info` in the template (errors only if unset) | `info` logs per page/label — needed for troubleshooting. |
| `SUPVAN_DUMP_DIR` | unset | Saves every page as PBM/PGM + manifest JSON (manifest holds the error of a failed print). Directory must exist at start and lie in `/var/lib/supvan-printer-app` (the sandbox makes everything else read-only). |
| `SUPVAN_PORT` | `8631` | IPP port. |
| `SUPVAN_IGNORE` | unset | *(patch 16)* Printers to leave alone — not paired, not added, forgotten if they were: comma-separated printer names (`/ipp/print/<name>`), Bluetooth names or addresses. `stickerbox-admin printer remove\|add` sets it. |
| `SUPVAN_ALLOWED_HOSTS` | unset | *(patch 21)* Extra host names port 8631 answers to (comma-separated), besides IP addresses, names without a dot, `.local`, `.lan`, `.home.arpa`, `.internal`, `.localdomain` and the machine's name. Others get **421** — a web page can't reach the port under its own domain (DNS rebinding). |
| `SUPVAN_MEDIA_FORM` | unset | *(patch 21)* `1` turns on supvan-cups' media form (`http://<vm>:8631/media/<name>`), which records a label size and writes it onto **blank** RFID tags (genuine tags are refused). Posts are accepted only from that page itself. Stickerbox doesn't use it. |
| `SUPVAN_TRANSPORT` | `auto` | *(patches 23, 24, experimental)* `auto`: USB, then Classic Bluetooth, then BLE, then Home Assistant. `ble`: BLE only - the T50 series answers BLE on its Classic address (service `e0ff`, which it doesn't advertise). A printer paired over Classic Bluetooth also needs `Experimental = true` under `[General]` in `/etc/bluetooth/main.conf`: supvan-cups then sets BlueZ's `PreferredBearer` to `le` itself. `ha`: through Home Assistant's Bluetooth only, see [Printing through Home Assistant's Bluetooth](#printing-through-home-assistants-bluetooth-experimental). |
| `SUPVAN_HA_URL` | unset | *(patch 24)* Home Assistant's address (plain `http` only), for the older token setup: with an access token in `/etc/credstore/supvan-printer-app.ha-token` (or a bridge key there). Set, it wins over the settings made in Stickerbox or by the integration. Prefer the integration's setup, see [Printing through Home Assistant's Bluetooth](#printing-through-home-assistants-bluetooth-experimental). |
| `SUPVAN_HA_IDLE` | `60` | *(patch 24)* Seconds a link through Home Assistant is kept after its last use. `0` = stay connected (status checked every 30 s, but a proxy slot is taken all the time). |
| `SUPVAN_HA_SETTLE` | `5` | *(patch 24)* Seconds a new link through Home Assistant is left alone before it is used (`0` = off). Right after connecting, printer and proxy renegotiate the connection; prints sent in that moment have stalled. Costs this long on the first print after the link was released. |
| `SUPVAN_HOST` | `0.0.0.0` | Listen address of port 8631. `127.0.0.1` = this machine only, not announced (patch 14); `install.sh --printing` sets it. |
| `SUPVAN_MOCK` | unset | `1` = simulated printer, for testing: `SUPVAN_MOCK_FAIL`, `SUPVAN_MOCK_FAIL_AFTER` simulate failures, `SUPVAN_MOCK_DELAY_MS` makes a run take that long, `SUPVAN_MOCK_REMAINING` (230) and `SUPVAN_MOCK_BATTERY` (`low`/`usb`) set the simulated roll and battery; `SUPVAN_MOCK_PRINTERS=N` simulates N printers, `SUPVAN_MOCK_ROLLS=40x30,50x80,none` their rolls (`none` = untagged). |

## Local supvan-cups patches

Twenty-three commits on top of upstream `908430b`, in `patches/` (apply in order with
`git am`). All workspace tests and clippy pass with them.

| # | File | Fixes |
|---|---|---|
| 1 | `0001-Fit-sheet-sized-raster-pages-…` | Sheet-sized pages from drivers that ignore label sizes: correct black/white, trim + fit onto the roll, optional rotation |
| 2 | `0002-Mirror-1-bpp-raster-lines-…` | 1-bit pages printed mirror-imaged |
| 3 | `0003-Print-all-labels-of-a-job-in-one-printer-run` | Pause between labels |
| 4 | `0004-Burn-a-page-in-density-strips-…` | Different densities within one label (darkness test) |
| 5 | `0005-Resume-interrupted-jobs-…` | Labels printed twice after an interruption; overheated head aborting the job |
| 6 | `0006-Harden-the-IPP-input-paths-…` | Malformed or hostile documents; memory growth; jobs interleaving |
| 7 | `0007-Resume-from-the-highest-label-count-seen-…` | Resume not working on the T50M Pro (counter reset by the lid); next label printed over the spoiled one |
| 8 | `0008-Stop-a-run-when-its-job-is-canceled` | Cancel had no effect on a print in progress |
| 9 | `0009-Serve-printer-details-…` | Labels left, battery flags, roll and firmware not available to clients |
| 10 | `0010-Keep-the-last-log-lines-in-memory-…` | No log view without journal access |
| 11 | `0011-Tell-how-far-a-canceled-job-got` | Cancelling one print of a joined run lost the others |
| 12 | `0012-Leave-labels-out-of-a-running-job-…` | Cancelling one print of a joined run: continue the run like after an opened lid |
| 13 | `0013-Give-the-mock-a-real-looking-roll-tag-…` | Unrealistic simulated roll; two log tests failing at random |
| 14 | `0014-Don-t-announce-the-printer-when-it-listens-…` | With `--printing local` the printer was still announced on the network |
| 15 | `0015-Let-the-mock-simulate-several-printers-…` | Several printers couldn't be tested without hardware |
| 16 | `0016-Leave-printers-on-an-ignore-list-alone` | Every Supvan printer in range was paired and added at each start — a removed one, or a neighbour's, came back |
| 17 | `0017-Keep-a-job-s-record-until-it-has-ended-…` | Resume and skip records cleared all at once after 256 jobs (a held job could reprint from label 1); a cancel just after a run ended couldn't tell the labels were out; job ids repeat after a restart — status.json, job.json and /job/skip now carry the service's boot id |
| 18 | `0018-Let-several-printers-print-at-the-same-time` | All printers took turns through one lock |
| 19 | `0019-Info-server-answer-loopback-names-only-…` | A web page in a browser on the server could reach the details server under its own domain name; idle connections could keep clients out |
| 20 | `0020-Forget-the-roll-when-the-lid-opens-…` | After swapping a tagged roll for an untagged one, the old roll was still reported |
| 21 | `0021-Guard-the-IPP-port-against-requests-from-web-pages-…` | A web page opened on the network could make a browser print or cancel through port 8631 (a `text/plain` POST needs no CORS preflight and was parsed as IPP), read it via DNS rebinding, and post the media form. Now: local host names only, `Content-Type: application/ipp` required, foreign `Origin` refused, media form off unless `SUPVAN_MEDIA_FORM=1` |
| 22 | `0022-Update-serde_json-and-tokio-…` | serde_json and tokio had security advisories (RUSTSEC-2026-0649, -0650, -0659, -0386); no route from the network, updated in `Cargo.lock` anyway |
| 23 | `0023-Reach-a-printer-over-BLE-only-on-request-…` | The T50 series also speaks BLE, but doesn't advertise its service, so supvan-cups only ever used Classic Bluetooth. `SUPVAN_TRANSPORT=ble` uses BLE only and, for a printer paired over Classic Bluetooth, asks BlueZ to connect over BLE (first step towards Bluetooth proxies) |
| 24 | `0024-Reach-printers-through-Home-Assistant-s-Bluetooth-…` | Reaches printers through Home Assistant's Bluetooth (an ESPHome Bluetooth proxy or its adapter) with the Stickerbox integration: `SUPVAN_TRANSPORT=ha`, `SUPVAN_HA_URL`, a token. The link is held only while printing or checking. `supvan-cli … ha://<address>` too |
| 25 | `0025-Never-report-labels-as-printed-that-the-printer-didn.patch` | A run ends only when the printer's label counter shows every label (T50M Pro, or a counter seen working). A label the printer gave up on is printed again on the retry; if it's missing a second time in a row, the print fails with a message instead of being reported printed |
| 26 | `0026-Home-Assistant-bridge-key-and-settings-endpoint.patch` | Reaches Home Assistant with the integration's bridge key (its own endpoint, nothing else in Home Assistant). The bridge settings live in a root-only file, changed through a local endpoint that answers only to the installer's secret; `SUPVAN_TRANSPORT` and `SUPVAN_HA_URL` still win |
| 27 | `0027-Find-printers-through-Home-Assistant-after-the-start.patch` | Registers a printer that Home Assistant sees only after supvan-cups started (it was off, or the bridge was set up later), without a restart. Asks Home Assistant at every status check whether it still hears the printer, so one that was switched off goes offline, and comes back by itself |

Each patch's commit message explains the why and how in detail
(`git -C /opt/supvan-cups log`, or the top of each `.patch` file). What you
may need from them:

- **Printing.** All labels of a job go out in one run (3); 1-bit pages are
  mirrored for the printhead (2); sheet-sized pages (Windows sends A4) are
  trimmed, rotated by `SUPVAN_ROTATE` and fitted onto the roll (1); a page
  can carry density strips — that is the darkness test (4).
- **Interruptions.** After an opened lid, a jam or an empty roll the job is
  held and retried; the retry skips the labels that came out, counted by the
  highest label count the printer reported during the run, because opening
  the lid resets its counter to 0 (5, 7). After a lid or jam it starts with a
  blank label that pushes the spoiled one out (`SUPVAN_RESUME_FEED`; the
  printer has no feed command — `PAPER_SKIP` is ignored, tested). An
  overheated head is waited out for up to 3 min (5). Cancel stops a run at
  the next block (8); a client can leave labels out of a running job, which
  then continues like after an opened lid (12).
- **Limits** (6): page headers checked before anything is allocated (1/8/24
  bpp, ≤ 8000 × 16000 dots, ≤ 40 M pixels), copies ≤ 999, labels per job ≤
  `SUPVAN_MAX_LABELS`, JPEGs ≤ 12000 px per side, at most 32 unfinished jobs,
  jobs take turns on the printer, 2 MB per IPP request.
- **Info server on `127.0.0.1:8632`** (loopback only; `SUPVAN_INFO_PORT`):
  `GET /status.json` — roll (size, gap, labels left, product number, tag ID),
  status flags, firmware (9; there is no battery percentage, only low/USB
  flags); `GET /log.json?after=SEQ` — the last 1000 log lines at `info` and
  up, whatever `RUST_LOG` is (10); `GET /job.json?id=N` — how far a job got,
  updated when a run ends or stops (11); `POST /job/skip?id=N&from=A&count=C`
  — leave labels out of a job (12).
- **Network** (14): with `SUPVAN_HOST` on a loopback address the printer isn't
  announced on the network.
- **Several printers** (16): supvan-cups already serves every printer it
  finds, each at its own `/ipp/print/<name>`; `SUPVAN_IGNORE` keeps chosen
  ones out.
- **Testing** (9, 13, 15): `SUPVAN_MOCK=1` simulates a printer, including a roll
  (`SUPVAN_MOCK_REMAINING`), battery flags (`SUPVAN_MOCK_BATTERY=low|usb`)
  and run time (`SUPVAN_MOCK_DELAY_MS`); `SUPVAN_MOCK_PRINTERS` /
  `SUPVAN_MOCK_ROLLS` simulate several printers with their rolls.

Useful log lines (`RUST_LOG=info`):

```
raster page 0: 320x240, 1bpp, Black, invert=false, label=320x240 dots, fit=false, rotate=0
raster page 0: density bands (rows, density) [(16, 8), (44, 4), …]
darkness 53 from the raster header
KsJob::flush: 5 label(s) from 5 page(s) in one run
run interrupted: 2 of 5 label(s) printed (counter started at Some(0), highest progress 2, now Some(0); 5 fully sent)
job 7: resuming — 2 label(s) already printed, skipping them
job 7: the last attempt stopped mid-label — starting with a blank label
KsJob::flush: 3 label(s) from 5 page(s) in one run, after a blank lead-in label
run canceled before label 4 of 5
job 2: leaving out labels 5..6 — interrupting the run
run stopped to leave labels out — 3 label(s) were out, continuing from label 4
printhead too hot while waiting for printing to finish — waiting for it to cool
raster page 0: 8000x16000 dots is more than 40000000 pixels
```

## Updating supvan-cups (git)

`/opt/supvan-cups` is upstream plus our twenty-seven commits.

```bash
cd /opt/supvan-cups
git status                 # must be clean
git log --oneline -27      # our twenty-seven commits on top of upstream
git fetch origin
git rebase origin/master   # replays our commits onto the new upstream
make build
systemctl stop supvan-printer-app && make install && systemctl start supvan-printer-app
```

On a rebase **conflict**: `git rebase --abort` returns to the working state;
resolve with an agent or by hand. If upstream adopts one of the fixes, rebuild
the branch without it: `git reset --hard origin/master`, then `git am` only
the patches still needed.

**New patches from a Stickerbox update**: `install.sh` applies only the
patches that aren't in yet, then builds and installs (see [Installing and
updating](#installing-and-updating)). By hand:

```bash
cd /opt/supvan-cups
git am <package>/patches/00NN-*.patch     # each new one, in order
make build && systemctl stop supvan-printer-app && make install && systemctl start supvan-printer-app
```

"Patch does not apply" / "already exists": `git am --abort`, then compare
`git log --oneline -26` with the `patches/` folder — that patch is probably
already in.

From scratch: `install.sh` on a fresh server, or by hand: clone upstream,
`git checkout -b stickerbox 908430b`, `git am patches/*.patch`, build.

## Stickerbox

### Files

| Path (package → installed) | What |
|---|---|
| `app/stickerbox.py` → `/opt/stickerbox/app/` | Flask app: API, uploads, templates, settings, docs |
| `app/guard.py` | Input validation: typed checks, template sanitising, Host check (see [Security](#security)) |
| `app/printqueue.py` | The print queue and its worker thread (see [Print queue](#print-queue)) |
| `app/eventlog.py` | Stickerbox's own log (queue, settings, uploads, templates, refusals, errors) |
| `app/raster.py` | Geometry, fitting, black/white, test patterns, PWG encoder |
| `app/ipp.py` | Minimal IPP client (Get-Printer-Attributes, Print-Job, Get-Job-Attributes, Cancel-Job) |
| `app/static/` | UI: `index.html`, `theme.js`, `app.css`, `app.js`, `vendor/qrcode.js` (MIT) |
| `app/docs/*.md` | This documentation (the **?** button) |
| `systemd/` | Units and the supvan-cups settings template |
| `avahi/stickerbox.service` | mDNS web-service announcement |
| `patches/` | supvan-cups patches |
| `install.sh` | Installer and updater (see [Installing and updating](#installing-and-updating)) |
| `VERSION` → `/opt/stickerbox/VERSION` | Package version; the installer compares it with the installed one |
| `app/auth.py` | Keys, sessions, password, failed-attempt limits ([Access](#access-login-and-keys)) |
| `tools/stickerbox-admin` → `/usr/local/sbin/stickerbox-admin` | Access from the terminal (also headless) |
| `tools/memreport.py` → `/opt/stickerbox/tools/` | Read-only memory report for the VM (see [Memory](#memory)) |
| `tests/` | Attack/fuzz suites for both services, queue scenarios (see [Testing](#development-and-testing)) |

### Runtime

- Service `stickerbox`: throwaway user (`DynamicUser=yes`), only
  `CAP_NET_BIND_SERVICE` (port 80), full sandbox (see [Security](#security));
  web server waitress (6 threads, 60 connections, 60 s idle timeout).
- Data in `/var/lib/stickerbox` (systemd `StateDirectory`):
  `settings.json` (`sizes`, `rotation`, `darkness`, `queue_mode`, `run_labels`),
  `templates/<id>.json`, `uploads/<id>/` (kept 24 h), `queue/` (print queue:
  `state.json` + one folder per print with its documents and label pictures;
  `damaged/` holds the last 20 entries that couldn't be read),
  `printers.json` (friendly names, roll sizes confirmed by hand), `events.log` (Stickerbox's log as JSON lines,
  cut back to the last 1000 when over 1 MB), `rolls.json` (highest label count seen per roll
  tag ID, the "full" mark of the labels-left bar; 50 rolls kept),
  `auth.json` + `auth.lock` (access). Stickerbox
   logs "Roll in the printer" / "Roll changed" when the tag ID differs
  from the last one it saw.
- Debian packages: `python3-flask python3-pil python3-waitress python3-markdown
  poppler-utils fonts-dejavu-core fonts-dejavu-extra avahi-daemon`.

Optional `/etc/default/stickerbox`: `STICKERBOX_HEADLESS` (`1` = API only,
no web interface; see [Installing and updating](#installing-and-updating)),
`STICKERBOX_PORT` (80),
`STICKERBOX_HOST`, `STICKERBOX_SUPVAN_URL` (`http://localhost:8631`),
`STICKERBOX_PRINTER_URI` (one fixed printer; else the printers are read from
the supvan-cups index page every 30 s), `STICKERBOX_STATE`, `STICKERBOX_ALLOWED_HOSTS` (extra host
names to answer to, comma-separated — see [Security](#security)),
`STICKERBOX_SUPVAN_INFO_URL` (default
`http://127.0.0.1:8632/status.json`), `STICKERBOX_SUPVAN_LOG_URL` (default:
`log.json` next to it). Settings still named `LABELWERK_*` or
`LABELSTUDIO_*` (the project's earlier names) are read too.

### From design to printer

- **Sizes**: a `W×H` mm label is `W·8 × H·8` dots (203 dpi). For printing,
  the design is turned by the size's calibrated rotation and cropped to the
  384-dot printhead; a rotation is only allowed if the side across the head
  is ≤ 50 mm.
- **Designs** are drawn by the browser (1 px per dot, black/white) and sent
  as PNGs, one per `{N}` value. **PDFs** are rendered by `pdftoppm` at 203
  dpi; pages within ±1.5 mm of the label size print 1:1, others open the fit
  dialog (fit, trim and fit, actual size; *Sharp* = threshold, *Photo* =
  dithering).
- **Darkness** (1–15, none = printer default 8) goes with every page in the
  PWG header (`cupsCompression`, the CUPS label-driver convention). The
  darkness test is one label with 5–7 strips two levels apart, centred on
  the current level (patch 4).
- Every print becomes PWG documents of ≤ 1.9 MB (supvan-cups takes 2 MB per
  request) and **one** queue entry; several files of one batch print as one
  continuous run.

## Print queue

`app/printqueue.py`. Every print from Stickerbox goes into the queue; one
worker thread hands prints to supvan-cups, one job per printer at a time
(see [Several printers](#several-printers) for which printer takes which), so
everything not yet handed over can still be reordered, cancelled or paused.

- **Joined runs.** Prints queued right behind the front go out in the same
  printer job, as one continuous run, when they can share it: same size, same
  darkness, one part each, not test prints, ≤ 50 prints and ≤ 1.9 MB
  together. Joining stops at the first that can't join; the order never
  changes. Each keeps its own queue entry.
- **Cancelling one print of a joined run.** Stickerbox first checks the
  job: if the run already finished, the print is marked printed. Otherwise
  supvan-cups leaves exactly its labels out (`/job/skip`, patch 12): the run
  stops like for an opened lid and continues with the others after a blank
  label. If the run ended just as the cancel arrived, supvan-cups answers with
  how many labels came out (patch 17) and the print is marked printed or
  "1 of its 2 labels had already printed". Otherwise a few seconds later
  Stickerbox reads where the run stopped (`/job.json`) and corrects the entry
  the same way.
- **Cancelling a print with its own job**: removed if waiting, else
  Cancel-Job (the run stops at the next block, patch 8); a job that had
  already completed is marked printed.
- **A cancel is refused rather than guessed.** When supvan-cups doesn't
  answer, the entry stays as it is and the cancel says so (503) — showing
  "Cancelled" for a print that may still come out would print it twice on
  Retry. The request may still reach supvan-cups once it answers again (a
  frozen process's system keeps it); the entry then follows what supvan-cups
  did, printed or cancelled. A print
  whose run is being handed over right then shows "Cancelling…" and is
  cancelled the moment the hand-over is done.
- **Pause**: what is printing finishes, nothing new starts.
- **Printer not ready** (off, lid open, no roll, jam, head cooling): nothing is
  handed over; prints collect and go out together once it's ready — up to
  ~30 s after switching it on (supvan-cups polls every 30 s). An interrupted
  run is held and resumed by supvan-cups (patches 5, 7). **Printer server
  down**: prints wait, retried every 5 s.
- **Printer server restarted** (update, adding or removing a printer, crash):
  its job numbers start at 1 again. Every job sent remembers supvan-cups' boot
  id (from `/job.json`, patch 17); when it changes, those prints are marked
  *interrupted* — never taken for a new job that got their old number. A job
  of another owner under that number has the same effect.
- **States**: `queued` → `printing` / `waiting` → `done`, or `failed`,
  `canceled`, `interrupted`. The last three can be **retried** (at the end of
  the queue): labels known to have printed — from supvan-cups' count after a
  failure or a cancel — are not sent again; after a restart that count is
  gone, so labels that came out before may print again. Finished prints can
  be **printed again** (as few jobs as possible, even if the shared queue
  split them).
- **Pictures**: the first 12 different labels of a print are kept as 1-bit
  PNGs — exactly the dots that print; Cancel shows them before asking.
- **Persistence**: `queue/<id>/` with `item.json`, `part-N.pwg`,
  `preview-N.png`, flushed to disk (fsync) before they count; prints, order
  and pause survive restarts and power cuts. Entries are checked field by
  field at start; a damaged one is moved to `queue/damaged/` and logged.
- **Other computers**: prints sent straight to supvan-cups (print dialog,
  deprecated) aren't in the queue; the Queue tab lists them with a Cancel button.
- **Darkness** is fixed when a print is queued (one setting for all printers).

### Limits and guards

All in `stickerbox.py` unless noted; [Security](#security) explains why.

| Limit | Value | Where |
|---|---|---|
| Request body | 80 MB | `MAX_REQUEST_MB` (a 300-label print of dithered 50×80 labels fits) |
| One uploaded file | 25 MB | `MAX_UPLOAD_MB` |
| Upload formats | PDF, PNG, JPEG, GIF, WebP, BMP (no EPS/TIFF/…) | `api_upload` |
| PDF pages used | first 100 (`total_pages` tells the UI) | `MAX_PDF_PAGES` |
| PDF page size | longest side ≤ 1000 mm, area ≤ 600 000 mm² (≈ A1) each, ≤ 6.5 m² together (≈ 100 A4) — every page box (Media/Crop/Bleed/Trim/Art) checked with `pdfinfo -box` before rendering; the crop box is rendered | `MAX_PAGE_MM`, `MAX_PAGE_AREA_MM2`, `MAX_TOTAL_AREA_MM2` |
| PDF tools | 1 GB address space (below the service's `MemoryMax`), 120 s CPU, 256 MB per output file (`prlimit`); one PDF renders at a time | `PDF_LIMITS`, `_PDF_RENDER` |
| Image size | 25 MP, checked before decoding | `Image.MAX_IMAGE_PIXELS` |
| Label PNG from the browser | PNG only, ≤ 4 MB, ≤ 2× the label size, checked before decoding | `decode_png` |
| Labels per print | 300, counted before any image is decoded | `MAX_LABELS_PER_JOB` |
| Files per batch | 50 | `MAX_BATCH_FILES` |
| IPP request | ≤ 1.9 MB, else split into several parts | `IPP_PART_BYTES` |
| Print queue | 100 unfinished prints, 600 MB stored; finished kept 24 h / 50 | `printqueue.py` |
| Queue pictures | 12 per print, PNG only, ≤ 64 KB each | `MAX_PREVIEWS`, `MAX_PREVIEW_BYTES` |
| Uploads kept | 24 h, at most 300, at most 1.5 GB | `UPLOAD_TTL_S`, `MAX_UPLOADS_KEPT`, `MAX_UPLOAD_STORE_MB` |
| Free disk | uploads and template saves refused below 300 MB free (507) | `MIN_FREE_MB` |
| Templates | 500; ≤ 200 elements, ≤ 12 MB each | `MAX_TEMPLATES`, `guard.py` |
| Template file (export / import) | ≤ 32 MB, ≤ 500 templates; names without direction-override characters | `MAX_TEMPLATE_FILE_MB`, `template_name` |
| Label sizes in settings | 12 | `MAX_SIZES` |
| Label size | one side ≤ 50 mm (across the head), other ≤ 120 mm | `MAX_ACROSS_MM`, `MAX_FEED_MM` |

Unexpected server errors come back as JSON `{"error": …}` (500) and are logged
(`journalctl -u stickerbox`). A 500 is a bug: malformed input must give 4xx.

## Several printers

**Untested with real hardware:** only one printer has been used so far; the
behaviour below is covered by the test suite against simulated printers
(patch 15).

supvan-cups finds and pairs every Supvan printer in range when it starts and
offers each as its own printer (`/ipp/print/<name>` — also for the Windows
print dialog). With one printer nothing below is visible or changes anything.

- **Adding** one: switch it on near the server, `stickerbox-admin printer add`
  (or `install.sh --add-printer`): restarts the printer server, which finds
  it. **Removing**: `stickerbox-admin printer remove <name>` puts it on the
  ignore list (`SUPVAN_IGNORE`, patch 16) and restarts the printer server;
  `printer add <name>` takes it back. A restart interrupts a running print
  (it shows as interrupted; Retry sends it again). `printer rename <name>
  "Office"` sets the name Stickerbox shows (`printers.json` in its data folder).
- **Queue mode** (Settings → Printers, shared by all devices):
  - *Per printer* (default): every print goes to the printer it names. The
    web app names the printer chosen at the top of the page, which each device
    remembers; a print without one (API) goes to the first printer. The
    printers print at the same time (one lock per printer, patch 18), each
    through its own prints in order.
  - *Shared*: a free printer takes the next print whose label size matches
    its **confirmed roll size**. Long prints are handed out in runs of up to
    *N* labels (setting: 1–50, or never split), so they spread over the free
    printers. A print that is printing on one printer comes after the prints
    still waiting, so a print added while a long one prints goes to another
    free printer instead of waiting until the long one is handed out.
    A print is split only when at least two printers have its roll — with one
    it goes whole (every run is a job of its own, with a short pause). Darkness
    tests stay on the printer they test.
- **Confirmed roll size**: the size the roll tag reports, else a size
  confirmed by hand in Settings → Printers. supvan-cups forgets a roll it read
  when it sees the lid open or the roll out (patch 20), until it reads one
  again. A printer with neither gets **no**
  shared-queue prints; prints with no matching printer wait and say which
  printer to confirm. A size confirmed by hand is **forgotten** (logged) as
  soon as supvan-cups reports the lid open, the roll empty or missing, or the
  printer off — a new roll may be in. supvan-cups checks the printer every
  ~30 s (`IPP_PRINTER_APP_POLL_SECS`): a lid opened and closed between two
  checks goes unnoticed, so after changing an untagged roll, check the size
  in Settings. In per-printer mode a size that doesn't match (or isn't known)
  only brings up a question before printing.
- **Warnings before printing** (roll size, labels left) use the chosen
  printer — in the shared queue, the printers whose roll matches.

## Rules that must hold

- Label-sized pages are never fitted, rotated or inverted by supvan-cups;
  only sheet-sized ones are (patch 1). Stickerbox relies on this.
- Every page reaching the printhead is mirrored exactly once (patch 2).
- Stickerbox never rescales an upload without asking.
- Stickerbox sends PWG `black_1` with 1 = ink; never JPEG.
- Darkness travels in `cupsCompression` (0 = default); strips in VendorData.
- Settings are either **shared** (server: sizes, rotation, darkness, queue
  mode, printer names and confirmed roll sizes, templates) or **per device**
  (browser `localStorage`: theme, batch default, snap, chosen printer, current
  design) — never mixed.
- The shared queue never sends a print to a printer whose roll size isn't
  confirmed (reported by the roll, or confirmed by hand since the roll could
  last have changed).
- Every value from a request goes through `guard.py` (or an equivalent check)
  before use; sizes are checked before anything is decoded or allocated. New
  endpoints follow the same pattern — see [Security](#security).
- No inline scripts in the page (the Content-Security-Policy forbids them);
  user-supplied text reaches the DOM only via `textContent`.

## Access (login and keys)

Every API request (`/api/…`, `/docs/…`) needs a credential (`auth.py`); the
page, its icons and fonts are public so the login screen can load.

| Credential | Who | How it's obtained |
|---|---|---|
| Key — `Authorization: Bearer sb_…` | Programs (Home Assistant, scripts) | Settings → Access → *New key*, or `stickerbox-admin key create NAME`; shown once |
| Session cookie `sb_session` | Browsers | Login with the password (*login on*), or just opening the app (*login off*: an "open" session, allowed by the **passwordless-access key** that install.sh enrolls — nobody sends this key itself; it only switches passwordless access on, and its row in Settings → Access says whether it's in use) |

- **Login on/off** is a setting in `auth.json`, changed only in the terminal
  (`stickerbox-admin login on|off`, `install.sh --login`) — never from the
  web, so a visitor can't switch it. Switching it on ends all open sessions;
  so does revoking the passwordless-access key. **Headless**: keys only, no sessions or logins.
- **Keys made while the login is off** can come from any device on the
  network, so they are marked (`without_login` in `auth.json`; shown in
  Settings → Access and `stickerbox-admin key list`). Switching the login on
  revokes them: `stickerbox-admin login on` and `install.sh` list them and ask
  first (Enter = revoke; `--keep-keys` keeps them as ordinary keys; without a
  terminal, and with `install.sh --yes`, they are revoked).
- **Before the first decision** the app is closed: `stickerbox-admin setup`
  without a password leaves the login on with no password, so nobody gets in
  while the installer asks about the login. Login on without a password (e.g.
  after switching from headless to the web interface) is offered a password
  by `install.sh`.
- **Keys** can use everything except access management: creating/revoking
  keys, the device list and the password need a browser session (a key that
  leaks, e.g. from a backup, can't make more keys). The passwordless-access key can only be
  changed in the terminal. Requests with a key needn't carry
  `X-Stickerbox` (browsers never send an `Authorization` header on their
  own, so there's no cross-site risk); session requests must.
- **Storage** (`/var/lib/stickerbox/auth.json`, mode 600, owned by the
  service): keys and session tokens only as SHA-256, the password as scrypt
  (n=2^14, r=8). Written atomically under `auth.lock`; the running service
  notices changes by the terminal tool at once. A damaged or missing file
  locks everything (fail closed) — `stickerbox-admin setup` repairs it.
- **Sessions** last 400 days from the last use (cookie `HttpOnly`,
  `SameSite=Strict`, `Secure` over HTTPS); the password change signs every
  other device out; logout deletes the session on the server. At most 200
  sessions and 50 keys.
- **Brute force**: 10 failed attempts (wrong password, invalid key) per
  address within 10 minutes block that address for the rest of the window;
  IPv6 addresses count per /64 (a device can pick any address in it). Past
  50 failures server-wide within 10 minutes, new logins are slowed to one
  attempt every 2 seconds for the whole server (not blocked, so one device
  with many addresses can't lock everyone out) — logged-in devices and valid
  keys are never held up. At most two password checks run at
  once (scrypt is deliberately slow). A stale cookie is only cleared, not
  counted.
- **Log**: logins, wrong passwords, invalid keys, keys created/revoked,
  devices signed out — never a password or key (only a key's first 4
  characters).

`stickerbox-admin` (root, `/usr/local/sbin`): `status`, `login on|off`,
`password [--generate]`, `key list|create NAME|revoke ID|NAME|app`,
`devices [--sign-out]`, `setup` (what install.sh runs). Forgot the password:
`stickerbox-admin password`.

| Endpoint | Body | Needs | Returns |
|---|---|---|---|
| `GET /api/auth/status` | — | nothing | `{login, headless, configured, password_set, logged_in, via, session, key}` |
| `POST /api/auth/login` | `{password}` (login off: `{}`) | nothing | status + cookie; 401 wrong password, 429 blocked |
| `POST /api/auth/logout` | — | session | `{ok}` |
| `GET /api/auth/sessions` · `DELETE /api/auth/sessions/<id>` · `POST /api/auth/sessions/end-others` | — | session | devices |
| `GET /api/auth/keys` · `POST /api/auth/keys {name}` · `DELETE /api/auth/keys/<id>` | — | session | keys (`POST`: `{key, entry}`, the key shown once) |
| `POST /api/auth/password` | `{current, new}` | login session | `{ok}` |

## HTTP API

JSON; errors are `{"error": "…"}` with 400 (malformed input), 401 (no or
invalid credential — see [Access](#access-login-and-keys)), 403 (missing app
header, or a key managing access), 404, 413 (too large), 421 (unknown host
name, plain text), 429 (blocked after failed attempts), 507 (disk full), 502
(printer server) or 500 (bug). Every request needs a key or a session;
non-GET requests with a session also need the header `X-Stickerbox: 1`. Print endpoints return `queued` (the new [queue
entry](#print-queue), as `GET /api/queue/<id>` gives it) and `labels`.

| Method & path | Body / query | Returns |
|---|---|---|
| `GET /api/status` | `?printer=<name>` (default: the first) | That printer: `online, state, reasons[], attention[], accepting, loaded, model, printer, label, details`; plus `server, headless, sizes[], rotation{}, allowed_rotations{}, queue{pending, labels, paused}, printers[]` (every printer as in `/api/printers`), `queue_mode, run_labels, shared` (`error` if unreachable). `details` (null without patch 9): `remaining, roll_max, roll{width_mm, height_mm, gap_mm, product, type, tag_id, tag_code}, battery (ok\|low\|usb), flags{…}, regs, unknown_bits, name, firmware, version, online, parked, updated`; `parked` = reached through Home Assistant and not linked right now, so everything is as of `updated`, `online` too |
| `GET /api/settings` | — | `sizes, rotation, allowed_rotations, canvas, darkness, default_darkness, queue_mode, run_labels, max_run` |
| `PUT /api/settings` | `{sizes?, rotation?: {"40x30": 90}, darkness?: 1–15 \| null, queue_mode?: printer\|shared, run_labels?: 0–50}` | as GET |
| `GET /api/printers` | — | `{printers: [{name, label, online, attention, state, loaded, details, reported_size, manual_size, size, size_source (roll\|manual\|null), wait}]}` |
| `PUT /api/printers/<name>/roll` | `{size: "40x30" \| null}` | confirm (or clear) the roll size of a printer whose roll doesn't report it; 409 if it does |
| `GET /api/geometry/<size>` | `?rotation=` | `width, height, rotation, allowed_rotations, margin, margin_sides` |
| `POST /api/test-print` | `{size, rotation, printer?}` | `{queued, labels}` |
| `POST /api/darkness-test` | `{size, printer?}` | `{queued, labels, levels, center}` |
| `POST /api/print` | `{size, name, labels: [{png, copies}], printer?}` | `{queued, labels}` |
| `POST /api/uploads` | multipart `file`, `size` | upload description |
| `GET /api/uploads/<id>` | `?size=` | upload description |
| `GET /api/uploads/<id>/pages/<n>.png` | `?size&mode&rotate&render` (`mode=original` = raw) | 1-bit preview |
| `POST /api/uploads/<id>/print` | `{size, render, mode, rotate, copies[], pages?: [{mode, rotate}]}` | `{queued, labels}` |
| `POST /api/batch/print` | `{size, render, items: [{id, copies[], pages?: [{mode, rotate}]}]}` — files in print order | `{queued, labels, files}` |
| `GET /api/queue` | — | `{paused, pending[], finished[], others[], server}` — `others` = jobs from other computers |
| `GET /api/queue/<id>` | — | `{id, name, size, source, labels, labels_done, state, message, parts, parts_done, part, printer, pinned, on[], ahead, together, previews, created, finished, can_cancel, can_move, can_retry, can_reprint, can_remove}` — `on`: the printers it is printing on |
| `GET /api/queue/<id>/preview/<n>` | — | picture `n` (1…`previews`) of a print, 1-bit PNG |
| `POST /api/queue/<id>/cancel` · `/retry` · `/reprint` | — | the entry (`reprint`: the new entry) |
| `POST /api/queue/<id>/move` | `{where: up\|down\|top\|bottom}` | the entry (queued prints only) |
| `DELETE /api/queue/<id>` | — | `{ok}` (finished prints only) |
| `POST /api/queue-clear` · `PUT /api/queue-paused` | — · `{paused: bool}` | `{removed}` · counts |
| `GET /api/log` | query `app_after`, `printer_after`, `printer_boot` (last seq / boot the caller has) | `{app: {lines, last}, printer: {available, lines, last, boot, restarted?, error?}}` — lines `{seq, time, level, topic, message}` |
| `GET /api/jobs/<id>` · `POST /api/jobs/<id>/cancel` | — | supvan-cups job by IPP id: `{state, reasons, message}` · `{ok}` (used for other computers' jobs) |
| `GET/POST /api/templates`, `GET/DELETE /api/templates/<id>` | `{id?, name, size, elements, thumbnail}` | list / template |
| `GET /api/templates/export` | `?ids=a,b` (default: all) | file `{format: "stickerbox-templates", version: 1, app, exported, templates: [{name, size, elements, thumbnail, updated}]}` — no ids; at most 32 MB |
| `POST /api/templates/import` | `{data: <export file>, check?: true, conflict?: keep\|replace\|skip}` | `{new[], conflicts[], same[], invalid[], invalid_count, imported, replaced, checked}` — `check` (or name clashes without `conflict`) changes nothing. Every template is checked like a saved one; unusable ones are left out and listed, identical ones skipped, a newer `version` refused |
| `GET /api/docs[/<id>]`, `GET /docs/<id>.md` | — | docs |
| `GET /fonts/<file>` | — | DejaVu fonts from the system |

`printer` (optional, every print endpoint): the printer's name in per-printer
mode; unknown names are refused (404). In the shared queue only test prints
keep it.

Upload description: `{id, name, kind, size, all_match, pages: [{n, width_mm,
height_mm, width_px, height_px, matches, turned}]}`.

## Browser side

`app/static/app.js`, plain JavaScript, no build step; coordinates in dots,
the UI shows mm.

- **Templates**: elements share `id, type, x, y, w, h`; `text` (`text, font,
  size, bold, italic, align, valign, shrink, rot`), `qr` (`data`), `image`
  (`src` as PNG data URL, `render`, `keepAspect`, `rot`), `rect` (`stroke,
  fill, radius, line`). The server keeps only known fields (`guard._FIELDS`)
  — **a new element field must be added there too**, or it's dropped on save.
- **Counters**: `{N}`, `{N:3}` (zero-padded).
- **Rendering**: fonts come from the server (DejaVu) so every device renders
  the same; antialiased drawing thresholded at 128.
- **Per device** (`localStorage`): theme, render mode, snapping, the current
  design (autosave), the open tab.
- **Docs links** never navigate the page (phones close a dialog when the URL
  changes): `#section` scrolls, `<doc>.md` switches the tab, others open a
  new tab.
- **Icons**: `icon.svg` is the source; the PNGs (`favicon.ico`,
  `icon-32/192/512.png`, `apple-touch-icon.png`, `icon-maskable-512.png`)
  are rendered from it with `rsvg-convert` — home screens need them. After
  changing the logo, re-render all and raise the `?v=` number on the
  `apple-touch-icon` and manifest links (iOS caches icons per URL).

## Memory

Stickerbox uses about 45 MB, supvan-cups about 10 MB; 512 MB of RAM is enough
to run (the one-time build wants more — the installer adds a temporary swap
file). Both units set `MALLOC_ARENA_MAX=2` and `MALLOC_MMAP_THRESHOLD_=131072`,
and Stickerbox calls `malloc_trim` after work, so memory goes back down after a
big batch.

`python3 /opt/stickerbox/tools/memreport.py` (reads only) shows where memory
goes. A hypervisor often shows a VM using far more than it does: file cache
(handed back on demand), what the compiler used during a build, and — without
memory ballooning — memory the guest freed long ago.

## Security

The server is meant for a home or office network. The goal: nothing a device
on that network — or a web page someone opens — sends can crash either
service, exhaust the machine, run code, or read or change files. Every claim
below is covered by the attack suites in `tests/`.

### Who can reach what

| Port | Service | Reachable by |
|---|---|---|
| TCP 80 | Stickerbox | The page: anyone on the LAN; the API: only with the password (browser) or a key — or, with login off, any browser on the LAN |
| TCP 8631 | supvan-cups (IPP) | `--printing local` (default for new installs): this machine only; `--printing network`: IPP clients on the LAN, no login — print dialogs (deprecated); web pages can't use it through a browser (patch 21) |
| UDP 5353 | mDNS (Avahi, supvan-cups) | LAN only (link-local multicast) |
| TCP 8632 | supvan-cups printer details, log lines, job progress; leave labels out of a job; the Home Assistant bridge settings (`/ha-bridge`, only with the installer's secret) | **This machine only** (bound to 127.0.0.1) |
| Outgoing, TCP 8123 | supvan-cups → Home Assistant (only when printing through Home Assistant) | Nothing listens: supvan-cups connects out to the integration's printer bridge with the bridge key |

Port 8631 has no login of its own: with `--printing network`, any IPP
client on the LAN can print, check, list and cancel jobs. New installs use
`--printing local`, so only this machine (Stickerbox) reaches it. Its one
setting-changing page, the media form (writes a label size onto blank RFID
tags), is off unless `SUPVAN_MEDIA_FORM=1`. Don't forward these ports to the
internet.

### Protections in Stickerbox

- **Login and keys**: see [Access](#access-login-and-keys) — every API call
  needs a credential; brute force is blocked; a damaged credential store
  fails closed.
- **Cross-site requests**: non-GET `/api/` calls need `X-Stickerbox: 1`
  (403 otherwise). Other sites can't send it without a CORS preflight, which
  is never approved — so a web page can't make a visitor's browser print or
  change settings.
- **DNS rebinding** (`guard.host_allowed`): a hostile page can point its own
  domain at this server and then talk to it as "same origin" (custom headers
  included). Such requests carry the attacker's domain in `Host`, so only
  names nobody can register publicly are served: IP addresses, single-label
  names, `.local`, `.lan`, `.home.arpa`, `.internal`, `.localdomain`, the
  machine's own host name, and `STICKERBOX_ALLOWED_HOSTS` — everything else
  gets **421**. Reaching the app under another DNS name (e.g. a router's
  `labels.fritz.box`) needs that name in `STICKERBOX_ALLOWED_HOSTS`
  (`/etc/default/stickerbox`, then restart).
- **Response headers**: strict Content-Security-Policy (scripts only from the
  app itself, no inline scripts, no framing, no plugins), `X-Frame-Options:
  DENY`, `nosniff`, `Referrer-Policy: no-referrer`.
- **Typed input**: every field is checked for type and range (`guard.whole`,
  `number`, `text`, `items`, `mapping`); malformed input is a 400 with a
  readable message, never a 500. Names lose control characters and are cut to
  length; uploaded file names are reduced to their base name.
- **Images**: label PNGs and uploads are size-checked from the header
  **before** decoding (a 1 KB PNG can claim 60 000 × 60 000 pixels). Only
  plain bitmap formats are opened — Pillow could otherwise open EPS, which runs
  Ghostscript.
- **PDFs**: every page box is checked with `pdfinfo` before rendering, and
  exactly the checked box is rendered (a page can claim a small crop box over
  a huge media box); `pdfinfo` and `pdftoppm` run under `prlimit` (1 GB
  address space — below the unit's memory limit, so a runaway render fails on
  its own instead of taking the service down — CPU time, output size), with
  time limits, one render at a time. A PDF that exploits a poppler bug is
  still confined by the sandbox.
- **Templates**: only known element types and fields are stored, numbers
  bounded, image `src` must be inline PNG/JPEG/GIF/WebP data (an outside URL
  would leak each view to that site and block printing). Stored templates are
  re-checked when loaded.
- **Disk and memory**: upload store capped by age, count and size; free-space
  floor; label counts checked before any decoding; prints over 1.9 MB split.
- **Deeply nested JSON** (`[[[[…`) in a request or a state file is refused
  like any other malformed input (Python's parser raises `RecursionError`,
  which is caught everywhere JSON is read).
- **Queue pictures** are served only by queue id and picture number
  (`/api/queue/<32 hex>/preview/<n>`, n within the stored count); stored
  files are checked to be PNGs.
- **Log**: readable by whoever may use the app; shows print, file and
  template names, logins and failed attempts — never file contents,
  passwords or keys.
- **Damaged state**: `settings.json`, template and upload files that are
  corrupt or hand-edited fall back to defaults field by field or give a clear
  error; they can't take the app down. A damaged field in `auth.json` drops
  only its entry; a file that can't be read at all is kept as
  `auth.json.damaged-<time>` rather than overwritten. Damaged queue entries
  are set aside in `queue/damaged/`.
- **Login page**: malformed requests count as failed attempts (same limit as
  wrong passwords), so they can't flood the log.
- **The root tool** (`stickerbox-admin`, also run by `install.sh`): the data
  folder belongs to the web app's service user. The tool enters it as root,
  then gives up root and works as that user; files are written through new
  temp files that refuse links. So a link planted there by a compromised web
  app (e.g. `auth.lock` → `/etc/shadow`) gets only the service user's rights.

### Protections in supvan-cups (patches 5–20)

- Page headers validated before allocation; copies, labels per job, JPEG size
  and memory bounded; 2 MB per IPP request (framework).
- **Port 8631 against web pages** (patch 21, `guard.rs`): the `Host` must be
  a local name (as for Stickerbox; `SUPVAN_ALLOWED_HOSTS` adds more), else
  421; IPP requests must be `application/ipp` — a type browsers can't send to
  another site without a CORS preflight, which is never approved — else 415;
  a request with a foreign `Origin` gets 403; the media form is off by
  default and, when on, accepts posts only from its own page.
- One job at a time per printer; at most 32 unfinished jobs.
- The details endpoint listens on 127.0.0.1 only and answers exactly `GET
  /status.json`, `/log.json`, `/job.json` and `POST /job/skip` —
  everything else is a 404; requests that name a host other than a loopback
  name get a 403 (a web page in a browser on the server can't reach it under
  its own domain name); numbers are checked, skipped ranges are bounded; 64
  connections at a time, 2 s to send the request. Stickerbox checks every field and line it reads from it (types,
  ranges, lengths; tag IDs must be hex).
- Malformed IPP requests are rejected by the framework (HTTP 400).

### Sandboxes (systemd)

| | Stickerbox | supvan-cups |
|---|---|---|
| User | throwaway (`DynamicUser`) | root (Bluetooth discovery needs raw HCI), capabilities limited to `CAP_NET_RAW CAP_NET_ADMIN CAP_NET_BIND_SERVICE` |
| File system | read-only except `/var/lib/stickerbox`; no `/home`, private `/tmp` | read-only except `/var/lib/supvan-printer-app`; no `/home`, private `/tmp` |
| Devices | none | all (needs Bluetooth/USB) |
| Network families | IP, Unix | IP, Unix, Netlink, Bluetooth |
| System calls | `@system-service` minus `@privileged` | `@system-service` |
| Also | no new privileges, no kernel tunables/modules/logs, no namespaces, no realtime, no SUID | same, plus no writable+executable memory |
| Limits | 1.5 GB memory, 64 tasks | 512 MB memory, 64 tasks |

`systemd-analyze security <unit>` rates them about 1.5 and 2.8 (0 = locked
down, 10 = unprotected). If supvan-cups doesn't start after an update with
"Operation not permitted" in the log, the sandbox blocks something that
machine needs: `install.sh` then offers a drop-in
(`/etc/systemd/system/supvan-printer-app.service.d/relax-sandbox.conf`) that
loosens it — only when asked interactively, never with `--yes`, after saying
plainly what it allows: nearly full root rights (no system-call filter, the
whole file system writable, `CAP_SYS_ADMIN`, `CAP_SYS_RAWIO`, `CAP_SETUID` …)
for a service that reads print jobs from the network. Better: read the log
and find what is blocked. Every later run lists the drop-in as a to-do.
Delete it to return to the full sandbox.

### Not covered (accepted)

- **Login off** (if chosen) and **port 8631 with `--printing network`**: anyone
  on the LAN can use the app, respectively print and cancel jobs with an IPP
  client.
- **Large requests before the login check** (accepted risk). The web server
  reads a request body (up to 80 MB) before Stickerbox can check the
  credential, and so do up to 60 connections at once. Someone on the network
  can use that to fill the service's memory or its `/tmp`; the worst case is
  that Stickerbox is unreachable for a moment and restarts (the queue is on
  disk and survives) — never access. A lower connection limit doesn't help:
  it would stop several devices from loading the app at once, and holding
  all connections open blocks the app whatever the number.
  Everyone who is logged in has the same rights (no separate users).
- **Flooding.** A LAN device can keep the printer busy or fill the job queue
  (bounded: 32 jobs, 2000 labels each, then refusals). The framework's job
  list itself is not pruned; it grows by a few hundred bytes per job until the
  service restarts (memory cap and `Restart=on-failure` bound it).
- **Bluetooth.** Anything in radio range could pair with or jam the printer.
- **supvan-cups' own install** (`make install`) adds a D-Bus policy file
  (`/etc/dbus-1/system.d/com.supvan.battery.conf`) for its battery service;
  Stickerbox doesn't use it.
- **Plain HTTP.** Traffic on the LAN is not encrypted: someone who can read
  your network traffic (e.g. on an open Wi-Fi) could see the password while
  you log in, or a session cookie. On a home network with WPA2/3 that takes a
  compromised device on it.

## Network names (Avahi, mDNS)

- `/etc/avahi/avahi-daemon.conf`: `[server] host-name=labels` (original in
  `.orig`); the OS hostname is unchanged.
- `/etc/avahi/services/stickerbox.service` announces `_http._tcp` on the port
  Stickerbox listens on (`STICKERBOX_PORT`, 80 by default).
- mDNS stays within one subnet; Android browsers often can't resolve `.local`.
- Check: `avahi-browse -rt _http._tcp`, `avahi-browse -rt _ipp._tcp`.

## Printing from computers

**Deprecated.** Printing from an operating system's print dialog still works
(tested with Windows) and stays covered by the tests, but it is no longer
needed: Stickerbox's upload (the **Batch print** tab, `POST /api/uploads`) does the
same with the queue, label previews, size checks and the login. It gets no
new features and may be removed in a later version. New installs leave it
off (`--printing local`); `--printing network` turns it on.

With `--printing network`, supvan-cups is an IPP Everywhere printer and
announces itself on the network. Each printer is at
`http://<vm>:8631/ipp/print/<name>`.

- **Windows** (tested): Settings → Printers → Add device, or "add by address"
  with the URL above. Driver: Microsoft IPP Class Driver. It offers only
  A4/Letter whatever the printer's sizes (a Windows limitation); patch 1 makes
  A4 usable (trim, fit, `SUPVAN_ROTATE`). Print at 100 %, margins none,
  headers and footers off.
- **macOS, Linux** (untested): usually found automatically (Bonjour /
  driverless CUPS); add it as an AirPrint / IPP Everywhere printer, or by the
  URL above. The same rules apply: label-sized pages print 1:1, sheet-sized
  ones are fitted.
- **Phones** (untested): iPhone/iPad (AirPrint) and Android (Default Print
  Service) may list it; the web app is the simpler way to print from a phone.

## Printing from scripts and Home Assistant

Programs use a key (Settings → Access → *New key*, or `stickerbox-admin key
create NAME`) and the [HTTP API](#http-api). The simplest call prints labels
that are already images at the label's resolution (8 dots per mm: 40 × 30 mm
= 320 × 240 pixels; the image is turned to black and white):

```bash
KEY=sb_…   # the key
IMG=$(base64 -w0 label.png)
curl -s -H "Authorization: Bearer $KEY" -H "X-Stickerbox: 1" -H "Content-Type: application/json" \
  -d "{\"size\": \"40x30\", \"name\": \"From a script\", \"labels\": [{\"png\": \"data:image/png;base64,$IMG\", \"copies\": 1}]}" \
  http://labels.local/api/print
```

A PDF goes through `POST /api/uploads` (multipart `file`, `size`) and then
`POST /api/uploads/<id>/print` with `{"size": "40x30", "render": "sharp",
"mode": "exact", "rotate": 0, "copies": [1]}`.

Home Assistant (`configuration.yaml`), with the key in `secrets.yaml`:

```yaml
rest_command:
  print_label:
    url: http://labels.local/api/print
    method: POST
    headers:
      Authorization: !secret stickerbox_key      # "Bearer sb_…"
      X-Stickerbox: "1"
    content_type: application/json
    payload: '{"size": "40x30", "name": "{{ name }}", "labels": [{"png": "{{ png }}", "copies": 1}]}'
```

`X-Stickerbox: 1` is only needed with login off, but does no harm. The
answer is `{"queued": {…its queue entry, with "id"…}, "labels": N}`;
`GET /api/queue` shows how it went. There is no "print this template with these values" call yet: the label has
to be made into an image first.

## Printing through Home Assistant's Bluetooth (experimental)

Home Assistant talks Bluetooth Low Energy through its own adapter or through
ESPHome Bluetooth proxies anywhere in the house. With the Stickerbox
integration installed in Home Assistant, supvan-cups can use that: the
printer then doesn't have to be in range of the Stickerbox machine, only of
a proxy. The T50 series speaks BLE as well as Classic Bluetooth (tested:
printing, runs of several labels, darkness test, lid opened mid-run).

How it fits together: supvan-cups connects out to Home Assistant, to the
integration's printer bridge (`/api/stickerbox/bridge`), and logs in with a
**bridge key** the integration made. The bridge knows three commands: list
the printers Home Assistant sees, open a link to one, write to it. Home
Assistant picks the adapter or proxy that hears the printer best. Everything
else (the print protocol, resuming, darkness) stays in supvan-cups.

**Connection slots.** A proxy has only a few connection slots, and every new
connection makes the printer beep. So a link is opened for a print (or the
first check at start, or Identify) and closed `SUPVAN_HA_IDLE` seconds (60)
after its last use. The 30-second status checks don't connect to such a
printer; they ask Home Assistant whether it still hears it (patch 27). Three
checks without it, and it counts as off; heard again, it's checked once over a
new link (one beep). Home Assistant takes some minutes to forget a printer
that went silent, so "off" shows up late. Its details (roll, labels left, battery) are read after every print and show
as last known in between (`"parked": true` in `status.json` and in the API's
`details`; the pages then say when the printer was last seen). A roll changed
while nothing prints shows up with the next print. `SUPVAN_HA_IDLE=0` keeps
the link open instead, like a local Bluetooth printer. A printer that was
off when the service started (so Home Assistant didn't list it) is found once
it's switched on: Home Assistant is asked every 10 s while no printer is
registered, every 5 minutes for further ones, over one connection kept for it.

**Setting it up.** The proxy that hears the printer must allow active
connections (ESPHome: `bluetooth_proxy: active: true`, the default).

1. In Stickerbox: Settings → Access → Keys for programs → create a key
   (e.g. "Home Assistant").
2. In Home Assistant: install the Stickerbox integration
   (<https://github.com/matsck/stickerbox-ha>, through HACS), then Settings →
   Devices & services → *Add integration* → Stickerbox. Enter Stickerbox's
   address and the key.
3. The next screen asks whether Stickerbox may print through Home
   Assistant's Bluetooth. Turn it on, check Home Assistant's address (as
   Stickerbox reaches it, `http://`), and choose *Only through Home
   Assistant*, or *Stickerbox's own Bluetooth first*. The integration hands
   Stickerbox the bridge key; supvan-cups restarts once to use it.

Or by hand: the integration's options → *Show the bridge key*, then in
Stickerbox Settings → Home Assistant → *Set up by hand*. Settings →
Home Assistant shows what is set up, whether it works (the last error, or
when it last connected), and turns it off.

The log shows `ha discover: found T0… through Home Assistant`, then `linked
to … through Home Assistant` and, a minute later, `releasing the link`.

`supvan-cli probe ha://A4:93:40:…` (with `SUPVAN_HA_URL` set in the shell)
checks the path by hand.

**Coming from `SUPVAN_TRANSPORT=ble`:** in BLE mode the Stickerbox machine's
Bluetooth holds the connection to the printer (BlueZ owns it, so it outlives
supvan-cups), and the printer takes only one connection. Before switching to
`ha`, let go of it and forget the printer on that machine:
`bluetoothctl disconnect A4:93:40:…` and `bluetoothctl remove A4:93:40:…`.

**When it's slow or labels need a retry.** A new link is left alone for
`SUPVAN_HA_SETTLE` seconds (5) before use. Writes or printer replies slower
than a second are logged (`ha: slow link …`, `ha: no reply …`), and every
link logs a summary when it closes (`ha: link to … closed: …`). In Home
Assistant, the Stickerbox integration logs writes slower than a second as
warnings (and every write and reply with debug logging on). Stalls of
10-20 s usually come from the proxy (weak Wi-Fi, an ESPHome device that
keeps losing its connection to Home Assistant) or from Home Assistant being
busy. A label the printer gave up on during such a stall is printed again
(patch 25).

**Security.**

- The bridge key opens the printer bridge and **nothing else** in Home
  Assistant: it is not a Home Assistant token, and the bridge endpoint knows
  only its three commands. Even those reach only Supvan printers (their
  address prefix or a printer name) and open links only on the printer
  services, so the key can't be used to write to other Bluetooth devices.
  Whoever holds it could reach label printers near your proxies.
- Wrong keys count as failed logins in Home Assistant (its "Login attempt
  failed" notification, and its IP ban if that is on).
- The integration's options replace the key (the old one stops working at
  once; Stickerbox gets the new one if the integration handed it over) or
  turn the bridge off (Stickerbox forgets the key, the bridge gets a new
  one).
- On the Stickerbox machine, the key lives in supvan-cups' state folder
  (`/var/lib/supvan-printer-app/supvan-printer-app.ha-bridge.json`, root
  only). Stickerbox's web app passes it on and never stores, shows or logs
  it. Stickerbox runs without root, so it changes these settings through
  supvan-cups' local settings endpoint (`127.0.0.1:8632/ha-bridge`), which
  answers only to a secret the installer made
  (`/etc/credstore/supvan-printer-app.config-key`, root only, handed to
  Stickerbox as a systemd credential). Without that file the endpoint is
  off; browser requests and foreign host names are refused.
- The connection is plain `http` (Home Assistant's local address): like Home
  Assistant's own web page on `http`, the key crosses the local network
  unencrypted. `https` addresses are refused for now. Everything Home
  Assistant sends is checked before use (message size, hex, lengths,
  timeouts).
- **The older setup** (a Home Assistant access token in
  `/etc/credstore/supvan-printer-app.ha-token` with `SUPVAN_HA_URL` in
  `/etc/default/supvan-printer-app`) still works, but such a token gives full
  access to Home Assistant. Stickerbox's settings page warns about it;
  switch to the bridge key: remove `SUPVAN_HA_URL` and `SUPVAN_TRANSPORT`
  from `/etc/default/supvan-printer-app`, delete the token file, restart
  supvan-printer-app and set it up as above.

## As a Home Assistant app (experimental)

`homeassistant/` packages Stickerbox as an app for Home Assistant OS
(`repository.yaml` makes the repository an app store). One image holds the
web app and supvan-cups with the same patches; `homeassistant/run.py` does in
it what install.sh and systemd do on a server.

- **Services:** both run without root, as two users, and are started again
  when they end. Their data is in `/data/stickerbox` and `/data/supvan`. The
  secret they share is made new on each start.
- **Printer:** only through Home Assistant's Bluetooth
  (`SUPVAN_TRANSPORT=ha`), so the container gets no Bluetooth, USB or extra
  rights.
- **Port 8099 (ingress):** for the page in Home Assistant. It answers only to
  the Supervisor's address (172.30.32.2), which passes on requests of people
  logged in to Home Assistant; they need no second login and may manage
  access. By default Home Assistant shows the page to administrators only.
  `STICKERBOX_INGRESS_PORT` turns this port on; on a server it stays off.
- **Port 8098:** the normal web app and API, with password and keys. Inside
  Home Assistant's own network the integration uses it; for other devices it
  is closed until a port is set in the app's configuration.
- **Discovery:** on each start the app sends its address and a key made for
  the integration to Home Assistant. The key is kept in
  `/data/integration-key` and made again if it was revoked.
- **Image:** `.github/workflows/ha-app.yml` builds and tests it for amd64 and
  aarch64 and publishes it under the version in
  `homeassistant/stickerbox/config.yaml`, once per version.

Tests: `HA_APP_IMAGE=stickerbox-ha-app python3 tests/ha_app.py` runs the
image next to a stand-in for the Supervisor; `tests/ui/ingress.py` opens the
app in a frame under Home Assistant's kind of address.

## What happens when…

Current behaviour, verified with the simulated printer where possible.

| Situation | supvan-cups | Stickerbox shows |
|---|---|---|
| Printer off / asleep / out of range before printing | Job held, retried every ≤ 30 s | "Waiting: Printer off or out of range…" |
| No roll / roll empty / lid open before printing | Job held (recoverable reason) | "Waiting: Out of labels / Lid open…" |
| Same during a multi-label run | Run fails, job held; on the retry it **resumes** after the labels that printed; the label that was printing when it stopped is printed again | "Waiting: … printing continues where it stopped" |
| Printer gives up on a label but ends the run anyway (seen when earlier labels weren't torn off, or a Bluetooth link stalled) | The label counter shows fewer labels than were sent: job held, the retry prints only the missing ones (patch 25). A second short count in a row fails the print instead (no endless reprints, never reported printed) | "Waiting: Printer off or out of range" for a moment, then printed; after a second miss "failed: the printer didn't confirm … twice in a row: check the printer …" with *Retry* |
| Printhead too hot | Run waits up to 3 min for it to cool; then the job is held and retried | "Waiting: Printer paused — printhead cooling down" |
| Label jam / tag read error | `MEDIA_JAM` → held | Waiting: "Labels jammed" |
| Different roll loaded than the design | Prints anyway (Windows path fits to the loaded roll) | Asks before printing |
| Roll without readable tag (third-party) | Size unknown; fit path uses the first configured size | No roll check |
| Lid opened / jam during a run | As above, and the retry starts with a blank label that pushes the half-printed one out | Same |
| Cancel while printing | Run stops at the next block (STOP_PRINT); buffered labels may still come out | "Print cancelled" |
| Cancel one print of a joined run | Its labels are left out; the run stops and continues in the same job after a blank label (patch 12) | The others keep printing; the cancelled one "Cancelled" — corrected after a few seconds to "Already printed when you cancelled" or "1 of its 2 labels had already printed" if they were out |
| … while supvan-cups isn't answering | The entry stays as it is; the run continues, unless the request still reaches supvan-cups later | "Couldn't confirm leaving just this print out … try again in a moment" |
| Wrong password 10× from one device | That device is blocked for 10 min; logged-in devices and keys keep working | "Too many failed attempts … try again in N min" |
| Login switched on in the terminal | Browsers that got in without a password are signed out within seconds | Login screen |
| Roll swapped | New tag read at the next poll | "Roll changed: … (roll …)" in the log; labels-left bar starts over |
| supvan-cups restarted mid-print | In-flight job lost | Queue entry **interrupted** after ~15 s; *Retry* prints the unfinished part again |
| supvan-cups down | — | Red status; prints wait in the queue ("Waiting for the printer server") and go out once it's back |
| Prints added faster than they print | Those of the same size and darkness that wait together go out as one run | Queue shows "one run with N other prints" |
| Printer off while prints are added | Nothing sent; all collect | "Waiting for the printer: …"; once it's on (≤ ~30 s), joinable prints go out as one run |
| Stickerbox or the server restarted | — | Queue (order, pause) is kept and continues |
| More than 100 prints waiting | — | New prints refused: "The queue already holds 100 prints" |
| Print from Windows while the queue runs | Printed in between, in arrival order | Listed under "Sent from other computers", cancellable |
| Very big print (> 1.9 MB of raster) | Arrives as several jobs, printed in order | One queue entry, "Printing … (part 1 of 2)" |
| Malformed or hostile document | Job aborted with the reason; service unaffected | "Printing failed: raster page 0: …" |
| Upload older than 24 h | Deleted | "That upload has expired" |

## Troubleshooting

First: `systemctl status supvan-printer-app stickerbox avahi-daemon`,
`journalctl -u supvan-printer-app -n 50` (with `RUST_LOG=info`).

| Symptom | Cause | Fix |
|---|---|---|
| supvan index (`:8631`) lists no printer | Printer off at service start | Printer on and near the server, `stickerbox-admin printer add` |
| Printer missing from print dialogs | `--printing local` (the default for new installs); printer off (advert withdrawn), other subnet, firewall | `install.sh --printing network`; switch on, wait 30 s; same LAN; open UDP 5353 / TCP 8631 |
| Mirrored text from Stickerbox / PDFs | Patch 2 missing | Apply 0002, rebuild, install; recalibrate |
| Solid black label from Windows | Patch 1 missing | Apply 0001; log should show `invert=true` for `sGray` |
| `timed out waiting for the printer buffer to drain` | Page longer than the label, or printer jammed | Patch 1 fits sheets; check the roll; power-cycle |
| `RFCOMM connect … Device or resource busy` | Earlier connection still open (stalled job, phone app connected) | Cancel jobs, power-cycle printer, restart service, disconnect the phone app |
| Printer refuses jobs: fails right after `CHECK_DEVICE`, job held | Printer stuck in an error state | Power-cycle; reseat the roll; the latest dump manifest shows the error |
| Pause between labels | Patch 3 missing or `SUPVAN_CONTINUOUS=0` | Log should show `in one run` |
| Run stops after one label / labels misplaced in a run | Firmware dislikes the run, or lid/media | Fix media; else `SUPVAN_CONTINUOUS=0` |
| After an interruption the label that was printing comes out twice | It is printed again on purpose (it may be half printed) | Expected |
| After an interruption *all* labels print again | Patch 5/7 missing, `SUPVAN_RESUME=0`, or the counter gave no usable answer (log: `run interrupted: 0 of … highest progress 0`) | Apply 0005 and 0007; check the log line (needs `RUST_LOG=info`) |
| After a lid-open the next label prints over the spoiled one | Patch 7 missing or `SUPVAN_RESUME_FEED=0` | Log should show `starting with a blank label` |
| A blank label comes out after reloading the roll | That's the feed after an open lid (patch 7), pushing the spoiled label out | Expected; `SUPVAN_RESUME_FEED=0` turns it off |
| Cancel doesn't stop a print in progress | Patch 8 missing | Apply 0008 |
| Log view says the printer's log isn't available | Patch 10 missing or supvan-cups not running | Apply 0010; Stickerbox's own lines still show |
| No "labels left" / battery in Stickerbox | Patch 9 missing, supvan just started (first poll after ~30 s), or port 8632 taken (`journalctl -u supvan-printer-app \| grep info:`) | `curl -s http://127.0.0.1:8632/status.json` on the VM |
| "Labels left" bar shows less than full on a new roll | The bar's "full" is the highest count Stickerbox has seen for that roll | Expected for a roll first seen part-used |
| Queue entry "interrupted" | supvan-cups restarted mid-print | *Retry* in the Queue tab; check which labels came out first |
| Queue doesn't move | Paused (orange badge), or it holds prints because the printer isn't ready ("Waiting for the printer: …") | Queue tab shows why; *Resume queue*; switch the printer on / fix what it says |
| Printing starts only ~30 s after switching the printer on | supvan-cups checks the printer every 30 s | Expected; `IPP_PRINTER_APP_POLL_SECS=10` in `/etc/default/supvan-printer-app` checks more often (more Bluetooth traffic) |
| Cancelling a print says "the printer server isn't answering … try again" | Stickerbox can't reach supvan-cups' info port (restarting, `SUPVAN_INFO_PORT=0`, older supvan-cups without patch 12) | Wait a moment and cancel again; the entry shows what happened meanwhile. Still refused: `systemctl status supvan-printer-app`, check the patches |
| Login screen, password forgotten | — | `stickerbox-admin password` on the server (signs every browser out) |
| "Access isn't set up yet" | `auth.json` missing (or deleted) | `stickerbox-admin setup` or run `install.sh` |
| Home Assistant / a script gets 401 | Key revoked, mistyped, or sent without `Bearer ` | Settings → Access → new key; header `Authorization: Bearer sb_…` |
| 429 "Too many failed attempts" | 10 failures from that address (or 50 on the server) in 10 min | Wait; check what keeps sending a wrong key (log) |
| Queue shows `?` instead of a label picture | Print queued before pictures existed | Expected; new prints have pictures |
| Two prints didn't join | Different size or darkness, a test print, a print in several parts, or a print between them that can't join | Expected |
| No log lines for prints | `RUST_LOG=info` missing or commented out in `/etc/default/supvan-printer-app` | Remove the `#`, restart; check `tr '\0' '\n' < /proc/$(systemctl show -p MainPID --value supvan-printer-app)/environ` |
| Long print stops: "printhead stayed too hot" | Head didn't cool within 3 min | The job is held and continues by itself; let the printer rest |
| "too many jobs waiting" | 32 jobs queued (flood, or printer off with many prints) | Cancel old jobs or restart supvan-printer-app |
| "Stickerbox doesn't answer to the name …" (421) | Opened under a DNS name that isn't allowed (DNS-rebinding guard) | Use the IP or `labels.local`, or add the name to `STICKERBOX_ALLOWED_HOSTS` |
| supvan-printer-app doesn't start after updating, "Operation not permitted" | The sandbox blocks something on this machine | Report what the log says. `install.sh` (without `--yes`) offers `relax-sandbox.conf`, which gives the service nearly full root rights — a last resort |
| A computer can't print any more; port 8631 answers "421 Unknown host name" | It reaches the server under a name that isn't local (e.g. a router's `labels.fritz.box`) | Add the name to `SUPVAN_ALLOWED_HOSTS` in `/etc/default/supvan-printer-app`, restart the service; or add the printer by IP address or `labels.local` |
| 403 "missing X-Stickerbox header" | A client other than the app calling the API | Send the header |
| Darkness test strips all look the same | Density barely affects this stock | Expected possibility — keep the default |
| Darkness test is one uniform darkness | Patch 4 missing | Log should show `density bands` |
| `SUPVAN_ROTATE` no effect | Old binary, or page is label-sized (never rotated) | Rebuild + install; check `rotate=` in the log |
| Rotated / clipped from Stickerbox | Calibration | Settings → Test print |
| Stickerbox: "supvan-cups is not reachable" | supvan service down | `systemctl restart supvan-printer-app` |
| Stickerbox page doesn't load | Service down / port 80 taken | `journalctl -u stickerbox`; set `STICKERBOX_PORT` |
| `labels.local` doesn't resolve | Avahi down, Android, other subnet | `systemctl status avahi-daemon`; use the IP |
| No Bluetooth adapter in the OS (`bluetoothctl list` empty) | Passthrough or firmware missing | Check the VM's USB device; install the adapter's firmware package; fully stop/start the VM |

## Useful commands

```bash
# Services and logs
systemctl status supvan-printer-app stickerbox avahi-daemon
journalctl -u supvan-printer-app -f

# Printer name (<name>) and status
curl -s http://localhost:8631/ | grep -o 'ipp/print/[a-z0-9_]*'
curl -s http://localhost/api/auth/status | python3 -m json.tool       # no key needed
curl -s -H "Authorization: Bearer $KEY" http://localhost/api/status | python3 -m json.tool

# Printers
stickerbox-admin printer list

# Access
stickerbox-admin status
stickerbox-admin key create "Home Assistant"
stickerbox-admin password

# Printer over Bluetooth
supvan-cli discover                 # lists only Supvan printers, with <printer-mac>
supvan-cli probe <printer-mac>
bluetoothctl trust <printer-mac>

# What supvan-cups received, per page
journalctl -u supvan-printer-app -n 100 | grep -E "raster page|density bands|in one run"

# Print a JPEG directly (bypasses Stickerbox)
NAME=$(curl -s http://localhost:8631/ | grep -o 'ipp/print/[a-z0-9_]\+' | head -1 | cut -d/ -f3)
ipptool -tf test.jpg "ipp://localhost:8631/ipp/print/$NAME" /usr/share/cups/ipptool/print-job.test
```

## Development and testing

All suites run against supvan-cups' simulated printer — no hardware needed:

```bash
SUPVAN_BIN=/opt/supvan-cups/target/release/supvan-printer-app \
SUPVAN_CLONE=/opt/supvan-cups  tests/run_tests.sh          # or: installer unit queue multi ui attack
```

| Suite | What |
|---|---|
| `installer` | `install.sh` on simulated machines: fresh, older install, revised and renamed patches, own commits, modified source, a patch that doesn't apply, login/printing/headless options, uninstall |
| `unit` | The queue's decisions with a fake printer server (cancel cases, restarts, fairness), and — as root — the root tool against links planted in the data folder |
| `queue` | Printer server restarting mid-print or down, Stickerbox restarting with prints waiting, damaged queue files, joined runs, cancelling within a run (incl. a refused cancel) |
| `multi` | Three simulated printers: per-printer queues in parallel, the shared queue (routing by roll, runs, splitting), confirming and forgetting roll sizes, cancelling a print on two printers, renaming and removing a printer |
| `ui` | Browser tests on desktop and phone sizes: designer, batch, queue, settings, log, docs links, login and access, several printers, template export/import (`pip install playwright && playwright install chromium`) |
| `attack` | Hostile input: every endpoint with typed junk, image/PDF bombs, rebinding, forged keys and cookies, brute force, damaged state files; documents and raw IPP against supvan-cups |

The runner uses its own ports (18080, 18631, 18632) and a temporary folder,
and its simulated printer listens on this machine only — safe to run on the
label server itself. Exit status 0 = all passed; a suite that can't run
(e.g. no browser for `ui`, not root for parts of `unit`) is reported as
skipped — with `SB_STRICT=1` a skip counts as a failure (as in CI). Logs and
screenshots stay in `/tmp/sb-tests.*`.

The simulated printer (`SUPVAN_MOCK=1`) saves every page as an image
(`SUPVAN_DUMP_DIR`) but doesn't exercise the Bluetooth/USB protocol; that is
covered by supvan-cups' own tests (`cargo test`, `cargo clippy --workspace
--all-targets` in `/opt/supvan-cups`), including scripted interruptions, the
label counter and an overheating head. Simulated failures:
`SUPVAN_MOCK_FAIL=media-empty SUPVAN_MOCK_FAIL_AFTER=2`.
