# Stickerbox

A small, self-hosted web app for Supvan / Katasymbol T50 series label printers
(tested with the T50M Pro). Design and print labels from any phone or computer
on your network. It runs on a little Debian machine or VM that talks to the
printer over Bluetooth. No vendor app, no account, no cloud.

![The label designer](docs/screenshots/designer.png)

## Why Stickerbox

### Light

Both services together use about 55 MB of RAM. It runs comfortably on a VM
with one core and 512 MB. There is no database, no container and no Node.js:
just a Python app from Debian's own packages and the printer driver, one small
Rust program. Settings, templates and the queue are plain files.

### Secure by default

- The web app asks for a password, stored as a slow scrypt hash. After 10
  wrong guesses a device has to wait. Scripts and Home Assistant get their
  own keys, which you can revoke one at a time.
- Both services run in a systemd sandbox. The web app runs as a throwaway user
  without root and can only write to its own data folder.
- The page loads nothing from the internet, and nothing is sent anywhere.
- On new installs, other devices can only print through the web app, not
  straight to the printer service.
- Every change runs through a set of attack tests: broken and hostile
  requests, PDFs and images, login floods. Before the first release the
  project went through security reviews, and the findings were fixed or
  documented. See [SECURITY.md](SECURITY.md).

### One script to install

No Docker. One script sets everything up on a plain Debian machine: packages,
the printer driver, the services and the Bluetooth pairing. It shows what it
is going to do and asks before each step, and `--check` shows the plan without
changing anything. Run it again to update or repair. `--uninstall` removes it
all again.

## Features

- Label designer with text, QR codes, images, boxes, lines and counting numbers
- Templates, with export and import
- Print PDFs and images, several files as one strip
- Print queue with a preview of every label. Prints wait while the printer is off.
- Labels left on the roll, battery level and roll type
- Several printers: a queue for each, or one shared queue that picks a printer by roll size (untested with real printers, see below)
- API keys for scripts and Home Assistant
- Experimental: print through Home Assistant's Bluetooth, so the printer only
  has to be near an ESPHome Bluetooth proxy, not near the server. Needs the
  [Stickerbox integration](https://github.com/matsck/stickerbox-ha) in Home
  Assistant.

![The print queue](docs/screenshots/queue.png)

The printer driver is [supvan-cups](https://github.com/heeen/supvan-cups). The
installer downloads it and applies the patches in [`patches/`](patches/).

## Tested with

- One Katasymbol T50M Pro, connected over Bluetooth. Experimental: over
  Bluetooth Low Energy, and through Home Assistant OS with one ESPHome
  Bluetooth proxy (an Everything Presence Lite)
- Labels of 40 × 30 mm and 50 × 80 mm
- Debian 13 on amd64, in a VM with 1 core and 512 MB RAM and a USB Bluetooth
  adapter passed through
- Printing from the Windows print dialog (deprecated)

Not tested with real hardware:

- Several printers. The support is there, but it has only been tested
  against simulated printers in the test suite.
- Other printers of the T50 series, and printers connected by USB
- Debian 12, and arm64 (e.g. a Raspberry Pi 4/5)
- Print dialogs on macOS, Linux and phones

If you try one of these, please open an issue and say how it went.

## Requirements

- A Supvan T50 series printer (see above)
- An always-on Debian machine or VM with 512 MB RAM and about 3 GB of free
  disk space for building the driver once. With little RAM, the installer adds
  a temporary swap file for the build. The Rust toolchain (about 1 GB) stays
  installed for later updates.
- Bluetooth the machine can use. In a VM, pass a USB Bluetooth adapter through
  to it. `bluetoothctl list` should show a controller. Or, experimental:
  Home Assistant with an ESPHome Bluetooth proxy near the printer and the
  Stickerbox integration (see the technical reference).

Close the vendor app on your phone before installing. While a phone is
connected, the printer is busy.

## Install

As root on the server:

```bash
apt update && apt install -y git
git clone https://github.com/matsck/stickerbox.git
cd stickerbox
./install.sh
```

No git? Download the latest release, unpack it and run `./install.sh` in the
folder.

The installer shows what is already installed and asks before each step. It
installs the packages and Rust, builds supvan-cups (this takes a few minutes),
sets up the services and checks that the printer is found. Pairing happens by
itself. Everything it does is logged to `/var/log/stickerbox-install.log`.

On a first install it asks for a password for the web app, or makes one up
and shows it once. Then open
http://labels.local (or the server's IP address), log in and print a test
label for each size under Settings > Label sizes.

### In Home Assistant (experimental)

With Home Assistant OS, Stickerbox can run as an app (formerly "add-on") on
the same machine, without a server of its own. It needs the
[Stickerbox integration](https://github.com/matsck/stickerbox-ha) and reaches
the printer through Home Assistant's Bluetooth.

1. Settings → Apps → App store → ⋮ → Repositories: add
   `https://github.com/matsck/stickerbox`.
2. Install **Stickerbox** and start it.

The app's [documentation](homeassistant/stickerbox/DOCS.md) has the rest.

## Update

```bash
cd stickerbox
git pull
./install.sh
```

Settings, templates, the queue and the printer pairing are kept. Coming from
Labelwerk or Label Studio (the earlier names)? The installer moves everything
over, and your keys keep working.

## Installer options

| Option | What it does |
|---|---|
| `--check` | Show what would be done, change nothing |
| `--yes` | Don't ask |
| `--hostname NAME` | Use `NAME.local` instead of `labels.local` |
| `--login on` / `off` | Password for the web app (default: on) |
| `--printing local` / `network` | Allow printing from other computers' print dialogs (default for new installs: local, see below) |
| `--headless` / `--web-ui` | API only, without the web interface / back |
| `--add-printer` / `--remove-printer NAME` | Pair another printer / stop using one |
| `--rebuild` / `--clean-build` | Build supvan-cups again / from scratch |
| `--uninstall [--purge]` | Remove Stickerbox (`--purge`: also its data, settings and source) |

`./install.sh --help` lists them all.

## Network

Stickerbox uses port 80 (web app), 5353/udp (the name `labels.local`) and,
with `--printing network`, 8631. Keep them inside your home network and don't
forward them to the internet. Traffic is plain HTTP, like most devices on a
home network.

Each device logs in once. Scripts and Home Assistant use keys instead:
Settings > Access, or `stickerbox-admin key create NAME` on the server. The
technical reference has example requests.

Printing straight from a computer's print dialog (Windows, macOS) still works,
but it is deprecated and off on new installs. It has no login and skips the
queue, and uploading the file in Stickerbox does the same job.

## Documentation

The ? button in the app opens the same documents:

- [User guide](app/docs/user-guide.md)
- [Technical reference](app/docs/technical.md): installer, settings, API, Home Assistant, security, troubleshooting
- [Changelog](CHANGELOG.md), [Security policy](SECURITY.md), [Contributing](CONTRIBUTING.md)

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). The patches in `patches/` are MIT
licensed like supvan-cups itself ([patches/LICENSE](patches/LICENSE)), so they
can be offered upstream.

## Credits

- [supvan-cups](https://github.com/heeen/supvan-cups) by Florian Hänel (MIT)
- `app/static/vendor/qrcode.js`: QR Code Generator for JavaScript 2.0.4 by
  Kazuhiko Arase (MIT). "QR Code" is a registered trademark of DENSO WAVE
  INCORPORATED.
- DejaVu fonts, from Debian's packages

Not affiliated with Katasymbol or Supvan.

## Contributing

The code was written with AI (Claude) and tested on one Katasymbol T50M Pro.
That makes feedback from humans all the more welcome:

- Found a bug, or something is awkward to use? Please open an issue
- Experience with other printers of the T50 series, with several printers or
  with setups other than mine, even if everything works
- Ideas and suggestions
- Pull requests. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to run the tests
