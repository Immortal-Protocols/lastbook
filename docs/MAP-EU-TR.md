# Türkiye (eu-tr): a nationwide offline map

Streets, buildings, water, land use, rail, named places and help points for the whole of Türkiye, built by one command
from Geofabrik's OpenStreetMap GeoPackage and kept in its own folder. The result is a map set that setup can install
the way it installs a US state map: `Lastbook-Map-eu-tr.zip`.

The id is the one [`packaging/europe-countries.json`](../packaging/europe-countries.json) already gives Türkiye,
`eu-tr`, so it can never take a US state's code (see "State maps" in [SETUP-API.md](SETUP-API.md)). A country build
from `packaging/build_packs.py` holds the low-zoom base only today, because its detailed source layers are US-only.
This builder adds the OpenStreetMap detail for one country. It runs `tools/build_map.py` unchanged and reuses the
extract steps of the Spain builder (`tools/build_region_es.py`); Geofabrik publishes one Türkiye extract, so nothing
is merged.

It does not overlap the Istanbul work in #134 and #386: those build one province (`TR-34`) with official İBB help
points, Istanbul street addresses and Turkish address search. This builds every province from OpenStreetMap alone,
with no addresses.

## Build it

```sh
python3 tools/build_region_tr.py fetch   # downloads the source, about 1.55 GB, into derived/regions/eu-tr/source/
python3 tools/build_region_tr.py build   # writes derived/regions/eu-tr/data/ and Lastbook-Map-eu-tr.zip (about 3 minutes)
python3 tools/build_region_tr.py demo    # adds an empty library beside data/ for trying the map alone
python3 server.py --data derived/regions/eu-tr/demo --no-index
```

Python 3.11 or newer and its standard library. `fetch` is the only step that uses the network, and it refuses a file
whose SHA-256 differs from the pinned one.

A build has three outputs that must describe the same data: `data/`, `Lastbook-Map-eu-tr.zip` and
`catalog-entry.json` (the entry a manifest would list, `kind: "country"`). `build` writes all three into `build.new/`
and checks them there: the set with `engine/setup/install.check_map`, the zip with `install.check_zip` against the set's
unpacked size. Only then does it switch them in, moving the previous three into `build.old/` first. If any move fails,
the moves already made are undone, so the previous build is back as it was. A build that fails or stops before the
switch leaves the previous build untouched; what it made stays in `build.new/` to look at, and the next build clears it.
If moving the previous build back ever failed too, it would still be in `build.old/`; the next build then stops and
says so rather than delete it.

## Source

| What | Source | Licence | Attribution |
|---|---|---|---|
| Streets, water, land use, rail, buildings, named places and points | OpenStreetMap via Geofabrik, `europe/turkey/turkey-261101-free.gpkg.zip` (the snapshot of 1 November 2026, 1,546,974,543 bytes, SHA-256 `ef5d0dd3…4b53fd8`) | ODbL 1.0 | © OpenStreetMap contributors |
| Box | `packaging/europe-countries.json` `eu-tr` (the bounding box of Geofabrik's clipping polygon), widened by 0.15° and rounded outward to 0.01° | | |

The box is 25.37, 35.56, 45.01, 43.23 (west, south, east, north). Geofabrik's extract follows its own polygon, so the
set also holds a strip of the neighbouring countries along the land borders.

## What the build holds

Built on 7 December 2026 from the snapshot above, on an Apple silicon Mac, in about 3 minutes:

| Layer | Features |
|---|---|
| Buildings (`bldg`) | 5,803,200 |
| Roads (`road`) | 2,672,639 |
| Land use and protected areas (`land`) | 506,207 |
| Waterways (`waterway`) | 107,846 |
| Named places (`place`) | 71,134 |
| Water and wetland (`water`, `wet`) | 26,426 |
| Rail (`rail`) | 17,173 |
| Beaches (`beach`) | 1,822 |

Help points (`poi`): 137,205, among them 25,406 pharmacies, 7,865 shelters, 5,447 drinking-water points,
2,514 clinics, 2,074 hospitals and 1,694 police stations.

| File | Bytes |
|---|---|
| `derived/geo/national.sqlite` | 2,043,813,888 |
| `derived/geo/places.sqlite` | 17,477,632 |
| `derived/geo/map.sqlite` (schema only) | 32,768 |
| `Lastbook-Map-eu-tr.zip` | 742,400,760 |

## Try it

With the demo server running, the map tiles hold street detail across the country (checked at zoom 8, 12 and 15 over Kadıköy, Kızılay,
Şanlıurfa, Iğdır and Gökçeada), and "Find a place" finds places by their Turkish names and as typed on a keyboard without Turkish letters: `Kadıköy`
and `Kadikoy`, `Şanlıurfa` and `Sanliurfa`, `Diyarbakır` and `Diyarbakir`.

## Limits

- **No street addresses.** Türkiye's national address database (UAVT, Ulusal Adres Veri Tabanı) is reached through
  a protocol and an authorisation, not as an open download, and no Turkish source was found among Overture's or
  OpenAddresses' address credits (searched on 7 December 2026, not checked in the data). OpenStreetMap's own addresses
  are sparse outside the large cities, and Lastbook's address search reads US and German addresses only.
- **Dotless ı.** SQLite's `unicode61` tokenizer folds `ş`, `ğ`, `ü`, `ö`, `ç` and `İ` but keeps `ı` apart from `i`.
  The build therefore indexes each name that has an `ı` a second time with `i` (`index_dotless_i`), so `Sanliurfa`
  finds Şanlıurfa; the `place` table, and so the result list, keeps the name as written. This is data only. The
  other way round, typing `ı` for a name mapped with `i`, still needs the runtime folding proposed in #134.
- **No terrain or crops.** Copernicus GLO-30 terrain for regions is proposed in #396.
- **Help points are OpenStreetMap's.** They follow `tools/build_map.py`'s `POI_KEEP` rules; the shared help-point rules
  are being settled in #629. Pharmacy duty rotas (*nöbetçi eczane*) are not in any offline source.
- **One map per library.** A map set replaces the library's own (see "State maps" in [SETUP-API.md](SETUP-API.md)), so
  installing this in a library with the whole-US map replaces it.
- **Not published.** Country publishing is opt-in (`packaging/country-publication.json`), and this change does not
  list Türkiye there.
