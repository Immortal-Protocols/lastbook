# Austria offline map

`tools/build_region_at.py` builds one nationwide [country map](SETUP-API.md#state-maps), `eu-at`,
and a separate `AT` house index. This is the whole-country option in [REGIONS-AT.md](REGIONS-AT.md).
It keeps Vienna and both parts of Tyrol in the same search. The receipt uses the Austria box from
[`europe-countries.json`](../packaging/europe-countries.json) plus the usual 0.15° on each side
(west 9.3768, south 46.2198, east 17.3141, north 49.174). This is a viewing envelope. Detail
follows the Geofabrik extract, which can include parts of neighbouring countries.

## Reproduce the local build

From the repository root in PowerShell, use a dedicated folder on a drive with room for the original
ZIPs, a 2,907,365,376-byte GeoPackage, the staged set and any prior build. The following commands
use 64-bit Python 3.13 and the pyproj wheel with its bundled PROJ database.

```powershell
$at = 'D:\lastbook-builds\at'
New-Item -ItemType Directory -Force "$at\tmp" | Out-Null
$env:TEMP = $env:TMP = $env:TMPDIR = $env:SQLITE_TMPDIR = "$at\tmp"
$env:PYTHONPATH = "$at\packages"
python -B -m pip install --no-cache-dir --only-binary=:all: --target "$at\packages" pyproj==3.8.0
python -B tools/build_region_at.py fetch --out $at
python -B tools/build_region_at.py build --out $at
python -B tools/build_region_at.py check --out $at
```

Only `fetch` needs the network once the dependency is installed. It keeps both pinned ZIPs in
`sources/`. Preserve those copies because a publisher can retire dated files. A mismatch stops the
build. Move a damaged file aside before fetching again.

The builder stages `data/`, both archives and the local catalog in `build.new/`. It checks SQLite
integrity, feature and search rows, receipt fields, allowed Setup members, unpacked sizes and
SHA-256 hashes before moving the old `build/` aside. It refuses to replace a preview directory that
contains unexpected or personal files (or a modified preview library), so move user files out before
rebuilding. If the second rename fails it restores the previous directory. If the new bundle
publishes cleanly but deleting `build.old/` fails, the new build stays live and the builder prints a
warning so you can inspect and remove `build.old/` before the next rebuild. After an interrupted
process, inspect any remaining `build.new/` or `build.old/` before retrying.

## Sources and permissions

Both downloads were retrieved and hashed on 2026-12-28.

| Snapshot | Bytes | SHA-256 |
|---|---:|---|
| [Geofabrik Austria GeoPackage](https://download.geofabrik.de/europe/austria/austria-261101-free.gpkg.zip), 2026-11-01 21:21:36 UTC | 1,510,193,708 | `3bab6eb0dd6071c9118fe29f7fe6c9c20fd212cceb3f583a389bef21d18e2c65` |
| [BEV address tables](https://data.bev.gv.at/download/Adressregister/Archiv_Adressregister/Adresse_Relationale_Tabellen_Stichtagsdaten_20260401.zip), 2026-04-01 | 98,187,906 | `687b7075efd5834fb130ad458f51bd7f686f38a23b75b45c53b7ba3c6c4e529b` |

- © OpenStreetMap contributors via [Geofabrik](https://download.geofabrik.de/europe/austria/index.html).
  The ZIP's README gives the timestamp and licence. Map features, help points and OSM search rows
  are filtered and indexed under [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
  See [OpenStreetMap copyright and attribution](https://www.openstreetmap.org/copyright).
- © Österreichisches Adressregister, Stichtagsdaten vom 01.04.2026.
  [BEV dataset record](https://data.bev.gv.at/geonetwork/srv/api/records/69980a2b-a223-40cf-897f-b9c24ec4a99e),
  [publisher's terms](https://www.bev.gv.at/Services/Downloads/Produktbezogene-Downloads/Unentgeltliche-Produkte/Adressregister.html),
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The archived date and credit agree in
  `Aktualitaetsstand.txt` and `Nutzungsbedingungen.txt`. The builder joins street and locality keys,
  converts EPSG:31254/31255/31256 to WGS 84, filters house labels and groups locations for search.
  BEV gives no warranty of accuracy, currency or completeness.

## What to try

The preview folder includes a minimal empty library and a pack marker for desktop map bounds.
Close the preview before rebuilding on Windows.

```powershell
& "$env:LOCALAPPDATA\Programs\Lastbook\Lastbook.exe" --data "$at\build\data"
# Or run from source and open http://127.0.0.1:8890/#/map?lat=48.2082&lon=16.3738&z=15
python -B server.py --no-index --data "$at\build\data"
```

Open **Map** and try `Wien`, `Österreich` / `Oesterreich`, `Kärnten` / `Kaernten` and
`Mödling` / `Moedling`. For a house try `Kärntner Straße 1 Wien` or `Kaerntner Strasse 1 Wien`.
The separate address index uses the engine's existing German `de-1` normalization and keeps the
four-digit postcode in the result. Search for a postal area with `1010` or `Wien 1010`.
The current parser expects five digits for a postcode in an address. It can interpret `1010 Wien`
as a house search. Omit the postcode in a street query. Slash-separated staircases or apartments
and house ranges are unsupported. The builder skips plot numbers and keeps a numeric house number
with at most one letter.

`places.sqlite` includes named OpenStreetMap places and help points, with separate BEV-derived
street and postal-area rows. Each street and postal-area result points at the first qualifying
address in its group. Country and state search points are means
of indexed coordinates. Native names stay visible. Additional German spellings in the detail field
let the existing full-text index match `ae`, `oe`, `ue` and `ss`.

The map uses the shared `build_map.py` selection for streets, rail, water, land cover, building
outlines, places and help points. It omits aerial photos, terrain, height models, dedicated water
resources, crops, the police register and any promises about emergency staffing. The shared UI
still shows US-specific credits and the fixed date 25 Oct 2026. For Austria, use the dates
and credits in `map-set.json` above the `derived/` directory.

Setup's [allowed paths](../engine/setup/install.py) keep house indexes outside map ZIPs. The
local `manifest-v1.json` lists both archives with their sizes and hashes. Like the Spain catalog,
it omits hosted URLs. This is a local preview, with no change to the publication list. Publishing
would need the missing detail layers required by [country coverage](../packaging/state_maps.py),
visible credits in the app, and a decision on linking map `eu-at` to address index `AT`.

## Measured nationwide build

On 2026-12-28 the offline `build` command took 695.0 seconds with Python 3.13.13,
pyproj 3.8.0 and PROJ 9.8.1 on Windows. The time includes verification and both ZIPs.
The two inputs total 1,608,381,614 bytes.

| Installed file | Bytes | Contents |
|---|---:|---|
| `national.sqlite` | 1,723,662,336 | 8,422,416 features, including 2,534,240 road features and 4,290,887 building outlines, plus 87,914 help points |
| `map.sqlite` | 32,768 | Base schema and metadata required by the tile reader |
| `places.sqlite` | 42,766,336 | 242,637 entries including 141,558 street rows and 4,903 postcode/town pairs |
| `national-status.json`, `socal-cells.json` | 62 | Complete national layer and empty California coverage list |
| `map-set.json` | 1,132 | Map receipt with both source pins and credits |
| `addresses/AT.sqlite` | 301,408,256 | 2,494,053 house records across all nine states |

| Setup archive | ZIP bytes | Unpacked bytes | SHA-256 |
|---|---:|---:|---|
| `Lastbook-Map-eu-at.zip` | 699,581,492 | 1,766,462,634 | `f8baed552ccfb4095c71964b348f78d4ec6ba26cbdd272cbb5bc5b12a9242dbd` |
| `Lastbook-Addresses-AT.zip` | 87,365,672 | 301,408,256 | `69e59fe289c175a6eb179387f5a308652fea188dcdc70088de045999bb3d934a` |

Both archives together unpack to 2,067,870,890 bytes. The local preview also includes
`pack.json`, `library-data/catalog.json` and `library-data/summary.json` outside the ZIPs.
The output hashes identify this Windows build. SQLite and compression library versions can
affect the bytes of a rebuild.
