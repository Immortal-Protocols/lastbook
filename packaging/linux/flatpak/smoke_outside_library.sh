#!/usr/bin/env bash
# The installed org.lastbook.Lastbook Flatpak with a library the person chose outside the app's own folder, as on a real desktop,
# with the installed permissions (network allowed, for setup's downloads and Check for updates) and neither of those used:
#   1. no grant: given the outside folder's path with --data, the sandbox cannot see it, and the app says it found no library
#   2. open: --ask, then the real file chooser (the document portal and its GTK chooser), driven with the keyboard; the app opens the
#      library through the portal's /run/user/<uid>/doc/ path and remembers it
#   3. reopen: the whole session is ended and a new one started (as after logging out); the app starts with no arguments, opens
#      the remembered library, and a video plays, a search finds the page and the reader shows it
#   4. offline: the same reopening with no network at all (--unshare=network)
# Every run of the app is traced (strace -f, the app and its WebKit processes): runs 1 to 3 must make no internet socket at all.
# The library is a synthetic one (make_synthetic_library.sh) in outside-folder (default ~/LastbookOutside), removed afterwards.
# A library in the app's own folder, and the remembered choice, are moved aside for the run and put back.
# It runs in a user and mount namespace of its own (unshare) with an empty /run/user/<uid> and its own session bus, document
# portal and permission store, so the person's desktop session and their own portal permissions are never touched, and the
# chooser shows on a private Xvfb display. Needs unshare and setpriv (util-linux), dbus-daemon, xdg-desktop-portal and
# xdg-desktop-portal-gtk, strace, Xvfb, openbox, xdotool, ImageMagick and tesseract.
#   bash packaging/linux/flatpak/smoke_outside_library.sh [shots-folder] [outside-folder]
set -uo pipefail
HERE="$(dirname "$(realpath "$0")")"
DISP=:99
. "$HERE/smoke_common.sh"
APPDIR="$HOME/.var/app/$APP"
LIB="$APPDIR/data/Lastbook/LastbookData"
SETTINGS="$APPDIR/config/Lastbook/settings.json"

if [ "${1:-}" != --inside ]; then
  # ---------------------------------------------------------------------------------------------------- outside the namespace --
  OUT="$(realpath -m "${1:-shots-outside}")"
  OUTSIDE="$(realpath -m "${2:-$HOME/LastbookOutside}")"
  running && { echo "Lastbook is open: quit it first"; exit 2; }
  [ -e "$OUTSIDE/LastbookData" ] && { echo "$OUTSIDE/LastbookData already exists"; exit 2; }
  case "$OUTSIDE/" in "$APPDIR"/*) echo "the outside folder must not be in $APPDIR"; exit 2;; esac
  for t in unshare setpriv dbus-daemon strace Xvfb openbox xdotool import magick tesseract; do command -v $t >/dev/null || { echo "needs $t"; exit 2; }; done
  PRIVATE="$(mktemp -d /tmp/lastbook-portal.XXXXXX)"
  mkdir -p "$OUT" "$PRIVATE/data" "$PRIVATE/config/xdg-desktop-portal"
  printf '[preferred]\ndefault=gtk\n' > "$PRIVATE/config/xdg-desktop-portal/lastbooktest-portals.conf"
  [ -e "$LIB" ] && mv "$LIB" "$PRIVATE/library.saved"
  [ -f "$SETTINGS" ] && mv "$SETTINGS" "$PRIVATE/settings.json.saved"
  restore() {
    kill "${XVFB:-}" "${WM:-}" 2>/dev/null
    cp "$OUTSIDE/LastbookData/derived/logs/lastbook.log" "$OUT/app.log" 2>/dev/null   # the app's own log, kept with the shots
    rm -rf "$OUTSIDE/LastbookData"; rmdir "$OUTSIDE" 2>/dev/null
    [ -e "$PRIVATE/library.saved" ] && mv "$PRIVATE/library.saved" "$LIB"
    rm -f "$SETTINGS"; [ -f "$PRIVATE/settings.json.saved" ] && mv "$PRIVATE/settings.json.saved" "$SETTINGS"
    rm -rf "$PRIVATE"
  }
  trap restore EXIT
  bash "$HERE/make_synthetic_library.sh" "$OUTSIDE" >/dev/null 2>"$OUT/make-library.log" || { echo "could not make the library"; exit 2; }
  echo "== $(flatpak info $APP | grep -E 'Version|Runtime|Commit' | tr -s ' ' | paste -sd' ')"
  echo "== a synthetic library outside the app's folder: $OUTSIDE/LastbookData"
  Xvfb $DISP -screen 0 1360x900x24 -nolisten tcp >"$OUT/xvfb.log" 2>&1 & XVFB=$!
  sleep 2; DISPLAY=$DISP openbox >/dev/null 2>&1 & WM=$!; sleep 1
  # Its own user and mount namespace (keeping this user's id) with an empty /run/user/<uid>: the document portal mounts its FUSE
  # file system there, at the path a real desktop has, which the setuid fusermount cannot do in a namespace.
  unshare --user --map-current-user --mount --keep-caps env PRIVATE="$PRIVATE" HERE="$HERE" OUT="$OUT" OUTSIDE="$OUTSIDE" bash -c '
    RUNTIME="/run/user/$(id -u)"
    mount -t tmpfs -o mode=0700 tmpfs "$RUNTIME" || exit 3
    export XDG_RUNTIME_DIR="$RUNTIME" XDG_DATA_HOME="$PRIVATE/data" FLATPAK_USER_DIR="$HOME/.local/share/flatpak"
    export XDG_CONFIG_DIRS="$PRIVATE/config:/etc/xdg" XDG_CURRENT_DESKTOP=lastbooktest GIO_USE_VFS=local GIO_USE_VOLUME_MONITOR=unix DISPLAY=:99
    unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS
    exec bash "$HERE/smoke_outside_library.sh" --inside "$OUT" "$OUTSIDE"'
  exit $?
fi

# ------------------------------------------------------------------------------------------------------- inside the namespace --
OUT="$2"; OUTSIDE="$3"; FAILED=0
NOCAPS=(setpriv --inh-caps=-all --ambient-caps=-all)     # flatpak's own bwrap refuses to start with capabilities
fp() { setpriv --inh-caps=-all --ambient-caps=-all flatpak "$@"; }
start() {   # start RUN [flatpak options] [-- app options]: the app, traced, in the background
  local run="$1" fo=(); shift
  while [ $# -gt 0 ] && [ "$1" != -- ]; do fo+=("$1"); shift; done; [ "${1:-}" = -- ] && shift
  (strace -f -qq -e trace=socket,connect,bind,listen,sendto,sendmsg -o "$OUT/$run.net" \
     setpriv --inh-caps=-all --ambient-caps=-all flatpak run --nosocket=wayland --socket=x11 "${fo[@]}" $APP "$@" >"$OUT/$run.log" 2>&1 &); }
since_start() { awk '/ start pid=/ {s = ""} {s = s $0 "\n"} END {printf "%s", s}' "$OUTSIDE/LastbookData/derived/logs/lastbook.log"; }
remembered() { python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["library"])' "$SETTINGS" 2>/dev/null; }
app_routes() {   # routes in the running app's own network namespace (1 = only the header line: no network at all)
  local pid; pid="$(ps -eo pid=,comm=,args= | awk '$2 == "python3" && /\/app\/lastbook\/lastbook\.py/ {print $1; exit}')"
  [ -n "$pid" ] && wc -l < "/proc/$pid/net/route"; }
no_errors() { since_start | grep -q Traceback && fail "a Python error in the log: $(since_start | grep -E '^[A-Za-z.]+Error' | tail -1)"; true; }
session() {   # one desktop session: its own bus and document portal; the steps run without the namespace's capabilities
  local doc rc
  doc="$(sed -n 's/^Exec=//p' "$(for d in ${XDG_DATA_DIRS//:/ }; do ls "$d/dbus-1/services/org.freedesktop.portal.Documents.service" 2>/dev/null; done | head -1)")"
  # The bus starts every other service when asked, without capabilities: GTK's image loaders and Flatpak's portal run bwrap.
  # Only the document portal keeps them, to mount its FUSE file system.
  export DBUS_SESSION_BUS_ADDRESS
  DBUS_SESSION_BUS_ADDRESS="$("${NOCAPS[@]}" dbus-daemon --session --fork --print-address=1 --print-pid=3 3>"$OUT/.bus-pid" | head -1)"
  $doc >"$OUT/document-portal.log" 2>&1 & local docpid=$!
  for _ in $(seq 20); do grep -q " $XDG_RUNTIME_DIR/doc " /proc/self/mounts && break; sleep 0.5; done
  "${NOCAPS[@]}" bash -c ". \"$HERE/smoke_common.sh\"; FAILED=0
$1
exit \$FAILED"; rc=$?
  running && fp kill $APP; kill "$docpid" "$(cat "$OUT/.bus-pid")" 2>/dev/null; sleep 1
  umount "$XDG_RUNTIME_DIR/doc" 2>/dev/null; rm -f "$OUT/.bus-pid"
  return $rc
}
export -f fp start since_start remembered app_routes no_errors
export OUT OUTSIDE DISP SETTINGS LIB HERE

echo "== 1. no grant: --data names the outside folder"
session '
  start 1-no-grant -- --data "$OUTSIDE/LastbookData"
  if wait_app; then sleep 3; shot 1-no-grant; fi
  fp run --command=sh $APP -c "test -e \"$OUTSIDE/LastbookData\"" && fail "the sandbox can see $OUTSIDE without a grant" \
    || pass "the sandbox cannot see the outside folder without a grant"
  x xdotool key Return; sleep 2; running && { fp kill $APP; sleep 1; }' || FAILED=1

echo "== 2. open: --ask, then the file chooser (installed permissions)"
session '
  start 2-open -- --ask
  wait_app || { fail "no question window"; exit 1; }
  sleep 2; shot 2-ask
  x xdotool key Return                                  # "Choose Folder…", the default
  wait_window "Choose the folder called LastbookData" || { fail "the file chooser did not open"; exit 1; }
  sleep 2; pass "the file chooser opened (document portal, GTK chooser)"
  w=$(x xdotool search --onlyvisible --name "Choose the folder called LastbookData" | head -1)
  x xdotool windowactivate --sync $w key alt+Home; sleep 1
  x xdotool key ctrl+l; sleep 1; x xdotool key ctrl+a
  x xdotool type --delay 15 "$OUTSIDE/LastbookData/"; sleep 2
  x xdotool key Return; sleep 3
  x xdotool search --onlyvisible --name "Choose the folder called LastbookData" >/dev/null 2>&1 && { x xdotool key Return; sleep 3; }
  for _ in $(seq 30); do [ -n "$(remembered)" ] && break; sleep 1; done
  lib="$(remembered)"
  case "$lib" in /run/user/*/doc/*/LastbookData) pass "chosen and remembered through the document portal: $lib";;
                 *) fail "remembered library: ${lib:-none}"; shot 2-open-failed; exit 1;; esac
  wait_window "^Lastbook$" && sleep 6 && fit && shot 2-opened
  doc="${lib%/LastbookData}"; doc="${doc##*/}"     # the app logs the resolved path, /run/flatpak/doc/<id>/LastbookData
  since_start | head -1 | grep -qE "args=\[.--ask.\] data=/run/(flatpak|user/[0-9]+)/doc/$doc/LastbookData$" \
    && pass "the app opened it (its log, in the outside folder, says so)" || fail "the log does not show the app opening $lib"
  no_errors
  quit && pass "Ctrl+Q ends the app" || fail "still running after Ctrl+Q"' || FAILED=1

echo "== 3. reopen, in a new session (installed permissions)"
session '
  start 3-reopen
  wait_window "^Lastbook$" || { fail "no window on reopening"; exit 1; }
  sleep 6; fit
  lib="$(remembered)"
  case "$lib" in /run/user/*/doc/*/LastbookData) ;; *) fail "nothing remembered to reopen: ${lib:-none}"; exit 1;; esac
  doc="${lib%/LastbookData}"; doc="${doc##*/}"
  since_start | head -1 | grep -qE "args=\[\] data=/run/(flatpak|user/[0-9]+)/doc/$doc/LastbookData$" \
    && pass "reopened the remembered library with no arguments: $lib" || fail "did not reopen $lib"
  use_library 3
  no_errors
  quit && pass "Ctrl+Q ends the app" || fail "still running after Ctrl+Q"' || FAILED=1

echo "== 4. reopen with no network at all (--unshare=network)"
session '
  start 4-offline --unshare=network
  wait_window "^Lastbook$" || { fail "no window offline"; exit 1; }
  sleep 6; fit
  routes="$(app_routes)"
  [ "$routes" = 1 ] && pass "no network in the running app sandbox (no routes)" || fail "the running app sandbox has a network: ${routes:-no app process}"
  use_library 4
  no_errors
  quit && pass "Ctrl+Q ends the app" || fail "still running after Ctrl+Q"' || FAILED=1

echo "== network activity with the installed permissions (strace of runs 1 to 3: the app, WebKit and their children)"
for run in 1-no-grant 2-open 3-reopen; do
  f="$OUT/$run.net"
  [ -s "$f" ] || { fail "$run: no trace"; continue; }
  procs=$(cut -d' ' -f1 "$f" | sort -u | wc -l); unix=$(grep -c 'AF_UNIX' "$f")
  inet=$(grep -E 'AF_INET6?[,}]|PF_INET6?[,}]' "$f")
  if [ -z "$inet" ]; then pass "$run: no internet socket ($procs processes traced, $unix local AF_UNIX calls: D-Bus, X11, WebKit)"
  else fail "$run: internet sockets:"; echo "$inet" | head -10 | sed 's/^/      /'; fi
done

echo "== screenshots, traces (*.net) and the app's log (app.log) in $OUT"
[ $FAILED = 0 ] && echo "== all checks passed" || { echo "== some checks FAILED"; exit 1; }
