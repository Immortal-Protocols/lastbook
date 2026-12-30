# Estonia (Eesti) places and help points

This local pilot covers all 15 counties (*maakonnad*) in one lookup. It contains **9,523 named
places** and **5,167 help points**. There are no street features, terrain, water layers, buildings,
aerial images, addresses or official emergency inventories. The ZIP exercises the Setup unpacker
locally. The pilot has no listing in Setup and cannot pass the full country publication checks.

## Reproduce the build

Use Python 3.11 or later with SQLite FTS5 and R-tree support and the same build dependency as
[`build_places_region.py`](../tools/build_places_region.py). The measurements below used Python
3.13.13, SQLite 3.50.4 and `osmium==4.4.0` on Windows. The builder reads two local files and makes
no network requests. Keep both snapshots. The Geofabrik download rotates and MaRu replaces its ZIP.
The builder checks byte counts and SHA-256 before extraction.

Both downloads were retrieved on 28 December 2026 and rechecked from the read-only cache on
29 December. The filenames in the commands below are the cache names.

| Source | Data date | Bytes | SHA-256 |
|---|---|---:|---|
| [Geofabrik Estonia PBF](https://download.geofabrik.de/europe/estonia/estonia-261227.osm.pbf) | 2026-12-27 21:21:36 UTC | 125,603,972 | `fb794441c98ca12af5d31164f4b4f4a58e0ef127d5e6d5972bc1c542fbc66a6f` |
| [MaRu Maakonnad SHP](https://s3.pilw.io/rp-kemit-kataster/EHAK/maakond_shp.zip) | 2026-11-01 | 8,233,358 | `8c48fabe4e04006641cd82347b12f82561282aa0d10c79df251ed42a08926e46` |

From the repository root in PowerShell, with the verified cache and its pyosmium installation
available, run

```powershell
$out = 'D:\lastbook-builds\pilot-ee'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$env:TEMP = $env:TMP = $env:TMPDIR = $out
$env:PYTHONIOENCODING = 'ascii:strict'
$env:PYTHONPATH = 'D:\lastbook-builds\regions\ee\libs'
python -B tools/build_pilot_ee.py --pbf D:\lastbook-builds\regions\ee\estonia.osm.pbf --counties D:\lastbook-builds\regions\ee\maakond_shp.zip --out D:\lastbook-builds\pilot-ee
python -B -m unittest app.tests.test_build_pilot_ee app.tests.test_test_list
```

For another machine use the two linked files and a local install of pyosmium in place of the cache.
The SHP reader and projection need only the Python standard library.

## What the boundary check does

The [Geofabrik](https://download.geofabrik.de/europe/estonia.html) PBF header spans
`20.85166, 57.49764, 28.21426, 59.99705` (west, south, east, north). The administrative land
extent is `21.76454, 57.50931, 28.20896, 59.82201`, rounded here to five decimals. Both rectangles
include water and land beyond the intended coverage. County rectangles overlap.

The builder reads the whole PBF using the shared place and POI rules. It tests each node or
representative area centroid against the actual county rings. It projects longitude and latitude
into the SHP's [L-EST97 grid](https://epsg.io/3301) with the two standard parallels in
`maakond.prj` and the [Lambert conformal conic equations](https://epsg.io/9802-method).
The parity test covers 2,454 exterior pieces and respects Rapla's interior hole. The separate WFS
GeoJSON returned metre-scale coordinates even when asked for EPSG:4326. It is not an input.

| Rows | Extracted | Duplicates | Outside all polygons | Stored |
|---|---:|---:|---:|---:|
| Places | 9,845 | 0 | 322 | 9,523 |
| Help points | 5,199 | 1 | 31 | 5,167 |

The exclusions cover possible spillover toward Latvia, Russia and Finland. A rejected point can
also be a small islet or a centroid in water. The mask cannot identify a foreign country, establish
jurisdiction or determine border access. The receipt gives exclusions by kind and a count for
each county. Every county has both places and help points.

The build checks kind and county for Tallinn, Tartu, Narva, Jõhvi, Pärnu, Võru, Põlva, Kuressaare
on Saaremaa, Kärdla on Hiiumaa, both main islands, Muhu, Vormsi, Ruhnu, Kihnu, Piirissaar,
Vaindloo and Nootamaa. Kuressaare must match the town in Saare County. A hamlet in Viljandi
County shares its name. Tallinn has two city records at different coordinates.

## Measured outputs

| File in `build/` | Bytes | SHA-256 |
|---|---:|---|
| `data/derived/geo/places.sqlite` | 1,777,664 | `6b714da6f0210af7719d4d033960e70a16fabcf17e2e101d826b5ed67e962a4e` |
| `data/derived/geo/national.sqlite` | 577,536 | `ae3c922c8c2a5a091239069943779845033259ea0a26b821d1361c2d06eaa48d` |
| `data/map-set.json` | 6,943 | `09c230b61b596d4125d96b051eb62c8f63198d4017b84689762f080f892a7b0d` |
| `Lastbook-Pilot-EE.zip` | 713,479 | `b755a128c84c649690fa5f2fc1da88d2bb5d342d93f5111f9e47aaa3eeb68c30` |

The nationwide build took 295.92 seconds. A 220.22-second rebuild on the same Windows host and
toolchain reproduced all six files byte for byte. Across different operating systems or toolchains
(for example Windows vs. macOS), exact ZIP and SQLite digests can differ because `ZipInfo` records
the host system and SQLite/zlib versions vary (for example, macOS produced a 713,481-byte ZIP
versus 713,479 bytes on Windows). Cross-platform reproduction is established by matching the two
pinned input SHA-256 digests, reproducing all row and county counts (`9,523` places and `5,167`
help points across all 15 counties), passing SQLite `PRAGMA integrity_check`, and verifying exact
ZIP member parity against the locally built files. The databases total 2,355,200 bytes on Windows.
Setup unpacked 2,362,143 bytes including the receipt.
Both databases passed `PRAGMA integrity_check`. The empty preview library and the local
`pilot.json` entry (`eu-ee`, `available: false`) stay outside the ZIP.

## Preview and search

Preview a **copy** so the app can create its own caches without changing the build. With the
`$out` from above, use a fresh destination for each preview.

```powershell
$preview = Join-Path $out ("preview-" + [guid]::NewGuid())
Copy-Item -LiteralPath (Join-Path $out 'build\data') -Destination $preview -Recurse
& "$env:LOCALAPPDATA\Programs\Lastbook\Lastbook.exe" --data $preview
# Or from a source checkout with the app dependencies
python -B server.py --no-index --data $preview --port 8890
```

On loopback, [search for Parnu](http://127.0.0.1:8890/api/places?q=Parnu) or
[look up nearby pharmacies](http://127.0.0.1:8890/api/map/near?lat=59.437&lon=24.754&cls=pharmacy&limit=3).
The nationwide pin query for hospitals, clinics and pharmacies returned 613 sites, matching
58, 75 and 480 stored rows. A Tallinn tile request returned `map not built`, as expected without
base geometry. Counts describe OSM records and give no assurance of completeness or opening hours.

The shared FTS5 index folds diacritics. The pilot also keeps distinct `name:ru`, `name:sv` and
`name:vro` translations in the searchable detail alongside the shared reader's first translation.

When ranking exact matches below town rank, [the server](../server.py) looks up nearby map
features. The builder uses the [standard map schema](../tools/build_map.py) in `national.sqlite`
and leaves `feat` and its R-tree `feat_idx` empty. That lookup returns no matching feature and
the server applies its default ranking. Only the help points carry map data. The builder checks
that neither feature table contains rows before publishing the local preview.

| Loopback queries with both databases present | Observed result |
|---|---|
| Tallinn, Tartu, Narva, Pärnu / Parnu, Võru / Voru, Põlva / Polva, Jõhvi / Johvi, Püssi / Pussi, Türi / Turi | The expected city or town appeared first. |
| Нарва, Таллин, Dirslätt / Dirslatt, Ormsö / Ormso, Võro, Tarto | Found Narva, Tallinn, Aulepa, Vormsi, Võru and Tartu respectively. `Voro` ranked Voropi above Võru. |
| Kärdla / Kardla, Kuressaare | Kärdla and Kuressaare returned the towns first. `Kardla` placed Kärdla third behind two exact spellings. |
| Saaremaa, Hiiumaa, Muhu, Vormsi, Ruhnu, Kihnu, Piirissaar, Vaindloo, Nootamaa | All exact queries returned results. Saaremaa ranked the hamlet above the island. Ruhnu returned the hamlet alone because the server groups nearby same-name results. Both Ruhnu rows remain in the index. |
| Förby / Forby, Garaaži / Garaazi, Dolgaja Luža / Dolgaja Luza, Mõisaküla / Moisakula | Both spellings found the intended rows. |
| Š / S | The prefixes returned matching names starting with S. No retained name or detail contains š. The offline fixture tests an actual š in a name. |

All 61 loopback searches returned HTTP 200 with results and matched the finder-only control.
The earlier pilot lacked the two ranking tables and returned HTTP 500 on 15 of those queries.
The other 46 responses were unchanged.

## Safe rebuilds

The builder checks the live file list and hashes before extraction and again before publication.
It refuses extra directories, personal files, links, an altered library or a leftover stage.
After validating the databases, receipt, ZIP and local entry together in `build.new/`, it renames
`build/` to `build.old/` and promotes the stage. A failed promotion restores the previous build.

- If only `build.old/` remains, inspect it and **restore `build.old/` to `build/`**. Preserve that
  backup while investigating any interrupted `build.new/`.
- If cleanup fails after promotion, the new build stays live. The command warns on stderr and
  reports `retained_old` and `cleanup_error`. Verify both directories and preserve anything needed
  before clearing the backup. Its presence blocks a rebuild.

## Attribution and excluded sources

- **© OpenStreetMap contributors** via Geofabrik. The filtered database is under
  [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Keep the
  [credit](https://www.openstreetmap.org/copyright/en) and licence notice with offline copies.
  Public use of a derivative database carries share-alike and database or change-offer duties.
- **Haldus- ja asustusjaotus: Maa- ja Ruumiamet 01.11.2026**. The
  [county download](https://geoportaal.maaruum.ee/est/Ruumiandmed/Haldus-ja-asustusjaotus-p119.html)
  uses [MaRu-MTP](https://kataster.ee/sites/default/files/documents/2024-03/MTP_andmeteenuste_kasutustingimused.pdf).
  All 15 `EKSPORT` fields give 1 November. The ZIP was posted on 9 November.
- ETAK and elevation have [separate MaRu terms](https://geoportaal.maaruum.ee/docs/Avaandmed/ETAK_ruumiandmete_litsentsileping.pdf).
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) is one option under
  [EU 2023/138](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32023R0138).
  That does not assign CC BY to the county file. [AKS](https://aks.geoportaal.ee/aks-ogc?service=wfs&version=2.0.0&request=getCapabilities)
  register attributes and reference coordinates carry CC0. External geometry requires separate checks.
- The [20 December ADS postcode extract](https://aks.geoportaal.ee/aks-open-api/public/valjav6te/vv17_20261220_011757.zip)
  had 347,956 short addresses without an ASCII digit. A farm or cottage name can identify a
  property. This pilot does not pass those records through a street-and-number parser.
- The [Rescue Board files](https://www.rescue.ee/et/juhend/avaandmed/avalikud-varjumiskohad)
  held 329 public shelters. The [AKS export](https://aks.geoportaal.ee/aks-open-api/public/valjav6te/vv18_20261220_011004.zip)
  carried 299 older entries dated 21 April 2026. Neither list is included. See the
  [Board's terms](https://www.rescue.ee/et/juhend/avaandmed). The 61 OSM `shelter` rows include
  weather shelters and huts. **OSM `amenity=shelter` is not an official public shelter designation.**
