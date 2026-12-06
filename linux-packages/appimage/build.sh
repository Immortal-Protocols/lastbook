#!/bin/bash
# Builds Lastbook as an AppImage. Nothing is installed on the computer that builds it: the payload is the
# official Ubuntu package, unpacked, with its Python packages for python 3.12, 3.13 and 3.14 side by side,
# and one launcher that picks the folder this computer's python3 matches.
#
# GTK 3, WebKitGTK 4.1 and GStreamer come from the computer that runs it (see README.md: the app removes
# the loader and typelib paths a bundled copy would need, so only the system's can work).
#
#   bash appimage/build.sh
#
# Output: derived/appimage/Lastbook-<version>-x86_64.AppImage and its .zsync, which is what AppImageUpdate
# reads to update the file in place.
set -euo pipefail
HERE="$(dirname "$(realpath "$0")")"
ROOT="$(dirname "$HERE")"
VERSION="${LASTBOOK_VERSION:-1.1.26}"
OUT="$ROOT/derived/appimage"
APP="$OUT/AppDir"
REQUIREMENTS="$ROOT/flatpak/requirements.txt"          # the pins from upstream's packaging/linux
DEB24="Lastbook_${VERSION}_amd64.deb"                  # Ubuntu 24.04, python3 3.12: the app's files and wheels
DEB26="Lastbook_${VERSION}_ubuntu26.04_amd64.deb"      # Ubuntu 26.04, python3 3.14: only its wheels, taken below

fetch() { curl -fL --retry 3 --silent --show-error -o "$2" "$1"; }

echo "fetching the official packages"
rm -rf "$APP"
mkdir -p "$APP/usr/lib/lastbook" "$OUT"
fetch "https://downloads.lastbook.org/$DEB24" "$OUT/$DEB24"
fetch "https://downloads.lastbook.org/$DEB26" "$OUT/$DEB26"
fetch "https://lastbook.org/SHA256SUMS.txt" "$OUT/SHA256SUMS.txt"

# Both packages are checked against the project's published checksums before anything is unpacked.
(cd "$OUT" && grep -F " $DEB24" SHA256SUMS.txt > "$DEB24.sha256" && grep -F " $DEB26" SHA256SUMS.txt > "$DEB26.sha256")
(cd "$OUT" && sha256sum -c "$DEB24.sha256" && sha256sum -c "$DEB26.sha256")

rm -rf "$OUT/deb24" "$OUT/deb26"
dpkg-deb -x "$OUT/$DEB24" "$OUT/deb24"
dpkg-deb -x "$OUT/$DEB26" "$OUT/deb26"

# The app's own files (app/, engine/, web/, content/, gst/, setup/) as upstream ships them, and one Ubuntu
# python's packages. The 26.04 package holds the same files and only other wheels, so only those are taken.
cp -a "$OUT/deb24/opt/lastbook/." "$APP/usr/lib/lastbook/"
mv "$APP/usr/lib/lastbook/lib" "$APP/usr/lib/lastbook/lib-312"
mv "$OUT/deb26/opt/lastbook/lib" "$APP/usr/lib/lastbook/lib-314"
cp "$HERE/start.py" "$APP/usr/lib/lastbook/start.py"

# python 3.13 (Debian 13, Fedora and others): upstream publishes no package built for it, so the same pins
# come from PyPI as wheels and are unpacked here. A wheel is a zip file, so no 3.13 interpreter is needed.
WHEELS="$OUT/wheels313"
rm -rf "$WHEELS"
if python3 -m pip download --quiet --only-binary=:all: --no-deps --dest "$WHEELS" \
     --python-version 3.13 --implementation cp --abi cp313 \
     --platform manylinux2014_x86_64 --platform manylinux_2_17_x86_64 --platform manylinux_2_28_x86_64 \
     -r "$REQUIREMENTS"; then
  mkdir -p "$APP/usr/lib/lastbook/lib-313"
  for w in "$WHEELS"/*.whl; do unzip -qo "$w" -d "$APP/usr/lib/lastbook/lib-313"; done
  rm -rf "$APP/usr/lib/lastbook/lib-313/bin"
else
  echo "warning: no python 3.13 wheels; this AppImage runs on python 3.12 and 3.14 only" >&2
fi

# Menu entry, icon and the launcher the AppImage runtime starts
cp "$HERE/lastbook.desktop" "$APP/lastbook.desktop"
cp "$HERE/AppRun" "$APP/AppRun"
install -Dm644 "$OUT/deb24/usr/share/icons/hicolor/512x512/apps/lastbook.png" "$APP/lastbook.png"
ln -sf lastbook.png "$APP/.DirIcon"
install -Dm644 "$HERE/lastbook.desktop" "$APP/usr/share/applications/lastbook.desktop"
for s in 256 512; do
  install -Dm644 "$OUT/deb24/usr/share/icons/hicolor/${s}x${s}/apps/lastbook.png" \
    "$APP/usr/share/icons/hicolor/${s}x${s}/apps/lastbook.png"
done
chmod 755 "$APP/AppRun"
chmod 644 "$APP/usr/lib/lastbook/start.py"

# appimagetool, and the update information AppImageUpdate follows: the .zsync of the latest release
TOOL="$OUT/appimagetool-x86_64.AppImage"
if [ ! -x "$TOOL" ]; then
  fetch "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage" "$TOOL"
  chmod 755 "$TOOL"
fi
SLUG="${GITHUB_REPOSITORY:-Immortal-Protocols/lastbook}"
UPDATE_INFO="gh-releases-zsync|${SLUG%%/*}|${SLUG##*/}|latest|Lastbook-*-x86_64.AppImage.zsync"
TARGET="$OUT/Lastbook-${VERSION}-x86_64.AppImage"
rm -f "$TARGET" "$TARGET.zsync"
echo "building the AppImage, update information: $UPDATE_INFO"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream -u "$UPDATE_INFO" "$APP" "$TARGET"

# appimagetool writes the .zsync itself when zsyncmake is there; without it there is no updating by delta
if [ ! -f "$TARGET.zsync" ] && command -v zsyncmake >/dev/null 2>&1; then
  (cd "$OUT" && zsyncmake -u "Lastbook-${VERSION}-x86_64.AppImage" \
     -o "Lastbook-${VERSION}-x86_64.AppImage.zsync" "Lastbook-${VERSION}-x86_64.AppImage")
fi

echo "Built:"
ls -l "$TARGET" "$TARGET.zsync" 2>/dev/null || ls -l "$TARGET"
