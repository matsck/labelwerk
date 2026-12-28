# Security

Stickerbox runs on your home network and controls a printer; its security
design is described in the technical reference (`app/docs/technical.md`,
section *Security*), including what it deliberately does not cover.

## Reporting a vulnerability

Please report security problems **privately**, not as a public issue: use
GitHub's private vulnerability reporting — the repository's **Security** tab →
**Report a vulnerability**. Include what you found, how to reproduce it, and
which version (`VERSION` file) you tested.

You'll get an answer as soon as possible; a fix is released as a new version
and mentioned in the [changelog](CHANGELOG.md).

## Supported versions

Only the latest release gets security fixes. Updating is `git pull` (or
unpacking the new release) and `./install.sh`.

## Scope

In scope: the Stickerbox app, `install.sh`, `stickerbox-admin`, the service
files, and the supvan-cups patches in `patches/`. Problems in supvan-cups
itself without these patches belong upstream:
<https://github.com/heeen/supvan-cups>.
