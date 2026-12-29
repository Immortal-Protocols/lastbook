# Finland places and help points

**Local pilot, 29 December 2026.** [The FI builder](../tools/build_pilot_fi.py) produced
**41,976 places and 19,950 help points** across all 19 *maakunnat*, including Åland.
The two databases total **9,179,136 bytes**. The download size of a complete Finnish map is unknown.

The pilot keeps the search and help-point rules of [build_places_region.py](../tools/build_places_region.py).
It adds no roads, terrain, water layer, crops, buildings, Finnish addresses, AED layer or new shelter
classification. There is no base map, Setup ZIP, catalog entry or publication. A mapped facility says
nothing about opening hours, current access or suitability in an emergency.

## Reproduce the local build

Use Python 3.11+ with SQLite FTS5 and R*Tree. The measured Windows runs used Python 3.13.13,
SQLite 3.50.4 and osmium 4.4.0. Both inputs were downloaded on 28 December 2026 and rechecked
for size and SHA-256 on 29 December. The PBF is Geofabrik's **full 1 December extract**.
No part of the filtered sizing file from [the proposal](REGIONS-FI.md) enters the build.
The WFS input is the HTTP-decoded EPSG:4326 response for the 1 January 2026 divisions.

| File | Bytes | SHA-256 |
|---|---:|---|
| [finland-261201.osm.pbf](https://download.geofabrik.de/europe/finland/finland-261201.osm.pbf) | 779,111,449 | `5c54e41cecf624d80cf7f1f88552276d7e7676ffba28515fe2b8d514f496f013` |
| [maakunta1000k_2026.geojson](https://geo.stat.fi/geoserver/tilastointialueet/wfs?service=WFS&version=1.0.0&request=GetFeature&typeName=tilastointialueet:maakunta1000k_2026&outputFormat=application/json&srsName=EPSG:4326) | 2,291,800 | `8e2fc8bacc21962a238436417081be2baba93dfe0fa5fa9f4070e6b0f13df440` |
| `derived/geo/places.sqlite` | 7,086,080 | `e1349ab268470f786808f63b9300906d3908b57fa0674f5acca933fe062d18e1` |
| `derived/geo/national.sqlite` | 2,093,056 | `bca39788275e69279caea90eadf17ac1248f368db5ccf17ed9408d124ce2be20` |
| `outside.jsonl` | 1,837,442 | `4e9c6b5002651ecfc44f4a930af3901d0dde9d12e5f6460ab7230664acbc349d` |
| `receipt.json` | 9,287 | `b58a43190da4d02a5da414c663dd948a0cf9397f1262c71bbca78c0c0f29ac67` |

The first two rows are inputs, totalling 781,403,249 bytes. The rest are relative to `build/`.
`receipt.json` records the actual input fingerprints, source dates, credits, output hashes, counts,
language tags and example OSM IDs. It includes a checksum over the report before the checksum field
is added. Two full builds took 139.24 and 86.06 seconds including input checks. All four outputs were
byte-identical. Both databases passed `PRAGMA integrity_check`. SQLite versions can affect file hashes.

Run from the repository root. Set `$src` to the directory containing the two inputs. The PowerShell
example uses an existing read-only cache and an isolated output directory. With osmium already installed,
omit the pip command and the `PYTHONPATH` setting.

```powershell
$src = 'D:\lastbook-builds\regions\fi'
$out = 'D:\lastbook-builds\pilot-fi'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$env:TMP = $env:TEMP = $env:TMPDIR = $env:SQLITE_TMPDIR = $out
$env:PYTHONIOENCODING = 'ascii:strict'
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B -m pip install --no-cache-dir --no-compile --target "$out\libs" osmium==4.4.0
$env:PYTHONPATH = "$out\libs"
python -B tools/build_pilot_fi.py --pbf "$src\finland-261201.osm.pbf" --boundary "$src\maakunta1000k_2026.geojson" --out $out
python -B -m unittest app.tests.test_build_pilot_fi app.tests.test_test_list
```

**Fresh WFS responses.** The default check requires the exact snapshot, including
`"timeStamp":"2026-12-28T20:58:08.852Z"`. For an independent check on macOS or elsewhere,
save the linked response without reformatting and add `--allow-wfs-timestamp` to the same command.
This option substitutes just that one root value in memory and requires the original byte length
and hash afterwards. It records the actual response hash and timestamp. Any other difference,
including whitespace, fails. A separate fetch on 29 December at `15:23:05.509Z` was 2,291,800 bytes,
SHA-256 `07919fd77db3e62e0e05eaca789231f2f3ece0abbb2c37cc25b6faf47700eb2a`.
The timestamp-only check passed. The measured builds used the strict pin.

**Rebuilding.** The tool checks the live tree before reading the inputs and again before the swap.
Keep other files out of `build/`. It refuses additions, links, edited files and a leftover `build.new/`.
It checks both staged databases and the receipt before renaming `build/` to `build.old/` and
`build.new/` to `build/`. A failed second rename rolls the first one back. A cleanup warning with
`retained_old` and `cleanup_error` means the new build is live. Inspect the remaining backup before
removing it. **If only `build.old/` exists, inspect and restore `build.old/` to `build/`** to keep the
previous build. Discard it only after verification.

## Where the points fall

The builder passes the full file through osmium's location cache and area assembler. It selects
relevant tags for Python callbacks after assembly. A closed way or multipolygon contributes the
centroid of its largest outer ring, using the existing extractor. The clip tests points in longitude,
latitude order against the padded national box `(19.15, 59.60, 31.74, 70.25)`, then each candidate
part's bounding box and rings. The Python ray test counts crossings across all rings to exclude
holes. Shared edges go to the lowest ISO code. The [crosswalk](regions-fi-proposed.json) maps
Statistics Finland's two-digit codes to ISO 3166-2. The table counts successful SQLite inserts.

| ISO | maakunta | Finnish / Swedish | Polygon parts | Places | Help points |
|---|---|---|---:|---:|---:|
| **FI-01** | 21 | **Ahvenanmaa / Åland** | **685** | **1,128** | **262** |
| FI-02 | 09 | Etelä-Karjala / Södra Karelen | 1 | 1,848 | 451 |
| FI-03 | 14 | Etelä-Pohjanmaa / Södra Österbotten | 1 | 1,605 | 852 |
| FI-04 | 10 | Etelä-Savo / Södra Savolax | 1 | 2,046 | 621 |
| FI-05 | 18 | Kainuu / Kajanaland | 1 | 1,498 | 624 |
| FI-06 | 05 | Kanta-Häme / Egentliga Tavastland | 1 | 1,096 | 605 |
| FI-07 | 16 | Keski-Pohjanmaa / Mellersta Österbotten | 29 | 502 | 222 |
| FI-08 | 13 | Keski-Suomi / Mellersta Finland | 1 | 2,146 | 947 |
| FI-09 | 08 | Kymenlaakso / Kymmenedalen | 123 | 1,504 | 779 |
| FI-10 | 19 | Lappi / Lappland | 40 | 2,311 | 2,183 |
| FI-11 | 06 | Pirkanmaa / Birkaland | 1 | 4,090 | 1,364 |
| FI-12 | 15 | Pohjanmaa / Österbotten | 362 | 1,361 | 636 |
| FI-13 | 12 | Pohjois-Karjala / Norra Karelen | 1 | 3,504 | 815 |
| FI-14 | 17 | Pohjois-Pohjanmaa / Norra Österbotten | 52 | 2,463 | 1,525 |
| FI-15 | 11 | Pohjois-Savo / Norra Savolax | 1 | 2,495 | 752 |
| FI-16 | 07 | Päijät-Häme / Päijänne-Tavastland | 1 | 1,641 | 684 |
| FI-17 | 04 | Satakunta / Satakunta | 102 | 1,748 | 758 |
| FI-18 | 01 | Uusimaa / Nyland | 485 | 3,731 | 4,294 |
| FI-19 | 02 | Varsinais-Suomi / Egentliga Finland | 1,093 | 5,259 | 1,576 |
| **FI** | | **Suomi / Finland** | **2,981** | **41,976** | **19,950** |

| Stage or origin | Places | Help points |
|---|---:|---:|
| Outside the padded box | 3 | 1 |
| Inside the box but outside every polygon | 15,531 | 467 |
| Duplicate keys inside the polygons | 5 | 2 |
| Stored from nodes | 23,341 | 12,917 |
| Stored from closed ways | 17,006 | 6,927 |
| Stored from multipolygon relations | 1,629 | 106 |

**Shoreline limits.** `outside.jsonl` lists all 15,998 rejected in-box candidates with OSM reference,
name, table and coordinates, before deduplication. Of these, 3,637 places and 27 help points lie in
Åland's unpadded rectangle and 7,018 places and 72 help points in the Varsinais-Suomi rectangle.
The rectangles overlap by 754 candidates. Their union accounts for 10,000 rejections. Neither box
assigns those points to a region. The 1:1,000,000 outlines can omit small skerries and harbours,
centroids can fall offshore, and the extract includes foreign territory. These counts alone cannot
tell how many Finnish points a finer shoreline would recover.

## Searches on the actual databases

The checks used `place_fts` and the unmodified `server.py` handler on loopback.
The API uses prefix matching and ranks results. Counts include other places with the same name or
prefix. Each spelling in a grouped row was queried separately.

| Query | First result | ISO | HTTP results per query |
|---|---|---|---:|
| Helsinki | Helsinki | FI-18 | 3 |
| Turku | Turku | FI-19 | 5 |
| Tampere | Tampere | FI-11 | 1 |
| Oulu | Oulu | FI-14 | 8 |
| Rovaniemi | Rovaniemi | FI-10 | 1 |
| Jyväskylä, Jyvaskyla | Jyväskylä | FI-08 | 2 |
| Östersundom, Ostersundom | Östersundom | FI-18 | 1 |
| Mariehamn | Mariehamn | FI-01 | 1 |
| Kökar, Kokar | Kökar | FI-01 | 1 |
| Jomala | Jomala | FI-01 | 1 |
| Inari | Inari (town, 68.9062456° N) | FI-10 | 2 |
| Utsjoki | Utsjoki | FI-10 | 1 |
| Nuorgam | Nuorgam (70.0814015° N) | FI-10 | 1 |
| Boratbokcá, Boratbokca | Boratbokcá | FI-10 | 1 |
| Geavgŋávuolle | Geavgŋávuolle | FI-10 | 1 |
| Geavgnavuolle | Spelling gap (ŋ → n) | | 0 |
| Helsingfors, Maarianhamina, Åbo, Enare | Alias gaps | | 0 |
| Anár, Aanaar, Aanar | Alias gaps | | 0 |
| Hillágurra, Hillagurra | Outside Finland | | 0 |
| Haparanda, Kirkenes, Vyborg, Tallinn | Foreign city checks | | 0 |

**The northern check changed.** The earlier box-only run found Hillágurra. OSM node `9880412470`
is at 27.9280772° E, 70.0916484° N. At that latitude the FI-10 outline crosses 27.9475890° E
and 27.9599272° E, both east of the node. [Norway's place-name register](https://ws.geonorge.no/stedsnavn/v1/navn?sok=Hill%C3%A1gurra&treffPerSide=10)
lists Hillágurra in Deatnu–Tana, Finnmark (19898). The builder records it in the exclusion log.
Nuorgam (`60252993`) is the northernmost stored place.

**Why the aliases fail.** The extractor uses `name` and at most one alternate in `detail`,
preferring Chinese variants, then English, Russian, Spanish, French and Arabic. The five language
keys below have no special treatment. SQLite's `unicode61` folds many accents but leaves `ŋ`
distinct from `n`. The receipt counts keys on raw nodes, ways and relations before clipping
(`name:fi` 457,334, `name:sv` 155,001, `name:se` 2,196, `name:smn` 213, `name:sms` 82).
The inventory keeps example tags separately from the index. Both objects in each row carry the
listed aliases in this PBF.

| Indexed name | OSM node | Administrative relation | Missing alternatives |
|---|---:|---:|---|
| Helsinki | 1372477580 | 34914 | `name:sv=Helsingfors` |
| Mariehamn | 249423791 | 2297665 | `name:fi=Maarianhamina` |
| Turku | 21847490 | 399906 | `name:sv=Åbo` |
| Inari | 50531218 | 1724821 | `name:sv=Enare`, `name:se=Anár`, `name:smn=Aanaar`, `name:sms=Aanar` |

Boratbokcá (`2939282546`) matches `name:se`, and Geavgŋávuolle (`14157041306`) matches both
`name:se` and `name:smn`. They work because these are also the primary names. The Inari
alternatives show the remaining Northern Sámi, Inari Sámi and Skolt Sámi gaps.

For a local preview, set `LASTBOOK_DATA` to the absolute `build` path **before** importing `server`.
From the repository root, the following starts just the HTTP handler at a loopback address.
Open `http://127.0.0.1:8890/api/places?q=Kokar` and
`http://127.0.0.1:8890/api/map/near?lat=60.10&lon=19.94&cls=pharmacy&limit=2`.
Stop the handler before rebuilding.

```powershell
$env:LASTBOOK_DATA = "$out\build"
python -B -c "import server; server.HTTPServer(('127.0.0.1',8890), server.Handler).serve_forever()"
```

The nearby query returned two pharmacies around Mariehamn. Other pharmacy checks returned one
around Inari and two near central Helsinki. `national.sqlite` has empty `feat` and `feat_idx`
tables from Lastbook's map schema because the server consults them to rank smaller places.
A tile request returned `map not built`. For a Windows desktop experiment, copy the two SQLite
files into `derived\geo` of a disposable test library and run `Lastbook.exe --data <test-library>`.
The pilot alone lacks a library and the desktop app was not tested.

## Permissions and full download status

**Only the first two sources enter this build.** Both databases and the receipt carry
“© OpenStreetMap contributors (ODbL 1.0)” and “Source: Statistics Finland (underlying municipal divisions: National Land Survey of Finland, CC BY 4.0)”.
The Statistics Finland polygons select OSM records and provide regional counts. They contribute
no place names or help points.

The checks below use the [28 December source review](REGIONS-FI.md#licences-and-attribution)
and [download and access records](regions-fi-proposed.json), with publisher pages and cached
notices rechecked on 29 December. Syke ZIP lengths come from HTTP Content-Range after sampling
the first 65,536 bytes of each archive. The full ZIP contents, hashes and resulting layer sizes
remain unverified. MML sizes are publisher estimates where available.

| Dataset | Permission and credit | Access and full input size |
|---|---|---|
| [Geofabrik Finland](https://download.geofabrik.de/europe/finland.html) | [OSM terms](https://www.openstreetmap.org/copyright), [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/), credit above | Public, 779,111,449 bytes verified |
| [Statistics Finland, Maakunnat 2026](https://stat.fi/en/services/statistical-data-services/geographic-data/statistical-areas/municipality-based-statistical-units) | [CC BY 4.0](https://stat.fi/en/about-us/get-to-know-statistics-finland/legislation/terms-of-use), both publishers credited above, clipped in EPSG:4326 | Public WFS, 2,291,800 bytes verified |
| [Syke Ryhti open addresses](https://ryhti.syke.fi/palvelut/palvelut-tiedon-hyodyntajille/) | CC BY 4.0 for the open subset, Lähde: Syke Ryhti | [Daily CSV.gz](https://paikkatiedot.ymparisto.fi/geoserver/www/open_address.csv.gz), 349,841,398 bytes verified for 28 December, 3,883,708 records |
| [Syke CORINE 2024](https://metatieto.ymparisto.fi/geonetwork/srv/api/records/%7B65682849-C05E-4E7C-9C1C-1C94378BB166%7D) | CC BY 4.0, national raster. Lähde: Syke (osittain Luke, Ruokavirasto, Väylävirasto, DVV, EU, MML Maastotietokanta 01/2024). Copyright Copernicus Programme. | Public 20 m ZIP, 337,386,461 bytes advertised |
| [Syke Uomaverkosto](https://metatieto.ymparisto.fi/geonetwork/srv/api/records/%7BE15CD0B3-3934-4ABC-BF23-A8C622FA6A57%7D) | CC BY 4.0, Uomaverkosto, Lähde: Syke | Public ZIP, 74,687,258 bytes advertised |
| [Syke Ranta10](https://metatieto.ymparisto.fi/geonetwork/srv/api/records/%7BC40D8B4A-DC66-4822-AF27-7B382D89C8ED%7D) | CC BY 4.0, Rantaviiva10-aineisto, Lähde: Syke, MML. **Check upstream acquisition date and [MML v1](https://www.maanmittauslaitos.fi/avoindata-lisenssi-versio1) credit and link for data acquired through 15 January 2015 before use.** | Public ZIPs, 343,936,372 bytes for lakes and 219,872,496 for rivers advertised |
| [Syke flood hazard zones](https://metatieto.ymparisto.fi/geonetwork/srv/api/records/%7BD8975CE2-CD68-4A0A-A628-D061BFAD9F2B%7D) | CC BY 4.0, Lähde: Syke ja Elinvoimakeskukset | Public ZIPs, sea 5,590,049,509 bytes and inland 5,670,066,478 advertised |
| MML [10 m](https://www.maanmittauslaitos.fi/en/maps-and-spatial-data/datasets-and-interfaces/product-descriptions/elevation-model-10-m) and [2 m elevation](https://www.maanmittauslaitos.fi/en/maps-and-spatial-data/datasets-and-interfaces/product-descriptions/elevation-model-2-m) | CC BY 4.0, MML, product and delivery date | HTTP 401 anonymously for both. Both sizes unknown. Check 2 m gaps in the archipelago and east. |
| MML [Topographic Database](https://www.maanmittauslaitos.fi/en/maps-and-spatial-data/datasets-and-interfaces/product-descriptions/topographic-database) | CC BY 4.0, MML, product and delivery date. Retain municipal, route and depth notices where applicable. | HTTP 401 anonymously. [GeoPackage](https://www.maanmittauslaitos.fi/en/geopackage) about 23 GB compressed, 52 GB unpacked excluding elevation |
| MML [Geographical Names](https://www.maanmittauslaitos.fi/en/maps-and-spatial-data/datasets-and-interfaces/product-descriptions/geographic-names) | CC BY 4.0, MML, product and delivery date | HTTP 401 anonymously, size unknown |
| [Syke embankments and dams](https://metatieto.ymparisto.fi/geonetwork/srv/api/records/%7BB8F46CEA-3BA7-4F63-A188-A1D06F3355E6%7D) and [PATOTURVA](https://metatieto.ymparisto.fi/geonetwork/srv/api/records/%7B87FB981C-2691-4503-8A59-BD740ECF38D9%7D) | **Not usable as found.** Agreement with Syke and the dam safety authority for the first, credentials for the second | Restricted, excluded, no payload measured |
| [Defi.fi AED register](https://defi.fi/tietosuojaseloste/) | **Not usable as found.** Commercial use prohibited. No open licence verified for location reuse. | Excluded, no payload measured |

[Syke's terms](https://www.syke.fi/fi/ymparistotieto/kayttolupa-ja-vastuut) require product and source credits.
For MML the anonymous responses are from the 28 December process probes. Use an
[OmaTili API key](https://www.maanmittauslaitos.fi/rajapinnat/api-avaimen-ohje) or
[MapSite email checkout](https://www.maanmittauslaitos.fi/en/e-services/mapsite).
No order was placed. Verify each delivered file, coverage, date and
[MML notice](https://www.maanmittauslaitos.fi/en/opendata-licence-cc40) before publication.

A future release still needs a measured full download and a review of the permissions for every
included layer. Keep [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/legalcode.en) notices,
source links and descriptions of changes. For public use of a derivative OSM database, review
[display attribution](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines), ODbL share-alike
and the offer of the database or machine-readable changes under sections 4.4 and 4.6.
