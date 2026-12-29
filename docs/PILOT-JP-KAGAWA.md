# Kagawa (JP-37) places and help points

[The pilot builder](../tools/build_pilot_jp_kagawa.py) cuts the Shikoku extract to 香川県 using the
[Japan proposal](REGIONS-JP.md). It found **1,344 places and 2,723 ordinary help points**.
The local preview shows place labels and service pins. It has no streets, terrain, water, crops, buildings,
aerial imagery, addresses, AED layer, routing, live status or official evacuation records. Nothing is listed in Setup.

## What a shelter means here

The 16 `shelter` rows in `national.sqlite` describe ordinary OSM shelters or huts. An `amenity=shelter` tag
does **not** establish an official Japanese municipal disaster evacuation designation.
The [two municipal registers published through GSI](https://www.gsi.go.jp/bousaichiri/hinanbasho.html)
are both excluded.

- **指定緊急避難場所** are places for immediate emergency evacuation. Preserve eight independent hazard
  flags for flood, landslide or debris flow, storm surge, earthquake, tsunami, large fire, inland flooding
  and volcanic phenomena. A blank flag gives no designation for that hazard.
- **指定避難所** are temporary-stay shelters. Eligibility, municipal conditions and notes matter.
  A school can have separate IDs and roles in both lists. Never sum the registers as distinct facilities
  or collapse overlapping records into a single pin.

[GSI's cautions](https://www.gsi.go.jp/bousaichiri/hinanbasho-menseki.html) apply to anyone using those records.
Municipal data may be incomplete or stale. Designations can change at any time and offline copies age.
Always confirm current details with the municipality. Never infer that a site is open or safe for another
hazard. Pass these cautions on and preserve `ご利用上の注意.txt` alongside any translations.
The pilot carries this distinction in its metadata and receipt.

## Reproduce the build

| Input, retrieved 28 December 2026 UTC | Bytes | SHA-256 |
|---|---:|---|
| [shikoku-261227.osm.pbf](https://download.geofabrik.de/asia/japan/shikoku/shikoku-261227.osm.pbf) | 93,630,968 | `77e17daa7cfae679b4039a9a380349264bcf10ec799fa480ac9d4dc95eb90cf1` |
| [N03-20260101_GML.zip](https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2026/N03-20260101_GML.zip) | 803,201,348 | `1f714fca019e22e6f84012dba420384fc7b49c6ad8bd0a867ab1cfb593a78477` |
| `N03-20260101_prefecture.geojson` inside that ZIP | 520,253,662 | `ec0ce93b4adf3f4bc0158bc4bae08fc0f84b85e71e4233764a9225d769c5e93a` |

Keep the dated files. Daily mirrors can rotate. The builder reads local copies, checks lengths and SHA-256,
and never fetches a replacement. Pass the original nationwide ZIP or the exact extracted member to
`--boundary`. In ZIP mode it verifies the archive and streams the unique named member through a second
digest without extracting to disk. A prefecture-only file or a reserialised GeoJSON will fail verification.

From the repository root in PowerShell, using the existing read-only cache and a separate output directory
on D: (Python 3.11+ with SQLite FTS5 and R*Tree, tested with Python 3.13.13 and SQLite 3.50.4).

```powershell
$pilot = 'D:\lastbook-builds\pilot-jp'
$source = 'D:\lastbook-builds\regions\jp'
New-Item -ItemType Directory -Force -Path $pilot | Out-Null
$env:TMP = $env:TEMP = $env:TMPDIR = $pilot
$env:PYTHONIOENCODING = 'ascii:strict'
$env:PYTHONPATH = "$pilot\packages"
# Once, if osmium is missing
python -B -m pip install --no-cache-dir --disable-pip-version-check --target "$pilot\packages" --only-binary=:all: osmium==4.4.0
python -B tools/build_pilot_jp_kagawa.py build --out $pilot --pbf "$source\shikoku-261227.osm.pbf" --boundary "$source\N03-20260101_GML.zip"
python -B tools/build_pilot_jp_kagawa.py check --out $pilot
python -B -m unittest app.tests.test_build_pilot_jp_kagawa app.tests.test_test_list
```

The tests use small local fixtures. Only the XML extraction test needs osmium.
The places and help points come from the same `Extract` logic and classes as
[build_places_region.py](../tools/build_places_region.py). Nodes use their own positions.
For closed ways and multipolygons the test point is the centroid of the largest outer ring.
The builder deduplicates by name, kind or service class, and exact coordinates.

### How the cut works

The first filter is west, south, east, north `133.29, 33.86, 134.60, 34.72`.
N03 supplies longitude then latitude in JGD2011 (EPSG:6668). The pilot compares the supplied degree
coordinates directly. It checks both `N03_001 = 香川県` and the `37` prefix of `N03_007`.
All **721 outer polygons** must load, including the small detached components.
Pure Python groups edges by latitude, checks each candidate polygon's bounding box and counts ray crossings.
Hole interiors are out. Polygon edges, including hole rims, count as covered. Kagawa takes priority
on a shared edge. Other prefectures only identify rejected points for the audit.

| Unique candidate points | Places | Help points |
|---|---:|---:|
| Inside the padded box | 3,022 | 4,841 |
| Kept in Kagawa | 1,344 | 2,723 |
| Excluded in Tokushima | 1,397 | 1,787 |
| Excluded in Ehime | 231 | 308 |
| Excluded in Okayama | 5 | 0 |
| Outside all N03 polygons | 45 | 23 |

The 68 unmatched points include 男木漁港, 男木港, 観音寺港 and 大井公衆便所.
Coastal labels and centroids can fall offshore. The count alone cannot explain each discrepancy.
`build/build.json` records counts and five examples per layer with coordinates. No point snaps to land.

### Output and preview

The 29 December 2026 Windows run took 124.85 s and a rebuild took 122.16 s.
All nine files matched byte for byte between runs. SQLite and compression library versions can affect
file hashes. Compare the rows and clipping counts too.

| File | Bytes | SHA-256 |
|---|---:|---|
| `build.json` | 6,066 | `9cce77564b86a7b91b2323e8cb8df8c2cbb931e11faacbbd0ebfe19b6702c433` |
| `Lastbook-Map-JP-37.zip` | 279,014 | `5d1bd48b967b4aafee180c97f19a2e99bd0524f14117cf80a152fb2c595827fa` |
| `map-set.json` | 5,575 | `36a634716ffaa27463b1fe675d5d6e4442511f3bf5c0de8680c4266ae1b70f0b` |
| `map.sqlite` | 32,768 | `f5caf151b38e1805af6d3c05b660b73cbc709b8c575fb3a2404663446a8e4072` |
| `national-status.json` | 57 | `e11a4b633a6b66fff4e6caeee95060193e1867cb2e1e17cc17a1c1b060a4960b` |
| `national.sqlite` | 536,576 | `83fea742688b0d053e554cb8e8d3b9afa06089c6e4d43ade192c99a85f2bbb2d` |
| `places.sqlite` | 393,216 | `45370dc95cb83f0a93af7d54bb9f117e972098d1d55d10cc9a7a5361216bad8f` |
| `socal-cells.json` | 2 | `4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945` |
| `catalog.json` | 3 | `37517e5f3dc66819f61f5a7bb8ace1921282415f10551d2defa5c3eb0985b570` |

The ZIP contains `map-set.json` and the five files in `derived/geo/` (968,194 bytes unpacked).
The 1,344 `place` rows also supply 1,344 point labels in `national.sqlite`. The unmodified reader
uses its spatial index for tiles and ranking exact island matches. It needs `map.sqlite` to open tiles,
so that file contains the empty base schema. Only the local preview has an empty library catalog.
The local receipt records the ZIP as unavailable for download. There is no change to the Setup catalog.

Use a separate copy for the reader, which may write caches. These commands create a fresh preview
and start a loopback server. Stop it with Ctrl+C before using the desktop command.

```powershell
$preview = Join-Path $pilot ("preview-" + [guid]::NewGuid())
Copy-Item -LiteralPath "$pilot\build\data" -Destination $preview -Recurse
python -B server.py --no-index --data $preview --port 8890
& "$env:LOCALAPPDATA\Programs\Lastbook\Lastbook.exe" --data $preview
```

Open Map and search for `高松市` or `小豆島`. The application still has US-specific defaults.
This standalone folder has no `pack.json`, so the reader can return `onMap: false` for Japanese
results even when the tile contains the label.

Rebuilds stage under `build.new/`. They check SQLite integrity, metadata, rows, the ZIP's member
list and contents, and inspect the live tree before the build and just before publication. Extra files,
directories, links and changes to the empty library block replacement. The previous directory moves
to `build.old/` and returns if publishing the new one fails. If **only** `build.old/` remains, inspect
and restore `build.old/` to `build/` to preserve the previous build. Inspect leftover staging separately.
If both directories remain after a cleanup warning, the new build is live. Check the receipt's
`retained_old` and `cleanup_error`, verify the new build and inspect the backup before removing it.

## What the reader found

Both runs used unmodified `server.py` at `2ec41fb` on loopback. For the baseline, the unchanged
`build_places_region.Extract('Kagawa', BOX)` supplied the names and detail text. Both indexes used
the same polygon cut, ranks and reader schemas. The pilot keeps that first alternate name, then
adds distinct, nonempty OSM values from the six alias keys below to the indexed `detail`.
It never generates readings or converts between kana scripts.

### Tags present in the PBF

IDs beginning with n are nodes and r are relations. A dash means the tag was absent.
The city labels use OSM's spelling, including `Kan-onji` for Kan'onji.

| OSM ID | `name` | `name:ja` | `name:ja-Hira` | `name:ja-Kana` | `name:ja_rm` | `name:ja-Latn` | `name:en` |
|---|---|---|---|---|---|---|---|
| n574804765 | 高松市 | 高松市 | たかまつし | — | — | Takamatsu-shi | Takamatsu |
| n1012320257 | 丸亀市 | 丸亀市 | まるがめし | — | — | Marugame-shi | Marugame |
| n1012320253 | 坂出市 | 坂出市 | さかいでし | — | — | Sakaide-shi | Sakaide |
| n691563041 | 善通寺市 | 善通寺市 | ぜんつうじし | — | — | Zentsūji-shi | Zentsuji |
| n6363182680 | 観音寺市 | 観音寺市 | かんおんじし | — | — | Kanonji-shi | Kan-onji |
| n1012320229 | さぬき市 | さぬき市 | さぬきし | — | — | Sanuki-shi | Sanuki |
| r4671549 | 小豆島 | 小豆島 | しょうどしま | — | Shōdoshima | — | Shodoshima |
| r2950944 | 直島 | 直島 | なおしま | — | — | Nao-shima | Naoshima |
| r2950945 | 豊島 | 豊島 | — | — | — | — | Teshima |
| n574787680 | 小豆島町 | 小豆島町 | しょうどしまちょう | — | — | Shōdoshima-chō | Shodoshima |
| n892741319 | 直島町 | 直島町 | なおしまちょう | — | — | Naoshima-chō | Naoshima |
| n1012320203 and r3795064 | 香川県 | 香川県 | かがわけん | — | — | Kagawa-ken | Kagawa Prefecture |

The original extractor takes Chinese before English. For 高松市 its `name:zh` equals `name`,
so the original detail is just `Kagawa (OpenStreetMap)`. The city has no indexed English reading there.
The two 香川県 objects have `place=province`, a class the extractor omits.

Of the 1,344 kept OSM objects, 1,126 carried `name:ja`, 1,085 `name:ja-Hira`, zero `name:ja-Kana`,
three `name:ja_rm`, 577 `name:ja-Latn` and 1,076 `name:en`. The two indexes agree on all names,
classes, coordinates, ranks and sources. The aliases changed 1,088 detail strings.

### Search counts

SQL counts all rows matching the FTS5 prefix expression `"query"*` in `place_fts`.
API counts are the number of results from `GET /api/places?q=…` without `near`. The API ranks,
deduplicates nearby same-name points and returns up to 20 results here. For example, it collapses
the two 丸亀町 points. The pilot queries ran against the ZIP unpacked by `engine.setup.install.unpack`.

| Query | Baseline SQL / API | Pilot SQL / API | First pilot API result |
|---|---:|---:|---|
| `高松` | 3 / 3 | 3 / 3 | 高松市 |
| `高松市` | 1 / 1 | 1 / 1 | 高松市 |
| `小豆島` | 2 / 2 | 2 / 2 | 小豆島 |
| `丸亀` | 4 / 3 | 4 / 3 | 丸亀市 |
| `丸亀市` | 1 / 1 | 1 / 1 | 丸亀市 |
| `直島` | 2 / 2 | 2 / 2 | 直島 |
| `坂出` | 2 / 2 | 2 / 2 | 坂出市 |
| `善通寺` | 9 / 9 | 9 / 9 | 善通寺市 |
| `観音寺` | 2 / 2 | 2 / 2 | 観音寺市 |
| `豊島` | 4 / 4 | 4 / 4 | 豊島 |
| `たかまつ` | 0 / 0 | 2 / 2 | 高松市 |
| `タカマツ` | 0 / 0 | 0 / 0 | No match |
| `しょうどしま` | 0 / 0 | 2 / 2 | 小豆島町 |
| `まるがめ` | 0 / 0 | 3 / 2 | 丸亀市 |
| `なおしま` | 0 / 0 | 2 / 2 | 直島町 |
| `Takamatsu` | 0 / 0 | 2 / 2 | 高松市 |
| `Shōdoshima` | 1 / 1 | 2 / 2 | 小豆島町 |
| `Shodoshima` | 1 / 1 | 2 / 2 | 小豆島町 |
| `Marugame` | 0 / 0 | 3 / 2 | 丸亀市 |
| `Naoshima` | 1 / 1 | 2 / 2 | 直島町 |
| `Zentsūji` | 8 / 8 | 9 / 9 | 善通寺市 |
| `Zentsuji` | 8 / 8 | 9 / 9 | 善通寺市 |
| `Kagawa` | 1344 / 20 | 1344 / 20 | 東かがわ市 |

The town ranks ahead of the island for the kana and Latin searches for Shōdoshima and Naoshima.
Both return the island second. The eight baseline Zentsūji matches omit the city itself.
Both macron pairs worked with this `unicode61` index, including baseline `Shōdoshima` against
`Shodoshima`. That says little about other spellings. Unspaced text remains a token, so `松市`
does not find 高松市. `タカマツ` still misses. `Kagawa` matches the region text on every row.
Reader changes belong to #724.

### Geographic checks

All six cities and three islands above appeared on their zoom-12 vector tiles. `さぬき市` returned
one SQL and one API row. Near 高松市 (34.3425592, 134.0465338), `/api/map/near` returned 25 rows
and `/api/map/pins` returned 56 sites at zoom 17 within ±0.01° for hospital, clinic, pharmacy,
police, shelter and drinking water.

- Both indexes and APIs missed 徳島市, 四国中央市, 大柄杓島, 高知市, 岡山市, 徳島, 愛媛, 高知,
  岡山, Tokushima, Ehime and Okayama. The first three were actual rejected candidates.
- `Kōchi` returned **one local quarter**, 山本町河内 (n8046453600, 34.0780941, 133.7415912).
  OSM supplies `Yamamoto-cho Kochi` and `Yamamoto-chō Kōchi`. The point lies inside Kagawa.
- The same pin classes returned zero sites within ±0.002° of 若槻クリニック in Tokushima, 松風病院 in Ehime,
  大柄杓島 in Okayama and a Kōchi control point (133.526 E, 33.861 N). This input supplied no qualifying
  Kōchi rows in the box and no Okayama help points. The offline fixture exercises places and help
  points in all four neighbours.

## Sources and attribution

- **© OpenStreetMap contributors (ODbL 1.0)** via [Geofabrik Shikoku](https://download.geofabrik.de/asia/japan/shikoku/),
  data through 27 December 2026. Preserve the [copyright notice](https://www.openstreetmap.org/copyright)
  and [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). For public use, follow the
  [attribution guidelines](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines) and offer
  the derivative database or machine-readable changes under the licence.
- [MLIT KSJ N03-2026](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-2026.html), as of 1 January 2026,
  under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/legalcode.ja) per the
  [KSJ terms](https://nlftp.mlit.go.jp/ksj/other/agreement_01.html). Some lines are provisional.
  In addition to the proposal's box calculation, Lastbook selected OSM points with the prefecture
  polygons. The output contains no boundary geometry.

> 出典：「国土数値情報（行政区域データ）」（国土交通省）（https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-2026.html）（2026年12月28日取得）。「国土数値情報（行政区域データ）」をもとにLastbookが香川県の外接矩形を算出し、行政区域ポリゴンでOSM地点を抽出。CC BY 4.0（https://creativecommons.org/licenses/by/4.0/legalcode.ja）
