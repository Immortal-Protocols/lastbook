# Chatham Islands place search and help points (NZ-CIT)

This local pilot follows the [New Zealand proposal](REGIONS-NZ.md) and its
[input measurements](regions-nz-proposed.json). It builds a searchable list of places and a set of
help points for Chatham Islands Territory. The five preview files total **86,700 bytes**.

| File under `build/derived/geo/` | Stored rows | Bytes | SHA-256 |
|---|---:|---:|---|
| `places.sqlite` | 66 places | 45,056 | `88d2025de76c4519f3a59f7f1ab4e605fe11f394996d145254b04b4ce474242c` |
| `national.sqlite` | 26 help points | 36,864 | `8f1392c2eb8d27a927ca95b35b630a7c4f2de80fad8902682658f92add51cfde` |

There are 14 public toilets, two fuel points, two shelters, two supermarkets and one each of
clinic, police, fire station, hardware store, community centre and campsite. The shared extractor's
`toilets` becomes the server's `toilet` pin class. The hospital and health centre is tagged as a clinic.
A mapped object gives no assurance of access, opening hours or available treatment.

## Where the pilot stops

The [builder](../tools/build_pilot_nz_chatham.py) reads Stats NZ's EPSG:4326 coordinates in longitude,
latitude order. Regional Council code `99` (Area Outside Region) has two polygons. Neither crosses
180°. The builder checks their signs and requires the **entire** negative-longitude ring to equal
Territorial Authority `067`, coordinate for coordinate. A different shape stops the build.

* The Chatham ring has 291 coordinate pairs, including the closing pair. Its marine boundary runs
  from 177.35790° W to 175.50002° W. A box speeds up the scan. A point-in-polygon test, including the
  edge, decides membership for each OSM node or largest-outer-ring area centroid.
* The other 193 pairs surround Manawatāwhi / Three Kings Islands at positive longitudes. The
  [proposal's geographic checks](regions-nz-proposed.json) put the Three Kings point
  (172.0922910777, −34.1587477715228) inside that excluded ring. Raoul Island in the Kermadecs
  (−177.922005763, −29.271703349) lies outside **both** rings. A longitude sign alone would miss this distinction.

The builder rechecks every stored point against both polygons. On 29 December 2026 both databases
passed SQLite integrity checks, all 92 positions were inside the Chatham polygon and none was in the
eastern polygon. The server returned 26 sites in the Chatham bounds and zero in the eastern bounds.

## What a name finds

The pilot keeps the OSM display name. It indexes Māori (`name:mi`), Moriori (`name:rrm`), English and
alternate names in the same row's detail. The existing FTS5 `unicode61` tokenizer matches macrons
and plain vowels. No island alias is applied to every place in the territory.

| Query to the local server | Observed result |
|---|---|
| Waitangi | Waitangi village first, then Waitangi West locality |
| Rēkohu, Rekohu | Wharekauri / Chatham Islands / Rēkohu (archipelago) and Chatham Island |
| Wharekauri | The locality, archipelago and main island |
| Pitt, Pitt Island, Rangihaute, Rangiāuria, Rangiauria | Pitt Island (Rangiauria), as spelled in the extract |
| Kaingaroa, Owenga | A hamlet and a village, respectively |
| Kairākau, Kairakau | Kairākau |
| Manawatāwhi, Manawatawhi, Three Kings Islands, Raoul, Kermadec | No results |

[Te Papa](https://www.tepapa.govt.nz/digital-museum/explore-digital-museum/rekohu-chatham-islands)
gives the island naming context. The search rows come from OSM. The server can drop one word on a
miss. For example, `Raoul Island` returns local matches for `Island`. Check coordinates for exclusion.

## Inputs and credits

The three files were retrieved on 28 December 2026 and reverified on 29 December. The Stats NZ layers
are effective 1 January 2025. The [Geofabrik New Zealand extract](https://download.geofabrik.de/australia-oceania/new-zealand.html)
contains OSM data through 27 December 2026 at 21:21:36 UTC.

| Local file and exact request | Bytes | SHA-256 |
|---|---:|---|
| [new-zealand-261227.osm.pbf](https://download.geofabrik.de/australia-oceania/new-zealand/new-zealand-261227.osm.pbf) | 408,859,731 | `1c6721e7834f92bd9d10c481af8eaafc8c7a387e6ca9280a0b4d1f0118d88054` |
| [regions.geojson](https://services2.arcgis.com/vKb0s8tBIA3bdocZ/ArcGIS/rest/services/Regional_Council_2025/FeatureServer/0/query?where=1%3D1&outFields=*&outSR=4326&f=geojson) | 9,478,397 | `533edfc3d4420681cc9c1c9fe408d2d886700e2adac62f7c03485bc969e82ffe` |
| [chatham.geojson](https://services2.arcgis.com/vKb0s8tBIA3bdocZ/ArcGIS/rest/services/Territorial_Authority_2025/FeatureServer/0/query?where=TA2025_V1_00_NAME%20LIKE%20%27Chatham%25%27&outFields=*&outSR=4326&f=geojson) | 11,442 | `5920f2829c8f55f3716e1059bdcf88d3dfeaab4439ea774a9ded1e3d6c6efbc0` |

**Stats NZ CC BY 4.0 · Crown copyright ©**

This work is based on/includes Stats NZ’s data which are licensed by Stats NZ for reuse under the
Creative Commons Attribution 4.0 International licence.

The [Regional Council 2025](https://www.arcgis.com/sharing/rest/content/items/e83157765acf4fca90a255888a368182?f=json)
and [Territorial Authority 2025](https://www.arcgis.com/sharing/rest/content/items/d3d3d1c8fb2142f6b222a4233360be16?f=json)
records both specify [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The [Stats NZ credit](https://www.stats.govt.nz/about-us/copyright/) covers the boundary selection,
coordinate transformation by the service and use as a filter.

**© OpenStreetMap contributors (ODbL 1.0)**

The [source notice](https://www.openstreetmap.org/copyright) and
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/) cover the extracted,
classified and indexed OSM records. Both source credits and links are in the two databases,
`map-set.json` and the `build.json` receipt.

Public distribution is separate work. Review visible attribution, source notices and ODbL share-alike
and derivative database access before any release. This pilot creates no Setup ZIP or download listing.
It omits street tiles, roads, buildings, addresses, terrain, imagery, water and crop layers.
`national.sqlite` has empty `feat` and `feat_idx` tables because the existing server consults them to rank
exact name matches. Search works without a map pack. The response's `onMap` flag remains false.

## Build and preview on Windows

Run from the repository root with Python 3.11+ and SQLite with FTS5, R-Tree and serialization support.
These measurements used Python 3.13.13, SQLite 3.50.4 and osmium 4.4.0. Two consecutive builds took
46.580 and 44.928 seconds and produced identical bytes. SQLite versions can affect file hashes.

```powershell
$root = 'D:\lastbook-builds\pilot-nz'
New-Item -ItemType Directory -Force "$root\tmp" | Out-Null
$env:TMP = $env:TEMP = $env:TMPDIR = $env:SQLITE_TMPDIR = "$root\tmp"
$env:PIP_CACHE_DIR = "$root\pip-cache"
$env:PYTHONPATH = "$root\packages"
$env:PYTHONIOENCODING = 'ascii:strict'
python -B -m pip install --only-binary=:all: --no-compile --target "$root\packages" osmium==4.4.0
python -B tools/build_pilot_nz_chatham.py fetch --root $root
python -B tools/build_pilot_nz_chatham.py build --root $root
python -B tools/build_pilot_nz_chatham.py check --root $root
python -B -m unittest app.tests.test_build_pilot_nz_chatham app.tests.test_test_list
```

Skip installation if already available. `fetch` downloads only missing files to `sources/`. Daily
snapshots may expire and service responses can change. If needed, put verified copies with the exact
names above in `sources/`. A different size or SHA-256 stops the run. Build, check and tests are offline.

Preview **a fresh copy** because the server adds its own index and caches. An empty
`library-data/catalog.json` supports local startup. Keep personal files out of the build directory.

```powershell
$preview = Join-Path $root ("preview-" + [guid]::NewGuid())
Copy-Item -LiteralPath "$root\build" -Destination $preview -Recurse
python -B server.py --no-index --data $preview --port 8890
```

Open [Waitangi](http://127.0.0.1:8890/api/places?q=Waitangi),
[Rēkohu](http://127.0.0.1:8890/api/places?q=R%C4%93kohu) or
[nearby help](http://127.0.0.1:8890/api/map/near?lat=-43.9511999&lon=-176.561027&cls=clinic,police,fire_station,fuel).
Stop with Ctrl+C. For a packaged desktop preview use `Lastbook.exe --data "$preview"` instead.

The builder checks the live tree before extraction and again just before the swap. Extra files,
directories, links, edited databases or a changed preview library stop replacement. It validates
`build.new/`, renames the previous `build/` to `build.old/` and restores it if the final rename fails.
A cleanup failure after success leaves the new preview live, prints a warning and reports
`retained_old` and `cleanup_error`. Inspect any leftover `build.old/` or `build.new/` before moving it
aside. If interrupted between renames with no `build/`, recover the inspected old directory first.
