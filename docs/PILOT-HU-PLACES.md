# Hungary (HU) · Places and help points

[build_pilot_hu.py](../tools/build_pilot_hu.py) builds one local map of Hungary. It indexes named
places for offline search, draws their labels and lets people look up nearby help points. Budapest
and Pest share one download. There is no separate download for a county or district.

This pilot has no roads, routes, buildings, water features, terrain, crops, aerial imagery, AED layer
or street addresses. No pack or download listing changes. A mapped facility gives no assurance of
opening hours, public access or service availability.

## Reproduce the build

Use Python 3.11 or later with SQLite FTS5 and R-tree. The measured Windows runs used Python 3.13.13,
SQLite 3.50.4, osmium 4.4.0 and pyproj 3.8.0 (PROJ 9.8.1). Only the builder needs the two Python
packages. The build reads local files and works offline.

These PowerShell commands use the verified D-drive cache and run from the repository root.

```powershell
$out = 'D:\lastbook-builds\pilot-hu'
$cache = 'D:\lastbook-builds\regions\hu'
$env:TEMP = $env:TMP = $env:TMPDIR = $env:SQLITE_TMPDIR = $out
$env:PYTHONIOENCODING = 'ascii:strict'
$env:PYTHONPATH = "$cache\libs"
$env:PROJ_NETWORK = 'OFF'
python -B tools/build_pilot_hu.py --out $out --pbf "$cache\hungary.osm.pbf" --boundaries "$cache\national\AU.zip"
python -B -m unittest app.tests.test_build_pilot_hu app.tests.test_test_list
```

Elsewhere, install `osmium==4.4.0` and `pyproj==3.8.0` in your build environment, omit the cache
`PYTHONPATH` and point the two input options at the files below. The Lechner input can also be the
unchanged GeoJSON member. The builder checks lengths and SHA-256 before using the data. A changed
release or an expired daily snapshot needs a fresh review and new pins.

| Source retrieved 28 December 2026 | Bytes | SHA-256 |
|---|---:|---|
| [Geofabrik Hungary](https://download.geofabrik.de/europe/hungary/hungary-261227.osm.pbf) through 2026-12-27T21:21:36Z | 334,080,399 | `958fc745c5653068ce12215d2992cff653dc6c427f7504e53161031bf0fcfe5e` |
| [Administrative Units 2025 GeoJSON ZIP](https://inspire.lechnerkozpont.hu/inspire/atom/data/AdministrativeUnits2025.geojson.zip) | 8,025,146 | `411a2cabd8503b91dd2ef43d11421e09186ac883be650622e76784c006f21d82` |
| Its only member, `AU.AdministrativeUnits.2025.geojson` | 30,276,644 | `a4ce979ceed2d47b1924b64f5f955a0e2daa1b4f0016f88337c0f356530c8086` |

Rechecked all three hashes on 29 December 2026. The [Lechner feed](https://inspire.lechnerkozpont.hu/inspire/atom/DS_AdministrativeUnits2025.xml)
reports 106,549 bytes for the ZIP. The table gives the measured lengths. The [catalogue](https://inspire.lechnerkozpont.hu/geonetwork/srv/eng/csw?service=CSW&request=GetRecordById&version=2.0.2&outputSchema=http://www.isotc211.org/2005/gmd&elementSetName=full&id=au2025_md_0feb6e36-9642-40ba-9c73-33e98d2cb42f)
mentions both 15 m and 25 m. Treat these generalised polygons as a reproducible point filter.
Border decisions can differ from finer boundaries or another year's survey.

## Which points count

The [regional reader](../tools/build_places_region.py) supplies named places and classified help
points from nodes, closed ways and multipolygons. An area counts at the centroid of its largest
outer ring. Unnamed help points can qualify. Transport shelters stay out, and ambulance stations and
water tanks retain their own classes. See the [tag rules](MAPS.md#building-the-place-finder-for-a-region-outside-the-us).

The builder selects the national feature `inspireid=HU.AU.BR.1` and the 20 features with
`gml_id=HU.AU.CY.County` by `namn`. It transforms every vertex from HD72/EOV (EPSG:23700) to
longitude and latitude (EPSG:4326, always XY, HD72 to WGS 84 (4)). Bounding boxes and latitude bands narrow
the search. A Python ray-crossing test uses all rings. The interior of Budapest (`HU-BU`) lies in the hole
in Pest (`HU-PE`). Points on the national edge count, and a shared edge goes to the first county
code in the table. The capital comes before Pest. No padding or rectangular cut decides membership.

## Measured coverage

Two complete runs on 29 December 2026 took 47.37 s and 57.20 s. All ten files in the local
bundle had identical sizes and SHA-256 hashes across the two runs. A control run without the
OSM tag prefilter produced the same input counts, exclusions and county totals.

| Rows | Offered | Duplicate keys | Outside Hungary | Stored |
|---|---:|---:|---:|---:|
| Places | 20,356 | 1 | 734 | 19,621 |
| Help points | 43,679 | 12 | 131 | 43,536 |

Counts use the regional reader's keys (name, kind and coordinates for places, class, name and
coordinates for help points). Duplicate keys are removed before the polygon test. Distinct
coordinates can represent the same site. The help points span 21 classes including 345 hospitals,
2,304 pharmacies, 632 police stations, 361 fire stations and 183 ambulance stations.

After unpacking through Setup, all 63,157 points passed the national test and intersected
exactly one county-level unit. Each example below appeared at its expected location in search
and on a zoom-11 vector tile from [server.py](../server.py).

| Code | County or capital | Example | Places | Help points |
|---|---|---|---:|---:|
| HU-BA | Baranya | Pécs | 1,041 | 1,680 |
| HU-BE | Békés | Békéscsaba | 381 | 1,762 |
| HU-BK | Bács-Kiskun | Kecskemét | 654 | 2,272 |
| HU-BU | Budapest (capital) | Budapest | 424 | 6,126 |
| HU-BZ | Borsod-Abaúj-Zemplén | Miskolc | 1,864 | 3,701 |
| HU-CS | Csongrád-Csanád | Szeged | 490 | 1,930 |
| HU-FE | Fejér | Székesfehérvár | 1,485 | 1,698 |
| HU-GS | Győr-Moson-Sopron | Győr | 898 | 2,141 |
| HU-HB | Hajdú-Bihar | Debrecen | 616 | 2,173 |
| HU-HE | Heves | Eger | 1,029 | 1,403 |
| HU-JN | Jász-Nagykun-Szolnok | Szolnok | 311 | 1,353 |
| HU-KE | Komárom-Esztergom | Tatabánya | 1,294 | 1,145 |
| HU-NO | Nógrád | Salgótarján | 582 | 1,287 |
| HU-PE | Pest | Érd | 2,688 | 5,222 |
| HU-SO | Somogy | Kaposvár | 1,190 | 1,629 |
| HU-SZ | Szabolcs-Szatmár-Bereg | Nyíregyháza | 863 | 2,217 |
| HU-TO | Tolna | Szekszárd | 420 | 1,122 |
| HU-VA | Vas | Szombathely | 917 | 1,387 |
| HU-VE | Veszprém | Veszprém | 1,544 | 2,072 |
| HU-ZA | Zala | Zalaegerszeg | 930 | 1,216 |

Bratislava, Košice, Oradea, Arad, Subotica, Osijek, Graz, Wien and Uzhhorod had zero exact
matches among the reader's place candidates, the stored places, the help points and the API
results. These nine names account for none of the measured exclusions. The prefix `Arad`
found Aradványpuszta in Hungary. The offline fixture also supplies all nine names as points
outside a synthetic border but inside its bounding box to exercise the exclusion itself.

## File sizes and integrity

| File | Bytes | SHA-256 |
|---|---:|---|
| `places.sqlite` | 2,428,928 | `2e072906f30ee3da57f976797d018cfb5b4aee6e369f2878627224d1ad0ecbc5` |
| `national.sqlite` | 6,262,784 | `f3e07f3dbeee2bee0576275b5752c60a08c1e3835ca0c17653d1019ee39abf4e` |
| `map.sqlite` | 32,768 | `fc959de686258ffd67a9f9fddf5855ec7b77d9e63131b11ce1eb29e7623eec4a` |
| `map-set.json` | 4,981 | `a3cf2e9675adf3c7aa1b7acaf27923d0342387529174fceb14c2b9d96812d6a8` |
| `Lastbook-Map-HU.zip` | 3,675,855 | `c76df2ff6b9c6b28a66d8a42e9d01d12d7e589f5e477db099b9d8861d1ce47c8` |

All three databases returned `ok` from `PRAGMA integrity_check`. The two principal databases
total 8,691,712 bytes. The national database also indexes the same 19,621 place labels in
`feat` and `feat_idx` for ranking and rendering. The server requires the empty base schema in
`map.sqlite`. With `national-status.json` (58 bytes), `socal-cells.json` (2 bytes) and the
receipt, Setup unpacked 8,729,521 bytes. Each of the six members matched the staged file.

## Offline search results

Loopback `/api/places?q=...` returned the expected Hungarian name for **41 of 42** distinct
queries without a location hint. The 25 displayed spellings (the 20 examples above plus
Siófok, Balatonfűzfő, Gödöllő, Újpest and Bük) all ranked first. The table covers the
17 additional ASCII queries.

| Displayed names | ASCII queries, in the same order | Position of intended name |
|---|---|---|
| Győr, Székesfehérvár, Nyíregyháza, Békéscsaba, Kecskemét | Gyor, Szekesfehervar, Nyiregyhaza, Bekescsaba, Kecskemet | First for each |
| Tatabánya, Salgótarján, Kaposvár, Szekszárd, Veszprém | Tatabanya, Salgotarjan, Kaposvar, Szekszard, Veszprem | First for each |
| Pécs | Pecs | Second, after Pecsenyésző |
| Érd | Erd | Absent from the first 20 |
| Siófok, Balatonfűzfő, Gödöllő, Újpest | Siofok, Balatonfuzfo, Godollo, Ujpest | First for each |
| Bük | Buk | Seventh |

The FTS5 `unicode61` index folded all nine accented vowels, including `ő` and `ű`. For `Erd`,
`Pecs` and `Buk`, the target came first in the database query. The server then promotes literal
prefixes before limiting the response. Use `Érd` for that search. Budapest returned two city
points at distinct coordinates, both in the capital. The standalone preview lacks a library
pack, so the existing server reports `onMap: false` for these matches even when the tile
contains the label. The Budapest tile `/api/map/tile/11/1132/716` contained both labels, and
`/api/map/near?lat=47.497&lon=19.04&cls=pharmacy` returned five pharmacies. The existing
`/api/map/info` dataset description still mentions the US gazetteers. Its `meta` field and the
map receipt identify the actual Hungarian sources.

## Preview and safe rebuilds

The local `build/` directory holds `data/`, `Lastbook-Map-HU.zip` and `catalog-entry.json`.
The entry describes the local archive only. The ZIP contains the five files listed by
`data/map-set.json` plus the receipt. The two empty preview library files stay outside the ZIP.
Preview a copy so the server can write its index, logs and tile cache without changing the build.
Choose a fresh destination each time.

```powershell
$preview = Join-Path $out 'desktop-preview'
if (Test-Path -LiteralPath $preview) { throw 'Choose an unused preview folder' }
Copy-Item -LiteralPath "$out\build\data" -Destination $preview -Recurse
Lastbook.exe --data "$preview"
```

Open Map and search for Budapest. From source, run `python -B server.py --no-index --port 8890 --data "$preview"`
and try [Gyor](http://127.0.0.1:8890/api/places?q=Gyor). Close the server before replacing the copy.

The builder checks the live tree before extraction and again before publication. It refuses extra
files or directories, links, edited preview library files and mismatches with the receipt, archive
or local entry. It checks the staged databases and all ZIP members before renaming `build/` to
`build.old/` and `build.new/` to `build/`. A failed final rename rolls back the first.

- If `build.old/` is the only copy, inspect it and **restore `build.old/` to `build/`** to keep
  the prior map. Preserve any interrupted `build.new/` separately for inspection.
- If cleanup fails after a successful swap, the new map stays live. The command warns on stderr
  and reports `retained_old` and `cleanup_error`. Check both copies, then move the backup aside
  after verification. A leftover staging directory or backup blocks the next build.

## Credits and follow-up sources

**© OpenStreetMap contributors (ODbL 1.0)** via [Geofabrik](https://download.geofabrik.de/europe/hungary.html).
Keep [the map credit](https://www.openstreetmap.org/copyright) and [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)
with the data. Public use of a derivative database requires share-alike and machine-readable access
to it or the complete changes. See the [OSMF attribution guidelines](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines)
and [Geofabrik terms](https://www.geofabrik.de/en/data/download.html).

**Lechner Knowledge Center (CC BY 4.0)**. Based on geospatial data provided by Lechner Knowledge
Center, modified by Lastbook (hello@lastbook.org). Licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Changes include boundary selection, reprojection, point filtering and county tallies. The receipt and
SQLite metadata retain both credits. Dataset and licence pages checked 29 December 2026.

Only the first Lechner distribution below was used. Keep the licence link, source, supplied
notices and a description of changes with each future layer, and recheck terms for its edition.

| Lechner INSPIRE distribution | Attribution and scope |
|---|---|
| [Administrative Units 2025](https://inspire.lechnerkozpont.hu/inspire/atom/DS_AdministrativeUnits2025.xml) | CC BY 4.0. Use the derived credit above for the national and county selection. |
| [Geographical Names 2026](https://inspire.lechnerkozpont.hu/inspire/atom/DS_GeographicalNames2026.xml) | CC BY 4.0. Credit © Lechner Knowledge Center and identify the modifier and contact for derivatives. Separate from the paid FNT1 product. |
| [Elevation DEM25](https://inspire.lechnerkozpont.hu/inspire/atom/DS_DEM25.xml) | CC BY 4.0. Credit Lechner Knowledge Center for the 25 m terrain grid. The 5 m product has separate terms. |
| [NGMHu hydrography](https://inspire.lechnerkozpont.hu/inspire/atom/DS_Hydrog.xml) | Creative Commons Attribution 4.0 International (CC BY 4.0). Source: Lechner Knowledge Center Nonprofit Ltd. Keep lake polygons, watercourse lines and areas distinct. |
| [Buildings 2D](https://inspire.lechnerkozpont.hu/inspire/atom/DS_Buildings.xml) | Data Source: © Lechner Knowledge Center. Licensed under CC BY 4.0. The sample covers Mesterszállás only. |

## Why there is no address index

A [single-line address](https://www.ksh.hu/elerhetoseg) can start with the four-digit postcode.
[Mailing addresses](https://www.posta.hu/ugyfelszolgalat/helyes_cimzes) can put it last.
In this checkout, [the parser](../engine/address_search.py) treats `1055` as the house number
in `1055 Budapest, Kossuth Lajos tér 1-3.` and takes `1037` as the house number in
`Budapest, Virág tér 3. IV. 61, 1037`. Both postcode fields stay empty. A future Hungarian
index needs the same accent folding in its reader and writer, four-digit postcodes as text,
street types, ranges and slash suffixes, and separate floor and door fields. This pilot changes
neither address parsing nor existing indexes.
