# Helpers for the Flatpak smoke tests (smoke_flatpak.sh, smoke_outside_library.sh). Sourced, never run on its own.
# The callers set OUT (screenshots and logs) and DISP (their private Xvfb display). Positions are for a 1280x860 window
# showing make_synthetic_library.sh's library, as smoke_deb.sh's are for its fixture: a layout change moves them.
APP=org.lastbook.Lastbook
SEARCH_BOX='1143 78'               # "Search the library", top right
VIDEO_CARD='427 614'               # the library's one video on the Videos page
PLAYER_START='592 306'             # the middle of the player
PLAYER_AREA='583x327+301+142'
FIRST_RESULT='478 747'             # the first page under "Most relevant pages"
FIRST_RESULT_AREA='934x125+301+725'
READER_PAGE_AREA='934x735+301+120'

pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; FAILED=1; }
running() { flatpak ps --columns=application | grep -qx "$APP"; }
x() { DISPLAY=$DISP "$@"; }
wait_window() { for _ in $(seq 40); do x xdotool search --onlyvisible --name "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
wait_app() {     # any window of the app's, its untitled dialogs too
  for _ in $(seq 40); do { x xdotool search --onlyvisible --classname '^[Ll]astbook$' || x xdotool search --onlyvisible --class '^[Ll]astbook$'; } \
    >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
fit() { for w in $(x xdotool search --name '^Lastbook$'); do x xdotool windowmove "$w" 0 0 windowsize "$w" 1280 860; done; sleep 2; }
shot() { x import -window root "$OUT/$1.png"; }
click() { x xdotool mousemove $1 click 1; sleep "${2:-4}"; }
quit() { for w in $(x xdotool search --name '^Lastbook$'); do x xdotool windowactivate --sync "$w" key ctrl+q 2>/dev/null; done
         for _ in $(seq 15); do running || return 0; sleep 1; done; return 1; }
app_pids() { ps -eo pid=,comm=,args= | awk '($2 == "python3" && /\/app\/lastbook\/lastbook\.py/) || $2 ~ /^WebKit/ { print $1 }'; }
frames_differ() {   # two crops of the player and its clock, two seconds apart
  x import -window root -crop $PLAYER_AREA "$OUT/.a.png"; sleep 2; x import -window root -crop $PLAYER_AREA "$OUT/.b.png"
  local n; n="$(compare -metric AE "$OUT/.a.png" "$OUT/.b.png" null: 2>&1 | cut -d' ' -f1 | cut -d. -f1)"; rm -f "$OUT"/.?.png; [ "${n:-0}" -gt 0 ]; }
reads() {   # reads SHOT AREA TEXT...: every TEXT is on that part of the screenshot (OCR, any case)
  local shot="$1" area="$2" seen; shift 2
  seen="$(magick "$OUT/$shot.png" -crop "$area" +repage -resize 200% png:- | tesseract - - 2>/dev/null | tr -s '\n' ' ' | tr '[:upper:]' '[:lower:]')"
  for t in "$@"; do case "$seen" in *"$(echo "$t" | tr '[:upper:]' '[:lower:]')"*) ;; *) echo "      read there: ${seen:0:160}"; return 1;; esac; done; }

# The steps every run checks on a library made by make_synthetic_library.sh. PREFIX names the screenshots.
use_library() {
  local p="$1"
  shot "$p-library"
  click "$VIDEO_CARD" 5; click "$PLAYER_START" 6; shot "$p-video"
  frames_differ && pass "the video plays (AV1, through lastbooksrc)" || fail "the video does not move"
  click "$SEARCH_BOX" 1; x xdotool type --delay 40 "boil water"; x xdotool key Return; sleep 6; shot "$p-search"
  reads "$p-search" "$FIRST_RESULT_AREA" "pdfsmall" "boil water for one minute" \
    && pass "search finds the page (\"pdfsmall\", \"boil water for one minute\")" || fail "search did not show the page"
  click "$FIRST_RESULT" 6; shot "$p-reader"
  reads "$p-reader" "$READER_PAGE_AREA" "boil water for one minute" \
    && pass "the page opens in the reader, drawn by pypdfium2" || fail "the reader does not show the page"
}
