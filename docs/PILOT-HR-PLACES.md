# Croatia (HR) places and help points

This local pilot builds **one nationwide place finder and 13,598 help points**. It uses the 20 counties
and the City of Zagreb for clipping and counting. There is no county download or Setup listing.
Keep this preview separate from a real library. Replacing a complete national map with these files
would lose the basemap.

## Reproduce the build

Use Python 3.11 or later with FTS5, R*Tree and the existing map tool dependency
[`osmium`](https://pypi.org/project/osmium/). The measured run used Python 3.13.13, SQLite 3.50.4
and osmium 4.4.0 on Windows. The [builder](../tools/build_pilot_hr.py) works offline. Save the two
downloads below under the names in the command, or pass their actual paths. Both files are read-only
inputs. The builder checks their lengths and SHA-256 digests before extraction.

```powershell
$env:PYTHONIOENCODING = 'ascii:strict'
$env:TEMP = $env:TMP = $env:TMPDIR = 'D:\lastbook-builds\pilot-hr\tmp'
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
python -B tools/build_pilot_hr.py --pbf D:\lastbook-builds\regions\hr\hr.pbf --boundary D:\lastbook-builds\regions\hr\hr.geojson --out D:\lastbook-builds\pilot-hr
python -B -m unittest app.tests.test_build_pilot_hr app.tests.test_test_list
```

The [Geofabrik Croatia extract](https://download.geofabrik.de/europe/croatia.html) and full
[geoBoundaries gbOpen HRV ADM1](https://www.geoboundaries.org/api/current/gbOpen/HRV/ADM1/) were
retrieved on 28 December 2026 and rechecked from the cache on 29 December. Keep the dated files because
the download list rotates. Do not substitute `latest` or the simplified boundary.

| Input | Snapshot | Bytes | SHA-256 |
|---|---|---:|---|
| [croatia-261227.osm.pbf](https://download.geofabrik.de/europe/croatia/croatia-261227.osm.pbf) | 2026-12-27 21:21:36 UTC | 203,296,238 | `014844180c58cb6c479552fd7f490d5a09a4b9ba6a8196305e2c2668dd10e464` |
| [geoBoundaries-HRV-ADM1.geojson](https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/HRV/ADM1/geoBoundaries-HRV-ADM1.geojson) | HRV-ADM1-27960609, represents 2017, built 2026-11-06 | 6,643,071 | `a9c6bb8040cdfad51dfb5693b9a3209626a02136e4436e8af159b28a1dc821fd` |

**[© OpenStreetMap contributors (ODbL 1.0)](https://www.openstreetmap.org/copyright)** via Geofabrik ·
**geoBoundaries gbOpen HRV ADM1 (OpenStreetMap / Wambacher, ODbL 1.0)**.
Both SQLite databases, the map metadata and the build receipt retain the credits. For public use,
follow the [attribution guidelines](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines)
and [ODbL 1.0 §§4.2–4.6](https://opendatacommons.org/licenses/odbl/1-0/). Keep the notices, display
attribution, link the licence and offer the derivative database or the complete machine-readable
changes including additions under the applicable share-alike terms.

## Measured output

The first build took 298.85 seconds. Rebuilding in place on the same Windows host and toolchain
took 213.71 seconds and reproduced all five file hashes, including the receipt. Across different
operating systems or toolchains (for example Windows vs. macOS), exact ZIP and SQLite digests can
differ because `ZipInfo` records the host system and SQLite/zlib versions vary. Cross-platform
reproduction is established by matching both pinned input SHA-256 digests, reproducing all row,
county and exclusion counts (`25,686` places, `13,598` help points, `1,533` unmatched exclusions),
passing SQLite `PRAGMA integrity_check`, and verifying exact ZIP member parity against the locally
built outputs. Under `build/data/` the two databases total 5,742,592 bytes on Windows.
With `map-set.json` the unpacked preview occupies 5,744,261 bytes. The local ZIP uses the existing
map member rules and contains only those three files. The separate `build/receipt.json` also records
the ZIP digest, candidate counts, every unmatched point and the two island adjustments.

| File under `build/` | Bytes | SHA-256 |
|---|---:|---|
| `data/derived/geo/places.sqlite` | 4,325,376 | `c11b84190a4d741a914843fdeb0e546687b70efd8bcf2f7681d4bb7a9af4daf1` |
| `data/derived/geo/national.sqlite` | 1,417,216 | `d6cb6079c6a14db55310c878eaa42d28a8c147e420d116ba9cdd2073676e80e9` |
| `data/map-set.json` | 1,669 | `bc236f83dbb1d3c321d7eab1e8c192b70feb928550f485b2c4068f0ec8283830` |
| `HR-places-preview.zip` | 2,478,220 | `10f3d7292e8cc341724f8b713a903b49ac4d6ff237757b44fd9a6991f1194a10` |

The [regional extractor](../tools/build_places_region.py) supplies named places, help-point classes,
node coordinates and area centroids. Of 26,949 place and 13,871 help-point candidates, the county test
excluded 1,262 and 271 respectively. The unique indexes suppressed one further place and two help points.
Counts below are stored rows. A site with multiple OSM objects can still appear more than once.

| Code | County or city | Places | Help points |
|---|---|---:|---:|
| HR-01 | Zagreb County | 1,506 | 813 |
| HR-02 | Krapina-Zagorje | 1,198 | 268 |
| HR-03 | Sisak-Moslavina | 1,460 | 474 |
| HR-04 | Karlovac | 2,087 | 407 |
| HR-05 | Varaždin | 471 | 328 |
| HR-06 | Koprivnica-Križevci | 867 | 297 |
| HR-07 | Bjelovar-Bilogora | 1,430 | 636 |
| HR-08 | Primorje-Gorski Kotar | 1,760 | 1,384 |
| HR-09 | Lika-Senj | 1,854 | 313 |
| HR-10 | Virovitica-Podravina | 373 | 157 |
| HR-11 | Požega-Slavonia | 343 | 172 |
| HR-12 | Brod-Posavina | 239 | 250 |
| HR-13 | Zadar | 1,816 | 978 |
| HR-14 | Osijek-Baranja | 444 | 585 |
| HR-15 | Šibenik-Knin | 1,770 | 519 |
| HR-16 | Vukovar-Syrmia | 230 | 313 |
| HR-17 | Split-Dalmatia | 3,585 | 1,708 |
| HR-18 | Istria | 2,396 | 1,281 |
| HR-19 | Dubrovnik-Neretva | 1,146 | 581 |
| HR-20 | Međimurje | 296 | 347 |
| HR-21 | City of Zagreb | 415 | 1,787 |
| **HR** | **Croatia** | **25,686** | **13,598** |

### Coastline and coverage gaps

The Python point-in-polygon test first checks each component's bounding box, then crosses its ring
edges at the point's latitude. It checks all 107 polygon components, subtracts holes and assigns a
shared exterior edge to the first ISO code. It uses no padded boxes or Shapely. Dubrovnik remains
in HR-19 across the Neum corridor. A point outside the outline gets no nearest-county assignment.

For Pag and Mali Brijun the area centroid fell outside both the island and the county polygons.
The builder took the middle of the widest interval inside the OSM island at that latitude and
checked it against the county polygons again. `coverage.island_changes` records both locations.
The county of the resulting label does not describe the extent of the island.

The 2017 geometry omits small islands and differs from newer coastlines. The 1,533 entries in
`coverage.unmatched` include 875 islets, 83 islands and 11 archipelagos, as well as border and
coastal points. They include the Palagruža dwelling, Mala Palagruža and the remote Jabuka islet.
A search for Jabuka still finds a Croatian village and hamlet. The cut makes no claim about sovereignty.

## Checking the preview

The ZIP passed `engine.setup.install.unpack` with `map_member` and `check_map`. Both unpacked
databases passed `PRAGMA integrity_check`. All 39,284 stored coordinates matched county polygons,
and the tallies agreed with the receipt. The unchanged server reads empty `feat` and `feat_idx`
tables when ranking exact island and village names. The only populated geographical layer in
`national.sqlite` is `poi`. There are **zero basemap features and zero street addresses**.
Roads, ferries, buildings, water overlays, elevation, aerial imagery and third-party rescue lists
are outside this pilot. A tile request returns `map not built`. Search results can have `onMap: false`.

To try the same local APIs from the worktree without creating a library, run the following in PowerShell.
Stop the listener with Ctrl+C.

```powershell
$env:LASTBOOK_DATA = 'D:\lastbook-builds\pilot-hr\build\data'
python -B -c "import server; server.serve(8890)"
```

- On loopback, `/api/places?q=Zagreb` and the searches for Split, Rijeka, Osijek, Zadar, Dubrovnik,
  Pula, Šibenik, Čakovec and Varaždin put the intended settlement first. Krk, Hvar, Korčula, Pag,
  Vis and Lastovo returned both a settlement and an island. Brač returned its island.
- The FTS index keeps original names. It includes OSM `name:hr` and `name:it` where present and
  adds both `d` and `dj` spellings for `đ`. SQLite's `unicode61` handles č, ć, š and ž.
  Čakovec/Cakovec, Varaždin/Varazdin, Poreč/Porec, Gospić/Gospic and Đakovo/Dakovo/Djakovo
  worked. Rovigno found Rovinj and Parenzo found Poreč first. Ranking has limits. Pola found Pula
  ninth, Sibenik found the city Šibenik second behind the village Sibenik, Brac found Brač twelfth
  and Korcula found the island fourth behind the town and other matches.
- **Foreign-search acceptance is defined by excluding foreign coordinates** (unrelated domestic
  Croatian partial matches or identically named domestic hamlets can still appear). No foreign city
  coordinate was included. Sarajevo, Bihać, Neum, Ljubljana, Maribor, Trieste and
  Pécs returned nothing. Banja Luka and Novi Sad returned partial Croatian matches. Mostar and
  Kotor returned Croatian hamlets in HR-13 and HR-08 respectively. Check coordinates as well as names.
- `/api/map/near?lat=45.81&lon=15.98&cls=hospital,pharmacy&limit=2` returned two of each in Zagreb.
  These pins describe mapped services. Availability, opening hours and water quality are unverified.

For a Windows desktop experiment, copy `build\data` into a **new disposable folder** outside
`build`, then follow [Opening a locally built map](MAPS.md#opening-a-locally-built-map-on-windows)
to create its empty library and run `Lastbook.exe --data <copy>`. Only the loopback API was tested.
The local ZIP has no catalog entry. Do not install it over a working map.

### Rebuild and recovery

The builder checks the live tree before extraction and again before publication. Added files or folders,
links, a library or altered bytes stop replacement. Move personal work somewhere safe first.
The builder validates `build.new/`, moves `build/` to `build.old/` and renames the stage to `build/`.
If the second move fails it restores the prior directory. Inspect leftover staging before retrying.

If only `build.old/` survives, **inspect and restore `build.old/` to `build/`** before rebuilding.
If cleanup fails after a successful swap, the new preview stays live. The warning and return value
record `retained_old` and `cleanup_error`. Check both directories and clear the retained backup only
after verifying the new copy. A retained backup blocks another run.

## Future national sources, excluded here

The source checks on 29 December used the published notices. The counts below come from the earlier
Croatian regional survey, which read the national ZIPs on 28 December. This builder reads neither ZIP.

- **Addresses.** [Državna geodetska uprava (DGU)](https://dgu.gov.hr/otvoreni-podaci/6596),
  [Adrese INSPIRE](https://data.gov.hr/ckan/en/dataset/adrese-inspire) and
  [NIPP 447](https://registri.nipp.hr/izvori/447) list Otvorena dozvola (OD). The
  [address ATOM feed](https://geoportal.dgu.hr/services/atom/ad/xml) restricts public access under
  INSPIRE Article 13(1)(e). Hold redistribution until DGU resolves this conflict. The 27 December
  [AD.zip](<https://geoportal.dgu.hr/services/atom/INSPIRE_Addresses_(AD).zip>) contained 1,684,554
  `Address.gml` members. Uniqueness and geocoding accuracy remain unchecked.
- **Water.** DGU's [Hidrografija INSPIRE](https://data.gov.hr/ckan/dataset/hidrografija-inspire)
  and [NIPP 454](https://registri.nipp.hr/izvori/454) list OD. The
  [HY-P feed](https://geoportal.dgu.hr/services/atom/hy-p/xml) reports unrestricted public access.
  The April 2024 data includes 1,103 combined `DamOrWeir` features. Keep the combined class.
  It cannot establish dam condition, flood protection or drinking-water safety. No open redistribution
  grant was verified for the separate [Hrvatske vode flood scenarios](https://registri.nipp.hr/izvori/933).
- **OD credit for future use.** Follow [Article 5 and Annex I](https://narodne-novine.nn.hr/clanci/sluzbeni/2017_07_67_1577.html).
  Name DGU, preserve its supplied attribution and modification date, link the dataset and
  [Otvorena dozvola](https://data.gov.hr/otvorena-dozvola), identify edits and avoid implying endorsement.
  Without a supplied source statement use “Sadrži informacije tijela javne vlasti u skladu s Otvorenom dozvolom”.
