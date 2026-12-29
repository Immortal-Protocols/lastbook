# Belgium place finder and help points

**Local pilot, 29 December 2026.** The nationwide build holds 15,118 places and 31,350 help points
in 4,407,296 bytes of SQLite. The size of a complete map remains open. See the [region proposal](REGIONS-BE.md)
for coverage and the [source inventory](regions-be-proposed.json) for the other layers.

## Reproduce the build

Use Python 3.11 or later with SQLite FTS5 and R*Tree. The real extract and the optional XML reader test
need `osmium` (tested with 4.4.0). Both inputs were retrieved on 28 December 2026. Save the two responses
under the filenames below. The builder reads local files only and verifies both lengths and SHA-256 digests.
The WFS is live and Geofabrik rotates daily extracts. Preserve these snapshots if repeating the measurement.

| Input | Bytes | SHA-256 |
|---|---:|---|
| [belgium-261227.osm.pbf][pbf] | 702,306,651 | `9705c479e0099f4b1db549a2ef0140c22ff3069e91334c84e86aadcfa833c1e9` |
| [regions.geojson][wfs] | 3,089,520 | `80821fecbf9cc0cf751933ff31db4f0e100309b6f9b6cd0f0d32a1279612e04d` |

- **© OpenStreetMap contributors (ODbL 1.0)** via [Geofabrik Belgium][geofabrik], data through
  2026-12-27 21:21:36 UTC. Lastbook selected, clipped, deduplicated and indexed these records. Keep
  [attribution][credit] visible and the [database licence][odbl] with the data. Public use of a derivative
  database carries the ODbL share-alike and machine-readable offer requirements.
- **FPS Finance – GAPD (CC BY 4.0)**, General Administration of Patrimonial Documentation,
  [Administrative units - current situation][gapd]. Lastbook reversed the axes, computed envelopes and
  used the outlines to select points and count them by region. The [CC BY 4.0][cc] source stays separate.
  Both databases carry both credits in `meta`. Every place and help point comes from OSM.

Run these commands in PowerShell from the repository root. This example uses a read-only input
directory that also holds a local installation of pyosmium.

```powershell
$work = 'D:\lastbook-builds\pilot-be'
$source = 'D:\lastbook-builds\regions\be'
$env:PYTHONPATH = "$source\tools"
$env:PYTHONIOENCODING = 'ascii:strict'
$env:TEMP = $env:TMP = $env:TMPDIR = $env:SQLITE_TMPDIR = $work
python -B tools/build_pilot_be.py --source $source --work $work
python -B -m unittest app.tests.test_build_pilot_be app.tests.test_test_list
```

Use an existing writable work directory. On other machines adjust the paths and pyosmium location.
The tests use small offline fixtures. Without pyosmium only the XML integration case is skipped.
`build/build.json` records the inputs, boundaries, counts and output hashes. Only the two databases under
`build/derived/geo/` and that receipt belong here. The builder checks the live tree before extraction and
again before replacement. It refuses extra entries, links, an altered database or an existing `build.new/`.
It checks the staged files, renames the old tree to `build.old/` and restores it if installing the new one fails.
If cleanup fails, the new tree stays live and the console report includes `retained_old` and `cleanup_error`.
Inspect and move the backup aside before another rebuild. **If only `build.old/` remains, inspect it and
restore `build.old/` to `build/` to preserve the previous build.**

## What the two files contain

| Region | GAPD AdReKey | Polygons | Holes | Places | Help points |
|---|---|---:|---:|---:|---:|
| Brussels-Capital (`BE-BRU`) | `04000` | 1 | 0 | 196 | 3,260 |
| Flanders (`BE-VLG`) | `02000` | 24 | 9 | 3,863 | 17,582 |
| Wallonia (`BE-WAL`) | `03000` | 2 | 5 | 11,059 | 10,508 |
| **Belgium** | | **27** | **14** | **15,118** | **31,350** |

This WFS encodes `[latitude, longitude]`. After reversing each pair, the builder checks the box of each
ring and counts ray crossings. A point must lie in an outer ring and outside its holes. This counts Brussels
once and preserves the 22 Belgian enclaves around Baarle. An independent longitude sweep reproduced all
six counts and checked one point on each side of each of the seven Dutch counter-enclaves there.

The [regional reader](../tools/build_places_region.py) supplies nodes and the centroid of the largest
outer ring for areas. A centroid can fall outside a concave site. The pilot also skips help points tagged
`yes` for `abandoned`, `disused`, `demolished` or `construction`. After classification, 15,704 places
and 31,489 help points reached the clip. There were 14 exact duplicate help points. Of the distinct
candidates, 586 places and 125 help points matched no region. These are geometric exclusions, without
a claim about nationality. The 21 help-point classes include 258 hospitals, 3,580 pharmacies and
1,094 drinking-water points. Tags cannot confirm operation, access or emergency care.

| File | Bytes | SHA-256 |
|---|---:|---|
| `places.sqlite` | 1,642,496 | `034487271af7e3261f333597c43fad9247c84211b1bbda22decde422e8d8ddbc` |
| `national.sqlite` | 2,764,800 | `175643c104edd9970a1783f43b350d5beffa83c444647b8b951bb38816e73751` |

Consecutive Windows builds with Python 3.13.13 and SQLite 3.50.4 took 84.77 and 70.32 seconds including
input checks. Both databases and the receipt repeated byte for byte. Both `PRAGMA integrity_check` results
were `ok`. The builder also checks FTS5 against its content table. `national.sqlite` has empty `feat` and
`feat_idx` tables because the server queries them when ranking exact village names.

## Offline preview and search

Make a separate disposable data folder so that Lastbook can create caches without changing the build.
With the variables above, use a fresh directory for each preview.

```powershell
$demo = Join-Path $work ("preview-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path "$demo\library-data" -Force
Set-Content -LiteralPath "$demo\library-data\catalog.json" -Value '[]' -Encoding ascii
Copy-Item -LiteralPath "$work\build\derived" -Destination $demo -Recurse
python -B server.py --data $demo --no-index
```

For desktop preview use `Lastbook.exe --data "$demo"` with the same copy. For the source server try
`http://127.0.0.1:8890/api/places?q=Luik`. The loopback check matched the name, place kind and coordinates
of each target. FTS5 indexes distinct `name:nl`, `name:fr`, `name:de` and `name:en` alongside `name`
on the same object. The index has 755 place rows with an alternate spelling in `detail`.

| Queries | Target returned by `/api/places` | Position in the response |
|---|---|---|
| Brussel, Bruxelles | Bruxelles - Brussel | 7 of 7, 1 of 2 |
| Gent, Gand | Gent | 1 of 10, 3 of 3 |
| Antwerpen, Anvers | Antwerpen | 1 of 6, 1 of 1 |
| Luik, Liège, Liege, Lüttich, Luttich | Liège | First for all five, ahead of Klein-Luik for Luik |
| Eupen, Baarle-Hertog | Eupen, Baarle-Hertog respectively | Sole hit for each |

The server favours primary-name prefixes over aliases. `Brusselsepoort` and `Gande Pièce` led the two
lower-ranked searches. Maastricht, Aachen and Luxembourg returned zero hits. All seven Lille hits lay
in Belgium, led by Lille in Antwerp province (51.238218, 4.8242404). The three fallback hits for
Baarle-Nassau were Belgian places containing Baarle. The Dutch village and French city were absent.
Around Brussels, `/api/map/near` returned three hospitals and three pharmacies at a limit of three per
class. `/api/map/pins` returned 32 sites in the test window. The tile endpoint reports `map not built`.

## Separate register checks

These checks used read-only copies matching the [recorded ZIP lengths and hashes](regions-be-proposed.json).
Neither register feeds the OSM tables. For each [BeSt CSV][best], `check_best` first rejects non-current
status, then unusable projected coordinates and finally invalid or out-of-country geographic points.
Boxes stay as text, including `0003` and `RDC`. Rows count units even when they share coordinates.

| Register | Rows | Proposed | Retired | Rejected status | Zero pair | Further outside | Kept |
|---|---:|---:|---:|---:|---:|---:|---:|
| BE-BRU | 849,674 | 180,523 | 3,639 | 1,520 | 0 | 0 | 663,992 |
| BE-VLG | 4,230,609 | 48,552 | 287,977 | 3,504 | 0 | 2 | 3,890,574 |
| BE-WAL | 2,111,047 | 0 | 0 | 0 | 130,462 | 56 | 1,980,529 |
| **Total** | **7,191,330** | **229,075** | **291,616** | **5,024** | **130,462** | **58** | **6,535,095** |

All 130,462 zero pairs in EPSG:3812 converted to populated longitude/latitude `(-3.77998, 44.50415)`.
An independent polygon check confirmed the additional 58 rows at 57 distinct coordinates outside Belgium.
Flag them for review. A padded country box alone would keep them.

For the [NGI/IGN POI][poi] GeoPackage the `healthcare` table had 334 rows with `subtype=5513`.
`ngi_hospital` kept the 274 marked “remarkable” (status 2) for review. The [specification][poispec]
identifies the other 60 as 10 demolished or disappeared (4), 49 former (5) and one under construction (6).
The inventory code establishes neither current opening nor emergency department availability.

## Full-country input sizes, measured separately

The [28 December inventory](regions-be-proposed.json) distinguishes complete downloads from archive
lengths reported with a 2,048-byte ZIP probe. The latter are source sizes only. The table counts the
Constructions file once for both buildings and dams. UrbIS is a Brussels alternative.

| Dataset | Compressed bytes | Evidence and licence |
|---|---:|---|
| [OSM Belgium][pbf] | 702,306,651 | Full PBF, ODbL 1.0 |
| [BeSt][best] Brussels / Flanders / Wallonia | 18,171,512 / 153,398,659 / 59,606,096 | Full ZIPs, CC BY 4.0 |
| NGI [DTM 20 m][dtm] | 431,403,273 | Advertised, CC BY 4.0 |
| NGI Top10Vector [Hydrography][hydro] | 253,823,714 | Advertised, CC BY 4.0 |
| NGI Top10Vector [Constructions][buildings] | 1,101,849,832 | Advertised, CC BY 4.0 |
| NGI Top10Vector [Land cover][land] | 602,134,834 | Advertised, CC BY 4.0 |
| NGI Top10Vector [Road network][roads] | 495,350,666 | Advertised, CC BY 4.0 |
| NGI [POI][poi] | 4,449,359 | Full ZIP, CC BY 4.0 |
| Paradigm [UrbIS Buildings][urbis], Brussels | 105,874,648 | Full ZIP, [CC0 1.0][cc0] for Buildings only here |

[BeSt Address via FPS BOSA][dcat], 27 December 2026, from DigitaalVlaanderen, Paradigm and Service
public de Wallonie, totals 231,176,267 ZIP bytes and 1,063,367,042 CSV bytes. Lastbook counted and
filtered rows for QA. The National Geographic Institute (NGI/IGN) POI member was 11,563,008 bytes.
Retain [NGI and partner notices][ngi] and check each complete archive before any distribution.
UrbIS Buildings has 247,626 rows. Separate cadastral parcel terms remain unresolved.

Roads, base tiles, terrain, water and flood defences, crops, buildings, `addresses/BE.sqlite`, AEDs,
Setup ZIPs and catalog publication remain out of scope. Measure installed and packaged sizes of the
complete layers before deciding whether to split Belgium.

[pbf]: https://download.geofabrik.de/europe/belgium/belgium-261227.osm.pbf
[geofabrik]: https://download.geofabrik.de/europe/belgium.html
[credit]: https://osmfoundation.org/wiki/Licence/Attribution_Guidelines
[odbl]: https://opendatacommons.org/licenses/odbl/1-0/
[gapd]: https://publish.geo.be/geonetwork/srv/api/records/63b98ade-71dc-11eb-8bf5-3448ed25ad7c?language=eng
[wfs]: https://eservices.minfin.fgov.be/geoservices/arcgis/services/WMS/Cadastral_LayersWFS/MapServer/WFSServer?SERVICE=WFS&VERSION=2.0.0&REQUEST=GetFeature&TYPENAMES=CL:Region&SRSNAME=EPSG:4326&OUTPUTFORMAT=GEOJSON
[cc]: https://creativecommons.org/licenses/by/4.0/
[best]: https://opendata.bosa.be/download/best/
[dcat]: https://opendata.bosa.be/download/best/dcat.rdf
[poi]: https://publish.geo.be/geonetwork/srv/api/records/6c697427-8b2e-4bc6-8737-50e7cf12f5b4
[poispec]: https://ac.ngi.be/remoteclient-open/ngi-standard-open/Specifications/Vectordata/POI_spectech_EN.pdf
[ngi]: https://ngi.be/faq-open-data-en/
[dtm]: https://publish.geo.be/geonetwork/srv/api/records/6657e6da-7345-416f-bef6-c6a8b2def9bd
[hydro]: https://publish.geo.be/geonetwork/srv/api/records/f1e1b0d5-b8b3-4b6e-a2c7-e13e36c84315
[buildings]: https://publish.geo.be/geonetwork/srv/api/records/1f4296b0-76f6-4f1b-8880-315406b367e1
[land]: https://publish.geo.be/geonetwork/srv/api/records/a71223fd-0bef-44b5-afe4-e3cb3e58b2dc
[roads]: https://publish.geo.be/geonetwork/srv/api/records/03417a9e-ef77-4da7-ba1d-116912c0c49a
[urbis]: https://backend.datastore.brussels/rest/metadata/datasetfulldetail/2cf42541-1813-11ef-8a81-00090ffe0001?language=FR
[cc0]: https://creativecommons.org/publicdomain/zero/1.0/
