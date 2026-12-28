# Contributing

Bug reports, ideas and pull requests are welcome. For a bigger change, open an
issue first so we can agree on the approach.

## Ground rules

- Stickerbox must stay hard to break: every value from a request is checked
  (see `app/guard.py`) before use, and malformed input gives a 4xx answer,
  never a 500. New endpoints follow the same pattern.
- It runs on Debian packages only (no pip at runtime) and on small machines:
  keep memory use low, no JavaScript build step, no frameworks.
- Docs change with the code: the user guide (`app/docs/user-guide.md`) for
  what users see, the technical reference (`app/docs/technical.md`) for
  everything else. Keep them short and true.

## Running the tests

Everything runs against supvan-cups' simulated printer — no hardware needed.
On Debian or Ubuntu:

```bash
apt install python3-flask python3-pil python3-waitress python3-markdown poppler-utils \
            fonts-dejavu-core shellcheck build-essential pkg-config libdbus-1-dev
pip install playwright && playwright install --with-deps chromium     # browser tests

# supvan-cups with this project's patches (needs Rust 1.88+):
git clone https://github.com/heeen/supvan-cups /tmp/supvan-cups
git -C /tmp/supvan-cups checkout -b stickerbox 908430b89a7fa5bb6298155e1074b8af306ef5a0
git -C /tmp/supvan-cups am "$PWD"/patches/0*.patch
cargo build --release --locked --manifest-path /tmp/supvan-cups/Cargo.toml

SUPVAN_BIN=/tmp/supvan-cups/target/release/supvan-printer-app \
SUPVAN_CLONE=/tmp/supvan-cups  tests/run_tests.sh      # or: installer unit queue multi ui attack
```

The suites use their own ports (18080, 18631, 18632) and temporary folders, so
they are safe to run on a machine with Stickerbox installed. `tests/admin_unit.py`
needs root (it plants files as another user); without root it is skipped.
GitHub Actions runs all suites on every push (`.github/workflows/tests.yml`).

## supvan-cups patches

`patches/` holds commits on top of upstream supvan-cups, applied in order by
`install.sh`. They are MIT-licensed (like supvan-cups) so they can be offered
upstream. To change one: apply the series to a clone, amend or add commits,
run `cargo test` and `cargo clippy --workspace --all-targets -- -D warnings`,
and export them again with `git format-patch 908430b..HEAD -o patches/`. A
renamed or removed patch's old subject goes into `patches/RETIRED`, so
existing installs recognise it.

## Licence of contributions

By contributing you agree that your contribution is published under the
project's licence: GPL-3.0-or-later, and MIT for anything in `patches/`.
