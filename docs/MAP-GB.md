# Great Britain offline maps

[`tools/build_region_gb.py`](../tools/build_region_gb.py) builds one local map and Setup ZIP
per invocation. Choose a code for `fetch`, `build` and `check`.

| Code | Map | Coverage |
|---|---|---|
| `GB-ENG` | England | Includes Greater London |
| `GB-SCT` | Scotland | Includes the Scottish islands |
| `GB-WLS` | Wales | Includes bilingual OS names such as Cardiff and Caerdydd |
| `GB-LND` | Greater London | Smaller option for the 32 boroughs and the City of London |

The [Geofabrik UK index](https://download.geofabrik.de/europe/united-kingdom.html) links to the
three country extracts. [England](https://download.geofabrik.de/europe/united-kingdom/england.html)
lists 47 smaller county and metropolitan extracts, with no nine-region set.
[Scotland](https://download.geofabrik.de/europe/united-kingdom/scotland.html) and
[Wales](https://download.geofabrik.de/europe/united-kingdom/wales.html) have no smaller cuts there.
The three country packs cover Great Britain. London overlaps England. Its existing Lastbook id
`GB-LND` means the City alone in ISO 3166-2. The [regional proposal](REGIONS-GB-LONDON.md)
suggests `GB-LON` for Greater London. Confirm the id before publication.

Northern Ireland (`GB-NIR`) is outside the two OS Great Britain products. It has separate
OSNI and Royal Mail coverage. See the [postcode receipt](RECEIPT-GB-POSTCODES.md) and
[Ireland proposal](REGIONS-IE.md) for the separate Ireland and Northern Ireland extract.

## What you can find

* Geofabrik supplies streets, railways, land, surface water, building outlines, named places and
  help points from OpenStreetMap. Features can extend across borders. The receipt records the
  west, south, east and north limits of the indexed feature geometries. The app computes its own
  display box from help points, which can be smaller.
* Both OS products use British National Grid (EPSG:27700). The builder converts points to WGS 84
  with the fixed OSGB36 to WGS 84 (6) transformation, then clips to the feature box. It also checks
  the OS country to keep cross-border points out. London uses Code-Point districts beginning
  with `E09` and Open Names `REGION=London`. The points are approximate.
* Code-Point Open supplies one pin per postcode unit. The displayed name contains a space and
  the indexed detail omits it. Try `CF10 1EP` or `CF101EP` in Wales and `SW1A 1AA` or `SW1A1AA`
  in London. Check the returned postcode. For an unknown multi-word query the app can drop a
  word and suggest partial matches.
* OS Open Names supplies roads, settlements, stations and other named features. Distinct
  `NAME1` and `NAME2` labels get separate search rows at the same point. Try `Abertawe` and
  `Swansea`, or `Eryri` and `Snowdonia`. The builder reads all CSV squares and skips Open Names
  postcode rows to avoid duplicating Code-Point pins.

There is no house-number or flat index, address sidecar, terrain, aerial photography, building
height, crop layer or separate water-resource inventory. Help points are mapped observations.
Opening hours and current availability are unknown.

## Rebuild and preview

Use Python 3.11 or newer with SQLite FTS5, R-tree and serialization support. Only the build
machine needs pyproj. Allow space for the source ZIPs, the unpacked GeoPackage and both
builds during replacement. England alone downloads over 3 GB of compressed OSM data.
London and Wales build the geometry database in memory before writing it. Scotland and
England use a disk database with a 512 MiB SQLite cache target.

In PowerShell from the repository root, install pyproj once, then select a region.

```powershell
$base = 'D:\lastbook-builds\gb'
New-Item -ItemType Directory -Force -Path "$base\tmp" | Out-Null
$env:TMP = $env:TEMP = $env:TMPDIR = "$base\tmp"
$env:PIP_CACHE_DIR = "$base\pip-cache"
$env:PYTHONPATH = "$base\packages"
$env:PROJ_USER_WRITABLE_DIRECTORY = "$base\tmp"
python -B -m pip install --no-compile --target "$base\packages" pyproj==3.7.2

$code = 'GB-WLS'
python -B tools/build_region_gb.py fetch $code --root $base
python -B tools/build_region_gb.py build $code --root $base
python -B tools/build_region_gb.py check $code --root $base
```

Only `fetch` uses the network. All regions share `sources\`. The builder verifies the selected
GeoPackage and both OS archives even on a cache hit. `build` works offline with those three ZIPs.
The result in `$base\$code\build\` contains `data\`, `Lastbook-Map-<CODE>.zip` and `manifest-v1.json`.
As in the Spain builder, the local archive catalog has no public download URL. These maps
are absent from the published Setup picker.

The builder validates all three outputs together in `build.new\`. It inspects the existing
`build\` at the start and again before publication. Extra files, directories, links and changes to
the demo library's catalog, summary or pack metadata block replacement. A failed final rename
restores the original bundle. If deleting `build.old\` fails after publication, the new map stays
live and the builder warns. Inspect and move or remove the retained directory before rebuilding.
An existing `build.new\` also requires inspection.

Preview a **copy** so a tile cache or library edits cannot block the next build. The preview
contains `pack.json`, an empty library catalog and an empty summary. Setup excludes those
three files. Use a new folder for each preview.

```powershell
$preview = Join-Path "$base\$code" ("preview-" + [guid]::NewGuid())
Copy-Item -LiteralPath "$base\$code\build\data" -Destination $preview -Recurse
& "$env:LOCALAPPDATA\Programs\Lastbook\Lastbook.exe" --data $preview
```

For a source preview run `python -B server.py --no-index --port 8893 --data $preview` and open
[Cardiff](http://127.0.0.1:8893/#/map?lat=51.478&lon=-3.179&z=16) or
[central London](http://127.0.0.1:8893/#/map?lat=51.501&lon=-0.142&z=16) for the selected pack.

Run `python -B -m unittest app.tests.test_build_region_gb app.tests.test_test_list`
for the offline fixtures, including failed rebuilds and a Setup unpack.

## Measured builds

These are Windows runs from the verified cache using Python 3.13.13, SQLite 3.50.4 and
pyproj 3.7.2. Times include validation and packaging. For England and Scotland the checks
covered source archives, country filters on real OS records and small synthetic builds.
Full map builds for these two countries remain untested.

| Metric | Wales | Greater London |
|---|---:|---:|
| Build time | 183.7 s | 228.0 s |
| Three input ZIPs, bytes | 415,650,197 | 332,373,280 |
| Uncompressed inputs including documentation, bytes | 2,548,178,990 | 2,441,314,367 |
| Mapped features | 1,734,446 | 1,866,669 |
| Roads | 492,081 | 571,975 |
| Buildings | 865,140 | 1,187,471 |
| Place labels | 4,968 | 763 |
| Help points | 15,088 | 26,656 |
| Search rows | 182,002 | 274,452 |
| OpenStreetMap labels and named help points | 14,630 | 22,303 |
| Code-Point Open units | 92,260 | 180,830 |
| OS Open Names search rows | 75,112 | 71,319 |
| Of which roads and road sections | 52,950 | 65,153 |
| House addresses | 0 | 0 |

A road can have several sections. The number of search rows includes alternative names.

| Setup member | Wales bytes | Greater London bytes |
|---|---:|---:|
| `derived/geo/national.sqlite` | 366,755,840 | 325,644,288 |
| `derived/geo/places.sqlite` | 19,746,816 | 31,305,728 |
| `derived/geo/map.sqlite` | 32,768 | 32,768 |
| `derived/geo/national-status.json` | 60 | 60 |
| `derived/geo/socal-cells.json` | 2 | 2 |
| `map-set.json` | 2,476 | 2,523 |
| **Installed** | 386,537,962 | 356,985,369 |
| **Setup ZIP** | 146,051,677 | 124,079,387 |

| Archive | SHA-256 |
|---|---|
| `Lastbook-Map-GB-WLS.zip` | `e2f3341355ff462cffa8aa4391ab680badf4b6b4c5107fcc00ce5aaec3291869` |
| `Lastbook-Map-GB-LND.zip` | `77a5917c15b7355e5ff62537bf38ba8543a723f71567da5ca34bc5ba767a86b8` |

Both ZIPs unpacked with Setup. All six members matched the originals by size and SHA-256.
Each SQLite database passed `PRAGMA integrity_check` after extraction. The detailed geometry
is in `national.sqlite`. The app also needs the base schema and credits in `map.sqlite`.

The Welsh Code-Point file selection contained 92,261 units. `SY18 9AA` had a zero easting
and northing, leaving 92,260 located pins. Searches for Cardiff and Swansea can return the
OpenStreetMap city first. Their Welsh names can return the OS point a short distance away.
Both Eryri and Snowdonia returned the same OS landcover point.

## Source receipt

Downloaded and checked on 2026-12-28. Sizes are bytes. The Geofabrik date below is the data
timestamp from the archive README. OS dates are product editions.

| Source and verified download | Edition | ZIP bytes | Uncompressed bytes | SHA-256 of ZIP |
|---|---|---:|---:|---|
| [Geofabrik England](https://download.geofabrik.de/europe/united-kingdom/england.html) · [england-261101-free.gpkg.zip](https://download.geofabrik.de/europe/united-kingdom/england/england-261101-free.gpkg.zip) | 2026-11-01T21:21:36Z | 3,146,474,680 | 6,443,647,646 | `13992081c7992c7e9b442b08c2dbaf64211cbbf8e78f65ac4cf03fbf2a195f92` |
| [Geofabrik Scotland](https://download.geofabrik.de/europe/united-kingdom/scotland.html) · [scotland-261101-free.gpkg.zip](https://download.geofabrik.de/europe/united-kingdom/scotland/scotland-261101-free.gpkg.zip) | 2026-11-01T21:21:36Z | 628,496,319 | 1,225,679,519 | `3e47eb5de0737b5465e08d34789e67e71b25acb7b28d14fb3f25e6faae8e3b71` |
| [Geofabrik Wales](https://download.geofabrik.de/europe/united-kingdom/wales.html) · [wales-261101-free.gpkg.zip](https://download.geofabrik.de/europe/united-kingdom/wales/wales-261101-free.gpkg.zip) | 2026-11-01T21:21:36Z | 297,867,241 | 577,155,740 | `b1c5d3ec774c33edcdd6a6790a8c3a01a06f481d65fd0a5bd75dc0908c56d625` |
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
