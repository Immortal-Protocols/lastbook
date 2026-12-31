"""Optional water-tap metadata for the pinned Lastbook #80 region builder.

Call after build_region_pilot.load_builder and before any spill wrapper::

    details = configure_water_point_metadata(geometry)
    report = geometry.build(args, box, staging_map)
    report['water_point_metadata'] = dict(details)

The writer is used only on a fresh staging map so the pinned builder records
the final SQLite size and checksum itself.

The metadata is local to one build. It comes from the exact OSM object the
builder selected for the pin. The hook does not join municipal data, copy tags
from nearby records, interpret schedules, or change any point class.
"""

from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from types import CodeType


PINNED_BUILDER_SHA256 = '9cfa60ea680098aa6498358a64f1c59e8819f9c754fc22e315154d7a56df57ce'
WATER_TAGS = (
    'seasonal', 'water_source', 'opening_hours', 'access', 'access:conditional',
    'foot', 'foot:conditional', 'drinking_water', 'drinking_water:legal', 'drinking_water:conditional',
)


def _declared_functions(code):
    return {child.co_name: child for child in code.co_consts if isinstance(child, CodeType)}


def _check_builder(geometry):
    source = Path(geometry.__file__).read_bytes()
    if hashlib.sha256(source).hexdigest() != PINNED_BUILDER_SHA256:
        raise ValueError('water-point metadata requires the pinned Lastbook #80 builder')
    top = _declared_functions(compile(source, geometry.__file__, 'exec'))
    region = _declared_functions(top['Region'])
    for owner, functions, names in (
        (geometry, top, ('build', 'write_map', 'unique_pois')),
        (geometry.Region, region, ('__init__', 'node', 'area', 'point')),
    ):
        for name in names:
            if getattr(getattr(owner, name, None), '__code__', None) != functions[name]:
                raise ValueError(f'water-point metadata requires the original #80 {name} callback')


def _write_details(path, rows):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True)) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN')
        db.execute('CREATE TABLE poi_detail (poi_id INTEGER PRIMARY KEY REFERENCES poi(id), detail TEXT NOT NULL)')
        for poi_id, point, detail in rows:
            stored = db.execute('SELECT cls, name, lon, lat FROM poi WHERE id=?', (poi_id,)).fetchone()
            if stored != point:
                raise ValueError(f'Lastbook #80 did not write the expected water point at poi.id {poi_id}')
            db.execute('INSERT INTO poi_detail VALUES (?, ?)',
                       (poi_id, json.dumps(detail, ensure_ascii=False, sort_keys=True)))


def configure_water_point_metadata(geometry):
    """Install the hooks and return counts populated after a successful write.

    Captured counts eligible OSM contributions with explicit tags. Stored
    counts their surviving pins. Deduplicated counts captured contributions
    omitted by the pinned writer. Tag and object-type counts cover stored rows.
    """
    _check_builder(geometry)
    upstream_region = geometry.Region
    upstream_writer = geometry.write_map
    upstream_deduplicate = geometry.unique_pois
    counts = {}

    class RegionWithWaterDetails(upstream_region):
        def __init__(self, box, prefer, boundary=None):
            super().__init__(box, prefer, boundary)
            self.water_detail_candidates = {}

        def node(self, node):
            first = len(self.pois)
            super().node(node)
            self.capture_water_detail(first, node, is_area=False)

        def area(self, area):
            first = len(self.pois)
            super().area(area)
            self.capture_water_detail(first, area, is_area=True)

        def capture_water_detail(self, first, obj, *, is_area):
            added = len(self.pois) - first
            if added == 0:
                return
            if added != 1:
                raise ValueError('Lastbook #80 emitted an unexpected number of points for an OSM object')
            if self.pois[first][0] != 'drinking_water':
                return
            tags = obj.tags
            detail = {key: tags.get(key) for key in WATER_TAGS if tags.get(key)}
            if not detail:
                return
            if is_area:
                detail.update(osm_type='way' if obj.from_way() else 'relation', osm_id=obj.orig_id())
            else:
                detail.update(osm_type='node', osm_id=obj.id)
            self.water_detail_candidates[first] = detail

    def write_map(geo, region, box, meta, buildings=True):
        if not isinstance(region, RegionWithWaterDetails) or geometry.unique_pois is not upstream_deduplicate:
            raise ValueError('water-point metadata requires the same #80 reader and deduplicator through writing')
        path = geo / 'national.sqlite'
        if path.exists() or path.is_symlink():
            raise FileExistsError(f'water-point metadata requires a fresh staging map at {path}')
        result = upstream_writer(geo, region, box, meta, buildings=buildings)

        # Pinned unique_pois preserves its third field but does not compare it.
        # Carry the append index through the exact algorithm and keep the real
        # alternate name intact for the builder's independent place-search pass.
        indexed = ((cls, label, index, lon, lat)
                   for index, (cls, label, _, lon, lat) in enumerate(region.pois))
        captured = region.water_detail_candidates
        rows = [(poi_id, (cls, label, lon, lat), captured[index])
                for poi_id, (cls, label, index, lon, lat) in enumerate(upstream_deduplicate(indexed), 1)
                if index in captured]
        _write_details(path, rows)
        by_tag = Counter(key for _, _, detail in rows for key in WATER_TAGS if key in detail)
        by_osm_type = Counter(detail['osm_type'] for _, _, detail in rows)
        counts.update(captured=len(captured), stored=len(rows), deduplicated=len(captured) - len(rows),
                      by_tag=dict(sorted(by_tag.items())), by_osm_type=dict(sorted(by_osm_type.items())))
        return result

    geometry.Region = RegionWithWaterDetails
    geometry.write_map = write_map
    return counts
