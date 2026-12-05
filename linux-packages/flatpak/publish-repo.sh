#!/bin/bash
# Publishes the OSTree repository that flatpak/build.sh wrote to the gh-pages branch of this repository, so
# that an install from it updates itself:
#
#   flatpak remote-add --if-not-exists --user lastbook https://<owner>.github.io/<name>/flatpak/org.lastbook.Lastbook.flatpakrepo
#   flatpak install --user lastbook org.lastbook.Lastbook
#   flatpak update org.lastbook.Lastbook          (GNOME Software does it on its own as well)
#
# Needs a push to gh-pages, so a token with write access; the build workflow passes one in GITHUB_TOKEN.
set -euo pipefail
HERE="$(dirname "$(realpath "$0")")"
ROOT="$(dirname "$HERE")"
REPO="$ROOT/derived/flatpak/repo"
[ -d "$REPO" ] || { echo "build first: bash flatpak/build.sh" >&2; exit 1; }
: "${GITHUB_REPOSITORY:?set GITHUB_REPOSITORY to owner/name}"
: "${GITHUB_TOKEN:?set GITHUB_TOKEN to a token that can push}"

OWNER="${GITHUB_REPOSITORY%%/*}"
NAME="${GITHUB_REPOSITORY##*/}"
URL="https://${OWNER}.github.io/${NAME}/flatpak"
REMOTE="https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
PAGES="$(mktemp -d)"

# gh-pages may not exist yet: the first publish makes it
if ! git clone --quiet --depth 1 --branch gh-pages "$REMOTE" "$PAGES" 2>/dev/null; then
  git init --quiet "$PAGES"
  git -C "$PAGES" checkout --quiet -b gh-pages
  git -C "$PAGES" remote add origin "$REMOTE"
fi

rm -rf "$PAGES/flatpak"
mkdir -p "$PAGES/flatpak"
cp -a "$REPO/." "$PAGES/flatpak/"

# What a person pastes into flatpak remote-add. The repository is unsigned, so the remote is added with
# --no-gpg-verify (see README.md); a signed one would carry a GPGKey line here.
cat > "$PAGES/flatpak/org.lastbook.Lastbook.flatpakrepo" <<TXT
[Flatpak Repo]
Title=Lastbook
Url=${URL}/
Homepage=https://lastbook.org
Comment=Offline survival library
Description=Offline survival library, maps and videos, packaged for Linux. Installs and updates itself with flatpak.
TXT

# GitHub Pages runs Jekyll over the branch unless it is told not to; the OSTree objects must be served as they are
touch "$PAGES/.nojekyll"

git -C "$PAGES" add -A
git -C "$PAGES" -c user.name='Lastbook build' -c user.email='noreply@lastbook.org' \
  commit --quiet -m "Flatpak repository ${GITHUB_REF_NAME:-latest}"
git -C "$PAGES" push --quiet origin gh-pages
echo "Published ${URL}/org.lastbook.Lastbook.flatpakrepo"
