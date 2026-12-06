# Lastbook for Linux: Flatpak and AppImage

Packaging for [Lastbook](https://lastbook.org) 1.1.26 ([source](https://github.com/Immortal-Protocols/lastbook), MIT),
which upstream publishes for Linux only as an Ubuntu `.deb`. This repository turns the same app into the two
formats that install and update themselves:

| | Flatpak `org.lastbook.Lastbook` | AppImage |
|---|---|---|
| Where it comes from | the official Ubuntu package's payload, run on the GNOME 48 runtime | the same payload in one file |
| Window and video | the runtime's GTK 3, WebKitGTK 4.1, PyGObject and GStreamer | your system's (see [why](#why-the-appimage-uses-your-systems-gtk-and-webkit)) |
| Installed by | `flatpak install` | download and run |
| Updates itself | yes, from the repository this project publishes | yes, with AppImageUpdate |

Nothing of the app is rebuilt or patched: the payload, its `web/`/`content/` assets, its setup contract and its
GStreamer source are the bytes upstream signed off in the `.deb`. What the packaging replaces is Ubuntu's own
Python packages, which are tied to Ubuntu's `python3`.

## Install

### Flatpak (recommended: it updates itself)

The build workflow publishes an OSTree repository on this repository's GitHub Pages branch, so an install from it
updates with `flatpak update` and, once a day on its own, through GNOME Software or KDE Discover:

```sh
flatpak remote-add --if-not-exists --user lastbook \
  https://<owner>.github.io/<name>/flatpak/org.lastbook.Lastbook.flatpakrepo
flatpak install --user lastbook org.lastbook.Lastbook
flatpak run org.lastbook.Lastbook
```

The repository is not signed with a GPG key, so add the remote with `--no-gpg-verify` unless you sign it
yourself (see [Signing](#signing-the-repository)):

```sh
flatpak remote-add --if-not-exists --user --no-gpg-verify lastbook \
  https://<owner>.github.io/<name>/flatpak/org.lastbook.Lastbook.flatpakrepo
```

A single bundle file from a release installs the same app, without updates:

```sh
flatpak install --user ./org.lastbook.Lastbook.flatpak
```

### AppImage

```sh
chmod +x Lastbook-1.1.26-x86_64.AppImage
./Lastbook-1.1.26-x86_64.AppImage
```

It needs this computer's Python 3.12, 3.13 or 3.14 with PyGObject, WebKitGTK 4.1 and the GStreamer plugins
for the library's videos. On Ubuntu 24.04 or 26.04 that is one command:

```sh
sudo apt install python3 python3-gi gir1.2-gtk-3.0 gir1.2-soup-3.0 gir1.2-webkit2-4.1 \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav
```

Without those, the AppImage says what is missing and stops instead of opening a broken window. To update it:

```sh
appimageupdatetool -O ./Lastbook-1.1.26-x86_64.AppImage      # AppImageUpdate
```

The `.zsync` in the release is what makes that a download of the changed blocks rather than the whole file;
the update information is embedded in the file (`gh-releases-zsync|<owner>|<name>|latest|Lastbook-*-x86_64.AppImage.zsync`).

## Your library and settings stay where they are

Both formats use the same folders as the `.deb`: `~/.local/share/Lastbook`, `~/.config/Lastbook`,
`~/.cache/Lastbook`, and the `LastbookData` folder chosen in setup. So a computer that already ran the `.deb`
reuses its library, map and chats straight away, with nothing to download again, and removing either package
leaves all of it in place.

## Build

Both packages build on a Linux x86_64 machine. The `Linux packages` workflow does exactly the same on every push and
attaches the results to a release for each `v*` tag, which is the way to get them without a Linux computer.

### Flatpak

```sh
sudo apt install flatpak flatpak-builder xdelta3
flatpak remote-add --user --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
flatpak install --user -y flathub org.gnome.Platform//48 org.gnome.Sdk//48
bash flatpak/build.sh
```

That writes `derived/flatpak/org.lastbook.Lastbook.flatpak` (the single file) and
`derived/flatpak/repo` (the repository an install updates from). `flatpak/publish-repo.sh` copies the
repository to a `gh-pages` branch and writes the `.flatpakrepo` file the install command above uses.

The manifest unpacks the official `.deb` and replaces its `lib/` with wheels for the runtime's `python3`,
which is why the app is built with the network available (`build-options: build-args: --share=network`).

### AppImage

```sh
sudo apt install curl zsync unzip python3-pip
bash appimage/build.sh
```

That writes `derived/appimage/Lastbook-1.1.26-x86_64.AppImage` and its `.zsync`. It unpacks both official
packages: the Ubuntu 24.04 one for the app's files and its Python 3.12 wheels, and the Ubuntu 26.04 one for
its Python 3.14 wheels. The Python 3.13 wheels come from PyPI with the same pins, because upstream publishes
no package built for 3.13.

### Bumping the version

`LASTBOOK_VERSION` (`1.1.26`) and the `.deb` URL and SHA-256 in `flatpak/org.lastbook.Lastbook.yml` are in
three places: the workflow, the AppImage script's default, and the manifest. The checksums are published in
<https://lastbook.org/SHA256SUMS.txt>.

## Why the AppImage uses your system's GTK and WebKit

`app/shell_linux.py` in the app removes `LD_LIBRARY_PATH`, `GI_TYPELIB_PATH`, `GST_PLUGIN_PATH*` and every
`WEBKIT_*` variable before it imports anything, on purpose: a packaged app may not be steered from outside into
loading other code. A bundled GTK 3 or WebKitGTK would only be found through exactly those variables, so a
fully self-contained AppImage of this app cannot work. The AppImage therefore bundles everything that does not
need them (the app, its Python packages for three Python versions) and takes GTK, WebKitGTK and GStreamer from
the distribution, as the `.deb` does. The Flatpak has no such problem: the runtime puts them where the system
keeps them.

## Flatpak sandbox

| Permission | Why |
|---|---|
| `--filesystem=home` | the library, its settings and WebKit's storage live in your home folder, and setup offers a library anywhere in it |
| `--share=network` | setup downloads the library, an optional state map and the optional local AI model; the update check asks `downloads.lastbook.org` |
| `--socket=pulseaudio` | sound for the library's videos |
| `--socket=wayland`, `--socket=fallback-x11`, `--share=ipc`, `--device=dri` | the window, and WebKit's renderer |

The app itself opens no network port and accepts no connection, as on macOS and Windows.

## Signing the repository

Without a key, installs use `--no-gpg-verify`. To sign: create a key, pass `--gpg-sign=<key id>` to
`flatpak-builder` and to `flatpak build-update-repo` in `flatpak/build.sh`, and add a `GPGKey=` line
(base64 of the public key) to the `[Flatpak Repo]` file that `flatpak/publish-repo.sh` writes. Keep the private
key out of this repository.

## Flathub

This is not on Flathub, and the package in this repository would not be accepted there. Four of Flathub's
requirements stand in the way, in order of size:

1. **Built from source.** An application whose source is available must be built entirely from source, with
   every dependency pinned as a hashed source and no network during the build (`--share=network` in
   `build-args` is explicitly refused). This package repacks upstream's `.deb`, which is a prebuilt binary.
   `extra-data` is the one way to ship binaries on Flathub, and it exists for sources that cannot be
   redistributed; Lastbook is MIT.
2. **A setup file that upstream does not publish.** A from-source build would need `setup/manifest-v1.json`,
   which `packaging/release_manifest.py` writes from a release folder that is not in the upstream repository,
   and it is not served at `https://downloads.lastbook.org/setup/manifest-v1.json` either (404). Without it,
   setup has no manifest to check the library downloads against.
3. **The application ID.** `org.lastbook.Lastbook` belongs to the project that controls `lastbook.org`; a
   third-party submission would need a code-hosting ID such as `io.github.<user>.Lastbook`, with the metainfo
   ID changed to match, and Flathub expects the metainfo to live in the upstream project rather than in the
   submission.
4. **Their AI policy.** Flathub says: "Flathub manifests must not contain AI-generated or AI-assisted content",
   and "AI tools or agents must not open or automate Flathub submission pull requests, or generate their commit
   messages, descriptions, review comments, or replies." So the submission is one a person writes and opens, with
   AI help disclosed to the reviewers.

The realistic routes, in order: ask the Lastbook project to package its own app for Flathub (they own the app
ID, the release manifest and the domain), or submit it yourself as a third-party app after writing a from-source
manifest by hand. Either way the pip pins become hashed sources — `flatpak-pip-generator` from
[flathub-infra/flatpak-builder-tools](https://github.com/flathub-infra/flatpak-builder-tools) writes that JSON
for `flatpak/requirements.txt` — and the build installs them with `--no-index --target
${FLATPAK_DEST}/lastbook/lib`.

Until then, the repository described above gives the same install and the same self-updates, without Flathub.

## What was checked, and what was not

The last measured build, of 1.1.22, ran in the `Linux packages` workflow on `ubuntu-24.04`: the AppImage in
38 seconds, the Flatpak in 2 minutes 27 seconds. That covers the two official packages and their checksums, the
unpacking of both, the wheel install for the runtime's `python3`, the app's prebuilt GStreamer plugin,
`appimagetool` and its `.zsync`, and `flatpak build-bundle`.

1.1.26 runs the same steps with new packages; this push is its first build, and that run is what confirms them.

What no build shows is the app itself running: the window, the library, video playback, the map and setup were
not opened here — a GitHub runner has no display, and this chat has no Linux machine. The first run on a real
desktop is what confirms those, plus `flatpak update` and AppImageUpdate once a release has been published.
