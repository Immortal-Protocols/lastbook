# Stuttgart (DE-STG): how this map set is built

`tools/build_region_de_stg.py` builds one city's offline map set from OpenStreetMap: streets, water, land use,
buildings, named places, help points and street addresses, all cut to the Stuttgart city boundary. The app reads the
same files it reads for a US state map (`docs/MAPS.md`). This is the data half only, like Berlin's
`tools/build_region_de_be.py`: the builder imports nothing from `engine/` or `server.py`. German address search is
runtime work, merged for Berlin in #79: German addresses are written street first with the house number after the
street, so the index carries a `de-1` normalization scheme in its meta, and that runtime searches any index whose
meta declares it — Stuttgart's included, with no further runtime change.

## Commands

```bash
python3 tools/build_region_de_stg.py fetch    # ~654 MB Baden-Württemberg extract, city boundary, extract, export
python3 tools/build_region_de_stg.py build    # writes derived/regions/DE-STG/data/
python3 tools/build_region_de_stg.py check    # integrity, counts, index keys and sample house lookups (data only)
python3 tools/build_region_de_stg.py demo     # prints the server command below
python3 server.py --data derived/regions/DE-STG/demo --no-index
python3 -B -m unittest app.tests.test_build_region_de_stg   # offline builder and de-1 runtime regressions
```

`fetch` needs `osmium` (`brew install osmium-tool` on macOS, `apt install osmium-tool` on Ubuntu) and the network.
`build`, `check` and `demo` are offline and use the Python standard library only.

## Sources

| What | Source | Licence |
|---|---|---|
| Streets, water, land use, buildings, places, help points, addresses | OpenStreetMap via Geofabrik, `baden-wuerttemberg-latest.osm.pbf` | ODbL 1.0, © OpenStreetMap contributors |
| City boundary (relation 62375) | OpenStreetMap through Nominatim, `polygon_geojson=1` | ODbL 1.0, © OpenStreetMap contributors |

Everything in the output derives from OpenStreetMap. `build.json` records the source URLs, the file sizes and the
SHA-256 of each download and output, and the data date of the extract.

## What the data folder holds

| File | Contents |
|---|---|
| `derived/geo/national.sqlite` | `feat` and `feat_idx` (roads, water, wetland, land use, buildings, railways, waterways, named places), `poi` (help points), `meta` (`source`, `data_as_of`, `bounds`, `region`, `help_points`) |
| `derived/geo/map.sqlite` | Empty schema with the set's meta; the app opens it for compatibility |
| `derived/geo/places.sqlite` | Place finder rows: the city, suburbs seen in addresses, streets, postcodes and named points of interest, with the FTS index |
| `derived/geo/addresses/DE-STG.sqlite` | Street addresses with `meta.norm = 'de-1'` |
| `map-set.json` | Names and sizes of the three map files above |

## What one build holds (built 1 December 2026 from the extract below; an offline rebuild from the fetched sources reproduces these counts)

| | |
|---|---|
| Extract data date | 2026-11-17 21:24 UTC (`osmosis_replication_timestamp`) |
| Features | 204,905 (69,596 road ways, 122,901 building outlines, water, land use, railways, named places) |
| Help points | 2,829 (16 hospitals, 101 pharmacies, 36 fire stations, 32 police, 16 clinics, 87 drinking-water taps, 73 emergency assembly points) |
| Addresses | 90,464; a house with no mapped postcode is still found. Mapped numbers that are not one house (`51/1`, 4,737 in this build) are skipped and counted in `build.json`, never truncated into another house |
| Places | 4,414 streets, 42 postcodes, 56 suburbs as tagged in addresses, 260 OSM place names |
| Data folder | 44 MB |

## Why the code and not DE-BW

ISO 3166-2:DE stops at the 16 states, so a city needs its own short code. `DE-STG` does not collide with any US state
code (which are the two-letter keys in `engine/address_search.py`) and reads as the city rather than the state. A
state-wide Baden-Württemberg set would be `DE-BW` under the proposal in `docs/REGIONS-DE.md`; this builder cuts the
same extract to the city boundary instead, which keeps the output small enough to build on a laptop.

## German address matching (`de-1`)

- The `de-1` scheme expands `ä ö ü ß` to `ae oe ue ss`, turns punctuation into spaces, and folds a word ending in
  `strasse` to `-str`, so `Königstraße`, `Koenigstrasse` and `Königstr.` all meet at `koenigstr`, while
  `Straße des 17. Juni` keeps its 17 in the street (`str des 17 juni`). The builder keeps an identical copy of the
  rule the engine folds queries with (`normalize_de` in `engine/address_search.py`, as Berlin's builder does);
  `app/tests/test_build_region_de_stg.py` keeps the copies equal.
- The query is read street first: the last number before an optional five-digit postcode and place is the house
  number, a detached letter (`27 a`) is joined to it as its suffix, and only an exact house number is returned —
  never a nearby one. A number-first query (`28 Königstraße`) is asked of the German indexes last, for that street
  in full.
- A leading postcode (`70173 Stuttgart`) stays a place query, and a query whose street, postcode or place does not
  match returns nothing rather than a nearby house.
- `engine/address_search.py` searches each index only under the scheme its own `meta.norm` declares: US indexes
  (no `norm` key) with the US rule, `de-1` indexes with the German one. The cases in
  `app/tests/fixtures/de_stg_queries.json` state the expectations and are run against that engine in the test.

## Limits

- OpenStreetMap only. There is no elevation (contours and 3D are absent), no crop layer, no dam inventory and no
  federal help-point register: Germany has no open nation-wide equivalents of USGS 3DEP, the USDA Cropland Data Layer
  or the National Inventory of Dams (see `docs/REGIONS-DE.md`).
- Addresses are the ones mapped in OpenStreetMap; a house with no `addr:*` tags cannot be found. `check` reports the
  count.
- Three help-point classes in the data have no layer in the app on main yet — `assembly_point`, `water_point` and
  `water_tank` are not in `server.HELP`, so they are stored but not shown as help points; named ones still appear in
  the place finder. Giving them a layer is runtime work in #31, not a data change.
- The extract strategy is `complete_ways`, so streets and buildings that cross the city line appear whole; the map
  shows a little of the neighbouring municipalities at the edge, which is the same behaviour as a US state map's
  0.15° margin.
- Setup's map picker still lists US states only (`packaging/state_maps.py`, `NAMES`), and the setup/installer
  address-index ids still take two letters (#31). This set is opened with `--data` or the library server until the
  region-aware picker (#146) lands.
