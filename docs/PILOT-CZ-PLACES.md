# Czechia places and help points

**One national pair of databases takes 13,869,056 bytes (13.23 MiB)** for 59,672 places and
36,600 help points. These two layers alone give little reason to split Czechia into 14 downloads.
Measure the heavier layers before deciding how to distribute a detailed map.

This is a local pilot of the [Czech proposal](REGIONS-CZ.md). There are no roads, street tiles,
terrain, water or crop layers, building footprints, AED layer, addresses or dual-house-number
reader. It adds no Setup download or public catalogue entry.

| File in `derived/geo/` | Rows | Bytes | SHA-256 |
|---|---:|---:|---|
| `places.sqlite` with FTS5 | 59,672 | 10,186,752 | `07825ce438b7f47686fb104053645416c32dc5738e6baf2b80158ba7120ae3bf` |
| `national.sqlite` help points | 36,600 | 3,682,304 | `4102e393e55e6b653b7e3a46d01f3da01d62f283becb6d1e659cdf728f2c5576` |

## What the boundary changes

The [earlier rectangle](REGIONS-CZ.md#suggested-first-pilot-build) gave 61,054 places and 37,277 help
points. The pilot uses the [regional extractor](../tools/build_places_region.py) on the whole
PBF. It tests each node or representative area centre against all 16 polygon parts of
the 14 *kraje* in longitude, latitude order. The full rings preserve holes, including Prague
inside Central Bohemia, and both small detached parts. A point on a border counts once, under
the first covering ISO code in sorted order. For an area, only the representative point is tested.
The builder retains unnamed help points and removes exact duplicates using the regional tool's keys.

These are row counts from the finished SQLite tables. One settlement or facility can have
multiple mapped points.

| ISO | Kraj | Places | Help points |
|---|---|---:|---:|
| CZ-10 | Hlavní město Praha | 365 | 3,575 |
| CZ-20 | Středočeský kraj | 6,660 | 4,571 |
| CZ-31 | Jihočeský kraj | 14,686 | 3,207 |
| CZ-32 | Plzeňský kraj | 4,343 | 2,550 |
| CZ-41 | Karlovarský kraj | 1,231 | 1,058 |
| CZ-42 | Ústecký kraj | 2,691 | 1,927 |
| CZ-51 | Liberecký kraj | 2,372 | 1,558 |
| CZ-52 | Královéhradecký kraj | 5,108 | 2,380 |
| CZ-53 | Pardubický kraj | 4,184 | 2,158 |
| CZ-63 | Kraj Vysočina | 3,003 | 2,215 |
| CZ-64 | Jihomoravský kraj | 5,412 | 4,257 |
| CZ-71 | Olomoucký kraj | 3,205 | 2,316 |
| CZ-72 | Zlínský kraj | 2,962 | 1,866 |
| CZ-80 | Moravskoslezský kraj | 3,450 | 2,962 |
| **CZ** | **Česko** | **59,672** | **36,600** |

The polygons excluded 1,382 of 61,054 place candidates and 677 of 37,284 help-point candidates.
The unique index removed seven duplicate help points. Of the retained help points, 14,582 have no name.
South Bohemia has the most places, with 11,404 of its 14,686 rows tagged `locality`.
The help points include 2,549 pharmacies, 301 hospitals and 1,099 shelters. A map tag gives no
assurance of opening hours, safety or emergency access.

A separate Shapely 2.1.2 check against the same geometries agreed on all 98,338 candidate
assignments, including rejections. It assigned **every stored point to exactly one region**
and reproduced all 14 counts for each table. Dresden, Passau, Linz,
Wien, Katowice and Bratislava were outside the polygons. None was an exact name in either table,
and all six returned empty results on `/api/places`. Some are outside even the extract envelope.
The polygon test and the rows it removes are stronger evidence than those six searches alone.

## Czech name coverage

All 13 distinct regional seats ranked first with their Czech spellings on the local server.
Praha, Brno, Ostrava, Plzeň, Liberec, Olomouc, České Budějovice, Hradec Králové, Ústí nad Labem,
Pardubice, Zlín, Jihlava and Karlovy Vary were checked. [Central Bohemia's office](https://csu.gov.cz/stc/charakteristika_kraje)
is in Prague. Praha counts only in CZ-10. Kladno ranked first and confirmed coverage inside CZ-20.

The place index uses SQLite FTS5 `unicode61`. Of 36,981 distinct display names, **28,259** (43,318 rows)
contained one or more of `á č ď é ě í ň ó ř š ť ú ů ý ž` or their capitals. For each, the audit compared
the set of row ids from a quoted `name:` phrase in `place_fts` with that from the same phrase using
`a c d e e i n o r s t u u y z`. Every pair returned identical sets including the original rows. The
28,259 names fold to 27,970 distinct spellings, so a folded match alone cannot identify a place.

All 46 positive loopback queries returned the target among the results, including `Ceske Budejovice`,
`Usti nad Labem`, `Hradec Kralove`, `Zdar nad Sazavou` and the village Lidice. The server ranks prefix
matches differently from a phrase search. `Plzen` and `Zlin` returned Plzeň and Zlín third, behind
results starting with the unaccented text. This checks searchability of supplied names. It does
not measure completeness against an official register. The extractor retains one alternate name
in the detail line and does not index all `name:cs` and `name:pl` variants.

## Inputs and credits

The two files were retrieved on 28 December 2026 and rechecked by byte count and SHA-256 on
29 December against the [proposal](regions-cz-proposed.json). Keep the dated files. A new
`latest` extract or simplified boundary will fail verification.

| Input | Bytes | SHA-256 |
|---|---:|---|
| [Geofabrik Czech Republic PBF][pbf], OSM through 2026-12-27 21:21:36 UTC | 957,393,627 | `416713792f0541f0ee0a9ec688f146a0cd664b81a679c1873eac5011e4c9b636` |
| [Full geoBoundaries CZE ADM1 GeoJSON][boundary], 2021 boundaries built 2026-11-02 | 17,203,601 | `a18d9c300d6c27de9f09d8ad897581c6ad9cf59a9e8f422e3c861b7db421ccf4` |

- [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright) ([ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)),
  via [Geofabrik](https://download.geofabrik.de/europe/czech-republic.html). Preserve notices and
  licence links. Public use of a derivative database requires offering the database or qualifying
  changes in machine-readable form under the ODbL.
- geoBoundaries (<https://www.geoboundaries.org/>) · ČÚZK, 2021 ·
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · point clipping and regional counts by Lastbook.
  The [gbOpen record](https://www.geoboundaries.org/api/current/gbOpen/CZE/ADM1/) identifies
  `CZE-ADM1-73172107`. No boundary geometry is shipped in either database.

Both SQLite `build_meta` tables, the national `meta` table, `map-set.json` and `build.json` carry the
credits and source information. A public release would also need visible credits in the app.

[pbf]: https://download.geofabrik.de/europe/czech-republic/czech-republic-261227.osm.pbf
[boundary]: https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/CZE/ADM1/geoBoundaries-CZE-ADM1.geojson

## Rebuild and preview on Windows

Use Python 3.11+ with SQLite FTS5 and R*Tree. Save the two pinned inputs as `cz.osm.pbf` and
`adm.geojson` in the source directory. The command below reuses the verified proposal cache
read-only. If using a fresh download, set `$src` to the directory containing those files.
Run from the repository root in PowerShell. The measured rebuild with Python 3.13.13, SQLite
3.50.4 and pyosmium 4.4.0 took 85.16 seconds, including verification and replacement.

```powershell
$root = 'D:\lastbook-builds\pilot-cz'
$src = 'D:\lastbook-builds\regions\cz'
New-Item -ItemType Directory -Force "$root\tmp" | Out-Null
$env:TMP = $env:TEMP = $env:TMPDIR = $env:SQLITE_TMPDIR = "$root\tmp"
$env:PYTHONPATH = "$root\libs"
$env:PIP_CACHE_DIR = "$root\pip-cache"
$env:PYTHONIOENCODING = 'ascii:strict'
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B -m pip install --target "$root\libs" osmium==4.4.0
python -B tools/build_pilot_cz.py --root $root --pbf "$src\cz.osm.pbf" --boundary "$src\adm.geojson"
python -B -m unittest app.tests.test_build_pilot_cz app.tests.test_test_list
```

The builder runs offline. It checks both source pins, stages the two databases, receipts and
empty library under `build.new`, then verifies integrity, searches, region assignments and hashes.
It inspects the existing `build` before extraction and again before replacement. Unexpected entries,
links, a changed library or changed database stop replacement. The previous directory moves to
`build.old` and is restored if the second rename fails. A cleanup warning with `retained_old` and
`cleanup_error` means the new `build` is live; verify `build` before moving `build.old` aside or
removing it. If an interrupted swap leaves only `build.old` with no live `build`, the builder refuses
and leaves `build.old` untouched because it may be the only intact previous result: inspect `build.old`
and restore it to `build` to preserve the previous result, or intentionally discard it only after
verification before retrying. Inspect any leftover `build.new` and move it aside or remove it before
retrying.

Use a fresh **copy** for the server or desktop because opening a library can add indexes and logs.
Choose one launch command at a time.

```powershell
$demo = Join-Path $root ("demo-" + [guid]::NewGuid())
Copy-Item -LiteralPath "$root\build" -Destination $demo -Recurse
python -B server.py --no-index --data $demo
# Or with the packaged application
Lastbook.exe --data $demo
```

With the server running, try [Plzen](http://127.0.0.1:8890/api/places?q=Plzen) and
[nearby pharmacies](http://127.0.0.1:8890/api/map/near?lat=50.08&lon=14.42&cls=pharmacy).
The preview has no street tiles. Do not copy its `national.sqlite` over a working map.

## Credits for possible later layers

The linked metadata and [ČÚZK spatial data terms](https://cuzk.gov.cz/Predpisy/Podminky-poskytovani-prostor-dat-a-sitovych-sluzeb/Podminky-poskytovani-prostorovych-dat-CUZK.aspx)
were opened on 29 December 2026. All four layers have records specifying [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The required source line on printouts and views of downloaded data is **`ČÚZK, [rok]`**. Replace
`[rok]` with the year the data represent. The organisation responsible for a product can differ from
the name in that line. ZÚ is *Zeměměřický úřad*, the Land Survey Office.

| Possible layer and metadata opened | Responsible office | Source line for the indicated data |
|---|---|---|
| RÚIAN [addresses][adr], [hierarchy][hie] and [VFR][vfr] | Český úřad zeměměřický a katastrální (ČÚZK) | `ČÚZK, 2026` for the 30 November 2026 snapshots |
| [ZABAGED® – Polohopis][zab] for topography | ZÚ | `ČÚZK, 2026` for the product updated 8 December 2026 |
| [ZABAGED® – Výškopis, DMR 5G][dmr] for terrain | ZÚ | `ČÚZK, [rok]` for each tile's data year. Use `ČÚZK, 2026` only for 2026 data. The product update of 1 June 2026 does not date every tile. |
| [Geonames][names] for Czech geographic names | ZÚ | `ČÚZK, 2026` for the product updated 2 December 2026 |

Carry the dataset metadata, source, terms and licence links, retained notices and a description of
changes such as reprojection. Check the vintage again when pinning a specific download. The
[ZÚ policy, §§1–2](https://geoportal.cuzk.gov.cz/Dokumenty/Podminky.pdf) covers open products and
exceptions for protected infrastructure. Under the [network terms](https://cuzk.gov.cz/Predpisy/Podminky-poskytovani-prostor-dat-a-sitovych-sluzeb/Podminky-poskytovani-sitovych-sluzeb-CUZK.aspx),
`ČÚZK – on-line` applies to embedding a viewing service. This pilot uses no such service.

[adr]: https://geoportal.cuzk.gov.cz/SDIProCSW/service.svc/get?REQUEST=GetRecordById&SERVICE=CSW&VERSION=2.0.2&OUTPUTSCHEMA=http://www.isotc211.org/2005/gmd&ELEMENTSETNAME=full&Id=CZ-00025712-CUZK_SERIES-MD_RUIAN-CSV-ADR-ST
[hie]: https://geoportal.cuzk.gov.cz/SDIProCSW/service.svc/get?REQUEST=GetRecordById&SERVICE=CSW&VERSION=2.0.2&OUTPUTSCHEMA=http://www.isotc211.org/2005/gmd&ELEMENTSETNAME=full&Id=CZ-00025712-CUZK_SERIES-MD_RUIAN-CSV-HIE-ST
[vfr]: https://geoportal.cuzk.gov.cz/SDIProCSW/service.svc/get?REQUEST=GetRecordById&SERVICE=CSW&VERSION=2.0.2&OUTPUTSCHEMA=http://www.isotc211.org/2005/gmd&ELEMENTSETNAME=full&Id=CZ-00025712-CUZK_SERIES-MD_RUIAN-S-K-U
[zab]: https://geoportal.cuzk.gov.cz/Default.aspx?lng=CZ&mapid=8&menu=241&metadataID=CZ-CUZK-ZABAGED-VP&mode=TextMeta&side=zabaged
[dmr]: https://geoportal.cuzk.gov.cz/Default.aspx?metadataID=CZ-CUZK-DMR5G-ETRS89-V&mode=TextMeta&side=vyskopis
[names]: https://geoportal.cuzk.gov.cz/Default.aspx?menu=261&metadataID=CZ-CUZK-GEONAMES-V&mode=TextMeta&side=Geonames
