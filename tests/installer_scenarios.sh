#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
# install.sh in simulated machines: a fresh one, an older install, revised
# patches, a modified source tree, foreign commits, a patch that doesn't
# apply, uninstall. System commands (apt-get, systemctl, make, curl, …) are
# stand-ins that record what happens; git is real. Needs a local clone of
# supvan-cups that contains the base commit:
#
#   SUPVAN_CLONE=/opt/supvan-cups bash tests/installer_scenarios.sh
set -uo pipefail
PKG="$(cd "$(dirname "$0")/.." && pwd)"
CLONE="${SUPVAN_CLONE:?set SUPVAN_CLONE to a supvan-cups clone}"
WORK="$(mktemp -d /tmp/installer-test.XXXXXX)"
trap '[[ -n ${KEEP:-} ]] || rm -rf "$WORK"' EXIT
pass=0; fail=0
check() {   # check "name" condition...
  local name=$1; shift
  if "$@"; then echo "ok   $name"; pass=$((pass + 1)); else echo "FAIL $name"; fail=$((fail + 1)); fi
}
has() { grep -qF -- "$1" "$OUT"; }
hasnt() { ! grep -qF -- "$1" "$OUT"; }

# ---------------------------------------------------------------- stand-ins
SHIMS="$WORK/shims"; mkdir -p "$SHIMS"
cat >"$SHIMS/dpkg-query" <<'EOF'
#!/bin/bash
pkg="${!#}"; grep -qx "$pkg" "$SB_PREFIX/fake/pkgs" 2>/dev/null && echo "install ok installed" || exit 1
EOF
cat >"$SHIMS/apt-get" <<'EOF'
#!/bin/bash
echo "apt-get $*" >>"$SB_PREFIX/fake/calls"
[[ $1 == install ]] || exit 0
for a in "$@"; do
  [[ $a == -* || $a == install ]] && continue
  echo "$a" >>"$SB_PREFIX/fake/pkgs"
  if [[ $a == avahi-daemon ]]; then
    mkdir -p "$SB_PREFIX/etc/avahi/services"
    printf '[server]\n#host-name=foo\nuse-ipv4=yes\n' >"$SB_PREFIX/etc/avahi/avahi-daemon.conf"
  fi
done
EOF
cat >"$SHIMS/systemctl" <<'EOF'
#!/bin/bash
S="$SB_PREFIX/fake/units"; mkdir -p "$S"
echo "systemctl $*" >>"$SB_PREFIX/fake/calls"
args=(); for a in "$@"; do [[ $a == -q || $a == --now ]] || args+=("$a"); done
now=0; [[ " $* " == *" --now "* ]] && now=1
cmd=${args[0]:-}; unit=${args[1]:-}
case $cmd in
  is-active) [[ -f $S/$unit ]] ;;
  start|restart) [[ $unit == supvan-printer-app && ! -x $SB_PREFIX/usr/bin/supvan-printer-app ]] && exit 1; touch "$S/$unit" ;;
  enable) (( now )) && touch "$S/$unit"; exit 0 ;;
  stop) rm -f "$S/$unit" ;;
  disable) (( now )) && rm -f "$S/$unit"; exit 0 ;;
  *) exit 0 ;;
esac
EOF
cat >"$SHIMS/journalctl" <<'EOF'
#!/bin/bash
echo "(journal)"
EOF
cat >"$SHIMS/make" <<'EOF'
#!/bin/bash
echo "make $*" >>"$SB_PREFIX/fake/calls"
dir=.; dest=""; target=""
while [[ $# -gt 0 ]]; do case $1 in -C) dir=$2; shift ;; DESTDIR=*) dest=${1#DESTDIR=} ;; *=*) ;; *) target=$1 ;; esac; shift; done
case $target in
  build) mkdir -p "$dir/target/release"
         git -C "$dir" rev-parse HEAD >"$dir/target/release/supvan-printer-app"
         cp "$dir/target/release/supvan-printer-app" "$dir/target/release/supvan-cli"
         chmod +x "$dir/target/release/"* ;;
  install) install -D -m 755 "$dir/target/release/supvan-printer-app" "$dest/usr/bin/supvan-printer-app"
           install -D -m 755 "$dir/target/release/supvan-cli" "$dest/usr/bin/supvan-cli" ;;
  uninstall) rm -f "$dest/usr/bin/supvan-printer-app" "$dest/usr/bin/supvan-cli" ;;
  clean) rm -rf "$dir/target" ;;
esac
EOF
cat >"$SHIMS/curl" <<'EOF'
#!/bin/bash
url="${!#}"
case $url in
  *:8631/*) [[ -f $SB_PREFIX/fake/units/supvan-printer-app && -f $SB_PREFIX/fake/printer ]] || exit 7
            echo '<a href="/ipp/print/supvan_t50">T50</a>' ;;
  */api/status|*/api/auth/status) [[ -f $SB_PREFIX/fake/units/stickerbox ]] || exit 7 ;;
  *) exit 7 ;;
esac
EOF
for c in udevadm ss swapon swapoff mkswap fallocate; do printf '#!/bin/bash\nexit 0\n' >"$SHIMS/$c"; done
chmod +x "$SHIMS"/*

APP_PKGS="python3 python3-flask python3-pil python3-waitress python3-markdown poppler-utils avahi-daemon avahi-utils fonts-dejavu-core fonts-dejavu-extra curl bluez git build-essential pkg-config libdbus-1-dev ca-certificates"

machine() {   # machine NAME: a new simulated root
  export SB_PREFIX="$WORK/$1"
  mkdir -p "$SB_PREFIX/fake" "$SB_PREFIX/run"
  : >"$SB_PREFIX/fake/calls"
}
run() {   # run [args] -> output in $OUT
  OUT="$SB_PREFIX/fake/out.$RANDOM"
  PATH="$SHIMS:$PATH" SUPVAN_REPO="$CLONE" bash "${INSTALLER:-$PKG/install.sh}" "$@" >"$OUT" 2>&1 </dev/null
  RC=$?
}
patches_in() { git -C "$SB_PREFIX/opt/supvan-cups" log --format=%s "908430b89a7fa5bb6298155e1074b8af306ef5a0..HEAD" | wc -l; }
NP=$(ls "$PKG"/patches/[0-9]*.patch | wc -l)

# ================================================================ fresh
echo "== fresh machine"
machine fresh
run --check
check "check: exits 0" test $RC -eq 0
check "check: lists packages, download, build, services, app, name" \
  bash -c "grep -q 'package(s)' '$OUT' && grep -q 'Download supvan-cups' '$OUT' && grep -q 'Build and install supvan-cups' '$OUT' && grep -q 'Install Stickerbox' '$OUT' && grep -q 'labels.local' '$OUT'"
check "check: changed nothing" test ! -e "$SB_PREFIX/opt"
touch "$SB_PREFIX/fake/printer"
run --yes
check "install: exits 0" test $RC -eq 0
check "install: all $NP patches on branch stickerbox" test "$(patches_in)" -eq "$NP"
check "install: branch is stickerbox" test "$(git -C "$SB_PREFIX/opt/supvan-cups" branch --show-current)" = stickerbox
check "install: program installed" test -x "$SB_PREFIX/usr/bin/supvan-printer-app"
check "install: settings written" test -f "$SB_PREFIX/etc/default/supvan-printer-app"
check "install: app copied with VERSION" test -f "$SB_PREFIX/opt/stickerbox/app/stickerbox.py" -a -f "$SB_PREFIX/opt/stickerbox/VERSION"
check "install: avahi name set" grep -qx "host-name=labels" "$SB_PREFIX/etc/avahi/avahi-daemon.conf"
check "install: printer found" has "Printer registered: supvan_t50"
check "install: All set" has "All set."
check "install: log written" test -s "$SB_PREFIX/var/log/stickerbox-install.log"
ADMIN="python3 $PKG/tools/stickerbox-admin --state $SB_PREFIX/var/lib/stickerbox"
check "access: set up, login on, app key" bash -c "$ADMIN status --short | grep -q 'configured=yes login=on password=yes appkey=yes'"
check "access: generated password shown on screen" has "Generated password:"
GEN_PW="$(sed -n 's/.*Generated password: \([a-z0-9-]*\).*/\1/p' "$OUT" | head -1)"
check "access: password not in the log" bash -c "test -n '$GEN_PW' && ! grep -q '$GEN_PW' '$SB_PREFIX/var/log/stickerbox-install.log'"
check "access: admin command linked" test -L "$SB_PREFIX/usr/local/sbin/stickerbox-admin"
run --login off --yes
check "--login off switches it off" bash -c "$ADMIN status --short | grep -q 'login=off'"
run --check
check "login off shows a warning" has "Login off - anyone on your network"
# A key made from a browser while the login was off (any device could have).
python3 -c "import sys; sys.path.insert(0, '$PKG/app'); import auth; from pathlib import Path; auth.Store(Path('$SB_PREFIX/var/lib/stickerbox')).create_key('Somebody', without_login=True)"
python3 -c "import sys; sys.path.insert(0, '$PKG/app'); import auth; from pathlib import Path; auth.Store(Path('$SB_PREFIX/var/lib/stickerbox')).create_key('Mine')"
run --login on --check
check "--login on: plan names the key made without a login" has "1 key(s) made without a login are revoked unless you keep them"
run --login on --yes
check "--login on --yes: lists and revokes the key made without a login" bash -c "grep -q 'Somebody' '$OUT' && grep -q 'They are revoked (--yes)' '$OUT' && $ADMIN key list | grep -q Mine && ! $ADMIN key list | grep -q Somebody"
check "--login on: on again, no new password needed" bash -c "$ADMIN status --short | grep -q 'login=on password=yes' && ! grep -q 'Generated password' '$OUT'"
run --check
check "again: nothing to do" has "Nothing to do"
: >"$SB_PREFIX/fake/calls"; run --yes
check "again: no make, no apt-get" bash -c "! grep -qE '^make|^apt-get' '$SB_PREFIX/fake/calls'"
run --check --hostname etiketten
check "new --hostname is planned" has "labels.local -> etiketten.local"
run --rebuild --check
check "--rebuild plans a build" has "Build and install supvan-cups"
: >"$SB_PREFIX/fake/calls"; run --rebuild --yes
check "build uses the lock file (--locked)" grep -q 'CARGO=cargo --locked' "$SB_PREFIX/fake/calls"
check "--rebuild builds without cleaning" bash -c "grep -q 'build' '$SB_PREFIX/fake/calls' && ! grep -q 'clean' '$SB_PREFIX/fake/calls'"
run --clean-build --check
check "--clean-build plans a build from scratch" has "Build supvan-cups from scratch"
: >"$SB_PREFIX/fake/calls"; run --clean-build --yes
check "--clean-build cleans before building" bash -c "grep 'make' '$SB_PREFIX/fake/calls' | head -2 | tr '\n' ' ' | grep -q 'clean.*build'"
check "--clean-build keeps the settings" test -f "$SB_PREFIX/etc/default/supvan-printer-app"
check "log has the commands' full output" grep -q '    | ' "$SB_PREFIX/var/log/stickerbox-install.log"

echo "== printing: local (new installs) / network"
check "printing: a new install is local" grep -qx "SUPVAN_HOST=127.0.0.1" "$SB_PREFIX/etc/default/supvan-printer-app"
run --printing network --check
check "printing: switch planned" has "Switch printing to network"
run --printing network --yes
check "printing network: setting commented out" bash -c "! grep -q '^SUPVAN_HOST=' '$SB_PREFIX/etc/default/supvan-printer-app'"
run --yes
check "printing: an existing install keeps network" bash -c "! grep -q '^SUPVAN_HOST=' '$SB_PREFIX/etc/default/supvan-printer-app'"
run --printing local --yes
check "printing local: SUPVAN_HOST=127.0.0.1" grep -qx "SUPVAN_HOST=127.0.0.1" "$SB_PREFIX/etc/default/supvan-printer-app"
check "printing local: one SUPVAN_HOST line" test "$(grep -c 'SUPVAN_HOST=' "$SB_PREFIX/etc/default/supvan-printer-app")" -eq 1
run --printing local --yes
check "printing local: shown, nothing to do" bash -c "grep -q 'this machine only' '$OUT' && grep -q 'Nothing to do' '$OUT'"
run --printing elsewhere
check "bad --printing refused" test $RC -eq 2

echo "== fresh install with --login off and headless"
machine fresh2
touch "$SB_PREFIX/fake/printer"
mkdir -p "$SB_PREFIX/tmp/.local/state"; echo '{"printers": []}' >"$SB_PREFIX/tmp/.local/state/supvan-printer-app.state.json"
run --login off --yes
check "fresh: a printer list in /tmp is not taken over" bash -c "! grep -q 'Moved the printer registration' '$OUT'"
check "fresh --login off: login off, no password made" bash -c "python3 $PKG/tools/stickerbox-admin --state $SB_PREFIX/var/lib/stickerbox status --short | grep -q 'login=off password=no appkey=yes' && ! grep -q 'Generated password' '$OUT'"
machine fresh3
run --headless --yes
check "fresh headless: app key, no password question" bash -c "python3 $PKG/tools/stickerbox-admin --state $SB_PREFIX/var/lib/stickerbox status --short | grep -q 'appkey=yes' && ! grep -q 'Generated password' '$OUT' && grep -q 'stickerbox-admin key create' '$OUT'"
export SB_PREFIX="$WORK/fresh"

echo "== headless mode"
run --headless --check
check "headless: switch planned" has "Switch to headless mode"
run --headless --yes
check "headless: setting written" grep -qx "STICKERBOX_HEADLESS=1" "$SB_PREFIX/etc/default/stickerbox"
check "headless: no web-interface announcement" test ! -e "$SB_PREFIX/etc/avahi/services/stickerbox.service"
check "headless: avahi name kept" grep -qx "host-name=labels" "$SB_PREFIX/etc/avahi/avahi-daemon.conf"
check "headless: final note" has "Headless: no web interface"
run --check
check "headless: stays headless without the flag, nothing to do" bash -c "grep -q 'Mode: headless' '$OUT' && grep -q 'Nothing to do' '$OUT'"
run --web-ui --yes
check "web-ui: setting back to 0" grep -qx "STICKERBOX_HEADLESS=0" "$SB_PREFIX/etc/default/stickerbox"
check "web-ui: announcement back" test -f "$SB_PREFIX/etc/avahi/services/stickerbox.service"
check "web-ui: one setting line only" test "$(grep -c '^STICKERBOX_HEADLESS=' "$SB_PREFIX/etc/default/stickerbox")" -eq 1

echo "== live view on a terminal"
OUT="$SB_PREFIX/fake/out.tty"
PATH="$SHIMS:$PATH" SUPVAN_REPO="$CLONE" script -qec "bash '$PKG/install.sh' --rebuild --yes" /dev/null </dev/null >"$OUT" 2>&1
check "live: result lines" bash -c "grep -q '\[ ok \].* Compile supvan-cups (' '$OUT'"
check "live: command shown while running" bash -c "grep -q 'make -C' '$OUT'"
check "install.sh is plain ASCII" bash -c "! LC_ALL=C grep -q '[^ -~[:space:]]' '$PKG/install.sh'"

# ================================================================ older install
echo "== older install (patches 1–11, old settings, old app)"
machine old
mkdir -p "$SB_PREFIX/opt" "$SB_PREFIX/etc/default" "$SB_PREFIX/etc/systemd/system" "$SB_PREFIX/usr/bin" "$SB_PREFIX/etc/avahi/services"
echo "$APP_PKGS" | tr ' ' '\n' >"$SB_PREFIX/fake/pkgs"
git clone -q "$CLONE" "$SB_PREFIX/opt/supvan-cups"
( cd "$SB_PREFIX/opt/supvan-cups" && git checkout -q -B master 908430b89a7fa5bb6298155e1074b8af306ef5a0 \
  && git -c user.name=me -c user.email=me@x am -q "$PKG"/patches/00{01..11}-*.patch )
PATH="$SHIMS:$PATH" make -C "$SB_PREFIX/opt/supvan-cups" build
PATH="$SHIMS:$PATH" make -C "$SB_PREFIX/opt/supvan-cups" install DESTDIR="$SB_PREFIX"
cat >"$SB_PREFIX/etc/default/supvan-printer-app" <<'EOF'
SUPVAN_ROTATE=90
#RUST_LOG=info
EOF
echo "[Service]" >"$SB_PREFIX/etc/systemd/system/supvan-printer-app.service"
mkdir -p "$SB_PREFIX/etc/systemd/system/supvan-printer-app.service.d"
echo "[Service]" >"$SB_PREFIX/etc/systemd/system/supvan-printer-app.service.d/debug.conf"
mkdir -p "$SB_PREFIX/opt/stickerbox"; cp -r "$PKG/app" "$SB_PREFIX/opt/stickerbox/app"
echo "# OLD-MARKER-4711" >>"$SB_PREFIX/opt/stickerbox/app/stickerbox.py"
cp "$PKG/systemd/stickerbox.service" "$SB_PREFIX/etc/systemd/system/"
printf '[server]\nhost-name=labels\n' >"$SB_PREFIX/etc/avahi/avahi-daemon.conf"
cp "$PKG/avahi/stickerbox.service" "$SB_PREFIX/etc/avahi/services/"
mkdir -p "$SB_PREFIX/fake/units"; touch "$SB_PREFIX/fake/units/"{supvan-printer-app,stickerbox,avahi-daemon} "$SB_PREFIX/fake/printer"
touch -d '2030-01-01' "$SB_PREFIX/opt/supvan-cups/target/release/supvan-printer-app"
run --check
check "status: 11 of $NP patches" has "Source has 11 of $NP patches"
check "status: built (no marker, same binary)" has "Built from the current source"
check "status: older app" has "Installed (older version)"
check "status: RUST_LOG off" has "RUST_LOG=info is off"
check "status: new settings listed" has "SUPVAN_RESUME_FEED"
check "status: old override file" has "debug.conf"
check "plan: apply new patches, no download, no packages" \
  bash -c "grep -q 'Apply $((NP - 11)) new patch' '$OUT' && ! grep -q 'Download' '$OUT' && ! grep -q 'package(s)' '$OUT'"
check "plan: network name untouched" hasnt "Network name labels.local and"
run --yes
check "update: exits 0" test $RC -eq 0
check "update: all patches" test "$(patches_in)" -eq "$NP"
check "update: stays on the user's branch" test "$(git -C "$SB_PREFIX/opt/supvan-cups" branch --show-current)" = master
check "update: new binary installed" cmp -s "$SB_PREFIX/opt/supvan-cups/target/release/supvan-printer-app" "$SB_PREFIX/usr/bin/supvan-printer-app"
check "update: SUPVAN_ROTATE=90 kept" grep -qx "SUPVAN_ROTATE=90" "$SB_PREFIX/etc/default/supvan-printer-app"
check "update: RUST_LOG turned on" grep -qx "RUST_LOG=info" "$SB_PREFIX/etc/default/supvan-printer-app"
check "update: new setting added commented" grep -q "^#SUPVAN_RESUME_FEED=1" "$SB_PREFIX/etc/default/supvan-printer-app"
check "update: settings backup" test -f "$SB_PREFIX/etc/default/supvan-printer-app.bak"
check "update: debug.conf removed" test ! -e "$SB_PREFIX/etc/systemd/system/supvan-printer-app.service.d/debug.conf"
check "update: app replaced, old kept" bash -c "! grep -q 'OLD-MARKER-4711' '$SB_PREFIX/opt/stickerbox/app/stickerbox.py' && grep -q 'OLD-MARKER-4711' '$SB_PREFIX/opt/stickerbox/app.old/stickerbox.py'"
check "update: service stopped for install, running after" bash -c "grep -q 'systemctl stop supvan-printer-app' '$SB_PREFIX/fake/calls' && test -f '$SB_PREFIX/fake/units/supvan-printer-app'"
run --check
check "after update: nothing to do" has "Nothing to do"
grep -c "Added by install.sh" "$SB_PREFIX/etc/default/supvan-printer-app" >"$WORK/n1"
run --yes
check "settings not added twice" test "$(grep -c 'Added by install.sh' "$SB_PREFIX/etc/default/supvan-printer-app")" -eq "$(cat "$WORK/n1")"

# ================================================================ revised patch
echo "== a patch was revised in a newer package"
REV="$WORK/pkg-revised"; cp -r "$PKG" "$REV"
last=$(ls "$REV"/patches/[0-9]*.patch | tail -1)
python3 - "$last" <<'PY'
import sys; p = sys.argv[1]; s = open(p).read()
import re
h = s.index("\n@@ ", s.index("diff --git"))   # first hunk
i = re.compile(r"\n\+(?!\+\+)").search(s, h).start()   # its first added line
j = s.index("\n", i + 1)
s = s[:j] + "\n+// revised" + s[j:]   # one more added line after it
hdr_end = s.index("\n", h + 1)
hdr = s[h + 1:hdr_end]
m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)", hdr)
a, b, c, d, rest = m.groups()
new = f"@@ -{a}{',' + b if b else ''} +{c},{int(d or 1) + 1} @@{rest}"
s = s[:h + 1] + new + s[hdr_end:]
open(p, "w").write(s)
PY
INSTALLER="$REV/install.sh" run --check
check "status: older version of the patches" has "older version of the patches"
check "plan: rebuild the branch with a backup" has "Rebuild the patch branch"
INSTALLER="$REV/install.sh" run --yes
check "revised: exits 0" test $RC -eq 0
check "revised: backup branch kept" bash -c "git -C '$SB_PREFIX/opt/supvan-cups' branch | grep -q stickerbox-backup-"
check "revised: revised patch in place" bash -c "git -C '$SB_PREFIX/opt/supvan-cups' show HEAD | grep -q '// revised'"
check "revised: on branch stickerbox, $NP patches" bash -c "test \"\$(git -C '$SB_PREFIX/opt/supvan-cups' branch --show-current)\" = stickerbox && test $(patches_in) -eq $NP"

# ================================================================ renamed patch
echo "== a patch was renamed in a newer package (listed in patches/RETIRED)"
REN="$WORK/pkg-renamed"; cp -r "$PKG" "$REN"
last=$(ls "$REN"/patches/[0-9]*.patch | tail -1)
old_subject="$(git mailinfo /dev/null /dev/null <"$last" | sed -n 's/^Subject: //p')"
python3 - "$last" <<'PY2'
import re, sys
p = sys.argv[1]; s = open(p).read()
# The Subject header may be folded over several lines.
s = re.sub(r"^Subject: .*(?:\n[ \t].*)*", "Subject: [PATCH] A new name for the last patch", s, count=1, flags=re.M)
open(p, "w").write(s)
PY2
echo "$old_subject" >>"$REN/patches/RETIRED"
INSTALLER="$REN/install.sh" run --check
check "renamed: rebuild planned, not foreign" bash -c "grep -q 'Rebuild the patch branch' '$OUT' && ! grep -q 'unknown commit' '$OUT'"
INSTALLER="$REN/install.sh" run --yes
check "renamed: new name in the history" bash -c "git -C '$SB_PREFIX/opt/supvan-cups' log -1 --format=%s | grep -qx 'A new name for the last patch'"
sed -i '$d' "$REN/patches/RETIRED"
INSTALLER="$REN/install.sh" run --check
check "renamed, not in RETIRED: own commits recognised by content" has "Source has all"

# ================================================================ dirty tree
echo "== modified source tree"
echo "// mine" >>"$SB_PREFIX/opt/supvan-cups/Makefile"
run --check
check "dirty: reported and left alone" has "has uncommitted changes"
check "dirty: no build planned" hasnt "Build and install supvan-cups"
git -C "$SB_PREFIX/opt/supvan-cups" checkout -q -- Makefile

# ================================================================ foreign commits
echo "== own commits on top"
machine foreign
echo "$APP_PKGS" | tr ' ' '\n' >"$SB_PREFIX/fake/pkgs"
mkdir -p "$SB_PREFIX/opt"; git clone -q "$CLONE" "$SB_PREFIX/opt/supvan-cups"
( cd "$SB_PREFIX/opt/supvan-cups" && git checkout -q -B master 908430b89a7fa5bb6298155e1074b8af306ef5a0 \
  && git -c user.name=me -c user.email=me@x am -q "$PKG"/patches/00{01..05}-*.patch \
  && echo x >mine.txt && git add mine.txt && git -c user.name=me -c user.email=me@x commit -qm "My own change" )
run --check
check "foreign: unknown commit shown" has "unknown commit: My own change"
check "foreign: missing patches planned on top" has "Apply $((NP - 5)) missing patch(es)"
run --yes
check "foreign: own commit kept" bash -c "git -C '$SB_PREFIX/opt/supvan-cups' log --format=%s | grep -qx 'My own change'"
check "foreign: all patches present" test "$(patches_in)" -eq $((NP + 1))

# ================================================================ patch doesn't apply
echo "== a patch that doesn't apply"
machine conflict
echo "$APP_PKGS" | tr ' ' '\n' >"$SB_PREFIX/fake/pkgs"
mkdir -p "$SB_PREFIX/opt"; git clone -q "$CLONE" "$SB_PREFIX/opt/supvan-cups"
( cd "$SB_PREFIX/opt/supvan-cups" && git checkout -q -B master 908430b89a7fa5bb6298155e1074b8af306ef5a0 \
  && git -c user.name=me -c user.email=me@x am -q "$PKG"/patches/00{01..11}-*.patch \
  && git apply "$(ls "$PKG"/patches/0012-*.patch)" \
  && sed -i 's/MAX_EXCLUDED_RANGES: usize = 64/MAX_EXCLUDED_RANGES: usize = 65/' crates/supvan-app/src/job.rs && git add -A \
  && git -c user.name=me -c user.email=me@x commit -qm "My own version of patch 12" )
mkdir -p "$SB_PREFIX/etc/avahi/services"; printf '[server]\n' >"$SB_PREFIX/etc/avahi/avahi-daemon.conf"
before=$(git -C "$SB_PREFIX/opt/supvan-cups" rev-parse HEAD)
run --yes
check "conflict: stops with an error" test $RC -ne 0
check "conflict: explains" has "doesn't apply"
check "conflict: source unchanged, no am in progress" bash -c "test \"\$(git -C '$SB_PREFIX/opt/supvan-cups' rev-parse HEAD)\" = $before && test ! -d '$SB_PREFIX/opt/supvan-cups/.git/rebase-apply'"

# ================================================================ printers
echo "== printers"
export SB_PREFIX="$WORK/fresh" SB_PRINTER_WAIT=1
: >"$SB_PREFIX/fake/calls"
run --remove-printer supvan_t50 --yes
check "remove-printer: on the ignore list" grep -qx "SUPVAN_IGNORE=supvan_t50" "$SB_PREFIX/etc/default/supvan-printer-app"
check "remove-printer: printer server restarted" grep -q "systemctl restart supvan-printer-app" "$SB_PREFIX/fake/calls"
check "remove-printer: other settings kept" grep -qx "RUST_LOG=info" "$SB_PREFIX/etc/default/supvan-printer-app"
run --remove-printer other_one --yes
check "remove-printer: a second one is added to the list" grep -qx "SUPVAN_IGNORE=supvan_t50,other_one" "$SB_PREFIX/etc/default/supvan-printer-app"
run --add-printer supvan_t50 --yes
check "add-printer NAME: taken off the list" grep -qx "SUPVAN_IGNORE=other_one" "$SB_PREFIX/etc/default/supvan-printer-app"
run --add-printer other_one --yes
check "add-printer: list empty, setting line gone" bash -c "! grep -q '^SUPVAN_IGNORE=' '$SB_PREFIX/etc/default/supvan-printer-app'"
check "add-printer: says what it does" has "Looking..."
run --remove-printer 'Bad;Name' --yes
check "bad printer name refused" test $RC -eq 2
run --remove-printer
check "--remove-printer without a name refused" test $RC -eq 2
run --check --add-printer
check "--check --add-printer refused" test $RC -eq 2
unset SB_PRINTER_WAIT

# ================================================================ earlier names
# An install under an earlier name (Labelwerk until 1.0.2, Label Studio
# before that): made from the fresh machine by giving everything its old
# name; the data in the private/ layout systemd uses with DynamicUser.
old_name_scenario() {
  local o=$1 title=$2 envp=$3 version=$4
  echo "== install under an earlier name ($title)"
  rm -rf "$WORK/old-$o"; cp -a "$WORK/fresh" "$WORK/old-$o"; machine "old-$o"
  O="$SB_PREFIX"
  mv "$O/opt/stickerbox" "$O/opt/$o"; mv "$O/opt/$o/app/stickerbox.py" "$O/opt/$o/app/$o.py"
  mv "$O/opt/$o/tools/stickerbox-admin" "$O/opt/$o/tools/$o-admin"
  echo "$version" >"$O/opt/$o/VERSION"
  mkdir -p "$O/var/lib/private" "$O/var/lib/stickerbox/templates"
  echo '{"id": "0123456789abcdef0123456789abcdef", "name": "Kept", "size": "40x30", "elements": []}' \
    >"$O/var/lib/stickerbox/templates/0123456789abcdef0123456789abcdef.json"
  mv "$O/var/lib/stickerbox" "$O/var/lib/private/$o"; ln -s "private/$o" "$O/var/lib/$o"
  sed "s/STICKERBOX_/$envp/g" "$O/etc/default/stickerbox" >"$O/etc/default/$o"; rm "$O/etc/default/stickerbox"
  echo "${envp}PORT=8080" >>"$O/etc/default/$o"
  mv "$O/etc/systemd/system/stickerbox.service" "$O/etc/systemd/system/$o.service"
  mv "$O/fake/units/stickerbox" "$O/fake/units/$o"
  rm "$O/usr/local/sbin/stickerbox-admin"; ln -s "$O/opt/$o/tools/$o-admin" "$O/usr/local/sbin/$o-admin"
  mv "$O/etc/avahi/services/stickerbox.service" "$O/etc/avahi/services/$o.service"
  git -C "$O/opt/supvan-cups" branch -m stickerbox "$o"
  mv "$O/opt/supvan-cups/target/.stickerbox-built" "$O/opt/supvan-cups/target/.$o-built"
  run --check
  check "$title: --check says it will be moved" has "Found an install under an earlier name: $title"
  check "$title: --check moved nothing" test -L "$O/var/lib/$o" -a -d "$O/opt/$o" -a -f "$O/etc/default/$o"
  run --add-printer --yes
  check "$title: printer commands ask to run install.sh first" bash -c "test $RC -eq 2 && grep -q 'earlier name' '$OUT'"
  : >"$O/fake/calls"
  run --yes
  check "$title: exits 0" test $RC -eq 0
  check "$title: old service stopped and disabled" grep -q "systemctl disable --now $o" "$O/fake/calls"
  check "$title: data moved (private layout), old link gone" \
    test -f "$O/var/lib/private/stickerbox/auth.json" -a -f "$O/var/lib/private/stickerbox/templates/0123456789abcdef0123456789abcdef.json" -a ! -e "$O/var/lib/$o"
  check "$title: settings moved and renamed, old file kept as .bak" \
    bash -c "grep -qx 'STICKERBOX_PORT=8080' '$O/etc/default/stickerbox' && ! grep -q $envp '$O/etc/default/stickerbox' && test -f '$O/etc/default/$o.bak'"
  check "$title: program moved and updated" test ! -e "$O/opt/$o" -a -f "$O/opt/stickerbox/app/stickerbox.py"
  check "$title: new service, old one gone" test -f "$O/etc/systemd/system/stickerbox.service" -a ! -e "$O/etc/systemd/system/$o.service"
  check "$title: Avahi announcement renamed" test -f "$O/etc/avahi/services/stickerbox.service" -a ! -e "$O/etc/avahi/services/$o.service"
  check "$title: stickerbox-admin, and $o-admin still works" \
    bash -c "test -L '$O/usr/local/sbin/stickerbox-admin' && test \"\$(readlink '$O/usr/local/sbin/$o-admin')\" = '$O/opt/stickerbox/tools/stickerbox-admin'"
  check "$title: supvan-cups branch renamed, no rebuild" \
    bash -c "test \"\$(git -C '$O/opt/supvan-cups' branch --show-current)\" = stickerbox && ! grep -q '^make.*build' '$O/fake/calls'"
  check "$title: no new password asked (access kept)" bash -c "! grep -q 'Generated password' '$OUT' && ! grep -q 'Set up access' '$OUT'"
  check "$title: runs on the old port" has "port 8080"
  run --check
  check "$title: afterwards nothing to do" has "Nothing to do"
}
old_name_scenario labelwerk "Labelwerk" LABELWERK_ "1.0.2"
old_name_scenario labelstudio "Label Studio" LABELSTUDIO_ "2026.12.25-1"

# A machine that went Label Studio -> Labelwerk keeps a labelstudio-admin link
# into /opt/labelwerk: moving to Stickerbox points it (and labelwerk-admin) at
# the new tool.
echo "== Label Studio -> Labelwerk -> Stickerbox: both old command names"
rm -rf "$WORK/old-both"; cp -a "$WORK/fresh" "$WORK/old-both"; machine old-both
O="$SB_PREFIX"
mv "$O/opt/stickerbox" "$O/opt/labelwerk"; mv "$O/opt/labelwerk/tools/stickerbox-admin" "$O/opt/labelwerk/tools/labelwerk-admin"
mv "$O/etc/systemd/system/stickerbox.service" "$O/etc/systemd/system/labelwerk.service"; mv "$O/fake/units/stickerbox" "$O/fake/units/labelwerk"
mv "$O/var/lib/stickerbox" "$O/var/lib/labelwerk"
sed "s/STICKERBOX_/LABELWERK_/g" "$O/etc/default/stickerbox" >"$O/etc/default/labelwerk"; rm "$O/etc/default/stickerbox"
rm "$O/usr/local/sbin/stickerbox-admin"
ln -s "$O/opt/labelwerk/tools/labelwerk-admin" "$O/usr/local/sbin/labelwerk-admin"
ln -s "$O/opt/labelwerk/tools/labelwerk-admin" "$O/usr/local/sbin/labelstudio-admin"
run --yes
check "both: exits 0, data moved" test $RC -eq 0 -a -d "$O/var/lib/stickerbox" -a ! -e "$O/var/lib/labelwerk"
check "both: labelwerk-admin and labelstudio-admin point at stickerbox-admin" \
  bash -c "for n in labelwerk labelstudio; do test \"\$(readlink '$O/usr/local/sbin/'\$n-admin)\" = '$O/opt/stickerbox/tools/stickerbox-admin' || exit 1; done"
check "both: the old command names really run" bash -c "'$O/usr/local/sbin/labelwerk-admin' --help | grep -q stickerbox-admin"

# ================================================================ uninstall
echo "== uninstall"
export SB_PREFIX="$WORK/fresh"
run --uninstall --yes
check "uninstall: services and programs gone" bash -c "test ! -e '$SB_PREFIX/opt/stickerbox' -a ! -e '$SB_PREFIX/usr/bin/supvan-printer-app' -a ! -e '$SB_PREFIX/etc/systemd/system/stickerbox.service'"
check "uninstall: settings and source kept" bash -c "test -f '$SB_PREFIX/etc/default/supvan-printer-app' -a -d '$SB_PREFIX/opt/supvan-cups'"
check "uninstall: avahi restored" bash -c "! grep -qx 'host-name=labels' '$SB_PREFIX/etc/avahi/avahi-daemon.conf'"
run --uninstall --purge --yes
check "purge: settings and source gone" bash -c "test ! -e '$SB_PREFIX/etc/default/supvan-printer-app' -a ! -e '$SB_PREFIX/opt/supvan-cups'"
run --check --uninstall
check "--check --uninstall refused" test $RC -eq 2
run --purge
check "--purge alone refused" test $RC -eq 2
run --hostname 'bad name!'
check "bad --hostname refused" test $RC -eq 2

echo
echo "$pass passed, $fail failed"
(( fail == 0 ))
