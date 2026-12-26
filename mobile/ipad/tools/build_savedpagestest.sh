#!/bin/bash
# Builds build/savedpagestest: the saved-page transcript checks (tools/savedpagestest/main.swift) against the engine
# sources, like tools/build_mediumalltest.sh. Run: build/savedpagestest
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$HERE/build"
SRC=()
while IFS= read -r f; do SRC+=("$f"); done < <(find "$HERE/Lastbook/Engine" "$HERE/Lastbook/API" -name "*.swift" | sort)
SRC+=("$HERE/tools/savedpagestest/main.swift")
xcrun swiftc -O -o "$HERE/build/savedpagestest" "${SRC[@]}"
echo "$HERE/build/savedpagestest"
