# Stickerbox

Stickerbox runs here completely: the label designer, the print queue and the
printer driver. Only the Bluetooth connection goes through the
[Stickerbox integration](https://github.com/matsck/stickerbox-ha), which you
install with HACS.

## Setup

1. Start the app. To have it in the sidebar, turn on "Show in sidebar".
2. Install the Stickerbox integration (0.4.1 or newer) and restart Home
   Assistant.
3. Settings → Devices & services → "Add integration" → Stickerbox →
   "Stickerbox app on this Home Assistant", then submit. Address and key are
   filled in. (If Stickerbox is shown as discovered, "Add" there does the
   same.)

If the integration is already set up with a Stickerbox server: ⋮ →
"Reconfigure" → "Stickerbox app on this Home Assistant".

Then switch the printer on and print a test label: Settings → Label sizes.

## Moving from a Stickerbox server

- Templates: on the server, open the templates and export them; import the
  file in the app. Settings and the queue don't move along.
- Stop the server's services (`systemctl disable --now stickerbox
  supvan-printer-app`) before you print from the app. The printer talks to
  one program at a time.

## Opening Stickerbox without Home Assistant

Off by default. To turn it on:

1. In the app's configuration under Network, enter a port, for example 8098.
2. In the app: Settings → Access → "Set a password".
3. Open `http://homeassistant.local:8098`.

The connection isn't encrypted; use it in your home network only.

## Limits

- Home Assistant must be reachable over http. If you set `ssl_certificate` in
  Home Assistant's http settings, the Bluetooth connection doesn't work yet.
- The page is for Home Assistant's administrators.
- USB printers and printing from other computers' print dialogs aren't
  available in the app.

## Help

Problems and questions: <https://github.com/matsck/stickerbox/issues>.
License: GPL-3.0-or-later.
