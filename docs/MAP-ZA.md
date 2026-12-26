# South Africa: a nationwide offline street map (review build)

This is a local build path, following Spain's GeoPackage map builder. It is independent
of the draft provincial registry (#30) and complements the Western Cape map (#81) and capital
map (#35); it does not add another Western Cape definition. The proposed country ID is
`ZA`, which does not collide with a US state. It is not a published setup choice.

## Source and build

Geofabrik's [South Africa extract](https://download.geofabrik.de/africa/south-africa/index.html)
is OpenStreetMap data, not the separate South Africa-and-Lesotho extract. On 20 December 2026
the page listed a roughly 1.1 GB GeoPackage ZIP. Use a dated snapshot (the dated link is
stable while Geofabrik retains it) and retain the ZIP and its checksum. Allow several GB
of free temporary space for the extracted file, SQLite databases and output ZIP.

On a build machine with Python 3.11+:

```sh
# Download on the build machine, never from inside the app.
curl -fLO https://download.geofabrik.de/africa/south-africa/south-africa-261101-free.gpkg.zip
# Record and independently compare the source digest before using it.
sha256sum south-africa-261101-free.gpkg.zip
python3 -B tools/build_region_za.py south-africa-261101-free.gpkg.zip \
  --sha256 <recorded-sha256> --data-as-of 2026-11-01
```

No real snapshot digest is asserted here. The builder expects the dated filename, checks the
supplied SHA-256 before unpacking, reads only the named GeoPackage member, and writes into
`derived/regions/south-africa/` by default. The source remains unchanged. Output consists of
`Lastbook-Map-ZA.zip` and `map-review.json`, a local review record with source URL, source hash,
date and archive hash. The receipt uses the actual feature extent (including any neighbouring
coverage from the extract), not the country's legal boundary. It passes the existing map archive
and unpacked receipt checks. Use a fresh output folder to retain a prior review build.

Map data: © OpenStreetMap contributors, via Geofabrik, under the
[Open Database License 1.0](https://www.openstreetmap.org/copyright). The archive records
that attribution. Any public redistribution of the derived map database must follow the ODbL.

## Using and checking a build

Like Spain's map, the result contains detailed street, building and water shapes, place labels
and mapped help points, with searchable place names. The data is a snapshot: an OSM water point,
clinic, road or shelter is not proof that it is safe, open, potable or accessible. Elevation,
contours, aerial imagery, authoritative emergency facilities and street-address/postcode search
are not included. Coastline and offshore islands need separate checking.

Unpack into an empty review data folder, add a copy of a Lastbook library's `library-data/`
(to avoid touching an installed map), then start the source app with that folder:

```sh
python3 app/main.py --data /path/to/review-data
```

There is no official download for this contribution. The maintainer must review the real archive,
coverage, attribution and setup behavior before publishing the manifest entry to Lastbook's
download host. Do not add it to the official catalog before those checks.

## Verification and handoff

`python3 -B -m unittest app.tests.test_build_region_za app.tests.test_spain_maps app.tests.test_test_list`
checks the full build using a tiny synthetic GeoPackage, including the archive allow-list, checksum,
receipt, road, waterway and place rows, hospital pin, search index and refusal of a wrong source hash.
Spain's existing nationwide build tests are unchanged. The real 1.1 GB download was attempted but
did not finish within the contribution session; no real South Africa ZIP, coverage counts or archive
digest are claimed. On a completed real build, check the SQLite integrity of both databases,
query roads and help points at Cape Town, Johannesburg, Durban, Gqeberha and rural areas,
check coastal rendering and compare sizes and hashes in the local review record. Verify install and
map rendering in the native app with outbound connections blocked before publication.
