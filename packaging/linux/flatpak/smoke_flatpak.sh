#!/usr/bin/env bash
# Smoke test of the installed org.lastbook.Lastbook Flatpak, following packaging/linux/smoke_deb.sh, with the library in the
# app's own folder: a synthetic library (make_synthetic_library.sh), so no published pack is needed.
#   decoders in the sandbox; the window on the library, a video, search and a manual page; a second copy exits; no listening
#   sockets; Ctrl+Q ends the app and its WebKit processes; setup with no library; the folder is left as it was
# Runs on a private Xvfb display, so nothing appears on the real screen. A library already in the app's folder is moved aside
# for the run and put back. Needs Xvfb, openbox, xdotool, ImageMagick, tesseract and iproute2.
#   bash packaging/linux/flatpak/smoke_flatpak.sh [shots-folder]
set -uo pipefail
HERE="$(dirname "$(realpath "$0")")"
OUT="$(realpath -m "${1:-shots}")"
DISP=:99
FAILED=0
. "$HERE/smoke_common.sh"
DATA="$HOME/.var/app/$APP/data/Lastbook"
for t in Xvfb openbox xdotool import magick tesseract ss; do command -v $t >/dev/null || { echo "needs $t"; exit 2; }; done
running && { echo "Lastbook is open: quit it first"; exit 2; }
mkdir -p "$OUT" "$DATA"
WORK="$(mktemp -d /tmp/lastbook-smoke.XXXXXX)"
start() { (env -u WAYLAND_DISPLAY DISPLAY=$DISP flatpak run --nosocket=wayland --socket=x11 $APP >"$OUT/$1.log" 2>&1 &); }

echo "== $(flatpak info $APP | grep -E 'Version|Runtime|Commit' | tr -s ' ' | paste -sd' ')"
[ -e "$DATA/LastbookData" ] && mv "$DATA/LastbookData" "$WORK/aside"
restore() {
  kill "${XVFB:-}" "${WM:-}" 2>/dev/null
  rm -rf "$DATA/LastbookData" "$DATA/LastbookData.smoke-aside"
  [ -e "$WORK/aside" ] && mv "$WORK/aside" "$DATA/LastbookData"
  rm -rf "$WORK"
}
trap restore EXIT
bash "$HERE/make_synthetic_library.sh" "$WORK/synthetic" >/dev/null 2>"$OUT/make-library.log" || { echo "could not make the library"; exit 2; }
mv "$WORK/synthetic/LastbookData" "$DATA/LastbookData"
Xvfb $DISP -screen 0 1360x900x24 -nolisten tcp >"$OUT/xvfb.log" 2>&1 & XVFB=$!
sleep 2; x openbox >/dev/null 2>&1 & WM=$!; sleep 1

echo "== 1. decoders in the sandbox"
uri="$(flatpak run --command=python3 $APP -I -c "import pathlib; print(pathlib.Path('$DATA/LastbookData/library-data/videos/a.mp4').as_uri())")"
timeout 120 flatpak run --command=gst-launch-1.0 $APP -q playbin uri="$uri" video-sink="fakesink sync=false" audio-sink="fakesink sync=false" \
  >/dev/null 2>&1 && pass "AV1 (dav1d) decodes the library's video to the end" || fail "AV1 does not decode"
flatpak run --command=gst-inspect-1.0 $APP avdec_h264 >/dev/null 2>&1 \
  && pass "an H.264 decoder is there (avdec_h264, codecs-extra); the synthetic library has no H.264 file to play" || fail "no H.264 decoder"

echo "== 2. with the library"
start run-library
wait_window '^Lastbook$' && { sleep 4; fit; pass "window opens on the library"; } || fail "no window"
use_library 1
t=$(date +%s); env -u WAYLAND_DISPLAY DISPLAY=$DISP timeout 30 flatpak run --nosocket=wayland --socket=x11 $APP >"$OUT/second.log" 2>&1
rc=$?; [ $rc = 0 ] && [ $(( $(date +%s) - t )) -lt 10 ] && pass "a second copy exits at once" || fail "second copy: exit $rc after $(( $(date +%s) - t )) s"
pids=$(app_pids | paste -sd'|')
if [ -n "$pids" ] && ss -ltunp 2>/dev/null | grep -qE "pid=($pids),"; then fail "a Lastbook process listens:"; ss -ltunp | grep -E "pid=($pids),"
else pass "no listening sockets ($(echo "$pids" | tr '|' ' ' | wc -w) app and WebKit processes)"; fi
quit && [ -z "$(app_pids)" ] && pass "Ctrl+Q ends the app and its WebKit processes" || fail "still running after Ctrl+Q"

echo "== 3. no library: setup"
mv "$DATA/LastbookData" "$DATA/LastbookData.smoke-aside"
start run-setup
wait_window '^Lastbook$' && { sleep 4; fit; pass "setup opens with no library"; } || fail "no setup window"
shot 2-setup
quit || fail "setup did not quit"
mv "$DATA/LastbookData.smoke-aside" "$DATA/LastbookData"
[ -f "$DATA/LastbookData/library-data/catalog.json" ] && pass "the library is kept" || fail "LIBRARY MISSING"

echo "== screenshots in $OUT"
[ $FAILED = 0 ] && echo "== all checks passed" || { echo "== some checks FAILED"; exit 1; }
