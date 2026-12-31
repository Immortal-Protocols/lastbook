# Versioned water outlines

The optional `meta.geometry_encoding` key in `derived/geo/water.sqlite`
describes the encoding used by that file's `feat.geom` column. A missing key
means `int32-delta-v1`, the existing little-endian 32-bit stream. A file marked
`zigzag-delta-v1` stores the same integers as ZigZag-encoded unsigned LEB128
values. Both readers use the original ring counts, points, and deltas for
tile generation. The R-tree, water resources, named-water index, and detail
fields use the existing schema and values.

Readers select the encoding per database. They skip outlines with an unknown
encoding or malformed compact row. In a desktop library with multiple map
sets, normalize each compact water row to its original integers before
deduplicating features from different map sets. Keep using the normal
named-water query for each database.

## Build and test a local fixture

```sh
python3 -B -m unittest app.tests.test_water_geometry
python3 -B tools/build_water.py compact /path/to/legacy/water.sqlite /path/to/new/water.sqlite
```

The fixture places a synthetic named pond in a tile. The desktop test checks
exact tile JSON and complete Find results for both database encodings. To
exercise the same route code as the iPad app, run on macOS with Xcode tools.

```sh
bash mobile/ipad/tools/build_apidump.sh
python3 -B -m app.tests.test_water_geometry --apidump mobile/ipad/build/apidump
```

The current iPad map engine opens one active water database. When it supports
multiple map sets, run the two-map fixture against that path as well. The
offline iPad install and Find smoke test also needs a device.

The review attachment also contains `check_water_multimap.py`. Set
`LASTBOOK_WATER_SOURCE` to the patched water-reader source and
`LASTBOOK_MULTIMAP_SOURCE` to the unpacked #610 source at
`ea22fb98dca0502a67bb5406d03b2f8d5da4d6b9`. Run
`python3 -B check_water_multimap.py` from the extracted attachment. It
adapts #610's water query in the test process and compares the tile and
Find results before and after switching one of two maps to compact water.

## Offering downloads in Setup

Keep the desktop v1 manifest and the current iPad catalog on legacy archives.
Older clients can read the existing schema but would misread compact outline
bytes. They also ignore unknown fields in the current catalog, so adding a
minimum-client field there cannot hide a compact entry.

Once compatible readers ship, publish compact archives under new URLs and
checksums. Expose them through a catalog endpoint that only supporting desktop
Setup clients request, and a catalog bundled with a compatible iPad app or
requested through the same capability boundary. During review, use an opt-in
test catalog. Before promotion, verify the existing clients' catalogs still
offer legacy archives and the compatible clients' test catalogs can install
and read the compact fixture offline.
