# Shared helpers for local map pilots

[`tools/pilot_helpers.py`](../tools/pilot_helpers.py) uses the Python 3.11+ standard library.
It is a standalone draft. Existing builders and the app have no dependency on it.

## Clip candidates

```python
from tools import pilot_helpers as pilot

pilot.verify_pinned(source, pin["bytes"], pin["sha256"], "boundary")
mask = pilot.RegionMask((f["properties"]["code"], f["geometry"]) for f in features)
extract_box = pilot.pad_box(mask.bbox)
audit = pilot.ClipAudit()
for row in candidates:
    code = mask.assign(row.lon, row.lat)
    if audit.record(code):
        save(row, code)
```

Verify inputs before parsing. Use `sha256_file(path)` for streamed digests. The caller owns
source-specific checks, including ZIP member names, sizes and hashes, and maps features to codes.
Supply valid geographic Polygon or MultiPolygon geometries. Use `swap_xy=True` only for sources
that encode latitude first. Queries always take longitude first. The country envelope is west,
south, east, north. Padding adds 0.15 degrees by default and only limits the candidate search.

By default, `PolygonPart` includes shell and hole edges and vertices, excludes hole interiors
and uses no distance tolerance. A separate part can reclaim an island in a hole. Shared points
go to the lexicographically first code. To preserve an existing half-open ray test such as
Belgium's, pass `half_open=True` to the mask. This counts crossings alone, including the west
and south sides of a rectangle and excluding its east and north sides. Axis order is independent.

For a single-region extract, pass `prefer=code` to
the mask and `target=code` to `ClipAudit`. Keep one audit per layer. Its `regions`, `neighbours`
and `unmatched` count calls to `record`. The builder decides when to deduplicate and log samples.

## Replace a local preview

```python
from hashlib import sha256

files = {
    "derived/geo/national.sqlite": None,
    "derived/geo/places.sqlite": None,
    "library-data/catalog.json": sha256(b"[]\n").hexdigest(),
}

def validate(stage):
    geo = stage / "derived/geo"
    pilot.check_sqlite_integrity(geo / "national.sqlite")
    pilot.check_sqlite_integrity(geo / "places.sqlite", ("place_fts",))

status = pilot.atomic_publish(root, files, build, validate)
```

Use a dedicated, single-writer `Path`. List every required file by relative POSIX name.
Parent directories are inferred. Pin empty library stubs to their exact SHA-256. A value of
`None` allows changing output, so the manifest alone cannot authenticate a pre-existing
database or receipt. Keep the pilot's ownership and provenance checks.

`build(stage)` writes the whole bundle under `build.new/`. For a places-only map, call
`ensure_server_ranking_tables(conn)` on the national database before committing. It creates
the empty `feat` and `feat_idx` tables used to rank exact matches. Close all handles.
`validate(stage)` raises on failure. Add row, metadata, receipt and archive checks appropriate
to the pilot. FTS5 checks require write access and compare external content with its index.

`validate_live_tree` checks the manifest, refuses links and Windows reparse points, and
returns file hashes. The helper compares live snapshots before building and before swapping.
It checks the stage around validation and the backup before removal. A failed second rename
triggers rollback. Failed stages containing unknown or unsafe entries stay for inspection.

- If only `build.old/` remains, inspect and restore `build.old/` to `build/` before rebuilding.
- If cleanup fails, the new `build/` stays live. Inspect `status["cleanup_error"]` when
  `status["retained_old"]` is true. Verify the live bundle before moving aside or removing the backup.
- Inspect an abandoned `build.new/` and move it aside or remove it before retrying.

Use `pilot.warn(error)` for ASCII stderr or `pilot.ascii_text(error)` in a CLI message.
Run the offline fixtures with `python -B -S -m unittest app.tests.test_pilot_helpers`.
