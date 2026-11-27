# Code sources

Lastbook can keep **offline copies of source code** and let Chat search and read them
with two tools: `search_code` and `read_code`. Citations look like
`repo@commit:path#L12-L40` and open a file viewer at `#/code/<repo>/<path>?L=12-40`.

This is not “Your documents” (#70). User-added repositories live in **LastbookCode**,
beside the data folder (`LastbookData`), so a library update, repair, or
[copy for someone else](../CONTRIBUTING.md) (#114) never takes them. Official
snapshots, if a pack ships any, live under `library-data/code/` and are listed in
that pack’s `pack-manifest.tsv`.

## Adding a repository

The app never fetches from the network. Add a **folder** or a **.zip** already on
this computer, from Library → Library and local AI, or:

```bash
python3 tools/add_code_source.py --data /path/to/LastbookData /path/to/folder-or-zip
python3 tools/add_code_source.py --data /path/to/LastbookData --list
python3 tools/add_code_source.py --data /path/to/LastbookData --remove mycode-example
```

A git bundle can be added only when `git` is already installed on the computer.
Binaries, `node_modules`, `.git` and similar folders are skipped. A user-added
tree is capped at 200 MB of kept source.

`/api/code` is this computer only (loopback), like notes and setup. Phones on
`--lan` cannot browse these files.

## Official starter repositories

Which repositories, if any, ship in a pack is a **maintainer decision**. This
project does not vendor third-party trees in the application itself. Candidates
that fit emergency communications (licenses must be re-checked at a pinned
commit before any pack is built) include:

- pat (MIT) — Winlink client
- direwolf (GPL-2.0) — AX.25 / APRS TNC
- unixcw (GPL) — Morse practice library
- codec2 (LGPL-2.1) — low-bitrate speech
- minimodem (typically GPL) — audio FSK modem

Hamlib, CHIRP, gpredict and others may belong in a later, optional pack.
GNU Radio and firmware trees with large vendor directories are a poor fit.

## Tests

`python3 -B -m unittest app.tests.test_code_sources`
