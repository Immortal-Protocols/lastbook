# Greater London offline map

[`tools/build_region_gb_london.py`](../tools/build_region_gb_london.py) builds a local Lastbook map and
Setup archive for the 32 boroughs and the City of London. `GB-LND` is the pack id used here. In ISO
3166-2 it refers to the City alone. The [regional proposal](REGIONS-GB-LONDON.md) suggests `GB-LON`
for Greater London (ONS region `E12000007`). Confirm the id before publication.

## What you can find

* The Geofabrik extract supplies streets, railways, land, surface water, building outlines, named
  places and help points. It can include features across the boundary. The display box comes from
  the help points, as in `server.map_contents`. No boundary file or extra margin is used.
* Code-Point Open supplies postcode units in the London districts (`DC` beginning with `E09`).
  Each unit has one pin. Its display name contains the space and its indexed detail omits it.
  Try `SW1A 1AA`, `sw1a1aa`, `EC1A 1BB` and `EC1A1BB` in the place finder.
  Check the returned postcode. For an unknown multi-word query the app can drop a word and
  suggest partial matches.
* OS Open Names supplies roads, settlements, stations and other named features. Search for
  `Downing Street` or `London`. The builder reads the TQ and TL squares and selects `REGION=London`.
  A scan of all 819 CSVs found the London rows in those squares. It skips Open Names postcode rows
  to avoid a second set of pins. Both OS products use British National Grid coordinates. The builder
  fixes the OSGB36 to WGS 84 (6) transformation so that installed correction grids cannot change the
  results. Treat the points as approximate.

Roads and postcodes identify an area. There is no house-number or flat index, address sidecar,
terrain, aerial photography, building heights, crop layer or separate water-resource inventory.
Only Greater London is covered. See the [postcode receipt](RECEIPT-GB-POSTCODES.md) for the limits
of these sources elsewhere in the UK.

## Rebuild and preview

Use Python 3.11 or newer with SQLite FTS5 and R-tree support. The build machine needs pyproj.
The map and the offline fixture tests do not. In PowerShell from the repository root, use a
dedicated output directory with room for both builds during a replacement.

```powershell
$base = 'D:\lastbook-builds\gb'
New-Item -ItemType Directory -Force -Path "$base\tmp" | Out-Null
$env:TMP = $env:TEMP = $env:TMPDIR = "$base\tmp"
$env:PIP_CACHE_DIR = "$base\pip-cache"
$env:PYTHONPATH = "$base\packages"
$env:PROJ_USER_WRITABLE_DIRECTORY = "$base\tmp"
python -B -m pip install --no-compile --target "$base\packages" pyproj==3.7.2
python -B tools/build_region_gb_london.py fetch --root $base
python -B tools/build_region_gb_london.py build --root $base
python -B tools/build_region_gb_london.py check --root $base
& "$env:LOCALAPPDATA\Programs\Lastbook\Lastbook.exe" --data "$base\build\data"
```

Only `fetch` accesses the source sites. Keep the three verified files in `sources\` for offline rebuilds.
The builder validates `build.new\` and moves the data, ZIP and catalog together. It restores the
previous directory if the final rename fails. Close any open preview before rebuilding. Treat
`build\data\` as disposable and keep personal library files elsewhere.

For a source preview run `python -B server.py --no-index --port 8893 --data "$base\build\data"`
and open [central London](http://127.0.0.1:8893/#/map?lat=51.501&lon=-0.142&z=16).
The preview adds `pack.json`, an empty library catalog and an empty summary. These stay outside
the ZIP. Like the Spain builder, `manifest-v1.json` is an archive catalog without a public URL.
The pack is absent from the published Setup picker.

Run `python -B -m unittest app.tests.test_build_region_gb_london app.tests.test_test_list`
for the offline fixtures, including failed rebuilds and a Setup unpack.

## Measured build

The Windows build took 620.7 seconds from verified local inputs (Python 3.13.13, SQLite 3.50.4,
pyproj 3.7.2). The spatial index is built in memory before writing the city database.

| Setup member | Bytes | Contents |
|---|---:|---|
| `derived/geo/national.sqlite` | 325,644,288 | 1,866,669 features and 26,656 help points |
| `derived/geo/places.sqlite` | 31,272,960 | 274,249 searchable rows |
| `derived/geo/map.sqlite` | 32,768 | Base schema and credits, with the detailed features in `national.sqlite` |
| `derived/geo/national-status.json` | 60 | Completed feature count |
| `derived/geo/socal-cells.json` | 2 | Empty list |
| `map-set.json` | 2,498 | Receipt, source pins and licences |
| **Installed** | **356,952,576** | Six Setup members |
| **Lastbook-Map-GB-LND.zip** | **124,317,696** | SHA-256 `3c09599f982655a697b3d12a14667d664fa44dce0b444b9052943fdb16af9fef` |

The map includes 571,975 road features, 1,187,471 building outlines and 763 place labels.
The help points include 199 hospitals, 1,287 pharmacies and 559 drinking-water points. These
are mapped observations. Opening hours and current availability are unknown.

The search index contains 22,303 OpenStreetMap names, 180,830 distinct Code-Point postcodes
and 71,116 Open Names rows, including 65,102 road and road-section records. A road can have
several sections. The number of indexed house addresses is zero.

## Source receipt

Downloaded and checked on 2026-12-28. Sizes are bytes. The Geofabrik date below is the data
timestamp from the archive README. OS dates are product editions.

| Source and verified download | Edition | ZIP bytes | Uncompressed bytes | SHA-256 of ZIP |
|---|---|---:|---:|---|
| [Geofabrik Greater London](https://download.geofabrik.de/europe/united-kingdom/england/greater-london.html) · [greater-london-261101-free.gpkg.zip](https://download.geofabrik.de/europe/united-kingdom/england/greater-london/greater-london-261101-free.gpkg.zip) | 2026-11-01T21:21:36Z | 214,590,324 | 470,291,117 | `3a9a1d291b3adc129cdc0691315a53d09dffd18fd6b8a4cada5ba8e822c20cc8` |
| [Code-Point Open](https://www.ordnancesurvey.co.uk/products/code-point-open) · [codepo_gb.zip](https://api.os.uk/downloads/v1/products/CodePointOpen/downloads?area=GB&format=CSV&redirect) | 2026-11 | 14,470,875 | 162,875,101 | `2b1718d5f63d4eabb44c61c7b801586908f0cc7cf820844affa97ed2ce4c439a` |
| [OS Open Names](https://www.ordnancesurvey.co.uk/products/os-open-names) · [opname_csv_gb.zip](https://api.os.uk/downloads/v1/products/OpenNames/downloads?area=GB&format=CSV&redirect) | 2026-10 | 103,312,081 | 1,808,148,149 | `81ee5ba2c96d8fe5ddbf83fb4f9928e8740563618c6c5eb9376280b399a74532` |

OS supplies temporary signed redirects. The dated paths were
`/downloads/CodePointOpen/2026-11/allGB/CSV/codepo_gb.zip` and
`/downloads/OpenNames/2026-10/allGB/CSV/opname_csv_gb.zip`. Direct unsigned requests did not
give access. The builder checks the redirect paths and verifies size and SHA-256, including for
cached inputs. If an edition rotates, use the saved files or review and repin a new edition,
including the licence texts and coverage checks.

## Attribution

The Geofabrik README identifies the data as OpenStreetMap under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
Both OS archives contain a Latin-1 `Doc/licence.txt` pointing to the
[Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).
The map receipt and map database metadata preserve both versions of the OS acknowledgements.

```text
© OpenStreetMap contributors (via Geofabrik). https://www.openstreetmap.org/copyright
Open Database License (ODbL) 1.0: https://opendatacommons.org/licenses/odbl/1-0/
Open Government Licence v3.0: https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/
Code-Point Open:
Contains Ordnance Survey data © Crown copyright and database right 2026.
Contains Royal Mail data © Royal Mail copyright and database right 2026.
Contains National Statistics data © Crown copyright and database right 2026.
OS Open Names:
Contains OS data © Crown Copyright and database rights 2026.
Contains Royal Mail data © Royal Mail copyright and database right 2026.
Contains National Statistics data © Crown copyright and database right 2026
```

For distribution, retain the notices, offer the OSM-derived databases under ODbL and follow the
[OSM attribution guidelines](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines).
The current map footer credits OpenStreetMap but also lists US sources. The app's dataset panel
still describes US layers, and its map header uses a fixed October date. Use the source dates above
for this build. Review the visible credits, licence links and dates before publishing this pack.
