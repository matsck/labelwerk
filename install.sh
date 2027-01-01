#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
# Stickerbox - installer and updater for Debian 12/13 (run as root).
#
#   ./install.sh                  look at this machine, show what's installed and
#                                 what would change, then ask before every step
#   ./install.sh --check          only show that overview; change nothing
#   ./install.sh --yes            do every step without asking (unattended)
#   ./install.sh --hostname NAME  network name NAME.local (new installs: labels;
#                                 an existing name is kept unless you give one)
#   ./install.sh --rebuild        run the supvan-cups build again even if nothing
#                                 changed (recompiles only what needs it)
#   ./install.sh --clean-build    build supvan-cups from scratch: delete the
#                                 compiled files first (several minutes; your
#                                 settings and data are not touched)
#   ./install.sh --headless       Stickerbox without web interface, API only
#                                 (for Home Assistant); --web-ui switches back
#   ./install.sh --login on|off   security: on (default) = every browser needs the
#                                 password once; off = browsers get in without
#                                 one. Programs always need a key.
#   ./install.sh --printing network|local
#                                 local (default for new installs) = only this
#                                 machine prints through port 8631 (Stickerbox,
#                                 Home Assistant through it); network = any
#                                 device may print there from its print dialog
#                                 (Windows/macOS, no login; deprecated - the
#                                 upload in Stickerbox replaces it)
#   ./install.sh --add-printer [NAME]
#                                 look for printers (turn them on near this
#                                 machine first); NAME takes a removed one back
#   ./install.sh --remove-printer NAME
#                                 stop using a printer (see stickerbox-admin
#                                 printer list for the names)
#   ./install.sh --plain          show all output of every command instead of
#                                 the live view of its last lines
#   ./install.sh --uninstall      remove the services and programs; keeps your
#                                 data, settings and the supvan-cups source
#   ./install.sh --uninstall --purge   ... and remove those too
#
# The same script sets up a fresh machine and updates an existing one: every
# step first checks what is there and only does what is missing or outdated.
# Your settings (/etc/default/*), templates, queue and the printer's
# registration are always kept. Every run is logged to
# /var/log/stickerbox-install.log, with the full output of every command.
set -Eeuo pipefail
shopt -s nullglob

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ----------------------------------------------------------------- settings
# SB_PREFIX moves every system path (used by the installer's own tests).
P="${SB_PREFIX:-}"
OPT="$P/opt/stickerbox"
SRC="$P/opt/supvan-cups"
UNITS="$P/etc/systemd/system"
DEFAULTS="$P/etc/default"
BIN="$P/usr/bin"
SBIN="$P/usr/local/sbin"
VARLIB="$P/var/lib"
CREDSTORE="$P/etc/credstore"   # root-only secrets, handed to services as systemd credentials
CONFIG_KEY="$CREDSTORE/supvan-printer-app.config-key"
AVAHI="$P/etc/avahi"
LOG="$P/var/log/stickerbox-install.log"
LOCK="$P/run/stickerbox-install.lock"
SWAPFILE="$P/var/cache/stickerbox-build.swap"   # root's folder: no one else can plant a file there

# supvan-cups upstream and the commit our patches are made for.
SUPVAN_REPO="${SUPVAN_REPO:-https://github.com/heeen/supvan-cups}"
SUPVAN_BASE="${SUPVAN_BASE:-908430b89a7fa5bb6298155e1074b8af306ef5a0}"
SUPVAN_BRANCH="stickerbox"
RUST_MIN="1.88"            # upstream uses let-chains (Rust 1.88+)
BUILD_DISK_MB=3000         # Rust toolchain + build directory
BUILD_MEM_MB=1500          # RAM + swap the compiler wants

APP_PKGS=(python3 python3-flask python3-pil python3-waitress python3-markdown
          poppler-utils avahi-daemon avahi-utils fonts-dejavu-core fonts-dejavu-extra
          curl bluez)
BUILD_PKGS=(git build-essential pkg-config libdbus-1-dev ca-certificates)

PKG_VERSION="$(cat "$HERE/VERSION" 2>/dev/null || echo unknown)"

# ----------------------------------------------------------------- options
YES=0; CHECK=0; REBUILD=0; CLEAN=0; WANT_LOGIN=""; WANT_PRINTING=""; UNINSTALL=0; PURGE=0; MDNS_NAME=""; PLAIN=0; WANT_MODE=""
PRINTER_ACTION=""; PRINTER_NAME=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --yes|-y) YES=1 ;;
    --check|-n) CHECK=1 ;;
    --rebuild) REBUILD=1 ;;
    --clean-build) REBUILD=1; CLEAN=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --purge) PURGE=1 ;;
    --plain) PLAIN=1 ;;
    --headless) WANT_MODE="headless" ;;
    --web-ui) WANT_MODE="web" ;;
    --printing)
      WANT_PRINTING="${2:-}"; shift
      [[ $WANT_PRINTING == network || $WANT_PRINTING == local ]] || { echo "--printing needs network or local" >&2; exit 2; } ;;
    --login)
      WANT_LOGIN="${2:-}"; shift
      [[ $WANT_LOGIN == on || $WANT_LOGIN == off ]] || { echo "--login needs on or off" >&2; exit 2; } ;;
    --hostname)
      MDNS_NAME="${2:-}"; shift
      [[ $MDNS_NAME =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]] \
        || { echo "--hostname needs a name of letters, digits and -" >&2; exit 2; } ;;
    --add-printer)
      PRINTER_ACTION="add"
      if [[ -n ${2:-} && ${2:0:1} != "-" ]]; then PRINTER_NAME="$2"; shift; fi ;;
    --remove-printer)
      PRINTER_ACTION="remove"; PRINTER_NAME="${2:-}"; shift
      [[ -n $PRINTER_NAME ]] || { echo "--remove-printer needs the printer's name (stickerbox-admin printer list)" >&2; exit 2; } ;;
    -h|--help) awk 'NR > 1 && /^# (SPDX|Copyright)/ { next } NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done
if (( PURGE && !UNINSTALL )); then echo "--purge only goes with --uninstall" >&2; exit 2; fi
if [[ -n $PRINTER_NAME && ! $PRINTER_NAME =~ ^[a-z0-9_]{1,64}$ ]]; then
  echo "Printer names are lower case letters, digits and _ (see: stickerbox-admin printer list)" >&2; exit 2
fi
if [[ -n $PRINTER_ACTION ]] && (( CHECK || UNINSTALL )); then
  echo "--add-printer / --remove-printer don't go together with --check or --uninstall." >&2; exit 2
fi

# ----------------------------------------------------------------- output
# Plain ASCII. On a terminal: colours, and a live view of each command (its
# last lines, redrawn in place, collapsed to one line when it ends).
LIVE=0
if [[ -t 1 ]]; then
  B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; D=$'\033[2m'; N=$'\033[0m'
  (( PLAIN )) || LIVE=1
else B=""; G=""; Y=""; R=""; D=""; N=""; fi
LOGGING=0
COLS=$(tput cols 2>/dev/null || echo 80); (( COLS > 20 )) || COLS=80
ROWS=$(tput lines 2>/dev/null || echo 24); (( ROWS > 5 )) || ROWS=24
# While a step runs, count the screen lines it prints, so that a step that
# worked can be collapsed to one line. Warnings, failures and notes you
# should know about (keep) are printed again under that line.
STEP_ACTIVE=0; STEP_LINES=0; STEP_FAILED=0; STEP_KEEP=()
rows_for() { local n=${#1}; (( n > 0 )) || n=1; echo $(( (n + COLS - 1) / COLS )); }
logline() { (( LOGGING )) && printf '%s\n' "$*" >>"$LOG"; return 0; }
say() {
  printf '%s\n' "$1"; logline "$2"
  if (( STEP_ACTIVE )); then STEP_LINES=$(( STEP_LINES + $(rows_for "$2") )); fi
  return 0
}
bold() { say "$B$*$N" "$*"; }
note() { say "  $*" "  $*"; }
keep() { say "  $*" "  $*"; STEP_KEEP+=("  $*"); }
good() { say "  ${G}[ ok ]${N} $*" "  [ ok ] $*"; }
todo() { say "  ${Y}[todo]${N} $*" "  [todo] $*"; STEP_KEEP+=("  ${Y}[todo]${N} $*"); }
bad()  { say "  ${R}[FAIL]${N} $*" "  [FAIL] $*"; STEP_FAILED=1; }
dim()  { say "  $D$*$N" "  $*"; }
# A secret (a generated password): on the screen, kept after the step
# collapses, but never written to the log.
secret() {
  printf '  %s\n' "$*"
  if (( STEP_ACTIVE )); then STEP_LINES=$(( STEP_LINES + $(rows_for "  $*") )); fi
  STEP_KEEP+=("  $*"); logline "  (a secret was shown on the screen; not logged)"
}
die()  { bad "$*"; exit 1; }

ask() {   # ask "question" -> 0 = yes
  if (( YES )); then note "$1 -> yes (--yes)"; return 0; fi
  local reply
  read -r -p "  $1 [y/N] " reply </dev/tty || reply=""
  logline "  $1 [y/N] $reply"
  if (( STEP_ACTIVE )); then STEP_LINES=$(( STEP_LINES + $(rows_for "  $1 [y/N] $reply") )); fi
  [[ $reply =~ ^[YyJj] ]]
}

hms() { local s=$1; if (( s < 60 )); then printf '%ds' "$s"; else printf '%dm%02ds' $((s / 60)) $((s % 60)); fi; }

# run "what" command... -- runs a command and shows what happens: the command
# itself and, while it runs, its last lines in a small window (like docker's
# build view); afterwards one line with the result and the time it took. With
# --plain or without a terminal, all output is shown. The full output always
# goes to the log. Returns the command's exit status.
RUN_PID=""; RUN_TMP=""
# What a terminal would show of raw output: the last \r-segment of each line,
# no colour codes, no blank lines.
screen_text() { tr -d '\000' <"$1" | awk -F'\r' '{print $NF}' | sed -e 's/\x1b\[[0-9;?]*[A-Za-z]//g' -e '/^[[:space:]]*$/d'; }
run() {
  local what=$1; shift
  local tmp start rc=0 win=6 view
  [[ $what == Compile* ]] && win=12
  tmp="$(mktemp)"; RUN_TMP=$tmp; view="$tmp.view"; start=$SECONDS
  logline "  \$ $*"
  if (( LIVE )); then
    "$@" >"$tmp" 2>&1 </dev/null &
    RUN_PID=$!
    local spin='|/-\' i=0 drawn=0 line bar pct head tail_txt
    while kill -0 "$RUN_PID" 2>/dev/null; do
      # cargo's progress frames are \r-separated: every frame is a line here
      tr -d '\000' <"$tmp" | tr '\r' '\n' | sed -e 's/\x1b\[[0-9;?]*[A-Za-z]//g' -e '/^[[:space:]]*$/d' >"$view"
      bar="$(grep -a '^ *Building \[' "$view" | tail -1 || true)"
      pct=""
      if [[ $bar =~ \]\ ([0-9]+)/([0-9]+) ]] && (( BASH_REMATCH[2] > 0 )); then
        pct="$(( BASH_REMATCH[1] * 100 / BASH_REMATCH[2] ))%, "
      fi
      (( drawn )) && printf '\033[%dA' "$drawn"
      # Every line shorter than the terminal: a wrapped line would throw off
      # the redraw.
      head="$what"; tail_txt=" ($pct$(hms $((SECONDS - start))))"
      (( ${#head} + ${#tail_txt} + 9 < COLS )) || head="${head:0:$(( COLS - ${#tail_txt} - 13 ))}..."
      printf '\033[2K  %s[%s]%s %s %s%s%s\n' "$Y" " ${spin:i++%4:1}  " "$N" "$head" "$D" "$tail_txt" "$N"
      printf '\033[2K    %s$ %s%s\n' "$D" "$(printf '%s' "$*" | cut -c1-$((COLS - 8)))" "$N"
      drawn=2
      while IFS= read -r line; do
        printf '\033[2K    %s| %s%s\n' "$D" "$line" "$N"
        drawn=$((drawn + 1))
      done < <({ grep -av '^ *Building \[' "$view" || true; } | tail -n "$win" | cut -c1-$((COLS - 8))
               if [[ -n $bar ]]; then printf '%s\n' "$bar" | cut -c1-$((COLS - 8)); fi)
      sleep 0.2
    done
    wait "$RUN_PID" && rc=0 || rc=$?
    RUN_PID=""
    (( drawn )) && printf '\033[%dA\033[J' "$drawn"
  else
    printf '    $ %s\n' "$*"
    { "$@" </dev/null 2>&1 && echo 0 >"$tmp.rc" || echo $? >"$tmp.rc"; } | tee -a "$tmp" | sed -u 's/^/    | /' || true
    rc=$(cat "$tmp.rc" 2>/dev/null || echo 1); rm -f "$tmp.rc"
    if (( STEP_ACTIVE )); then STEP_FAILED=1; fi   # plain output isn't collapsed
  fi
  if (( LOGGING )); then { screen_text "$tmp" | grep -av '^ *Building \[' | sed 's/^/    | /' >>"$LOG"; } || true; fi
  if (( rc == 0 )); then
    good "$what ($(hms $((SECONDS - start))))"
  else
    bad "$what failed (exit status $rc, after $(hms $((SECONDS - start))))"
    if (( LIVE )); then
      printf '    %sLast lines:%s\n' "$D" "$N"
      screen_text "$tmp" | grep -av '^ *Building \[' | tail -n 25 | sed 's/^/    | /' || true
    fi
    (( LOGGING )) && note "Full output: $LOG"
  fi
  rm -f "$tmp" "$view"; RUN_TMP=""
  return "$rc"
}

# ----------------------------------------------------------------- checks
[[ $EUID -eq 0 ]] || { echo "Please run as root (sudo ./install.sh)." >&2; exit 1; }
command -v apt-get >/dev/null || { echo "This installer is for Debian (apt-get not found)." >&2; exit 1; }
for f in app/stickerbox.py systemd/stickerbox.service systemd/supvan-printer-app.service \
         systemd/supvan-printer-app.default avahi/stickerbox.service; do
  [[ -f $HERE/$f ]] || { echo "Incomplete package: $f is missing next to install.sh." >&2; exit 1; }
done

mkdir -p "$(dirname "$LOCK")"
exec 9>"$LOCK"
flock -n 9 || { echo "Another install.sh is running." >&2; exit 1; }

if (( !CHECK )); then
  mkdir -p "$(dirname "$LOG")"
  LOGGING=1
  logline "=== $(date -Is) install.sh $* (package $PKG_VERSION)"
fi

cleanup() {
  if [[ -n $RUN_PID ]]; then kill "$RUN_PID" 2>/dev/null || true; fi
  [[ -n $RUN_TMP ]] && rm -f "$RUN_TMP" "$RUN_TMP.rc" "$RUN_TMP.view"
  if [[ -f $SWAPFILE ]]; then
    swapoff "$SWAPFILE" 2>/dev/null || true
    rm -f "$SWAPFILE"
  fi
  return 0
}
trap cleanup EXIT
trap 'printf "\n"; bad "Interrupted."; exit 130' INT
# Only the main shell reports; subshells (e.g. inside the live view) don't.
trap '[[ $BASHPID == "$$" ]] && bad "Stopped (line $LINENO). Nothing after this point was changed; the log is in $LOG."' ERR

# ============================================================ helpers
pkg_installed() { dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q "install ok installed"; }
missing_pkgs() { local p; for p in "$@"; do pkg_installed "$p" || printf '%s\n' "$p"; done; }
unit_active() { systemctl is-active -q "$1" 2>/dev/null; }
same_file() { [[ -f $1 && -f $2 ]] && cmp -s "$1" "$2"; }
# The web interface's announcement, for the port Stickerbox listens on.
avahi_service() { sed "s|<port>80</port>|<port>${SB_PORT:-80}</port>|" "$HERE/avahi/stickerbox.service"; }
ver_ge() { [[ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -1)" == "$2" ]]; }   # $1 >= $2
mem_mb() { awk -v k="$1" '$1==k":" {print int($2/1024)}' /proc/meminfo; }
free_mb() { local d=$1; while [[ ! -d $d ]]; do d="$(dirname "$d")"; done; df -Pm "$d" | awk 'NR==2 {print $4}'; }

cargo_bin() {
  if command -v cargo >/dev/null; then command -v cargo
  elif [[ -x $HOME/.cargo/bin/cargo ]]; then echo "$HOME/.cargo/bin/cargo"
  elif [[ -x /root/.cargo/bin/cargo ]]; then echo "/root/.cargo/bin/cargo"
  fi
  return 0
}
rust_version() {
  local c; c="$(cargo_bin)"; [[ -n $c ]] || return 0
  "$(dirname "$c")/rustc" --version 2>/dev/null | awk '{print $2}' || true
  return 0
}

# Patches in this package: file, subject (folded lines joined), patch-id;
# plus the subjects of patches earlier packages had (patches/RETIRED).
PATCH_FILES=(); PATCH_SUBJ=(); PATCH_PID=(); RETIRED_SUBJ=()
read_patches() {
  local p line
  if [[ -f $HERE/patches/RETIRED ]]; then
    while IFS= read -r line; do
      [[ -z $line || $line == \#* ]] || RETIRED_SUBJ+=("$line")
    done <"$HERE/patches/RETIRED"
  fi
  for p in "$HERE"/patches/[0-9]*.patch; do
    PATCH_FILES+=("$p")
    PATCH_SUBJ+=("$(git mailinfo /dev/null /dev/null <"$p" | sed -n 's/^Subject: //p')")
    PATCH_PID+=("$(git patch-id --stable <"$p" | awk '{print $1}')")
  done
  return 0
}

# ============================================================ detect
# Everything here only reads.
detect() {
  # --- system
  OS_ID="$(. /etc/os-release 2>/dev/null; echo "${ID:-?}")"
  OS_VER="$(. /etc/os-release 2>/dev/null; echo "${VERSION_ID:-?}")"
  MEM_TOTAL="$(mem_mb MemTotal)"; SWAP_TOTAL="$(mem_mb SwapTotal)"
  BT_ADAPTER=0; compgen -G "/sys/class/bluetooth/hci*" >/dev/null && BT_ADAPTER=1
  MISSING_APP_PKGS=(); mapfile -t MISSING_APP_PKGS < <(missing_pkgs "${APP_PKGS[@]}")

  # --- supvan-cups source and patches
  SV_STATE="none"         # none | clean | dirty | midam | notgit
  SV_PATCHES="none"       # none | ok | append | revised | foreign
  SV_APPLY_FROM=0; SV_MISSING=(); SV_UNKNOWN=()
  if [[ -d $SRC/.git ]]; then
    if [[ -d $SRC/.git/rebase-apply || -d $SRC/.git/rebase-merge ]]; then SV_STATE="midam"
    elif [[ -n "$(git -C "$SRC" status --porcelain --untracked-files=no 2>/dev/null)" ]]; then SV_STATE="dirty"
    else SV_STATE="clean"; fi
    analyse_patches
  elif [[ -e $SRC ]]; then
    SV_STATE="notgit"
  fi

  # --- supvan-cups build and install
  SV_BINARY=0; [[ -x $BIN/supvan-printer-app ]] && SV_BINARY=1
  SV_BUILT="no"           # no | current | stale
  if [[ -x $SRC/target/release/supvan-printer-app && $SV_STATE != none && $SV_STATE != notgit ]]; then
    local head marker
    head="$(git -C "$SRC" rev-parse HEAD 2>/dev/null || true)"
    marker="$(cat "$SRC/target/.stickerbox-built" 2>/dev/null || true)"
    if [[ $marker == "$head" ]]; then SV_BUILT="current"
    elif [[ -z $marker ]] && same_file "$SRC/target/release/supvan-printer-app" "$BIN/supvan-printer-app" \
         && (( $(stat -c %Y "$SRC/target/release/supvan-printer-app") >= $(git -C "$SRC" log -1 --format=%ct) )); then
      SV_BUILT="current"  # built before this installer kept a marker
    else SV_BUILT="stale"; fi
  fi
  SV_INSTALLED_CURRENT=0
  same_file "$SRC/target/release/supvan-printer-app" "$BIN/supvan-printer-app" && SV_INSTALLED_CURRENT=1
  RUST_VER="$(rust_version)"

  # --- supvan-cups service and settings
  SV_UNIT="missing"; [[ -f $UNITS/supvan-printer-app.service ]] && SV_UNIT="old"
  same_file "$HERE/systemd/supvan-printer-app.service" "$UNITS/supvan-printer-app.service" && SV_UNIT="current"
  SV_DEFAULTS="missing"; NEW_SETTINGS=(); RUST_LOG_OFF=0
  if [[ -f $DEFAULTS/supvan-printer-app ]]; then
    SV_DEFAULTS="present"
    local var
    while read -r var; do
      grep -qE "^[[:space:]]*#?[[:space:]]*${var}=" "$DEFAULTS/supvan-printer-app" || NEW_SETTINGS+=("$var")
    done < <(grep -oE '^#?[A-Z_]+=' "$HERE/systemd/supvan-printer-app.default" | tr -d '#=')
    grep -qE '^[[:space:]]*RUST_LOG=' "$DEFAULTS/supvan-printer-app" || RUST_LOG_OFF=1
  fi
  # Who may print through port 8631: SUPVAN_HOST on a loopback address = local.
  PRINTING="network"
  if [[ "$(sed -n 's/^[[:space:]]*SUPVAN_HOST=//p' "$DEFAULTS/supvan-printer-app" 2>/dev/null | tail -1 | tr -d '"[]' || true)" =~ ^(127\.[0-9.]+|::1|localhost)$ ]]; then
    PRINTING="local"
  fi
  # A new install prints through Stickerbox only (printing from other devices'
  # print dialogs is deprecated); an existing one keeps what it has.
  [[ $SV_DEFAULTS == missing ]] && PRINTING="local"
  PRINTING_TARGET="${WANT_PRINTING:-$PRINTING}"
  OLD_DROPINS=()
  local f
  for f in "$UNITS"/supvan-printer-app.service.d/*; do
    [[ -f $f && $(basename "$f") != relax-sandbox.conf ]] && OLD_DROPINS+=("$f")
  done
  SV_RUNNING=0; unit_active supvan-printer-app && SV_RUNNING=1

  # --- Stickerbox
  SB_VERSION="none"
  if [[ -f $OPT/app/stickerbox.py ]]; then SB_VERSION="$(cat "$OPT/VERSION" 2>/dev/null || echo "unknown")"; fi
  SB_APP_CHANGED=1
  if [[ -d $OPT/app ]] && diff -rq -x __pycache__ -x state "$HERE/app" "$OPT/app" >/dev/null 2>&1; then
    SB_APP_CHANGED=0
  fi
  SB_UNIT="missing"; [[ -f $UNITS/stickerbox.service ]] && SB_UNIT="old"
  same_file "$HERE/systemd/stickerbox.service" "$UNITS/stickerbox.service" && SB_UNIT="current"
  SB_RUNNING=0; unit_active stickerbox && SB_RUNNING=1
  SB_PORT="$(sed -n 's/^STICKERBOX_PORT=//p' "$DEFAULTS/stickerbox" 2>/dev/null | tail -1 || true)"; SB_PORT="${SB_PORT//[^0-9]/}"; SB_PORT="${SB_PORT:-80}"
  SB_MODE="web"
  if [[ "$(sed -n 's/^STICKERBOX_HEADLESS=//p' "$DEFAULTS/stickerbox" 2>/dev/null | tail -1 | tr 'A-Z' 'a-z' || true)" =~ ^(1|yes|true|on)$ ]]; then
    SB_MODE="headless"
  fi
  MODE="${WANT_MODE:-$SB_MODE}"
  PORT_BUSY=""
  if (( !SB_RUNNING )) && command -v ss >/dev/null; then
    PORT_BUSY="$(ss -Hltnp "sport = :$SB_PORT" 2>/dev/null | head -1 || true)"
  fi

  # --- access (login, keys): asked of the terminal tool in this package
  AUTH_CONFIGURED="no"; AUTH_LOGIN="on"; AUTH_PASSWORD="no"; AUTH_APPKEY="no"; AUTH_KEYS=0; AUTH_OPENKEYS=0
  if command -v python3 >/dev/null; then
    local line
    line="$(python3 "$HERE/tools/stickerbox-admin" --state "$VARLIB/stickerbox" status --short 2>/dev/null || true)"
    [[ $line =~ configured=([a-z]+) ]] && AUTH_CONFIGURED=${BASH_REMATCH[1]}
    [[ $line =~ login=([a-z]+) ]] && AUTH_LOGIN=${BASH_REMATCH[1]}
    [[ $line =~ password=([a-z]+) ]] && AUTH_PASSWORD=${BASH_REMATCH[1]}
    [[ $line =~ appkey=([a-z]+) ]] && AUTH_APPKEY=${BASH_REMATCH[1]}
    [[ $line =~ \ keys=([0-9]+) ]] && AUTH_KEYS=${BASH_REMATCH[1]}
    [[ $line =~ openkeys=([0-9]+) ]] && AUTH_OPENKEYS=${BASH_REMATCH[1]}
  fi
  [[ $AUTH_CONFIGURED == yes ]] || AUTH_LOGIN=""
  LOGIN_TARGET="${WANT_LOGIN:-${AUTH_LOGIN:-on}}"
  ADMIN_LINK="missing"; [[ -L $SBIN/stickerbox-admin ]] && ADMIN_LINK="present"

  # --- network name
  AVAHI_NAME=""
  [[ -f $AVAHI/avahi-daemon.conf ]] && AVAHI_NAME="$(sed -n 's/^host-name=//p' "$AVAHI/avahi-daemon.conf" | tail -1)"
  # The web interface is announced on the network; headless, it isn't.
  AVAHI_SERVICE="missing"; [[ -f $AVAHI/services/stickerbox.service ]] && AVAHI_SERVICE="old"
  [[ -f $AVAHI/services/stickerbox.service ]] && cmp -s <(avahi_service) "$AVAHI/services/stickerbox.service" \
    && AVAHI_SERVICE="current"
  if [[ $MODE == headless ]]; then
    if [[ $AVAHI_SERVICE == missing ]]; then AVAHI_SERVICE="current"; else AVAHI_SERVICE="old"; fi
  fi
  WANT_NAME="${MDNS_NAME:-${AVAHI_NAME:-labels}}"

  # --- printer
  PRINTER=""
  if (( SV_RUNNING )); then
    PRINTER="$(curl -fsS --max-time 3 http://localhost:8631/ 2>/dev/null | grep -o 'ipp/print/[A-Za-z0-9_-]*' | head -1 | cut -d/ -f3 || true)"
  fi
  return 0
}

# Compare the commits on top of the upstream base with this package's patches.
analyse_patches() {
  local commits=() c i n m subj known
  if ! git -C "$SRC" cat-file -e "${SUPVAN_BASE}^{commit}" 2>/dev/null \
     || ! git -C "$SRC" merge-base --is-ancestor "$SUPVAN_BASE" HEAD 2>/dev/null; then
    SV_PATCHES="foreign"
  else
    mapfile -t commits < <(git -C "$SRC" rev-list --reverse "$SUPVAN_BASE..HEAD")
  fi

  local c_subj=() c_pid=()
  if [[ $SV_PATCHES == foreign ]]; then
    # Unknown starting point: judge by what the history contains.
    mapfile -t c_subj < <(git -C "$SRC" log --format=%s -n 500)
  else
    for c in "${commits[@]}"; do
      c_subj+=("$(git -C "$SRC" log -1 --format=%s "$c")")
      c_pid+=("$(git -C "$SRC" show "$c" | git patch-id --stable | awk '{print $1}')")
    done
  fi
  n=${#c_pid[@]}; m=${#PATCH_FILES[@]}
  if [[ $SV_PATCHES != foreign ]]; then
    SV_PATCHES="append"
    if (( n <= m )); then
      for ((i = 0; i < n; i++)); do [[ ${c_pid[i]} == "${PATCH_PID[i]}" ]] || { SV_PATCHES="revised"; break; }; done
    else
      SV_PATCHES="revised"
    fi
    if [[ $SV_PATCHES == append ]]; then
      SV_APPLY_FROM=$n
      (( n == m )) && SV_PATCHES="ok"
    else
      # Revised only if every commit is one of ours (by subject, current or
      # retired); else foreign.
      for subj in "${c_subj[@]}"; do
        known=0
        for ((i = 0; i < m; i++)); do [[ $subj == "${PATCH_SUBJ[i]}" ]] && known=1; done
        for i in "${RETIRED_SUBJ[@]}"; do [[ $subj == "$i" ]] && known=1; done
        (( known )) || { SV_PATCHES="foreign"; SV_UNKNOWN+=("$subj"); }
      done
    fi
  fi
  if [[ $SV_PATCHES == foreign ]]; then
    for ((i = 0; i < m; i++)); do
      known=0
      for subj in "${c_subj[@]}"; do [[ $subj == "${PATCH_SUBJ[i]}" ]] && known=1; done
      (( known )) || SV_MISSING+=("$i")
    done
  fi
  return 0
}

# ============================================================ overview
show_status() {
  bold "Stickerbox installer - package $PKG_VERSION"
  echo
  bold "This machine"
  if [[ $OS_ID == debian && ( $OS_VER == 12 || $OS_VER == 13 ) ]]; then good "Debian $OS_VER"
  else todo "$OS_ID $OS_VER - made for Debian 12/13; other versions may work"; fi
  (( BT_ADAPTER )) && good "Bluetooth adapter present" \
    || todo "No Bluetooth adapter visible - fine for a USB printer; for Bluetooth pass the adapter through to this VM"
  note "Memory ${MEM_TOTAL} MB, swap ${SWAP_TOTAL} MB"
  if (( ${#MISSING_APP_PKGS[@]} )); then todo "Packages missing: ${MISSING_APP_PKGS[*]}"; else good "System packages installed"; fi
  echo
  bold "supvan-cups (printer server)"
  case $SV_STATE in
    none)   todo "Not downloaded yet ($SRC)" ;;
    notgit) bad "$SRC exists but is not a git checkout - left alone" ;;
    dirty)  bad "$SRC has uncommitted changes - left alone (commit or 'git stash' them first)" ;;
    midam)  bad "$SRC is in the middle of a 'git am' or rebase - left alone ('git am --abort' first)" ;;
    clean)
      case $SV_PATCHES in
        ok)      good "Source has all ${#PATCH_FILES[@]} patches" ;;
        append)  todo "Source has $SV_APPLY_FROM of ${#PATCH_FILES[@]} patches - $(( ${#PATCH_FILES[@]} - SV_APPLY_FROM )) new" ;;
        revised) todo "Source has an older version of the patches - the patch branch needs rebuilding" ;;
        foreign) if (( ${#SV_MISSING[@]} )); then
                   todo "Source has commits this package doesn't know; ${#SV_MISSING[@]} patch(es) missing"
                 else good "Source has all patches (plus commits of its own)"; fi
                 for s in "${SV_UNKNOWN[@]}"; do dim "    unknown commit: $s"; done ;;
      esac ;;
  esac
  if [[ -n $RUST_VER ]]; then
    ver_ge "$RUST_VER" "$RUST_MIN" && good "Rust $RUST_VER" || todo "Rust $RUST_VER - needs $RUST_MIN or newer"
  else
    note "Rust not installed (needed only to build supvan-cups)"
  fi
  case $SV_BUILT in
    current) good "Built from the current source" ;;
    stale)   todo "Build is older than the source" ;;
    no)      [[ $SV_STATE == none ]] || todo "Not built yet" ;;
  esac
  if (( SV_BINARY )); then
    (( SV_INSTALLED_CURRENT )) && good "Installed ($BIN/supvan-printer-app)" || todo "Installed program differs from the build"
  else todo "Program not installed"; fi
  case $SV_UNIT in current) good "Service file up to date" ;; old) todo "Service file outdated" ;; missing) todo "Service not set up" ;; esac
  if [[ $SV_DEFAULTS == present ]]; then
    good "Settings: $DEFAULTS/supvan-printer-app (kept)"
    (( ${#NEW_SETTINGS[@]} )) && todo "New settings to add (commented out): ${NEW_SETTINGS[*]}"
    (( RUST_LOG_OFF )) && todo "RUST_LOG=info is off - the log shows no print lines"
  fi
  if [[ $PRINTING == local ]]; then good "Printing through port 8631: this machine only"
  else note "Printing through port 8631: every device on the network, no login (print dialogs; deprecated - Stickerbox's upload replaces it)"; fi
  [[ $PRINTING_TARGET != "$PRINTING" ]] && todo "Switch printing to $PRINTING_TARGET (--printing $PRINTING_TARGET)"
  (( ${#OLD_DROPINS[@]} )) && todo "Old override files: ${OLD_DROPINS[*]##*/}"
  [[ -f $UNITS/supvan-printer-app.service.d/relax-sandbox.conf ]] \
    && todo "Runs with a relaxed sandbox: nearly full root rights (delete $UNITS/supvan-printer-app.service.d/relax-sandbox.conf to go back)"
  (( SV_RUNNING )) && good "Running" || todo "Not running"
  if [[ -n $PRINTER ]]; then good "Printer registered: $PRINTER"
  elif (( SV_RUNNING )); then todo "No printer registered yet (it must be on when the service starts)"; fi
  echo
  bold "Stickerbox"
  case $SB_VERSION in
    none)    todo "Not installed" ;;
    unknown) (( SB_APP_CHANGED )) && todo "Installed (older version) -> $PKG_VERSION" || good "Installed, same files as this package" ;;
    *)       if (( !SB_APP_CHANGED )); then good "Version $SB_VERSION, up to date"
             elif [[ $SB_VERSION == "$PKG_VERSION" ]]; then todo "Version $SB_VERSION, but files differ from this package"
             else todo "Installed $SB_VERSION -> $PKG_VERSION"; fi ;;
  esac
  case $SB_UNIT in current) good "Service file up to date" ;; old) todo "Service file outdated" ;; missing) todo "Service not set up" ;; esac
  if [[ $SB_MODE == headless ]]; then note "Mode: headless (API only, no web interface)"; else note "Mode: web interface and API"; fi
  if [[ $MODE != "$SB_MODE" ]]; then
    if [[ $MODE == headless ]]; then todo "Switch to headless (--headless)"; else todo "Switch the web interface on (--web-ui)"; fi
  fi
  (( SB_RUNNING )) && good "Running on port $SB_PORT" || todo "Not running"
  [[ -n $PORT_BUSY ]] && bad "Port $SB_PORT is used by another program: $PORT_BUSY"
  echo
  bold "Access"
  if [[ $AUTH_CONFIGURED != yes ]]; then
    todo "Not set up yet (the password for the web app)"
  else
    if [[ $MODE == headless ]]; then note "Headless: programs need a key; no browser logins"
    elif [[ $AUTH_LOGIN == on ]]; then good "Login on - every browser needs the password once"
    else todo "Login off - anyone on your network can use the web app (--login on)"; fi
    [[ $AUTH_APPKEY == yes ]] && good "passwordless-access key enrolled" || todo "passwordless-access key missing"
    note "Keys for programs: $AUTH_KEYS"
    (( AUTH_OPENKEYS > 0 )) && todo "$AUTH_OPENKEYS key(s) made while the login was off - revoked when it goes on, unless kept"
    [[ $MODE != headless && $AUTH_LOGIN == on && $AUTH_PASSWORD != yes ]] && todo "Login on but no password set - nobody can log in"
    if [[ -n $WANT_LOGIN && $WANT_LOGIN != "$AUTH_LOGIN" ]]; then todo "Switch login $WANT_LOGIN (--login $WANT_LOGIN)"; fi
  fi
  echo
  bold "Network name"
  if [[ -n $AVAHI_NAME && $AVAHI_NAME == "$WANT_NAME" && $AVAHI_SERVICE == current ]]; then good "$AVAHI_NAME.local"
  elif [[ -n $AVAHI_NAME && $AVAHI_NAME != "$WANT_NAME" ]]; then todo "$AVAHI_NAME.local -> $WANT_NAME.local"
  else todo "$WANT_NAME.local not set up"; fi
  echo
  return 0
}

# ============================================================ plan
# plan function "short title" ["details, shown while the step asks"]
PLAN_FN=(); PLAN_TEXT=(); PLAN_DETAIL=()
plan() { PLAN_FN+=("$1"); PLAN_TEXT+=("$2"); PLAN_DETAIL+=("${3:-}"); }

need_build() {
  (( REBUILD )) && return 0
  [[ $SV_STATE == none ]] && return 0
  [[ $SV_STATE != clean ]] && return 1
  [[ $SV_PATCHES == append || $SV_PATCHES == revised ]] && return 0
  [[ $SV_PATCHES == foreign ]] && (( ${#SV_MISSING[@]} )) && return 0
  [[ $SV_BUILT != current ]] && return 0
  (( SV_INSTALLED_CURRENT )) || return 0
  return 1
}

make_plan() {
  local pkgs=("${MISSING_APP_PKGS[@]}")
  BUILDING=0
  if need_build; then
    BUILDING=1
    mapfile -t -O "${#pkgs[@]}" pkgs < <(missing_pkgs "${BUILD_PKGS[@]}")
  fi
  (( ${#pkgs[@]} )) && plan step_packages "Install ${#pkgs[@]} package(s)" "${pkgs[*]}"
  NEED_PKGS=("${pkgs[@]}")
  if (( BT_ADAPTER )) && ! unit_active bluetooth; then plan step_bluetooth "Start the Bluetooth service"; fi
  if (( BUILDING )); then
    if [[ -z $RUST_VER ]]; then plan step_rust "Install Rust" "rustup (Debian's package where there is one), for building supvan-cups; about 1 GB in /root/.rustup"
    elif ! ver_ge "$RUST_VER" "$RUST_MIN"; then plan step_rust "Update Rust" "$RUST_VER -> current stable (needs $RUST_MIN or newer)"; fi
    case "$SV_STATE:$SV_PATCHES" in
      none:*)          plan step_clone "Download supvan-cups and apply ${#PATCH_FILES[@]} patches" "into $SRC, branch $SUPVAN_BRANCH at upstream ${SUPVAN_BASE:0:7}" ;;
      clean:append)    plan step_patches "Apply $(( ${#PATCH_FILES[@]} - SV_APPLY_FROM )) new patch(es)" "to $SRC" ;;
      clean:revised)   plan step_rebase "Rebuild the patch branch" "keeps the current state as a backup branch, starts again from upstream ${SUPVAN_BASE:0:7}, applies all ${#PATCH_FILES[@]} patches" ;;
      clean:foreign)   (( ${#SV_MISSING[@]} )) && plan step_patches "Apply ${#SV_MISSING[@]} missing patch(es)" "on top of your own commits in $SRC" ;;
    esac
    if (( MEM_TOTAL + SWAP_TOTAL < BUILD_MEM_MB )); then
      plan step_swap "Add a temporary swap file for the build" "2 GB, removed afterwards - ${MEM_TOTAL} MB RAM is tight for the compiler"
    fi
    if (( CLEAN )); then plan step_build "Build supvan-cups from scratch and install it" "--clean-build: the compiled files are deleted first; several minutes"
    else plan step_build "Build and install supvan-cups" "takes a few minutes"; fi
  fi
  if [[ $SV_UNIT != current || $SV_DEFAULTS == missing || ${#NEW_SETTINGS[@]} -gt 0 || $RUST_LOG_OFF == 1 \
        || $PRINTING_TARGET != "$PRINTING" \
        || ${#OLD_DROPINS[@]} -gt 0 ]] || (( BUILDING )) || { (( SV_BINARY )) && (( !SV_RUNNING )); } || [[ $SV_STATE == none ]]; then
    plan step_supvan_service "Set up the printer service" "service file and settings; your settings are kept"
  fi
  if [[ $MODE != "$SB_MODE" ]]; then
    if [[ $MODE == headless ]]; then plan step_mode "Switch to headless mode" "web interface off, the API keeps working"
    else plan step_mode "Switch the web interface on"; fi
  fi
  if (( SB_APP_CHANGED )) || [[ $SB_UNIT != current || $ADMIN_LINK != present ]] || (( !SB_RUNNING )); then
    if [[ $SB_VERSION == none ]]; then plan step_app "Install Stickerbox" "to $OPT, service 'stickerbox', port $SB_PORT"
    else plan step_app "Update Stickerbox to $PKG_VERSION" "templates, settings and queue are kept"; fi
  fi
  if [[ $AUTH_CONFIGURED != yes ]]; then
    if [[ $MODE == headless ]]; then plan step_access "Set up access" "enrolls the passwordless-access key; programs then need a key"
    elif [[ $LOGIN_TARGET == on ]]; then plan step_access "Set up access" "a password for the web app"
    else plan step_access "Set up access (login off)" "--login off: browsers get in without a password; programs need a key"; fi
  elif [[ $LOGIN_TARGET != "$AUTH_LOGIN" || $AUTH_APPKEY != yes || ( $LOGIN_TARGET == on && $AUTH_PASSWORD != yes && $MODE != headless ) ]]; then
    if [[ $LOGIN_TARGET != "$AUTH_LOGIN" ]]; then
      local extra=""
      [[ $LOGIN_TARGET == on ]] && (( AUTH_OPENKEYS > 0 )) && extra="; $AUTH_OPENKEYS key(s) made without a login are revoked unless you keep them"
      plan step_access "Switch login $LOGIN_TARGET" "browsers $( [[ $LOGIN_TARGET == on ]] && echo "need the password once" || echo "get in without a password" )$extra"
    elif [[ $AUTH_APPKEY != yes ]]; then plan step_access "Enroll the passwordless-access key"
    else plan step_access "Set a password for the web app" "login is on but no password is set, so nobody can log in"; fi
  fi
  if [[ -z $AVAHI_NAME || $AVAHI_NAME != "$WANT_NAME" || $AVAHI_SERVICE != current ]]; then
    if [[ $MODE == headless ]]; then plan step_avahi "Set the network name $WANT_NAME.local" "Avahi; headless: no web-interface announcement"
    else plan step_avahi "Set the network name $WANT_NAME.local" "Avahi, and the announcement of the web interface"; fi
  fi
  return 0
}

# ============================================================ steps
step_packages() {
  run "Update the package lists" apt-get update
  run "Install ${#NEED_PKGS[@]} package(s)" env DEBIAN_FRONTEND=noninteractive apt-get install -y "${NEED_PKGS[@]}"
  return 0
}

step_bluetooth() {
  run "Start the Bluetooth service" systemctl enable --now bluetooth
  return 0
}

# Rust comes from rustup. Debian 13 packages rustup itself (signed by Debian,
# like everything else apt installs); Debian 12 doesn't, so there Rust's own
# installer script is used (fetched over HTTPS from sh.rustup.rs, as the
# Rust project documents). Either way the toolchain then comes from
# static.rust-lang.org, checked by rustup.
rustup_bin() {
  if [[ -x $HOME/.cargo/bin/rustup ]]; then echo "$HOME/.cargo/bin/rustup"
  elif command -v rustup >/dev/null; then command -v rustup
  fi
  return 0
}
apt_offers() { [[ "$(apt-cache policy "$1" 2>/dev/null | awk '/Candidate:/ {print $2}')" =~ ^[0-9] ]]; }

step_rust() {
  local rustup; rustup="$(rustup_bin)"
  if [[ -z $rustup && -n $RUST_VER ]]; then
    die "Rust $RUST_VER came from somewhere other than rustup. Remove it (apt remove rustc cargo) and run again."
  fi
  if [[ -z $rustup ]]; then
    if apt_offers rustup; then
      run "Install rustup (Debian package)" env DEBIAN_FRONTEND=noninteractive apt-get install -y rustup
    else
      run "Install Rust (rustup script from sh.rustup.rs)" bash -c "set -o pipefail; curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal"
    fi
    rustup="$(rustup_bin)"
    [[ -n $rustup ]] || die "rustup didn't install."
  fi
  run "Install or update Rust (stable)" "$rustup" toolchain install stable --profile minimal
  "$rustup" default stable >/dev/null 2>&1 || true
  RUST_VER="$(rust_version)"
  ver_ge "${RUST_VER:-0}" "$RUST_MIN" || die "Rust ${RUST_VER:-?} is still older than $RUST_MIN."
  return 0
}

git_identity() {
  git -C "$SRC" config user.name >/dev/null || git -C "$SRC" config user.name "Stickerbox setup"
  git -C "$SRC" config user.email >/dev/null || git -C "$SRC" config user.email "stickerbox@localhost"
  return 0
}

apply_patch() {   # apply_patch index
  local p="${PATCH_FILES[$1]}"
  if ! run "Patch $(( $1 + 1 ))/${#PATCH_FILES[@]}: ${PATCH_SUBJ[$1]}" git -C "$SRC" am "$p"; then
    git -C "$SRC" am --abort >/dev/null 2>&1 || true
    die "$(basename "$p") doesn't apply - stopped there: that patch was undone, the patches before it in this run stay applied. See the technical reference, 'Updating supvan-cups'."
  fi
}

step_clone() {
  run "Download supvan-cups ($SUPVAN_REPO)" git clone --progress "$SUPVAN_REPO" "$SRC"
  git -C "$SRC" cat-file -e "${SUPVAN_BASE}^{commit}" 2>/dev/null \
    || die "Upstream no longer has commit $SUPVAN_BASE the patches are made for."
  git -C "$SRC" checkout -q -B "$SUPVAN_BRANCH" "$SUPVAN_BASE"
  git_identity
  local i
  for ((i = 0; i < ${#PATCH_FILES[@]}; i++)); do apply_patch "$i"; done
  return 0
}

step_patches() {
  git_identity
  local i
  if [[ $SV_PATCHES == foreign ]]; then
    for i in "${SV_MISSING[@]}"; do apply_patch "$i"; done
  else
    for ((i = SV_APPLY_FROM; i < ${#PATCH_FILES[@]}; i++)); do apply_patch "$i"; done
  fi
  return 0
}

step_rebase() {
  local backup
  backup="stickerbox-backup-$(date +%Y%m%d-%H%M%S)"
  git -C "$SRC" branch "$backup"
  keep "Current state saved as branch $backup (git -C $SRC log $backup)"
  git -C "$SRC" checkout -q -B "$SUPVAN_BRANCH" "$SUPVAN_BASE"
  git_identity
  local i
  for ((i = 0; i < ${#PATCH_FILES[@]}; i++)); do apply_patch "$i"; done
  return 0
}

step_swap() {
  if (( $(free_mb "$SWAPFILE") < 2500 )); then todo "Not enough disk for a swap file - building without"; return 0; fi
  { fallocate -l 2G "$SWAPFILE" 2>/dev/null || dd if=/dev/zero of="$SWAPFILE" bs=1M count=2048 status=none; } \
    && chmod 600 "$SWAPFILE" && mkswap -q "$SWAPFILE" >/dev/null && swapon "$SWAPFILE" \
    && good "Temporary swap on" \
    || { rm -f "$SWAPFILE"; todo "Couldn't add swap here (container?) - building with one job instead"; export CARGO_BUILD_JOBS=1; }
  return 0
}

step_build() {
  if [[ ! -f $SRC/Makefile ]]; then bad "No supvan-cups source in $SRC (download step skipped?) - nothing to build"; return 0; fi
  local cargo
  cargo="$(cargo_bin)"; [[ -n $cargo ]] || die "cargo not found - the Rust step was skipped?"
  PATH="$(dirname "$cargo"):$PATH"; export PATH
  (( MEM_TOTAL < BUILD_MEM_MB )) && export CARGO_BUILD_JOBS=1
  if (( $(free_mb "$SRC") < BUILD_DISK_MB / 2 )); then todo "Little disk space left ($(free_mb "$SRC") MB) - the build may fail"; fi
  if (( CLEAN )); then
    rm -f "$SRC/target/.stickerbox-built"
    run "Delete the compiled files (--clean-build)" make -C "$SRC" clean
  fi
  note "This takes a few minutes; harmless 'warning:' lines from the compiler can appear."
  # Let cargo draw its progress bar into our live view (it counts the units).
  if (( LIVE )); then export CARGO_TERM_PROGRESS_WHEN=always CARGO_TERM_PROGRESS_WIDTH=$(( COLS - 10 )); fi
  # --locked: exactly the library versions in Cargo.lock (checksums included);
  # if anything would pull different ones, the build stops instead.
  run "Compile supvan-cups" make -C "$SRC" build CARGO="cargo --locked"
  local was_running=0
  unit_active supvan-printer-app && was_running=1
  if (( was_running )); then run "Stop the printer service" systemctl stop supvan-printer-app; fi
  run "Install the programs" make -C "$SRC" install DESTDIR="$P"
  git -C "$SRC" rev-parse HEAD >"$SRC/target/.stickerbox-built"
  command -v udevadm >/dev/null && { udevadm control --reload || true; }
  # Upstream's install also drops a user unit we don't use; harmless.
  if (( was_running )); then run "Start the printer service" systemctl start supvan-printer-app; fi
  return 0
}

merge_settings() {
  local file="$DEFAULTS/supvan-printer-app" tpl="$HERE/systemd/supvan-printer-app.default" var block
  if [[ ! -f $file ]]; then
    install -D -m 644 "$tpl" "$file"
    # Carry SUPVAN_ROTATE over from an old debug drop-in.
    local old="$UNITS/supvan-printer-app.service.d/debug.conf" rot
    if [[ -f $old ]] && grep -q 'SUPVAN_ROTATE=' "$old"; then
      rot="$(grep -o 'SUPVAN_ROTATE=[0-9]*' "$old" | tail -1 | cut -d= -f2)"
      sed -i "s/^SUPVAN_ROTATE=.*/SUPVAN_ROTATE=${rot}/" "$file"
      keep "Kept SUPVAN_ROTATE=${rot} from the old debug.conf"
    fi
    good "Settings written to $file"
    apply_printing "$file"
    return 0
  fi
  if (( ${#NEW_SETTINGS[@]} )); then
    cp -p "$file" "$file.bak"
    printf '\n# --- Added by install.sh %s (package %s) ---\n' "$(date +%F)" "$PKG_VERSION" >>"$file"
    for var in "${NEW_SETTINGS[@]}"; do
      # The setting with the comment lines right above it, commented out.
      block="$(awk -v v="$var" '
        /^#?[A-Z_]+=/ { name=$0; sub(/^#/, "", name); sub(/=.*/, "", name)
                        if (name == v) { printf "%s", buf; line=$0; if (line !~ /^#/) line="#" line; print line; exit }
                        buf=""; next }
        /^#/ { buf = buf $0 "\n"; next }
        { buf="" }' "$tpl")"
      printf '\n%s\n' "$block" >>"$file"
    done
    keep "${#NEW_SETTINGS[@]} new setting(s) added to $file, commented out (old file: .bak)"
  fi
  if (( RUST_LOG_OFF )) && ask "Turn on RUST_LOG=info (the log then shows each print; recommended)?"; then
    cp -p "$file" "$file.bak"
    if grep -qE '^[[:space:]]*#[[:space:]]*RUST_LOG=' "$file"; then
      sed -i -E 's/^[[:space:]]*#[[:space:]]*RUST_LOG=.*/RUST_LOG=info/' "$file"
    else
      printf '\nRUST_LOG=info\n' >>"$file"
    fi
    keep "RUST_LOG=info turned on"
  fi
  apply_printing "$file"
  return 0
}

# Who may print through port 8631 (SUPVAN_HOST in the settings file).
apply_printing() {
  local file=$1 target=$PRINTING_TARGET
  if [[ $SV_DEFAULTS == missing && -z $WANT_PRINTING ]] && (( !YES )); then
    note "Other devices can print through Stickerbox (upload a PDF or image). Printing straight from their"
    note "print dialog (Windows/macOS, port 8631, no login) is deprecated, but still possible."
    ask "Also allow printing from other devices' print dialogs?" && target=network || target=local
  fi
  if [[ $target == local ]]; then
    if grep -qE '^[[:space:]]*#?[[:space:]]*SUPVAN_HOST=' "$file"; then
      sed -i -E 's/^[[:space:]]*#?[[:space:]]*SUPVAN_HOST=.*/SUPVAN_HOST=127.0.0.1/' "$file"
    else
      printf '\n# Printing through port 8631 from this machine only (install.sh --printing)\nSUPVAN_HOST=127.0.0.1\n' >>"$file"
    fi
    [[ $PRINTING == local && $SV_DEFAULTS != missing ]] || keep "Printing through port 8631: this machine only (other devices print through Stickerbox)"
  elif grep -qE '^[[:space:]]*SUPVAN_HOST=' "$file"; then
    sed -i -E 's/^[[:space:]]*SUPVAN_HOST=.*/#SUPVAN_HOST=127.0.0.1/' "$file"
    keep "Printing through port 8631: every device on the network again"
  elif [[ $SV_DEFAULTS == missing ]]; then
    keep "Printing through port 8631: every device on the network (print dialogs, deprecated)"
  fi
  return 0
}

# The secret Stickerbox uses to change the printer service's Home Assistant
# bridge settings (127.0.0.1:8632/ha-bridge). Root only; systemd hands it to
# Stickerbox (LoadCredential) and supvan-cups reads it itself. Made once.
ensure_config_key() {
  install -d -m 700 "$CREDSTORE"
  if [[ ! -s $CONFIG_KEY ]]; then
    ( umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(36))' > "$CONFIG_KEY" )
    note "Made the secret the two services share ($CONFIG_KEY, root only)"
  fi
  chmod 600 "$CONFIG_KEY"
}

step_supvan_service() {
  ensure_config_key
  install -D -m 644 "$HERE/systemd/supvan-printer-app.service" "$UNITS/supvan-printer-app.service"
  merge_settings
  if (( ${#OLD_DROPINS[@]} )); then
    note "Old override files: ${OLD_DROPINS[*]##*/} (their settings belong in $DEFAULTS/supvan-printer-app now)"
    if ask "Remove them?"; then
      rm -f "${OLD_DROPINS[@]}"
      rmdir "$UNITS/supvan-printer-app.service.d" 2>/dev/null || true
    fi
  fi
  # The printer registration used to live in root's home; keep it. (Only
  # there: a file in a folder other users can write to, like /tmp, could be
  # planted.)
  local state="$VARLIB/supvan-printer-app/supvan-printer-app.state.json" old
  if [[ ! -f $state ]]; then
    old="$P/root/.local/state/supvan-printer-app.state.json"
    if [[ -f $old && ! -L $old ]]; then
      install -d -m 700 "$VARLIB/supvan-printer-app"
      cp "$old" "$state" && keep "Moved the printer registration from $old"
    fi
  fi
  if [[ ! -x $BIN/supvan-printer-app ]]; then
    todo "The program isn't installed (build skipped?) - service file written, not started"
    return 0
  fi
  systemctl daemon-reload
  systemctl enable -q supvan-printer-app
  run "Start the printer service" systemctl restart supvan-printer-app || true
  sleep 3
  if unit_active supvan-printer-app; then good "supvan-printer-app running"; return 0; fi
  bad "supvan-printer-app did not start. Its last log lines:"
  journalctl -u supvan-printer-app -n 15 --no-pager | sed 's/^/    /'
  note "'Operation not permitted' or 'Permission denied' there means the sandbox blocks"
  note "something this machine needs."
  if (( YES )); then
    note "Run install.sh again without --yes to be offered a relaxed sandbox (it is never relaxed unasked)."
  else
    note "A relaxed sandbox would let the printer service run with nearly full root rights:"
    note "  no system-call filter, the whole file system writable, and extra powers (CAP_SYS_ADMIN,"
    note "  CAP_SYS_RAWIO, CAP_SETUID ...). The service reads print jobs from the network, so a flaw in"
    note "  it could then take over this machine. Better: find out from the log above what is blocked."
  fi
  if (( !YES )) && ask "Relax the sandbox anyway (a drop-in file; delete it to go back)?"; then
    install -d "$UNITS/supvan-printer-app.service.d"
    cat >"$UNITS/supvan-printer-app.service.d/relax-sandbox.conf" <<'CONF'
# Written by install.sh because the sandboxed service did not start.
# Delete this file and run: systemctl daemon-reload && systemctl restart supvan-printer-app
[Service]
SystemCallFilter=
RestrictAddressFamilies=
MemoryDenyWriteExecute=no
ProtectSystem=no
ProtectHome=no
PrivateTmp=no
RestrictNamespaces=no
CapabilityBoundingSet=CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH CAP_FOWNER CAP_CHOWN CAP_SYS_ADMIN CAP_SYS_RAWIO CAP_SETUID CAP_SETGID
CONF
    systemctl daemon-reload
    run "Start the printer service again" systemctl restart supvan-printer-app || true
    sleep 3
    unit_active supvan-printer-app && good "Running with the relaxed sandbox" \
      || bad "Still not running - journalctl -u supvan-printer-app -n 50"
  fi
  return 0
}

step_app() {
  if [[ -n $PORT_BUSY ]]; then
    bad "Port $SB_PORT is taken: $PORT_BUSY"
    note "Set STICKERBOX_PORT=8080 (for example) in $DEFAULTS/stickerbox, then run again."
    ask "Install anyway (it won't start until the port is free)?" || return 0
  fi
  mkdir -p "$OPT"
  if [[ $HERE != "$OPT" ]]; then
    rm -rf "$OPT/app.new"
    cp -r "$HERE/app" "$OPT/app.new"
    rm -rf "$OPT/app.new/state"
    find "$OPT/app.new" -name __pycache__ -prune -exec rm -rf {} +
    rm -rf "$OPT/app.old"
    [[ -d $OPT/app ]] && mv "$OPT/app" "$OPT/app.old"
    mv "$OPT/app.new" "$OPT/app"
    local f
    for f in patches systemd avahi tools tests; do
      [[ -d $HERE/$f ]] && { rm -rf "${OPT:?}/$f"; cp -r "$HERE/$f" "$OPT/$f"; }
    done
    for f in install.sh README.md VERSION LICENSE; do
      [[ -f $HERE/$f ]] && cp "$HERE/$f" "$OPT/$f"
    done
  fi
  chmod 755 "$OPT/tools/stickerbox-admin" 2>/dev/null || true
  mkdir -p "$SBIN" && ln -sfn "$OPT/tools/stickerbox-admin" "$SBIN/stickerbox-admin"
  ensure_config_key
  install -D -m 644 "$HERE/systemd/stickerbox.service" "$UNITS/stickerbox.service"
  systemctl daemon-reload
  systemctl enable -q stickerbox
  run "Start Stickerbox" systemctl restart stickerbox || true
  sleep 2
  if unit_active stickerbox; then
    good "Stickerbox running"
    [[ -d $OPT/app.old ]] && dim "  previous version kept in $OPT/app.old"
  else
    bad "Stickerbox did not start. Its last log lines:"
    journalctl -u stickerbox -n 15 --no-pager | sed 's/^/    /'
    if [[ -d $OPT/app.old ]] && ask "Go back to the previous version?"; then
      rm -rf "$OPT/app"; mv "$OPT/app.old" "$OPT/app"
      systemctl restart stickerbox
    fi
  fi
  return 0
}

# Named like the command, so the live view shows "stickerbox-admin setup".
stickerbox-admin() { python3 "$HERE/tools/stickerbox-admin" --state "$VARLIB/stickerbox" "$@"; }

ask_yes() {   # like ask, but Enter means yes
  if (( YES )); then note "$1 -> yes (--yes)"; return 0; fi
  local reply
  read -r -p "  $1 [Y/n] " reply </dev/tty || reply=""
  logline "  $1 [Y/n] $reply"
  if (( STEP_ACTIVE )); then STEP_LINES=$(( STEP_LINES + $(rows_for "  $1 [Y/n] $reply") )); fi
  [[ ! $reply =~ ^[Nn] ]]
}

# Ask for a new password twice (empty = generate one). Prints it to stdout
# for the caller; nothing of it reaches the log.
read_new_password() {
  local a b tries=0
  while (( tries < 3 )); do
    read -r -s -p "  New password for the web app (empty = generate one): " a </dev/tty || a=""; echo >/dev/tty
    if (( STEP_ACTIVE )); then STEP_LINES=$(( STEP_LINES + 1 )); fi
    [[ -z $a ]] && return 0
    if (( ${#a} < 8 )); then echo "  At least 8 characters, please." >/dev/tty; STEP_LINES=$(( STEP_LINES + 1 )); tries=$((tries + 1)); continue; fi
    read -r -s -p "  Again: " b </dev/tty || b=""; echo >/dev/tty
    if (( STEP_ACTIVE )); then STEP_LINES=$(( STEP_LINES + 1 )); fi
    if [[ $a == "$b" ]]; then printf '%s' "$a"; return 0; fi
    echo "  The two don't match." >/dev/tty; STEP_LINES=$(( STEP_LINES + 1 )); tries=$((tries + 1))
  done
  return 0   # give up asking: generate one
}

# Set a password: typed, or generated and shown once.
set_password() {
  local pw out
  pw=""
  (( YES )) || pw="$(read_new_password)"
  if [[ -n $pw ]]; then
    printf '%s\n' "$pw" | stickerbox-admin password --stdin >/dev/null
    good "Password set"
  else
    out="$(stickerbox-admin password --generate)"
    secret "Generated password: ${B}${out#New password: }${N}  - write it down; change it with stickerbox-admin password"
  fi
  return 0
}

# Keys made while the login was off could come from any device on the network.
# Before the login goes on: list them, ask whether to keep them (Enter = no;
# --yes revokes them). Sets KEYS_FLAG for `stickerbox-admin login on`.
keys_without_login() {
  KEYS_FLAG=--revoke-keys
  (( ${AUTH_OPENKEYS:-0} > 0 )) || return 0
  note "Keys made while the login was off (any device on your network could have made them):"
  local k
  while IFS= read -r k; do note "  $k"; done < <(python3 "$HERE/tools/stickerbox-admin" --state "$VARLIB/stickerbox" key list 2>/dev/null \
    | sed -n 's/^k_[0-9a-f]*  //; s/  (made without a login)$//p' | head -20)
  if (( YES )); then
    note "They are revoked (--yes)."
  elif ask "Keep them? Only if you made them yourself"; then
    KEYS_FLAG=--keep-keys
  fi
}

step_access() {
  if [[ ! -d $VARLIB/stickerbox && -z $P ]]; then
    bad "Stickerbox hasn't started yet, so its data folder doesn't exist - run install.sh again once it runs"
    return 0
  fi
  if [[ $AUTH_CONFIGURED != yes ]]; then
    run "Set up access" stickerbox-admin setup || return 0
    if [[ $MODE == headless ]]; then
      keep "Headless: create a key for each program with: stickerbox-admin key create NAME"
      return 0
    fi
    local login=$LOGIN_TARGET
    if [[ -z $WANT_LOGIN ]] && (( !YES )); then
      ask_yes "Require a login (password) for the web app? Recommended" && login=on || login=off
    fi
    if [[ $login == on ]]; then
      set_password
      stickerbox-admin login on --revoke-keys >/dev/null
      keep "Login on: each browser needs the password once, then stays logged in"
    else
      stickerbox-admin login off >/dev/null
      keep "Login off: anyone on your network can use the web app (turn on: install.sh --login on)"
    fi
  else
    if [[ $AUTH_APPKEY != yes ]]; then run "Enroll the passwordless-access key" stickerbox-admin key app || true; fi
    # Login on without a password (e.g. set up headless, now with the web
    # interface) lets nobody in: ask for one.
    if [[ $LOGIN_TARGET == on && $AUTH_PASSWORD != yes && $MODE != headless ]]; then set_password; fi
    if [[ $LOGIN_TARGET != "$AUTH_LOGIN" ]]; then
      if [[ $LOGIN_TARGET == on ]]; then
        keys_without_login
        stickerbox-admin login on "$KEYS_FLAG" >/dev/null
        keep "Login on: browsers that got in without it are signed out"
      else
        stickerbox-admin login off >/dev/null
        keep "Login off: anyone on your network can use the web app"
      fi
    fi
  fi
  keep "Keys, password, login: Settings -> Access, or stickerbox-admin on this machine"
  return 0
}

step_mode() {
  local file="$DEFAULTS/stickerbox" value=0
  [[ $MODE == headless ]] && value=1
  if [[ -f $file ]] && grep -qE '^#?[[:space:]]*STICKERBOX_HEADLESS=' "$file"; then
    sed -i -E "s/^#?[[:space:]]*STICKERBOX_HEADLESS=.*/STICKERBOX_HEADLESS=${value}/" "$file"
  else
    install -D -m 644 /dev/null "$file.tmp"
    { [[ -f $file ]] && cat "$file"
      printf '\n# 1 = no web interface, only the API (for Home Assistant). install.sh --headless / --web-ui\n'
      printf 'STICKERBOX_HEADLESS=%s\n' "$value"; } >"$file.tmp"
    mv "$file.tmp" "$file"
  fi
  good "STICKERBOX_HEADLESS=$value in $file"
  if [[ -f $UNITS/stickerbox.service ]]; then run "Restart Stickerbox" systemctl restart stickerbox || true; fi
  return 0
}

step_avahi() {
  local conf="$AVAHI/avahi-daemon.conf"
  if [[ ! -f $conf ]]; then bad "Avahi isn't installed (the package step was skipped?) - no network name"; return 0; fi
  [[ -f $conf.orig ]] || cp "$conf" "$conf.orig"
  if grep -qE '^#?host-name=' "$conf"; then
    sed -i -E "s/^#?host-name=.*/host-name=${WANT_NAME}/" "$conf"
  else
    sed -i "/^\[server\]/a host-name=${WANT_NAME}" "$conf"
  fi
  if [[ $MODE == headless ]]; then
    rm -f "$AVAHI/services/stickerbox.service"
  else
    mkdir -p "$AVAHI/services"
    avahi_service >"$AVAHI/services/stickerbox.service"
    chmod 644 "$AVAHI/services/stickerbox.service"
  fi
  systemctl enable -q avahi-daemon
  run "Restart Avahi" systemctl restart avahi-daemon
  good "Network name $WANT_NAME.local (original config: $conf.orig; the machine's hostname is unchanged)"
  return 0
}

# ============================================================ after
find_printer() {
  local name tries=0
  while :; do
    name="$(curl -fsS --max-time 3 http://localhost:8631/ 2>/dev/null | grep -o 'ipp/print/[A-Za-z0-9_-]*' | head -1 | cut -d/ -f3 || true)"
    if [[ -n $name ]]; then good "Printer registered: $name"; return 0; fi
    (( YES || tries >= 3 )) && break
    todo "No printer registered. The printer server looks for printers only when it starts."
    local reply
    read -r -p "  Switch the printer on, then press Enter to look again (s = skip) " reply </dev/tty || break
    [[ $reply =~ ^[Ss] ]] && break
    run "Restart the printer service (it looks for printers when it starts)" systemctl restart supvan-printer-app || true
    sleep 12
    tries=$((tries + 1))
  done
  todo "No printer yet: switch it on, keep it near this machine, and run: stickerbox-admin printer add"
  (( BT_ADAPTER )) && dim "  Bluetooth printers are found by name (T0...): 'supvan-cli discover' lists what is in range."
  return 0
}

final_check() {
  bold "Check"
  local ok=1 svc
  for svc in supvan-printer-app stickerbox avahi-daemon; do
    if unit_active "$svc"; then good "$svc running"; else bad "$svc NOT running"; ok=0; fi
  done
  if curl -fsS --max-time 5 -o /dev/null -H "Host: localhost" "http://localhost:${SB_PORT}/api/auth/status"; then
    good "Stickerbox answers on port $SB_PORT"
  else bad "Stickerbox does not answer on port $SB_PORT"; ok=0; fi
  unit_active supvan-printer-app && find_printer
  local ip; ip="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
  echo
  if (( !ok )); then
    bold "Finished with problems - see the [FAIL] lines above."
    note "Not everything is running yet: fix what they say (or run ./install.sh again and answer y), then look again."
    note "Log of this run: $LOG"
    return 0
  fi
  bold "All set."
  local port=""; [[ $SB_PORT != 80 ]] && port=":$SB_PORT"
  if [[ $MODE == headless ]]; then
    note "Headless: no web interface. API: http://${WANT_NAME}.local${port}/api/status"
    note "Next: make a key for each program with: stickerbox-admin key create NAME"
  else
    note "Open:  http://${WANT_NAME}.local${port}   or   http://${ip:-<IP of this machine>}${port}"
    note "Next: open it, log in (if login is on), then Settings -> Label sizes -> Test print for each roll."
  fi
  note "Help:  the ? button in the app, or $OPT/app/docs/"
  note "Log of this run: $LOG"
  return 0
}

# ============================================================ earlier names
# This project was called "Label Studio" until December 2026 and "Labelwerk"
# until 1.0.2. An install under one of those names (service, /opt/NAME,
# /var/lib/NAME, /etc/default/NAME, NAME-admin, supvan-cups branch NAME) is
# moved over once, before anything else looks at the machine. The old
# command names keep working as links to stickerbox-admin.
OLD_NAMES=(labelwerk labelstudio)
old_title() { case $1 in labelwerk) echo "Labelwerk" ;; labelstudio) echo "Label Studio" ;; esac; }
old_env() { case $1 in labelwerk) echo "LABELWERK_" ;; labelstudio) echo "LABELSTUDIO_" ;; esac; }
old_name_found() {
  local o=$1
  [[ -e $UNITS/$o.service || -d $P/opt/$o || -e $VARLIB/$o || -d $VARLIB/private/$o \
     || -f $DEFAULTS/$o || -f $AVAHI/services/$o.service ]]
}
old_install_found() {
  local o
  for o in "${OLD_NAMES[@]}"; do old_name_found "$o" && return 0; done
  return 1
}

migrate_from() {
  local o=$1 title; title="$(old_title "$1")"
  logline "migrating from an earlier name ($o)"
  systemctl disable --now "$o" >>"$LOG" 2>&1 || true
  # Data: with DynamicUser, systemd keeps it in private/ and links it from /var/lib.
  if [[ -d $VARLIB/private/$o && ! -e $VARLIB/private/stickerbox && ! -e $VARLIB/stickerbox ]]; then
    mv "$VARLIB/private/$o" "$VARLIB/private/stickerbox"
    ln -s private/stickerbox "$VARLIB/stickerbox"     # what systemd links at start; the steps below read it
    good "Data moved to $VARLIB/stickerbox"
  elif [[ -d $VARLIB/$o && ! -L $VARLIB/$o && ! -e $VARLIB/stickerbox && ! -e $VARLIB/private/stickerbox ]]; then
    mv "$VARLIB/$o" "$VARLIB/stickerbox"
    good "Data moved to $VARLIB/stickerbox"
  elif [[ -d $VARLIB/private/$o || ( -d $VARLIB/$o && ! -L $VARLIB/$o ) ]]; then
    bad "$VARLIB/stickerbox already exists - the old data ($VARLIB/$o) is left where it is"
  fi
  if [[ -L $VARLIB/$o && ! -e $VARLIB/$o ]]; then rm -f "$VARLIB/$o"; fi
  # Settings file: same settings under the new names; the old file is kept as .bak.
  if [[ -f $DEFAULTS/$o ]]; then
    if [[ ! -e $DEFAULTS/stickerbox ]]; then
      sed "s/$(old_env "$o")/STICKERBOX_/g" "$DEFAULTS/$o" >"$DEFAULTS/stickerbox"
      chmod --reference="$DEFAULTS/$o" "$DEFAULTS/stickerbox" 2>/dev/null || true
      good "Settings moved to $DEFAULTS/stickerbox"
    else
      note "$DEFAULTS/stickerbox already exists - kept; the old settings are in $DEFAULTS/$o.bak"
    fi
    mv "$DEFAULTS/$o" "$DEFAULTS/$o.bak"
  fi
  # Program: the update step installs the new files over it (keeping app.old).
  if [[ -d $P/opt/$o && ! -e $OPT ]]; then mv "$P/opt/$o" "$OPT"; elif [[ -d $P/opt/$o ]]; then rm -rf "$P/opt/$o"; fi
  rm -f "$UNITS/$o.service" "$AVAHI/services/$o.service"
  # supvan-cups: the patch branch gets the new name.
  if [[ -d $SRC/.git ]] && git -C "$SRC" show-ref --verify -q "refs/heads/$o" \
     && ! git -C "$SRC" show-ref --verify -q "refs/heads/$SUPVAN_BRANCH"; then
    git -C "$SRC" branch -m "$o" "$SUPVAN_BRANCH" >>"$LOG" 2>&1 && good "supvan-cups branch renamed to $SUPVAN_BRANCH"
  fi
  if [[ -f $SRC/target/.$o-built && ! -f $SRC/target/.stickerbox-built ]]; then
    mv "$SRC/target/.$o-built" "$SRC/target/.stickerbox-built"
  fi
  good "Moved from $title to Stickerbox"
}

# The old command names: their links now point to stickerbox-admin (they
# pointed into the old program folder).
old_admin_links() {
  local o
  for o in "${OLD_NAMES[@]}"; do
    [[ -L $SBIN/$o-admin ]] && ln -sfn "$OPT/tools/stickerbox-admin" "$SBIN/$o-admin"
  done
  return 0
}

migrate_old_name() {
  local o found=()
  for o in "${OLD_NAMES[@]}"; do old_name_found "$o" && found+=("$o"); done
  bold "Found an install under an earlier name: $(old_title "${found[0]}")"
  note "It is moved to Stickerbox first: templates, settings, queue, keys, password and"
  note "the network name stay as they are. Programs keep working with their keys."
  if (( CHECK )); then
    note "(--check: not moved now; the overview below doesn't include it yet)"
    echo
    return 0
  fi
  if ! ask "Move it to Stickerbox now?"; then
    echo "Nothing changed. The installer can't continue next to the old install."
    exit 1
  fi
  for o in "${found[@]}"; do migrate_from "$o"; done
  systemctl daemon-reload >>"$LOG" 2>&1 || true
  old_admin_links
  note "Old command names still work: $(cd "$SBIN" 2>/dev/null && ls -d labelwerk-admin labelstudio-admin 2>/dev/null | tr '\n' ' ')"
  echo
}

# ============================================================ uninstall
uninstall() {
  bold "Uninstall"
  note "Removes the services and programs. Kept unless --purge: your data"
  note "($VARLIB/stickerbox, $VARLIB/supvan-printer-app), settings ($DEFAULTS/...)"
  note "and the supvan-cups source ($SRC)."
  echo
  local o
  if [[ -f $UNITS/stickerbox.service || -d $OPT ]] || old_install_found \
     && ask "Remove Stickerbox (service and $OPT)?"; then
    systemctl disable --now stickerbox 2>/dev/null || true
    rm -f "$UNITS/stickerbox.service" "$SBIN/stickerbox-admin"
    for o in "${OLD_NAMES[@]}"; do          # the earlier names
      systemctl disable --now "$o" 2>/dev/null || true
      rm -f "$UNITS/$o.service"; rm -rf "$P/opt/$o"
      [[ -L $SBIN/$o-admin ]] && rm -f "$SBIN/$o-admin"
    done
    rm -rf "$OPT"
    good "Stickerbox removed"
  fi
  if [[ -f $AVAHI/services/stickerbox.service || -f $AVAHI/services/labelwerk.service || -f $AVAHI/services/labelstudio.service ]] \
     && ask "Remove the network name and announcement (restores the Avahi config)?"; then
    rm -f "$AVAHI/services/stickerbox.service" "$AVAHI/services/labelwerk.service" "$AVAHI/services/labelstudio.service"
    [[ -f $AVAHI/avahi-daemon.conf.orig ]] && mv "$AVAHI/avahi-daemon.conf.orig" "$AVAHI/avahi-daemon.conf"
    systemctl restart avahi-daemon 2>/dev/null || true
    good "Avahi restored"
  fi
  if [[ -f $UNITS/supvan-printer-app.service || -x $BIN/supvan-printer-app ]] \
     && ask "Remove the printer server supvan-cups (service and programs)?"; then
    systemctl disable --now supvan-printer-app 2>/dev/null || true
    rm -f "$UNITS/supvan-printer-app.service"; rm -rf "$UNITS/supvan-printer-app.service.d"
    if [[ -f $SRC/Makefile ]]; then run "Remove the programs" make -C "$SRC" uninstall DESTDIR="$P" || true
    else rm -f "$BIN/supvan-printer-app" "$BIN/supvan-cli"; fi
    good "supvan-cups removed"
  fi
  systemctl daemon-reload 2>/dev/null || true
  if (( PURGE )); then
    echo
    bold "Purge"
    ask "Delete templates, settings, queue and print history ($VARLIB/stickerbox, $DEFAULTS/stickerbox)?" \
      && { rm -rf "$VARLIB/stickerbox" "$VARLIB/private/stickerbox" "$DEFAULTS/stickerbox"
           for o in "${OLD_NAMES[@]}"; do rm -rf "$VARLIB/${o:?}" "$VARLIB/private/${o:?}" "$DEFAULTS/${o:?}" "$DEFAULTS/$o.bak"; done
           good "Deleted"; }
    ask "Delete the printer registration and settings ($VARLIB/supvan-printer-app, $DEFAULTS/supvan-printer-app, the Home Assistant bridge and the services' shared secret)?" \
      && { rm -rf "$VARLIB/supvan-printer-app" "$DEFAULTS/supvan-printer-app" "$DEFAULTS/supvan-printer-app.bak"
           rm -f "$CONFIG_KEY" "$CREDSTORE/supvan-printer-app.ha-token"
           rmdir "$CREDSTORE" 2>/dev/null || true
           good "Deleted"; }
    [[ -d $SRC ]] && ask "Delete the supvan-cups source ($SRC)?" && { rm -rf "$SRC"; good "Deleted"; }
    note "Packages and Rust stay installed (remove Rust with: rustup self uninstall)."
  fi
  echo
  bold "Done."
  return 0
}

# ============================================================ main
if [[ -n $PRINTER_ACTION ]]; then
  [[ -f $UNITS/supvan-printer-app.service ]] || { echo "Install first: ./install.sh" >&2; exit 2; }
  old_install_found && { echo "Run ./install.sh first: it moves the install under an earlier name (Labelwerk, Label Studio) over." >&2; exit 2; }
  args=(printer "$PRINTER_ACTION")
  [[ -n $PRINTER_NAME ]] && args+=("$PRINTER_NAME")
  (( YES )) && args+=(--yes)
  stickerbox-admin "${args[@]}" --supvan-env "$DEFAULTS/supvan-printer-app" --wait "${SB_PRINTER_WAIT:-60}"
  exit $?
fi
if (( UNINSTALL )); then
  (( CHECK )) && { echo "--check and --uninstall don't go together." >&2; exit 2; }
  uninstall
  exit 0
fi

old_install_found && migrate_old_name
command -v git >/dev/null || {
  (( CHECK )) && { note "git isn't installed - the overview needs it."; exit 0; }
  note "git is needed to look at the supvan-cups source; installing it first."
  run "Update the package lists" apt-get update
  run "Install git" env DEBIAN_FRONTEND=noninteractive apt-get install -y git
}
read_patches
detect
show_status
make_plan

if (( ${#PLAN_FN[@]} == 0 )); then
  bold "Nothing to do - everything is installed and up to date."
  (( CHECK )) || final_check
  exit 0
fi

if (( CHECK )); then
  bold "Would do"
  for i in "${!PLAN_TEXT[@]}"; do
    note "$((i + 1)). ${PLAN_TEXT[i]}"
    [[ -n ${PLAN_DETAIL[i]} ]] && dim "     ${PLAN_DETAIL[i]}"
  done
  echo
  note "(--check: nothing was changed)"
  exit 0
fi
if (( YES )); then bold "${#PLAN_FN[@]} step(s) to do"
else bold "${#PLAN_FN[@]} step(s) to do - each asks first; answering no skips it"; fi
echo

# A step that worked shrinks to one line (on a terminal, with the live view);
# one with a failure stays as it is. Kept notes are shown under the line.
end_step() {   # end_step ok|skip "title" seconds
  local title=$2 t=$3 k
  STEP_ACTIVE=0
  if (( LIVE && !STEP_FAILED && STEP_LINES < ROWS - 1 )); then
    printf '\033[%dA\033[J' "$STEP_LINES"
    local tt; tt=" ($(hms "$t"))"
    (( ${#title} + ${#tt} + 10 < COLS )) || title="${title:0:$(( COLS - ${#tt} - 14 ))}..."
    if [[ $1 == ok ]]; then say "  ${G}[ ok ]${N} $title$tt" "  [ ok ] $title$tt"
    else say "  ${D}[skip]${N} $title" "  [skip] $title"; fi
    for k in "${STEP_KEEP[@]}"; do say "       $k" "       $k"; done
  else
    echo
  fi
  return 0
}

for i in "${!PLAN_FN[@]}"; do
  STEP_ACTIVE=1; STEP_LINES=0; STEP_FAILED=0; STEP_KEEP=(); step_start=$SECONDS
  title="Step $((i + 1))/${#PLAN_FN[@]}: ${PLAN_TEXT[i]}"
  bold "$title"
  [[ -n ${PLAN_DETAIL[i]} ]] && dim "${PLAN_DETAIL[i]}"
  if ask "Do this?"; then
    "${PLAN_FN[i]}"
    end_step ok "$title" $((SECONDS - step_start))
  else
    note "Skipped."
    end_step skip "$title" 0
  fi
done
(( LIVE )) && echo
final_check
