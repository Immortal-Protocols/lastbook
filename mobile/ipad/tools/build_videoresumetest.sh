#!/bin/bash
# Builds build/videoresumetest: the video resume checks (tools/videoresumetest/main.swift) against the engine sources,
# like tools/build_mediumalltest.sh. Run: build/videoresumetest [FIXTURE_DIR, default build/video-resume/test]
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$HERE/build"
SRC=()
while IFS= read -r f; do SRC+=("$f"); done < <(find "$HERE/Lastbook/Engine" "$HERE/Lastbook/API" -name "*.swift" | sort)
SRC+=("$HERE/tools/videoresumetest/main.swift")
xcrun swiftc -O -o "$HERE/build/videoresumetest" "${SRC[@]}"
echo "$HERE/build/videoresumetest"
