# Build the Germany offline map

The `eu-de` map covers Germany and immediate border context. It has detailed streets, buildings, water outlines, place names, and mapped resource points. The local preview uses Lastbook's existing map format. Lastbook Setup publication and house-number indexes are separate work.

## Inputs and licences

| Input | SHA-256 |
| --- | --- |
| `germany-261101.osm.pbf`, Geofabrik's OpenStreetMap snapshot from 1 November 2026 | `21471d701e82b4863cfecdf89a6097fa8a3598c3f64dff3d8f28a66d7abeaec8` |
| `osmcoastline-land-split-4326.zip`, OSMCoastline polygons from 27 November 2026 | `5dd1d9d34fddd855cfda11ee05613e034e4418fbabb3c450dc54e8b9a88fda32` |
| `build_region_map.py`, PR #80 at `de997abc` | `9cfa60ea680098aa6498358a64f1c59e8819f9c754fc22e315154d7a56df57ce` |
| `lastbook-map-install.py`, `engine/setup/install.py` from Lastbook `40bac140` | `de9c61dca65b5f8a6f5ea23aaf77fa97a923f31bc0d138c293e2061b12df5fa2` |

Map and coastline data are © OpenStreetMap contributors, ODbL 1.0. The output receipt records source dates, hashes and attribution. Country relation `51477` controls the Germany label in place search. The bounding rectangle preserves useful border context. [Geofabrik](https://download.geofabrik.de/europe/germany.html) · [OSMCoastline](https://osmdata.openstreetmap.de/data/land-polygons.html) · [ODbL attribution](https://www.openstreetmap.org/copyright) · [PBF reader](https://github.com/Immortal-Protocols/lastbook/pull/80)

Use the pinned reader to reproduce the preview while the shared regional builder is under review. The address, Setup and display changes can be reviewed independently.

## Build and check

Run from the Lastbook source root. The build was tested with Python 3.13, `osmium==4.3.2`, `Shapely==2.2.0`, `pyshp==3.1.9`, and SQLite with FTS5 and RTree. Store the pinned files in `derived/germany-inputs` and use fresh output directories. Each stage writes a separate map and receipt. When disk space is limited, keep the current verified stage and plan room for the next copy.

```sh
tool=tools/germany_map
in=derived/germany-inputs
out=derived/germany-build
pbf="$in/germany-261101.osm.pbf"
pbf_sha=21471d701e82b4863cfecdf89a6097fa8a3598c3f64dff3d8f28a66d7abeaec8
coast_sha=5dd1d9d34fddd855cfda11ee05613e034e4418fbabb3c450dc54e8b9a88fda32
reader="$in/build_region_map.py"

python -B -m unittest discover -s "$tool" -p test_resource_classes.py
python -B "$tool/build_region_pilot.py" "$pbf" --builder "$reader" --source-sha256 "$pbf_sha" \
  --id eu-de --name Deutschland --bbox=5.71,47.12,15.2,55.21 --boundary 51477 \
  --disk-backed --out "$out/base"
python -B "$tool/fuel_access_delta.py" "$out/base/eu-de" "$pbf" --builder "$reader" --out "$out/access"
python -B "$tool/water_metadata_replay.py" "$out/access/eu-de" "$pbf" --builder "$reader" --out "$out/water"
python -B "$tool/apply_coastline.py" "$out/water/eu-de" --builder "$reader" \
  --land-zip "$in/osmcoastline-land-split-4326.zip" --land-sha256 "$coast_sha" \
  --land-date 2026-11-28 --stock-ocean-overlay --out "$out/preview"
python -B "$tool/verify_pack.py" "$out/preview/eu-de" --expectations "$tool/germany-expectations.json"
python -B "$tool/package_map.py" "$out/preview/eu-de" "$out/Lastbook-Map-eu-de-preview.zip" \
  --lastbook-install "$in/lastbook-map-install.py"
```

For an existing corrected preview from before assembly points were retained, `assembly_points_delta.py` can add them to a fresh copy from the same PBF and receipt. It checks all old file hashes and preserves existing point IDs.

## What we verified

The checked nationwide preview has 65,182,057 geometry features, 611,565 resource points and 582,465 place-search rows. The revision retained 4,925 assembly points, of which 498 have searchable names. The storage class stays separate from shelter and drinking-water classes. Visibility in a dedicated assembly-point layer is a separate app change. The 4.49 GB ZIP passed Lastbook's archive member checks and a streamed SHA-256 check of every payload.

The structural checker passed all 22 place and geometry expectations. A fresh Saarland pilot built from the relocated tools in this change also passed all 17 of its structural expectations. The pinned Windows request bridge, with outbound network calls blocked, returned 18 places and passed 16 resource cases for taps, medical and veterinary locations, emergency services and supplies. The installed Lastbook 1.1.19 app opened the isolated data folder. Find moved the map to Saarbrücken and showed its streets, taps, clinics and pharmacies. That version starts in a US view and initially uses US map copy.

To try the same path, follow [opening a local map on Windows](MAPS.md#opening-a-locally-built-map-on-windows). Install decisions depend on further country coverage checks for the dedicated water, terrain, building and crop files and on maintainers enabling `eu-de`.
