#!/bin/bash
# Builds Lastbook as a single-file Flatpak bundle, and the OSTree repository an installed copy updates
# itself from. Needs flatpak and flatpak-builder, the flathub remote, and the GNOME 48 runtime and SDK:
#
#   sudo apt install flatpak flatpak-builder
#   flatpak remote-add --user --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
#   flatpak install --user -y flathub org.gnome.Platform//48 org.gnome.Sdk//48
#   bash flatpak/build.sh
#
# Output goes to derived/flatpak/.
set -euo pipefail
HERE="$(dirname "$(realpath "$0")")"
ROOT="$(dirname "$HERE")"
OUT="$ROOT/derived/flatpak"
REPO="$OUT/repo"
mkdir -p "$OUT"

# --install-deps-from takes what the manifest needs that the runtime lacks (here: nothing, but a bumped
# runtime and a Flathub submission both want it); --force-clean keeps every build repeatable.
flatpak-builder --user --force-clean --install-deps-from=flathub \
  --repo="$REPO" "$OUT/build" "$HERE/org.lastbook.Lastbook.yml"

# The one file an install from a USB stick, a download or a release needs.
flatpak build-bundle "$REPO" "$OUT/org.lastbook.Lastbook.flatpak" org.lastbook.Lastbook

# The repository an installed copy updates itself from. Static deltas make an update a download of the
# changed blocks only; --prune drops the builds this one replaces.
if command -v xdelta3 >/dev/null 2>&1; then
  flatpak build-update-repo --generate-static-deltas --prune "$REPO"
else
  flatpak build-update-repo --prune "$REPO"
fi

echo "Built:"
ls -l "$OUT/org.lastbook.Lastbook.flatpak"
