# Switzerland places and help points

This local pilot tests [the Swiss proposal](REGIONS-CH.md) on one country extract.
[build_pilot_ch.py](../tools/build_pilot_ch.py) writes a place finder, a separate help-point
database and a receipt. It makes no installable map, Setup ZIP or catalogue entry. Leave it
out of installed data until the regional reader and installation path support these files.

## Sources and credits

Both source files were retrieved on 28 December 2026. This run reused local copies
after checking the byte counts and SHA-256 values in [the proposal](regions-ch-proposed.json).
The dated Geofabrik file may rotate off the server. Keep an exact copy for offline rebuilds.

| Input | Bytes | SHA-256 |
|---|---:|---|
| [Geofabrik Switzerland PBF](https://download.geofabrik.de/europe/switzerland/switzerland-261227.osm.pbf), OSM through 2026-12-27 21:21:36 UTC | 554,333,256 | `f94bc7892fc0990420e0352dd6dc07413fee652ef63b8790222b047c28be7d63` |
| [swissBOUNDARIES3D January 2026 ZIP](https://data.geo.admin.ch/ch.swisstopo.swissboundaries3d/swissboundaries3d_2026-01/swissboundaries3d_2026-01_2056_5728.gpkg.zip) | 37,361,779 | `68e922353c76fa5db3cef06a32f9711c0198faa6fbd2b5bcde9edc88b0f8999f` |
| Its only member, `swissBOUNDARIES3D_1_5_LV95_LN02.gpkg` | 74,231,808 | `1f122cb7a06f2d312a84b7c0a91116348ba907054d487f0a70b9d2302984e6fc` |

- **©swisstopo** supplies the country mask, canton and municipality information under the
  [swisstopo OGD terms, version 1.3.2021](https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices).
  Retain the source reference on derived data and any future map.
- **© OpenStreetMap contributors** provide places, aliases and help points via
  [Geofabrik](https://download.geofabrik.de/europe/switzerland/index.html) under the
  [Open Database License (ODbL 1.0)](https://opendatacommons.org/licenses/odbl/1-0/).
  Retain the [attribution and licence notice](https://www.openstreetmap.org/copyright).
  Review share-alike and access to the derivative database or qualifying changes before public use.

Both databases carry the credits, licence URLs and input pins in `build_meta`. The UTF-8
`receipt.json` records them alongside each output's row count, byte count and SHA-256.

## Reproduce the build

Use a dedicated directory and the build machine's Python. These commands start from the
repository root in PowerShell. The extra packages are build tools only. The measured run used
Python 3.13.13, SQLite 3.50.4, NumPy 2.5.4 and PROJ 9.8.1.

```powershell
$root = 'D:\lastbook-builds\pilot-ch'
New-Item -ItemType Directory -Force "$root\tmp","$root\cache" | Out-Null
$env:TEMP = $env:TMP = $env:TMPDIR = $env:SQLITE_TMPDIR = "$root\tmp"
$env:PIP_CACHE_DIR = $env:PROJ_USER_WRITABLE_DIRECTORY = "$root\cache"
$env:PROJ_NETWORK = 'OFF'
$env:PYTHONIOENCODING = 'ascii:strict'
$env:PYTHONPATH = "$root\deps"
python -B -m pip install --target "$root\deps" --no-compile osmium==4.4.0 pyproj==3.8.0 shapely==2.2.0 numpy==2.5.4
python -B tools/build_pilot_ch.py fetch --root $root
python -B tools/build_pilot_ch.py build --root $root
python -B tools/build_pilot_ch.py check --root $root
python -B -m unittest app.tests.test_build_pilot_ch app.tests.test_test_list
```

Of the three builder commands, only `fetch` accesses the network. For a local archive with `osm/switzerland-261227.osm.pbf`
and `2026.zip`, add `--reuse D:\lastbook-builds\regions\ch` to that command. Existing files in
`sources/` must match their pins. The offline tests use a tiny synthetic GeoPackage and OSM XML.

The builder stages `build.new/` beside `build/`. It verifies SQLite integrity, the external-content
FTS5 index against the place rows, metadata, mask membership, counts and hashes. The live directory
must contain exactly the two regular databases and their receipt. The builder checks it again before
renaming it to `build.old/`, then renames the stage to `build/`. Each rename is atomic. A failed
second rename restores the previous directory. Close readers before rebuilding. After a successful
swap a cleanup error leaves the new build live and reports `retained_old` and `cleanup_error`.
Inspect any remaining `build.old/` or `build.new/` before clearing it. Either blocks the next build.

## What was measured

| File under `build/` | Rows | Bytes | SHA-256 |
|---|---:|---:|---|
| `places.sqlite` | 76,345 places | 13,385,728 | `87969a63a6c118ba3dbc9d9ae57196770b1b551753ad4ea9238e42828cfd363f` |
| `national.sqlite` | 47,144 help points | 4,612,096 | `0d61f9b3ec7a7ce6ba2f0ff2eef0fac443cb27569240b40c9835d0b12b0450f7` |

The two databases total **17,997,824 bytes** (17.16 MiB). The [regional builder](../tools/build_places_region.py)
supplies the schema, place ranks, help-point classes and largest-outer-ring centroid rule.
Each point or centroid must intersect the Swiss polygon, including its edge. A centroid only
approximates an area. No roads, terrain, addresses or AED layer are built. Five objects tagged
as defibrillators also have a qualifying amenity. Only the independent amenity is stored.
The 47,144 records include 293 hospitals, 1,646 pharmacies and 133 ambulance stations.
A record does not confirm access, staffing or opening hours.

The builder transforms `tlm_landesgebiet` for `icc='CH'` from LV95 (EPSG:2056) to WGS 84
(longitude first), with both interior rings intact. The holes match the DE and IT polygons.
Liechtenstein is a separate neighbour. Checking every saved coordinate gave zero outside CH
and zero in Büsingen am Hochrhein, Campione d'Italia or Vaduz in either database.
Moutier's town point falls in municipality 6831 and canton 26 (CH-JU, Jura), outside Bern,
consistent with [the January 2026 change](https://www.swisstopo.admin.ch/en/landscape-model-swissboundaries3d-update-20260101).

The mask reproduces the proposal's 76,346 places before merging. Zürich's label node and
area have the same kind, name and Wikidata tag (`Q72`). One result keeps the node position
and the combined aliases. Distinct German, French, Italian, Romansh and English names go in
`detail`. FTS5's `unicode61` tokenizer folds accents and indexes both halves of Biel/Bienne.
The reader prefers exact display names. Its first 20 results used to fill with smaller places
named Biel. The builder appends the containing municipality to these namesakes using the
GeoPackage spatial index and a polygon test. All 21 remain searchable.

## Check place search locally

The pilot's `national.sqlite` contains `poi` and metadata only. The current reader also looks
for `feat` and `feat_idx` in that filename. Keep it separate. Use only a **copy** of
`places.sqlite` under a fresh preview root, outside the three managed build directories.

```powershell
$preview = Join-Path $root ([guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path "$preview\derived\geo","$preview\library-data" | Out-Null
Set-Content "$preview\library-data\catalog.json" '[]' -Encoding ASCII
Copy-Item "$root\build\places.sqlite" "$preview\derived\geo"
python -B server.py --no-index --data $preview --port 8890
```

From another PowerShell window, try `Invoke-RestMethod 'http://127.0.0.1:8890/api/places?q=Genf'`.
Stop the server with Ctrl+C. The loopback check used the real `server.py` handler on an
ephemeral port. Direct FTS5 and the default API page both found the following places.

| Search terms | Display name |
|---|---|
| Zurich, Zurigo, Turitg | Zürich |
| Geneve, Genf, Ginevra, Geneva, Genevra | Genève |
| Biel, Bienne | Biel/Bienne |
| Bâle, Bale, Basilea | Basel |
| Coire, Coira, Cuira | Chur |
| Lugano | Lugano |
| Sitten | Sion |
| Freiburg | Fribourg |
| Moutier | Moutier |

Both Biel and Bienne returned the paired city first. The reader prioritizes matches in the
display name. For example, Sitten found Sion third, after Sittenhueb and Sittenboden.
All 27 tested queries found the intended city or town once in the first three results.
