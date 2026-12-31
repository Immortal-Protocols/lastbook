"""Prove targeted water-point replay and optionally stage an enriched copy."""

import argparse
from collections import Counter
from contextlib import closing
import hashlib
from itertools import zip_longest
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import time

from apply_coastline import NATIONAL, copy_pack, read_json, write_json
from build_region_pilot import BUILDER_SHA256, file_sha256, load_builder, resource_classes, verify_sha256
from replay_subset import write_replay_subset
from water_point_metadata import WATER_TAGS, _write_details, configure_water_point_metadata


WATER_CLASSES = ('drinking_water', 'fountain', 'spring', 'water_point', 'water_tank', 'water_well')
WATER_SEEDS = (
    ('amenity', 'drinking_water'), ('amenity', 'fountain'), ('amenity', 'water_point'),
    ('natural', 'spring'), ('man_made', 'drinking_fountain'), ('man_made', 'water_tap'),
    ('man_made', 'water_well'), ('emergency', 'drinking_water'), ('emergency', 'water_tank'),
)
PLACES = 'derived/geo/places.sqlite'


def read_rows(path, select, kinds):
    placeholders = ','.join('?' for _ in kinds)
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        return db.execute(select.format(placeholders), kinds).fetchall()


def exact(values):
    return tuple(struct.pack('<d', item) if isinstance(item, float) else item for item in values)


def require_parity(expected, calculated, label):
    missing = object()
    for ordinal, (before, after) in enumerate(zip_longest(expected, calculated, fillvalue=missing), 1):
        if before is missing or after is missing:
            raise ValueError(f'{label} row count first differs at position {ordinal}')
        if before != after:
            raise ValueError(f'{label} ordered parity differs at position {ordinal}: {before!r} versus {after!r}')


def read_replay(geometry, path, receipt):
    boundary_id = receipt.get('boundary', {}).get('relation')

    class WaterRegion(geometry.Region):
        def __init__(self, box, prefer, boundary=None):
            super().__init__(box, prefer, boundary)
            self.origins = []

        def add(self, *args, **kwargs):
            pass  # Point positions and boundaries use the original reader without storing map geometry.

        def way(self, way):
            pass  # The original reader emits POIs through node and assembled-area callbacks.

        def node(self, node):
            if geometry.poi_class(node.tags) in WATER_CLASSES:
                super().node(node)

        def area(self, area):
            if (geometry.poi_class(area.tags) in WATER_CLASSES
                    or not area.from_way() and area.orig_id() == boundary_id):
                super().area(area)

        def capture_water_detail(self, first, obj, *, is_area):
            super().capture_water_detail(first, obj, is_area=is_area)
            if len(self.pois) != first:
                if self.pois[first][0] not in WATER_CLASSES or len(self.origins) != first:
                    raise ValueError('water replay lost synchronization with the pinned reader')
                kind = ('way' if obj.from_way() else 'relation') if is_area else 'node'
                self.origins.append((kind, obj.orig_id() if is_area else obj.id))

    region = WaterRegion(receipt['bbox'], receipt['label_names'], boundary_id)
    region.apply_file(str(path), locations=True, idx='flex_mem')
    if boundary_id and not region.boundary_rings:
        raise ValueError(f'targeted water replay could not assemble the pinned boundary {boundary_id}')
    return region


def raw_proof(region):
    for index, point in enumerate(region.pois):
        yield exact(point), region.origins[index], region.water_detail_candidates.get(index)


def record_metadata(published, winners, region, verify_full, type_sorted):
    # Exact duplicates can have different OSM IDs while producing identical
    # SQLite rows. A subset-only check cannot infer their original winner.
    duplicates = Counter(exact((cls, label, lon, lat)) for cls, label, _, lon, lat in region.pois)
    accepted, deferred = [], []
    for original, (_, _, ordinal, _, _) in zip(published, winners, strict=True):
        detail = region.water_detail_candidates.get(ordinal)
        if detail is None:
            continue
        item = {'poi_id': original[0], 'point': original[1:], 'detail': detail}
        if verify_full or (type_sorted and detail['osm_type'] == 'node' and duplicates[exact(original[1:])] == 1):
            accepted.append(item)
        else:
            deferred.append(item)
    return accepted, deferred


def audit(map_dir, pbf, builder, scratch, *, verify_full=False, include_rows=False):
    started = time.monotonic()
    receipt_path = map_dir.with_name(map_dir.name + '.build.json')
    receipt_bytes = receipt_path.read_bytes()
    receipt = json.loads(receipt_bytes)
    if receipt['geometry_builder']['sha256'] != BUILDER_SHA256:
        raise ValueError('water replay requires a pack from the pinned Lastbook #80 builder')
    rules = Path(resource_classes.__file__)
    verify_sha256(rules, file_sha256(rules), receipt['point_classifier']['sha256'])
    verify_sha256(pbf, file_sha256(pbf), receipt['source']['sha256'])
    for payload in (NATIONAL, PLACES):
        baseline = map_dir / payload
        verify_sha256(baseline, file_sha256(baseline), receipt['files'][payload]['sha256'])

    geometry = load_builder(builder, BUILDER_SHA256)
    configure_water_point_metadata(geometry)
    seeds = scratch / 'water.osm.pbf'
    boundary_id = receipt.get('boundary', {}).get('relation')
    with geometry.osmium.io.Reader(str(pbf)) as reader:
        type_sorted = reader.header().get('sorting') == 'Type_then_ID'
    filters = geometry.osmium.filter.TagFilter(*WATER_SEEDS, ('boundary', 'administrative'))
    write_replay_subset(pbf, seeds, lambda tags: any(tags.get(k) == v for k, v in WATER_SEEDS),
                        boundary_id, prefilter=filters)
    region = read_replay(geometry, seeds, receipt)
    if verify_full:
        full = read_replay(geometry, pbf, receipt)
        require_parity(raw_proof(full), raw_proof(region), 'full-extract callback and OSM identity')
    indexed = ((cls, label, i, lon, lat) for i, (cls, label, _, lon, lat) in enumerate(region.pois))
    winners = list(geometry.unique_pois(indexed))
    poi_sql = 'SELECT id,cls,name,lon,lat FROM poi WHERE cls IN ({}) ORDER BY id'
    published = read_rows(map_dir / NATIONAL, poi_sql, WATER_CLASSES)
    require_parity((exact(row[1:]) for row in published),
                   (exact((cls, label, lon, lat)) for cls, label, _, lon, lat in winners), 'water POI')

    boundary = geometry.Boundary(region.boundary_rings) if boundary_id else None
    geometry.write_places(scratch, region, receipt['name'], boundary)
    place_sql = 'SELECT id,name,kind,detail,lat,lon,rank,source FROM place WHERE kind IN ({}) ORDER BY id'
    kinds = tuple(cls.replace('_', ' ') for cls in WATER_CLASSES)
    original_places = read_rows(map_dir / PLACES, place_sql, kinds)
    replayed_places = read_rows(scratch / 'places.sqlite', place_sql, kinds)
    require_parity((exact(row[1:]) for row in original_places),
                   (exact(row[1:]) for row in replayed_places), 'water gazetteer')

    accepted, deferred = record_metadata(published, winners, region, verify_full, type_sorted)
    tags = Counter(key for item in accepted for key in WATER_TAGS if key in item['detail'])
    result = {
        'map_id': receipt['id'], 'source': receipt['source'],
        'baseline': {payload: receipt['files'][payload] for payload in (NATIONAL, PLACES)},
        'baseline_receipt_sha256': hashlib.sha256(receipt_bytes).hexdigest(),
        'geometry_builder_sha256': BUILDER_SHA256,
        'point_classifier_sha256': receipt['point_classifier']['sha256'],
        'water_points': dict(sorted(Counter(row[1] for row in published).items())),
        'gazetteer_rows': len(original_places), 'raw_candidates': len(region.pois),
        'full_source_identity_parity': verify_full, 'pbf_type_then_id': type_sorted,
        'eligible_detail_rows': len(accepted), 'deferred_detail_rows': len(deferred),
        'eligible_detail_tags': dict(sorted(tags.items())),
        'subset_bytes': seeds.stat().st_size, 'seconds': round(time.monotonic() - started, 2),
    }
    if include_rows:
        result.update(eligible_details=accepted, deferred_details=deferred)
    return result


def stage_metadata(map_dir, builder, result, scratch, out):
    details = result['eligible_details']
    if not details:
        raise ValueError('no verified water metadata rows to stage')
    receipt_path = map_dir.with_name(map_dir.name + '.build.json')
    original_bytes = receipt_path.read_bytes()
    verify_sha256(receipt_path, hashlib.sha256(original_bytes).hexdigest(), result['baseline_receipt_sha256'])
    receipt = json.loads(original_bytes)
    if 'water_point_metadata' in receipt:
        raise ValueError('the source receipt already records water-point metadata')
    manifest = read_json(map_dir / 'map-set.json')
    geometry = load_builder(builder, BUILDER_SHA256)
    name = geometry.region_id(manifest['name'])
    if name != receipt['id'] or name != result['map_id']:
        raise ValueError('map name, receipt and replay disagree')
    staged = scratch / 'output'
    target = staged / name
    copy_pack(map_dir, target, manifest, receipt, geometry)
    rows = [(item['poi_id'], tuple(item['point']), item['detail']) for item in details]
    database = target / NATIONAL
    _write_details(database, rows)
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        check = db.execute('PRAGMA quick_check(poi_detail)').fetchall()
        if check != [('ok',)] or db.execute('PRAGMA foreign_key_check(poi_detail)').fetchone():
            raise ValueError('the staged water metadata did not pass SQLite integrity checks')
    encoded = json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    receipt['water_point_metadata'] = {
        'method': 'targeted-replay', 'stored': len(rows), 'deferred': result['deferred_detail_rows'],
        'by_tag': result['eligible_detail_tags'], 'source_receipt_sha256': result['baseline_receipt_sha256'],
        'baseline_national_sha256': result['baseline'][NATIONAL]['sha256'],
        'evidence_sha256': hashlib.sha256(encoded).hexdigest(),
        'full_source_identity_parity': result['full_source_identity_parity'],
    }
    manifest['files'][NATIONAL] = size = database.stat().st_size
    receipt['files'][NATIONAL] = {'bytes': size, 'sha256': file_sha256(database)}
    manifest['bytes'] = sum(manifest['files'].values())
    write_json(target / 'map-set.json', manifest)
    write_json(staged / f'{name}.build.json', receipt)
    if os.path.lexists(out):
        raise FileExistsError(f'{out} appeared while staging water metadata')
    staged.rename(out)
    return receipt['water_point_metadata']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('map_dir', type=Path, help='pinned map folder with its sibling receipt')
    parser.add_argument('pbf', type=Path, help='same dated extract used for the map')
    parser.add_argument('--builder', required=True, type=Path, help='local pinned Lastbook #80 builder')
    parser.add_argument('--verify-full', action='store_true', help='compare raw OSM identities with a full callback replay')
    parser.add_argument('--include-rows', action='store_true', help='include staged metadata evidence in the JSON output')
    parser.add_argument('--out', type=Path, help='fresh output container for an enriched copy')
    args = parser.parse_args()
    try:
        parent = None
        if args.out:
            if os.path.lexists(args.out) or args.out.resolve().is_relative_to(args.map_dir.resolve()):
                raise ValueError('--out must be fresh and outside the source map folder')
            args.out.parent.mkdir(parents=True, exist_ok=True)
            parent = args.out.parent
        with tempfile.TemporaryDirectory(prefix='.lastbook-water-replay-', dir=parent) as temp:
            scratch = Path(temp).resolve()
            report = audit(args.map_dir, args.pbf, args.builder, scratch,
                           verify_full=args.verify_full, include_rows=bool(args.out or args.include_rows))
            if args.out:
                report['staged_metadata'] = stage_metadata(args.map_dir, args.builder, report, scratch, args.out)
                report['output'] = str(args.out.resolve())
                if not args.include_rows:
                    del report['eligible_details'], report['deferred_details']
        print(json.dumps(report, indent=2))
    except (OSError, ValueError, KeyError, sqlite3.Error, argparse.ArgumentTypeError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
