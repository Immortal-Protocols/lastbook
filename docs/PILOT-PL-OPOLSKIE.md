# Opolskie places and help points (PL-16)

[This local builder](../tools/build_pilot_pl_opolskie.py) tests the first region in the
[Poland proposal](REGIONS-PL.md). The place finder can search 2,457 names and the pins API can read
the supported classes among 3,073 help points. It makes no Setup ZIP or public map offer.
There is no base map, road geometry, terrain, PRG address data, PRNG enrichment or AED layer.

## Inputs and credit

Both full downloads returned HTTP 200 on 29 December 2026. Keep these files in `sources/`.

| File | Snapshot | Bytes | SHA-256 |
| --- | --- | ---: | --- |
| [opolskie-261227.osm.pbf](https://download.geofabrik.de/europe/poland/opolskie/opolskie-261227.osm.pbf) | 2026-12-27 21:21:36 UTC | 55,748,396 | `a19398aaa84389c999355cc7747c164a1b8d2478ab778951e3f30a64e6545677` |
| [prg.geojson](https://ogcapi.geoportal.gov.pl/res/ims/maps/PRG/apiFeatures/collections/GranicaWojewodztwa/items?limit=16&f=json) | 2026-12-29T01:43:59.223+01:00 | 13,066,803 | `b4a9badaa9b4e2f22c734c307d9234c7e39e0d54100f9644a38509e35945b264` |

- **© OpenStreetMap contributors (ODbL 1.0)**. Places and help points come from the
  [Geofabrik Opolskie extract](https://download.geofabrik.de/europe/poland/opolskie/).
  The publisher's MD5 also matched. Keep the [credit](https://www.openstreetmap.org/copyright)
  and [licence](https://opendatacommons.org/licenses/odbl/1-0/). Public use of a derivative database
  entails share-alike and machine-readable access to the database or its changes under §§4.2–4.6.
- **GUGiK / PRG (PGiK art. 40a/40c)**. Główny Urząd Geodezji i Kartografii, www.geoportal.gov.pl (PRG).
  The [boundary register](https://www.geoportal.gov.pl/pl/dane/panstwowy-rejestr-granic-prg/)
  supplies the clip. [PGiK](https://eli.gov.pl/api/acts/DU/2026/1389/text/T/D20261389L.pdf)
  art. 40a(2)(1)(a) and 40c(5) provide for free access without an individual licence.
  Art. 40c(3) and [Geoportal §3](https://www.geoportal.gov.pl/pl/o-geoportalu/regulamin/)
  require identifying the source in published work.

The PRG collection returns 16 features. The response includes a changing `timeStamp`. Changing only that
value in memory to the [proposal's timestamp](regions-pl-proposed.json) reproduced its full response hash.
The all-region geometry digest also matched. The builder checks the **whole saved response** and the
geometry of the single `kod=16`, `nazwaJednostki=opolskie` feature. Its geometry SHA-256 is
`496b7bdcb1b5b54b33ee399a326f2fb78d161df6d08e6d513015ce2fad7dd7b5`
over `json.dumps(geometry, sort_keys=True, separators=(',', ':')).encode()`.

## Rebuild and preview

Run from the repository root with Python 3.11 or later, SQLite FTS5 and R*Tree, and pyosmium
(tested with Python 3.13.13, SQLite 3.50.4 and osmium 4.4.0). The builder reads local inputs only.
The example uses a dedicated folder on D: with dependencies in `packages/`.

```powershell
$root = 'D:\lastbook-builds\pilot-pl'
$src = "$root\sources"
New-Item -ItemType Directory -Force -Path $src,"$root\tmp" | Out-Null
$env:TMP = $env:TEMP = $env:TMPDIR = $env:SQLITE_TMPDIR = "$root\tmp"
$env:PYTHONPATH = "$root\packages"
$env:PYTHONIOENCODING = 'ascii:strict'
# Once, if needed
python -B -m pip install --target "$root\packages" --cache-dir "$root\cache" osmium==4.4.0
```

With the two saved inputs in place, build and test offline.

```powershell
python -B tools/build_pilot_pl_opolskie.py --root $root
python -B -m unittest app.tests.test_build_pilot_pl_opolskie app.tests.test_test_list
```

<details>
<summary>Obtaining the snapshots on a new machine</summary>

Use the dated PBF link above. If you lack the saved PRG response, keep a fresh response from the
PRG link as `sources/prg-live.geojson`. This optional PowerShell step reconstructs the historical
bytes only if the timestamp is the sole difference. It preserves the fresh download, checks the
historical hash and refuses to overwrite a saved file. A changed dataset requires a new review.

```powershell
@'
from tools.build_pilot_pl_opolskie import PRG
from pathlib import Path
import hashlib, json, sys

src = Path(sys.argv[1])
raw = (src / 'prg-live.geojson').read_bytes()
stamp = json.loads(raw)['timeStamp'].encode('ascii')
saved = raw.replace(stamp, PRG['date'].encode('ascii'), 1)
if len(saved) != PRG['bytes'] or hashlib.sha256(saved).hexdigest() != PRG['sha256']:
    raise SystemExit('PRG changed beyond its timestamp. Stop and review the new source.')
with (src / 'prg.geojson').open('xb') as f:
    f.write(saved)
'@ | python -B - "$src"
```

</details>

The builder stages `build.new/` beside `build/`. It verifies both databases, counts, coordinates, credits
and hashes, then checks the existing preview again. It refuses unexpected files, directories, links and
edits to the empty preview library. It renames the previous preview to `build.old/` and restores it if
the final rename fails. If cleanup fails after the swap, the new preview stays live. The command warns on
stderr and includes `retained_old` and `cleanup_error` in its JSON output. Inspect and move aside any
leftover `build.old/` or `build.new/` before retrying.

Use a separate copy for each preview so that runtime indexes and personal files stay out of the build.
With the desktop executable available, run the following in PowerShell.

```powershell
$preview = Join-Path $root ("preview-" + [guid]::NewGuid())
Copy-Item -LiteralPath "$root\build" -Destination $preview -Recurse
Lastbook.exe --data "$preview"
```

For a source preview use `python -B server.py --no-index --data "$preview"` instead.
Try [Glubczyce](http://127.0.0.1:8890/api/places?q=Glubczyce) or
[Opole services](http://127.0.0.1:8890/api/map/pins?west=17.88&south=50.63&east=17.96&north=50.71&zoom=17&kinds=hospital,clinic,pharmacy,police).
Expect `onMap: false` and no tiles. The pilot has no `map.sqlite` or installed pack.

## What the boundary changed

The [regional reader](../tools/build_places_region.py) supplies named places, help-point classes and
area centroids. Membership uses the stored longitude and latitude, including for areas that straddle the
border. The builder tests every ring at source precision and excludes the boundary itself. This PRG
MultiPolygon has one exterior ring with 23,318 positions and no holes. Offline tests also cover an
interior ring and a detached piece. The extract can omit points inside PRG near its cutline.

| Output in `build/derived/geo/` | Before clipping | Kept | Removed | Bytes |
| --- | ---: | ---: | ---: | ---: |
| `places.sqlite` · `place` | 2,618 | 2,457 | 161 | 471,040 |
| `national.sqlite` · `poi` | 3,182 | 3,073 | 109 | 376,832 |

Both databases carry the credits in `build_meta`. The local `build/map-set.json` receipt records
sources, credits, counts, byte sizes and hashes. The empty `feat` and `feat_idx` tables support the
server's ranking of exact village names. The databases total 847,872 bytes. Two builds with the same
inputs and software produced identical files.

An independent Shapely check matched every stored point against the PRG geometry and all candidates from
the uncut extract. Among the exclusions were **Zlaté Hory**, **Bartultovice**, a clinic at
17.8044847 E, 49.995501 N and points in all four neighbouring voivodeships. Loopback searches for
Jeseník, Krnov, Zlaté Hory, Oława, Racibórz and Kępno returned no places. Wieluń matched only the
in-region prefix result Trakt Wieluński.

Opole, Kędzierzyn-Koźle, Nysa, Brzeg, Kluczbork, Głubczyce and Prudnik each ranked first.
FTS5 `unicode61` folds ą, ć, ę, ń, ó, ś, ź and ż. Where a name contains ł or Ł, an ASCII spelling
in the indexed detail supplies l or L. `Kedzierzyn-Kozle` and `Glubczyce` return the original Polish
names without duplicate place rows.
