# Stickerbox

Stickerbox runs here completely: the label designer, the print queue and the
printer driver. Only the Bluetooth connection goes through the
[Stickerbox integration](https://github.com/matsck/stickerbox-ha), which you
install with HACS.

## Setup

1. Start the app. To have it in the sidebar, turn on "Show in sidebar".
2. Install the Stickerbox integration (0.2 or newer) and restart Home
   Assistant.
3. If Settings → Devices & services shows **Stickerbox** as discovered,
   choose "Add" and confirm. That's all.

If it isn't discovered, or the integration is already set up with a
Stickerbox server:

1. In the app: Settings → Access → Keys for programs → create a key.
2. In the integration: "Add integration" (or ⋮ → "Reconfigure"). The address
   is in the app's log ("For the Stickerbox integration: ..."). It looks like
   `http://1a2b3c4d-stickerbox:8098`.
3. In the integration's options choose "Let Stickerbox use it", with
   `http://homeassistant:8123` as Home Assistant's address and "Only through
   Home Assistant".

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
