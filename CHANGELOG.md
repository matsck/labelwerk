# Changelog

Version numbers follow [Semantic Versioning](https://semver.org/):
MAJOR.MINOR.PATCH (`VERSION`). Updating is `git pull` (or the new release)
and `./install.sh`.

## Unreleased

- Experimental: Stickerbox as a Home Assistant app (`homeassistant/`). The
  web app and the printer service run in one container on the Home Assistant
  machine, Stickerbox opens in Home Assistant's sidebar with Home
  Assistant's login, and the printer is reached through the integration's
  bridge. An own port with a password is there, but off. On a server nothing
  changes.
- Printing through Home Assistant's Bluetooth no longer needs a Home
  Assistant access token (patch 26). The Stickerbox integration (0.2) makes
  a bridge key that opens its printer bridge and nothing else in Home
  Assistant, and only reaches Supvan printers. Set it up from Home Assistant
  (the integration hands the key over, after a warning) or paste it into
  Stickerbox's new Settings → Home Assistant card, which also shows whether
  it works and turns it off. Stickerbox passes the key to the printer
  service through a local settings endpoint that answers only to a secret
  the installer makes (`/etc/credstore/supvan-printer-app.config-key`); the
  web app never stores or shows it. The older token setup keeps working,
  with a warning to switch.
- A printer reached through Home Assistant no longer looks ready all the
  time: between prints, when Stickerbox isn't connected to it, the status
  says when it was last seen (`parked` in the API's printer details).
- Fixed: a printer that was off when the printer service started was never
  found through Home Assistant until a restart (patch 27). It now shows up
  by itself, and one that is switched off later is shown as off after some
  minutes instead of staying online.
- Fixed: a print of several parts could go on printing after "Cancelled" if
  the next part was sent at the moment of the cancel.
- Fixed: with several printers, one without details of its own could be shown
  with another's roll and labels left.
- Fixed: changing the label sizes wasn't noted in the log.

## 1.2.0 (2027-01-01)

- A label the printer gives up on is no longer reported as printed (patch
  25). The end of a run now also checks the printer's label counter (on the
  T50M Pro, or once the counter was seen working); if labels are missing,
  the job is held and the retry prints only those. If they're missing a
  second time in a row, the print fails with a message to check the printer
  (earlier labels not torn off, paper path) instead of being reported
  printed. Seen through Home Assistant, where a printer dropped labels
  while they still counted as printed.
- Home Assistant's Bluetooth: a new link is left alone for a few seconds
  before use (`SUPVAN_HA_SETTLE`, 5 s), slow writes and replies are logged,
  each link logs a summary when it closes, and an address with a leftover
  placeholder is refused with a clear message.
- Experimental: printing through Home Assistant's Bluetooth (patch 24). With
  the Stickerbox integration for Home Assistant
  (<https://github.com/matsck/stickerbox-ha>), supvan-cups reaches the
  printer through an ESPHome Bluetooth proxy or Home Assistant's own
  adapter: `SUPVAN_TRANSPORT=ha`, `SUPVAN_HA_URL` and an access token in
  `/etc/credstore/supvan-printer-app.ha-token`. The link is held only while
  printing or checking (`SUPVAN_HA_IDLE`, 60 s), so a proxy's connection
  slot isn't taken all the time and the printer doesn't beep every 30 s.
  `supvan-cli` takes `ha://<address>` too.
- Experimental: `SUPVAN_TRANSPORT=ble` reaches the printer over Bluetooth
  Low Energy instead of Classic Bluetooth (patch 23). The T50 series speaks
  both. Tested printing on a T50M Pro. When BlueZ would pick Classic
  Bluetooth for the printer, supvan-cups tells it to use BLE (this needs
  `Experimental = true` in `/etc/bluetooth/main.conf`; the log says so if
  it's missing).

## 1.1.0 (2026-12-27)

Labelwerk is now called **Stickerbox**: several other label printing projects
already use the name Labelwerk. Everything carries the new name: the service,
its folders, the terminal tool `stickerbox-admin`, the settings
(`STICKERBOX_*`), new keys (`sb_…`) and the repository.

- Updating moves an install over (the installer asks first), from Labelwerk or
  Label Studio: templates, settings, queue, keys, password and the network
  name stay. supvan-cups is built once more, as its patches carry the new
  name.
- `labelwerk-admin` (and `labelstudio-admin`) keep working, as do keys,
  settings, browsers and template files from before.
- Undo: typing in a text or QR code and then quickly adding something else
  made both one step, so undoing the new element also undid the typing.
  Typing is now its own step.
- The README leads with what sets Stickerbox apart: light, secure by default,
  one install script.

Entries below are from before the rename.

## 1.0.2 (2026-12-27)

- After adding a text or QR code, the cursor jumps into its text box a moment
  later. On a slow device that could happen after you had already moved on
  to another field, so what you typed there ended up in the label instead.
  It now stays where you are.

## 1.0.1 (2026-12-27)

- A cancel refused because the printer server isn't answering no longer
  claims that nothing changed: the request can still reach the server once
  it answers again. The queue then shows what the server did.
- The automatic tests on GitHub keep their logs when they fail.

## 1.0.0 (2026-12-27): first public release

### Labelwerk

- **Label designer** in the browser: text, QR codes, images, boxes, lines,
  counters (`{N}`), templates shared by all devices, with export and import.
- **PDF and image printing**: several files as one continuous strip, copies
  per page, label-sized pages printed 1:1, larger pages fitted only after
  asking.
- **Print queue**: prints wait while the printer is off and go out by
  themselves; prints added together go out in one run; cancelling one print of
  a run leaves the others printing; pictures of each print's labels; Retry and
  Print again; survives restarts.
- **Several printers**: per-printer queues in parallel, or one queue shared out
  by confirmed roll size in runs of a few labels (untested with real printers).
- **Printer details**: labels left, battery, roll, firmware; a log view of
  Labelwerk and the printer server.
- **Access**: a password for browsers (on by default) and keys for programs
  such as Home Assistant; a headless mode with the API only.
- **install.sh**: one script for first install, updates and uninstall; looks
  first, then asks per step; live view of every step.
- **supvan-cups**: twenty-six patches (`patches/`, MIT) — continuous runs,
  resuming interrupted jobs, cancelling, leaving labels out of a running job,
  printer details and log for local tools, several printers, and more.

### Formerly "Label Studio"

Before this release the project was called Label Studio (never published).
`install.sh` moves an install under the old name over by itself: service,
data (templates, settings, queue, keys, password), settings file and the
supvan-cups branch get the new names. What keeps working: keys starting with
`ls_`, a browser tab that was open during the update, `LABELSTUDIO_*`
settings, `labelstudio-admin` (an alias), and template files exported before.

### Fixed before release (independent review)

- A print cut off by a printer-server restart could be marked printed when a
  new job got its old job number; it is now marked interrupted (the server's
  boot id is checked).
- Several printers took turns instead of printing at the same time.
- Cancelling could print twice in three rare cases (during hand-over, with the
  printer server not answering, just as a run ended); a cancel that can't be
  done safely is now refused and nothing changes.
- The shared queue let one long print take every free printer.
- Retry after a failure sends only the labels not known to have printed.
- labelwerk-admin and install.sh, running as root, could be made to follow
  links planted in the data folder; they now act as the folder's owner.
- A crafted PDF could pass the page-size check and exhaust memory.
- A damaged access file could lose all keys; queue entries are flushed to disk
  and damaged ones set aside instead of deleted.
- The printer details server answers loopback names only.

### Fixed before release (security review)

- Keys made while the login was off (which any device on the network could
  do) survived switching the login on; they are now marked and revoked then,
  unless kept on purpose. During a first install the app is closed until the
  login question is answered.
- Port 8631 (printing) accepted requests a web page could make a browser
  send; it now checks the host name, the content type and the origin
  (patch 21). Its media form, which writes blank RFID tags, is off unless
  `SUPVAN_MEDIA_FORM=1`.
- serde_json and tokio updated past their security advisories (patch 22).
- Accepted, and documented: someone on the network can make Labelwerk
  restart by sending many large requests (they are read before the login
  check); they can't get in, and the queue survives.
- Past the server-wide limit of failed logins, logins are slowed instead of
  blocked for everyone.
- install.sh says plainly what the relaxed sandbox allows, no longer imports
  a printer list from `/tmp`, and takes rustup from Debian's package where
  there is one; CI actions are pinned to commits.

### Deprecated

- Printing from an operating system's print dialog (port 8631, IPP
  Everywhere). It still works (tested with Windows), but Labelwerk's upload
  (Batch print) does the same with the queue, label previews, size checks
  and the login. New installs leave it off (`--printing local`);
  `--printing network` switches it on, and existing installs keep their
  setting.
