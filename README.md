# Labelwerk

A web app for printing labels on a Katasymbol / Supvan T50M Pro from any phone
or computer on your network. It runs on a small always-on Debian machine (a VM
is fine) that talks to the printer over Bluetooth. No vendor app or account
needed.

![The label designer](docs/screenshots/designer.png)

## Features

- Label designer with text, QR codes, images, boxes, lines and counting numbers
- Templates, with export and import
- Print PDFs and images, several files as one strip
- Print queue with a preview of every label. Prints wait while the printer is off.
- Labels left on the roll, battery level and roll type
- Several printers: a queue for each, or one shared queue that picks a printer by roll size (untested with real printers, see below)
- API keys for scripts and Home Assistant

![The print queue](docs/screenshots/queue.png)

The printer driver is [supvan-cups](https://github.com/heeen/supvan-cups). The
installer downloads it and applies the patches in [`patches/`](patches/).

## Tested with

- One Katasymbol T50M Pro, connected over Bluetooth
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
  a temporary swap file for the build.
- Bluetooth the machine can use. In a VM, pass a USB Bluetooth adapter through
  to it. `bluetoothctl list` should show a controller.

Close the vendor app on your phone before installing. While a phone is
connected, the printer is busy.

## Install

As root on the server:

```bash
apt update && apt install -y git
git clone https://github.com/matsck/labelwerk.git
cd labelwerk
./install.sh
```

No git? Download the latest release, unpack it and run `./install.sh` in the
folder.

The installer shows what is already installed and asks before each step. It
installs the packages and Rust, builds supvan-cups (this takes a few minutes),
sets up the services and checks that the printer is found. Pairing happens by
itself. Everything it does is logged to `/var/log/labelwerk-install.log`.

On a first install it asks for a password for the web app, or makes one up
and shows it once. Then open
http://labels.local (or the server's IP address), log in and print a test
label for each size under Settings > Label sizes.

## Update

```bash
cd labelwerk
git pull
./install.sh
```

Settings, templates, the queue and the printer pairing are kept. Coming from
Label Studio (the old name)? The installer moves everything over.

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
| `--uninstall [--purge]` | Remove Labelwerk (`--purge`: also its data, settings and source) |

`./install.sh --help` lists them all.

## Network and security

Labelwerk uses port 80 (web app), 5353/udp (the name `labels.local`) and,
with `--printing network`, 8631. Keep them inside your home network and don't
forward them to the internet.

The web app asks for a password once per device. Scripts and Home Assistant
use keys instead: Settings > Access, or `labelwerk-admin key create NAME` on
the server. The technical reference has example requests.

Printing straight from a computer's print dialog (Windows, macOS) still works,
but it is deprecated and off on new installs. It has no login and skips the
queue, and uploading the file in Labelwerk does the same job.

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
