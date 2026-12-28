# Offline maps of the Netherlands

[The builder](../tools/build_region_nl.py) makes one standalone map per province. Use the full
[province code](REGIONS-NL.md), including `NL-`. For example, `NL-FL` is Flevoland and `FL` is Florida.
Each province has its own output directory and can be rebuilt independently.

## Build and preview

Run from the repository root with Python 3.11 or later and SQLite with R*Tree and FTS5. Only `fetch`
uses the network. These PowerShell commands keep the sources, staging files and outputs on the same drive.

```powershell
$root = 'D:\lastbook-builds\nl'
New-Item -ItemType Directory -Force -Path $root | Out-Null
$env:TEMP = $env:TMP = $env:TMPDIR = $env:SQLITE_TMPDIR = $root
python -B tools/build_region_nl.py fetch --province NL-FL --out D:\lastbook-builds\nl
python -B tools/build_region_nl.py build --province NL-FL --out D:\lastbook-builds\nl
python -B tools/build_region_nl.py check --province NL-FL --out D:\lastbook-builds\nl
$map = Join-Path $root 'NL-FL\build\data'
& "$env:LOCALAPPDATA\Programs\Lastbook\Lastbook.exe" --data $map
```

Open **Map**, find **Almere** and zoom to street level. To preview from source, run
`python -B server.py --no-index --data $map` and open
[Almere at zoom 16](http://127.0.0.1:8890/#/map?lat=52.3702&lon=5.2145&z=16).
Try `Albaniëstraat` and `Albaniestraat`. Both spellings should lead to the same street.

Keep the ZIP in `sources/`. Both fetch and build verify the size and SHA-256. A damaged copy must
be set aside before fetching again. Geofabrik [rotates old extracts](https://download.geofabrik.de/technical.html).
If a dated file expires, use an archived copy with the exact digest or review and update the pins together.

The builder creates three outputs under `NL-FL/build/`.

- `data/` holds a disposable map preview with an empty library. Keep personal files elsewhere.
- `Lastbook-Map-NL-FL.zip` contains only the map files and `map-set.json`. The demo's `pack.json` and
  `library-data/` stay out of the archive.
- `manifest-v1.json` is a one-map archive catalog like the Spain builder's. Publishing would require
  adding an approved download URL. This build adds nothing to the Setup picker.

Close the preview before rebuilding. The builder refuses to replace a preview directory that
contains unexpected or personal files (or a modified preview library), so move any user files out
before rebuilding. Otherwise it checks SQLite integrity, required layers, search, the map receipt,
catalog, ZIP members and hashes in `build.new/`, moves the old bundle aside as `build.old/`,
renames the staged directory and restores the old bundle if the rename fails. If the new bundle
publishes cleanly but deleting `build.old/` fails, the new build stays live and the builder prints a
warning so you can inspect and remove `build.old/` before the next rebuild. A leftover `build.new/`
blocks another build. After a hard stop, check for an active builder and inspect any leftover
directories before moving them aside. If only `build.old/` remains, the next build restores it first.

## Coverage and limitations

- Roads, paths, rail, land use, water polygons, wetlands, waterways, beaches, building outlines,
  place labels and help points come from the province GeoPackage. The [Geofabrik cut](https://download.geofabrik.de/technical.html)
  keeps crossing features whole. Extracts overlap. Receipt bounds describe the actual indexed geometry,
  including water beyond the province. They cannot establish administrative membership.
- As in the Spain maps, `national.sqlite` holds the 2D water and building layers. Buildings appear at
  zoom 15 and above. `map.sqlite` provides the empty base schema and source metadata. No separate
  US water-resource or 3D building database is required.
- The place finder indexes named settlements and localities, named help points and street names.
  A street result marks a vertex on a road. The builder keeps one per name per roughly kilometre-sized
  cell, so a name may appear more than once. Named ferry terminals are searchable even though the app
  has no ferry layer switch. The extract lacks shelter subtypes, so the builder omits shelters to avoid
  presenting bus shelters as emergency facilities.
- No house numbers, postcodes or BAG address index. Lastbook has no Dutch address parser and Setup
  requires two-letter address-index IDs. The [BAG API](https://www.kadaster.nl/zakelijk/producten/adressen-en-gebouwen/bag-ogc-api-s)
  serves changing data. A follow-up needs a reproducible snapshot and support for Dutch postcodes,
  additions and province IDs in search and Setup.
- No elevation, aerial imagery, crop register, flood defences, dedicated AED or emergency-department
  register, national merge or Caribbean coverage. Some shared map panel labels still mention US datasets.

## Source and licence

All twelve files were retrieved on 28 December 2026. Each archive's README dates its OpenStreetMap
data to `2026-11-01T21:21:36Z`. The table links to the exact [Geofabrik Netherlands](https://download.geofabrik.de/europe/netherlands/index.html)
downloads. Sizes and hashes are for the compressed sources.

© OpenStreetMap contributors via Geofabrik. The map databases are available under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
Keep the [OpenStreetMap credit](https://www.openstreetmap.org/copyright) and licence with any redistribution.

| Province | Source ZIP | Bytes | SHA-256 |
|---|---|---:|---|
| NL-DR Drenthe | [drenthe-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/drenthe/drenthe-261101-free.gpkg.zip) | 112,274,059 | `54f54c6aa986f34d7e1ca4eac53bbe18eb61b60ba83a6c5a72b8ab2d1100ca82` |
| NL-FL Flevoland | [flevoland-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/flevoland/flevoland-261101-free.gpkg.zip) | 65,349,006 | `496f547abafba4f8a70f4035a0d492ddbc73d0cc53292e646fd1db093e073fa9` |
| NL-FR Fryslân | [friesland-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/friesland/friesland-261101-free.gpkg.zip) | 174,883,792 | `c9d677eb74b74fe0d385629515d4038aeadad244e01a6085add57d6f9d224b22` |
| NL-GE Gelderland | [gelderland-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/gelderland/gelderland-261101-free.gpkg.zip) | 325,944,734 | `b8b6fb4c3d0c68e5c81cadb4ea989d21283c57f724756485966bb9f012c1a441` |
| NL-GR Groningen | [groningen-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/groningen/groningen-261101-free.gpkg.zip) | 96,905,331 | `9af55babf1bfcffaf431fc6a96fd457484ca00b4805b0f18796fcbd7305a2c98` |
| NL-LI Limburg | [limburg-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/limburg/limburg-261101-free.gpkg.zip) | 169,583,164 | `8edfeb3583397b5732ad78cb7f32a16a1af7d98b4f7c559ce743763095bbfe32` |
| NL-NB Noord-Brabant | [noord-brabant-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/noord-brabant/noord-brabant-261101-free.gpkg.zip) | 356,654,835 | `601724063f6063097fb3e140d690a78b630ae0123bfcedb5850de1229d3f074e` |
| NL-NH Noord-Holland | [noord-holland-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/noord-holland/noord-holland-261101-free.gpkg.zip) | 317,477,455 | `47c975b6e8cdd7940ad62fb7fab7f7dd1cdaeb7f7d9b52d4210771d86919181c` |
| NL-OV Overijssel | [overijssel-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/overijssel/overijssel-261101-free.gpkg.zip) | 203,927,742 | `5a8a326f2a4ecca1aa3206f59a705d3ab2473cb2f1388f337c0cc51eafd58037` |
| NL-UT Utrecht | [utrecht-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/utrecht/utrecht-261101-free.gpkg.zip) | 165,701,017 | `3bab3c5348e2fc1f5cbd6b0dcba93c954b3e0ae934c266ac8229892ebd036c45` |
| NL-ZE Zeeland | [zeeland-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/zeeland/zeeland-261101-free.gpkg.zip) | 81,008,706 | `e9001e7a5c5e38b7c85667778112cf9dcf1f9ee397fdf3851c9767c586f81414` |
| NL-ZH Zuid-Holland | [zuid-holland-261101-free.gpkg.zip](https://download.geofabrik.de/europe/netherlands/zuid-holland/zuid-holland-261101-free.gpkg.zip) | 347,728,001 | `da2030cb98bf8c34b1edd2e442a243356c92e646db7f58d46e2b9f20b916f554` |

## Measured builds

Both builds used Windows, Python 3.13.13 and SQLite 3.50.4. Times cover conversion, packaging
and validation from the cached ZIP. They exclude the download.

| Measurement | NL-FL Flevoland | NL-FR Fryslân |
|---|---:|---:|
| Uncompressed GeoPackage bytes | 139,624,448 | 340,983,808 |
| Build seconds | 208.63 | 405.33 |
| Roads and paths | 103,774 | 160,710 |
| Buildings | 295,092 | 546,519 |
| Land | 70,431 | 192,496 |
| Water polygons | 5,662 | 49,592 |
| Waterways | 1,918 | 5,138 |
| Wetlands | 866 | 6,102 |
| Rail | 715 | 485 |
| Beaches | 107 | 195 |
| Place labels | 63 | 944 |
| **Total features** | **478,628** | **962,181** |
| POIs (separate table) | 1,757 | 3,362 |
| Of which ferry terminals | 25 | 92 |
| **Place finder rows** | **11,398** | **24,531** |
| Named places in the finder | 63 | 943 |
| Named POIs in the finder | 1,082 | 2,365 |
| Street locations in the finder | 10,253 | 21,223 |
| Distinct street names | 6,566 | 11,735 |
| Address rows | 0 | 0 |

| File | NL-FL bytes | NL-FR bytes |
|---|---:|---:|
| `derived/geo/national.sqlite` | 90,939,392 | 213,102,592 |
| `derived/geo/places.sqlite` | 1,298,432 | 2,785,280 |
| `derived/geo/map.sqlite` | 32,768 | 32,768 |
| `derived/geo/national-status.json` | 59 | 59 |
| `derived/geo/socal-cells.json` | 2 | 2 |
| `map-set.json` | 861 | 861 |
| **Installed map** | **92,271,514** | **215,921,562** |
| Setup ZIP | 31,285,191 | 80,442,529 |
| `manifest-v1.json` | 526 | 526 |

| Archive | SHA-256 |
|---|---|
| `Lastbook-Map-NL-FL.zip` | `70037e4f5ba975e3cb3d1ad9289231bf5215ca5c9a43fb712f109c2ef4da4dc9` |
| `Lastbook-Map-NL-FR.zip` | `5e3bdf68b12f094482ef11808817b41bb44bebdf658b2cfb34db8a9baeb40e13` |

Setup unpacked and activated all six Flevoland files in a separate library. The local server found
Almere, Lelystad, Urk, Dronten, Zeewolde and Emmeloord, as well as nearby pharmacies. Nine Almere
tiles rendered at zoom 16 using the app's tile drawing and label code in Node.

For Fryslân, `/api/places` found Vlieland, West-Terschelling, Hollum and Schiermonnikoog. Both
`Wâlterswâld` and `Walterswald` found the same village, as did `Goënga` and `Goenga`. Use the names in
the extract. It has no alternate-name index. For example, `Oost-Vlieland` returned a different town
first, while `Vlieland` found the village on the island.
