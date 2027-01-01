# Denmark (DK) offline map

[build_region_dk.py](../tools/build_region_dk.py) makes one map for the five regions in
[the Denmark proposal](REGIONS-DK.md), including Bornholm and Ertholmene. Greenland and the Faroe Islands have
separate extracts and are outside this build. The display bounds come from the repository's
[Geofabrik country box](../packaging/europe-countries.json) for `eu-dk` (7.7011, 54.4406, 15.6545, 58.0624
in west, south, east, north order). The builder uses the Denmark extract as delivered. This avoids
overlapping regional cuts and keeps southern Sweden out of the extract.

## Build and preview on Windows

Run from the repository root with Python 3.11 or newer and SQLite with R-tree and FTS5. Only `fetch`
uses the network. Keep the two verified archives because Geofabrik rotates its dated snapshots.

```powershell
$out = 'D:\lastbook-builds\dk'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$env:TEMP = $env:TMP = $env:SQLITE_TMPDIR = $out
python -B tools/build_region_dk.py fetch --out $out
python -B tools/build_region_dk.py build --out $out
python -B tools/build_region_dk.py check --out $out
```

Use a dedicated build folder. Both `fetch` and `build` check byte lengths and SHA-256. A rebuild stages
`data/`, `Lastbook-Map-DK.zip` and `manifest-v1.json` in `build.new/`. It checks all three SQLite files,
the receipt, the search index, the catalog and every ZIP member against the staged files. It refuses
to replace `data/` if it contains unexpected files or directories, moves the catalog last and
reverses the moves on failure. If the new generation publishes cleanly but deleting `build.old/`
fails, the new build stays live and the builder prints a warning so you can inspect and remove
`build.old/` before the next rebuild. If a process stops abruptly, inspect `build.old/` and
`build.new/` before retrying. The catalog is a local entry like Spain's, with no published download URL.
This map does not appear in the Setup picker.

For a desktop preview, unpack into a fresh folder separate from the build. Keep the empty library catalog
and any application caches there. Choose another preview folder if one already exists.

```powershell
$map = Join-Path $out 'preview-final\LastbookData'
if (Test-Path -LiteralPath $map) { throw 'Choose a new preview folder' }
Expand-Archive -LiteralPath (Join-Path $out 'Lastbook-Map-DK.zip') -DestinationPath $map
New-Item -ItemType Directory -Path (Join-Path $map 'library-data') | Out-Null
Set-Content -LiteralPath (Join-Path $map 'library-data\catalog.json') -Value '[]' -Encoding ASCII
Set-Content -LiteralPath (Join-Path $map 'library-data\summary.json') -Value '{}' -Encoding ASCII
& "$env:LOCALAPPDATA\Programs\Lastbook\Lastbook.exe" --data $map
```

Alternatively run `python -B server.py --no-index --data $map` and open
[the local map](http://127.0.0.1:8890/#/map?lat=55.6761&lon=12.5683&z=16).
In a map-only library, search for København to center the view. Without a content pack Lastbook
can return `onMap: false` for Danish search hits. The preview also showed the US button, the default
map credits and a 25 October 2026 date. Use `map-set.json` for the Denmark sources, dates and credits.
The local tiles and coordinates work independently of that flag.

## Sources and attribution

Both ZIPs were downloaded without credentials on 28 December 2026.

| Source | Bytes | SHA-256 |
| --- | ---: | --- |
| [Geofabrik Denmark, 1 November 2026](https://download.geofabrik.de/europe/denmark/denmark-261101-free.gpkg.zip) | 840,012,004 | `6b3998c8cdf0aa715969628438ee3da106b31684598ee9bb51c7fae807def262` |
| [DAR via OpenAddresses, 27 March 2026](https://data.openaddresses.io/cache/uploads/jeffdefacto/2026-03-27-yr8up/dk_addresses.csv.zip) | 56,689,209 | `d9bdaaa12c95ac5542b0197377b9d9aea1325cd7c234be22bcad475fab68f1d5` |

- **© OpenStreetMap contributors via Geofabrik**. The [Denmark listing](https://download.geofabrik.de/europe/denmark/)
  and the ZIP's README identify the source. The README dates the OSM data to 2026-11-01T21:21:36Z.
  The GeoPackage is 1,682,198,528 bytes. See [OpenStreetMap's terms](https://www.openstreetmap.org/copyright)
  and the [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Keep the credit and
  license with the map and distribute the derived database under the ODbL.
- **Danmarks Adresseregister (DAR), Klimadatastyrelsen, now Danmarks Meteorologiske Institut, Kort og
  Grunddata, via OpenAddresses**. The [OpenAddresses source definition](https://raw.githubusercontent.com/openaddresses/openaddresses/master/sources/dk/countrywide.json)
  identifies the [DAR GraphQL](https://datafordeler.dk/dataoversigt/danmarks-adresseregister-dar/dar-graphql/)
  origin and the coordinate system. The [DAR terms](https://datafordeler.dk/vejledning/brugervilkaar/danmarks-adresseregister-dar/)
  require credit under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). This build groups,
  reprojects and indexes the records. The upload date is the snapshot identifier. It is not a live feed.

On 28 December 2026 anonymous GETs returned HTTP 401 for Dataforsyningen's
[addresses](https://api.dataforsyningen.dk/adresser) and [place names](https://api.dataforsyningen.dk/stednavne),
the [DAR schema](https://graphql.datafordeler.dk/DAR/v3/schema) and Datafordeler's
[DAR](https://api.datafordeler.dk/FileDownloads/GetAvailableFileDownloads?Register=DAR) and
[Danske Stednavne](https://api.datafordeler.dk/FileDownloads/GetAvailableFileDownloads?Register=DS)
download lists. The public OpenAddresses file worked with GET after a redirect. HEAD returned 405.

## What the finder returns

The 306,065,564-byte CSV contains 3,933,406 DAR records. Each street, postcode, postal town and supplementary
locality combination gets one point. Each postcode and town also gets a point. The builder sorts distinct
coordinate pairs in each group and takes the middle one so a block of flats does not outweigh its neighbours.
It converts ETRS89 / UTM zone 32N to longitude and latitude. These points locate a street or postal area.
They are **not exact addresses**. No house numbers, floors, doors or address index are included. The current
address parser lacks a Danish scheme for street-first queries with four-digit postcodes and district suffixes.

Search for a street first, for example `Nørrebrogade 2200` or `Noerrebrogade 2200`, or enter `2200` alone.
Lastbook treats a leading number followed by words as a house-number query. A separate FTS column holds
Danish spelling variants. The finder keeps the original labels for `Kobenhavn`, `Koebenhavn`,
`Oesterbro` and `Norrebro`. The two spellings `Århus` and `Aarhus` have separate search rows for
the same city point. Otherwise Lastbook puts streets starting with `Århus` ahead of the city.
Spelling variants can match several names.

The map uses the shared OSM converter for roads, rails, land use, buildings, water and named point places.
It keeps named and unnamed help points, with named points also searchable. It omits the generic shelter
class because the free layer cannot reliably distinguish bus and picnic shelters from other shelters.
These are mapped features, with no claim of official emergency coverage. This build omits separate terrain,
aerial imagery, detailed coastline, crops, flood and dam inventories, building heights and official place names.

## Nationwide build on 28 December 2026

The offline build took 1,407.6 seconds on Windows with Python 3.13.13 and a shared external drive.
The two inputs totaled 896,701,213 bytes. The Setup ZIP is 443,624,394 bytes and installs 1,188,603,229 bytes.

| Map layer | Features |
| --- | ---: |
| Buildings | 3,751,899 |
| Roads and paths | 1,472,625 |
| Land | 624,921 |
| Water bodies | 113,895 |
| Waterways | 66,221 |
| Wetlands | 11,465 |
| Named place points | 10,108 |
| Rail | 9,696 |
| Beaches | 1,541 |
| **Total** | **6,062,371** |

There are also 33,602 help points after excluding 7,782 generic shelters. The 154,956 finder rows
comprise 10,108 place labels, one alternate city spelling, 19,017 named help points, 124,741 street entries
and 1,089 postcode areas. There are zero house-number index rows. The empty base map supplies the schema Lastbook needs
alongside the populated national map.

Setup's `install.unpack` restored all six members byte for byte. The local server returned roads and
buildings at zoom 16 in København, Aarhus, Odense, Aalborg, Roskilde, Rønne and Christiansø. Across 31
Danish and ASCII queries, `/api/places` returned every target within the first 20 results. In the browser,
selecting the first result for `Århus` moved the map from central København to Aarhus and updated nearby help.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `derived/geo/national.sqlite` | 1,163,612,160 | `e9d8fe96e852eeb69b6ed5d9a0c1b0c37d5de47419876508e47da9e08a2cc482` |
| `derived/geo/places.sqlite` | 24,956,928 | `931ffbb9baece73f09a1e1f261177cccf73a3528a72b12150c85c54495637192` |
| `derived/geo/map.sqlite` | 32,768 | `026b267fc3352559b6d5053376e9bc40ddea4de9b5d8e7a0c467f98d39eb290e` |
| `derived/geo/national-status.json` | 60 | `3f04505882a0aacff5cfd92df7c990b7f5cf1762a8fb6efff90fedcb2fc5ba55` |
| `derived/geo/socal-cells.json` | 2 | `4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945` |
| `map-set.json` | 1,311 | `fed3d3b0433f88c5866ac603f0acb38f1cae80e83d775ea0623fe8c5c1940b33` |
| `Lastbook-Map-DK.zip` | 443,624,394 | `3afe87008fe440fd43d4c12cb8a4c8824ba86319ea8bc585008ee47968356928` |
| `manifest-v1.json` | 533 | `7d4821ec3c1a6a2c2e60727389d2c1441bc5ee5cac03f59c192810eb60f35bcf` |
