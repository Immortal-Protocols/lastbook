#!/usr/bin/env python3
"""Audit fuel access in a pinned Lastbook pack and optionally write a corrected copy."""

import argparse
import json
import os
import sqlite3
import struct
import tempfile
from collections import defaultdict
from contextlib import closing
from importlib.metadata import version
from pathlib import Path

from apply_coastline import GEO, NATIONAL, copy_pack, read_json, write_json
from build_region_pilot import BUILDER_SHA256, file_sha256, load_builder, resource_classes, verify_sha256
from replay_subset import write_replay_subset


PLACES = f'{GEO}/places.sqlite'
FUEL_QUERY = "SELECT id,cls,name,lon,lat FROM poi WHERE cls='fuel' ORDER BY id"
PLACE_QUERY = "SELECT id,name,kind,detail,lat,lon,rank,source FROM place WHERE kind='fuel' ORDER BY id"
PRIVATE = {'no', 'private'}
VEHICLE_ACCESS = ('vehicle', 'motor_vehicle', 'motorcar', 'motorcycle', 'moped', 'mofa',
                  'goods', 'hgv', 'psv', 'bus', 'agricultural')


def access_qualifiers(tags):
    evidence = {}
    for tag in tags:
        mode, suffix, _ = tag.k.partition(':')
        if tag.k == 'access:conditional' or (mode in VEHICLE_ACCESS and (suffix or tag.v not in PRIVATE)):
            evidence[tag.k] = tag.v
    return evidence


def replay_fuel(geometry, subset, receipt):
    boundary_id = receipt.get('boundary', {}).get('relation')

    class FuelRegion(geometry.Region):
        def __init__(self, *args):
            super().__init__(*args)
            self.evidence = []

        def add(self, *args, **kwargs):
            pass  # Geometry is read only to reuse the pinned point placement.

        def way(self, item):
            pass  # The pinned reader emits fuel at nodes and assembled areas.

        def candidate(self, callback, item, kind, osm_id):
            first = len(self.pois)
            callback(item)
            if len(self.pois) == first:
                return
            if len(self.pois) != first + 1 or self.pois[first][0] != 'fuel':
                raise ValueError('pinned reader emitted an unexpected fuel candidate')
            self.evidence.append({'osm_type': kind, 'osm_id': osm_id,
                                  'access': item.tags.get('access'), 'qualifiers': access_qualifiers(item.tags)})

        def node(self, item):
            if geometry.poi_class(item.tags) == 'fuel':
                self.candidate(super().node, item, 'node', item.id)

        def area(self, item):
            kind = 'way' if item.from_way() else 'relation'
            if geometry.poi_class(item.tags) == 'fuel':
                self.candidate(super().area, item, kind, item.orig_id())
            elif kind == 'relation' and item.orig_id() == boundary_id:
                super().area(item)

    region = FuelRegion(receipt['bbox'], receipt['label_names'], boundary_id)
    region.apply_file(str(subset), locations=True)
    if len(region.pois) != len(region.evidence) or (boundary_id and not region.boundary_rings):
        raise ValueError('fuel replay could not preserve source evidence or the pinned boundary')
    return region, geometry.Boundary(region.boundary_rings) if boundary_id else None


def read_rows(path, query):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        return db.execute(query).fetchall()


def signature(row):
    return tuple(struct.pack('<d', value) if isinstance(value, float) else value for value in row)


def verify_order(published, replayed, label):
    if [signature(row[1:]) for row in published] != [signature(row) for row in replayed]:
        raise ValueError(f'ordered fuel {label} parity failed ({len(published)} stored, {len(replayed)} replayed)')


def restricted(source):
    return source['access'] in PRIVATE and not source['qualifiers']


def audit_map(root, pbf, receipt, geometry, scratch):
    subset = scratch / 'fuel.osm.pbf'
    filters = geometry.osmium.filter.TagFilter(('amenity', 'fuel'), ('boundary', 'administrative'))
    write_replay_subset(pbf, subset, lambda tags: tags.get('amenity') == 'fuel',
                        receipt.get('boundary', {}).get('relation'), prefilter=filters)
    region, boundary = replay_fuel(geometry, subset, receipt)
    indexed = ((cls, label, i, lon, lat) for i, (cls, label, _, lon, lat) in enumerate(region.pois))
    winners = list(geometry.unique_pois(indexed))
    fuel = read_rows(root / NATIONAL, FUEL_QUERY)
    verify_order(fuel, [(cls, label, lon, lat) for cls, label, _, lon, lat in winners], 'POI')
    if len(fuel) != receipt['help_points'].get('fuel', 0):
        raise ValueError('verified fuel count disagrees with the build receipt')
    geometry.write_places(scratch, region, receipt['name'], boundary)
    places = read_rows(root / PLACES, PLACE_QUERY)
    rebuilt = read_rows(scratch / 'places.sqlite', PLACE_QUERY)
    verify_order(places, [row[1:] for row in rebuilt], 'gazetteer')

    # The pinned writer retains the first OSM object per class, name and 5-decimal coordinate.
    def key(cls, label, lon, lat):
        return cls, label, round(lon, 5), round(lat, 5)

    groups = defaultdict(list)
    for i, (cls, label, _, lon, lat) in enumerate(region.pois):
        groups[key(cls, label, lon, lat)].append(region.evidence[i])
    named = iter(places)
    removed, deferred = [], []
    for stored, (cls, label, i, lon, lat) in zip(fuel, winners):
        place = next(named) if label else None
        source = region.evidence[i]
        observations = groups[key(cls, label, lon, lat)]
        restricting = [record for record in observations if record['access'] in PRIVATE]
        if not restricting:
            continue
        item = {**source, 'poi_id': stored[0], 'name': label, 'lon': lon, 'lat': lat}
        if not all(map(restricted, observations)):
            deferred.append({**item, 'restriction_evidence': restricting})
        else:
            removed.append((item, place, bool(boundary and not boundary.holds(lon, lat))))
    report = {'policy': 'suppress explicit access=no/private without conflicting refinements',
              'fuel_poi_parity': len(fuel), 'fuel_gazetteer_parity': len(places),
              'removed': [item for item, _, _ in removed], 'deferred': deferred,
              'tagged_subset_bytes': subset.stat().st_size, 'pyosmium': version('osmium')}
    return report, removed


def remove_rows(target, removed):
    with closing(sqlite3.connect(target / NATIONAL)) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        for item, _, _ in removed:
            cursor = db.execute("DELETE FROM poi WHERE id=? AND cls='fuel'", (item['poi_id'],))
            if cursor.rowcount != 1:
                raise ValueError('expected fuel pin missing from staged database')
    with closing(sqlite3.connect(target / PLACES)) as db, db:
        for _, place, _ in removed:
            if place:
                pid, label, _, detail, *_ = place
                db.execute("INSERT INTO place_fts(place_fts,rowid,name,detail) VALUES('delete',?,?,?)",
                           (pid, label, detail))
                cursor = db.execute("DELETE FROM place WHERE id=? AND kind='fuel'", (pid,))
                if cursor.rowcount != 1:
                    raise ValueError('expected fuel place missing from staged database')
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES('integrity-check',1)")


def write_replacement(args, geometry, receipt, report, removed, scratch):
    manifest = read_json(args.map_dir / 'map-set.json')
    name = geometry.region_id(manifest['name'])
    if name != receipt['id']:
        raise ValueError('map name and receipt ID disagree')
    staged = scratch / 'output'
    target = staged / name
    copy_pack(args.map_dir, target, manifest, receipt, geometry)
    remove_rows(target, removed)
    receipt['help_points']['fuel'] -= len(removed)
    receipt['help_points_total'] -= len(removed)
    named = sum(place is not None for _, place, _ in removed)
    outside = sum(place is not None and is_outside for _, place, is_outside in removed)
    receipt['place_finder_rows'] -= named
    if 'boundary' in receipt:
        receipt['boundary']['place_finder_rows_inside'] -= named - outside
        receipt['boundary']['place_finder_rows_outside'] -= outside
    receipt['fuel_access'] = report
    for name_changed in (NATIONAL, PLACES):
        file = target / name_changed
        manifest['files'][name_changed] = size = file.stat().st_size
        receipt['files'][name_changed] = {'bytes': size, 'sha256': file_sha256(file)}
    manifest['bytes'] = sum(manifest['files'].values())
    write_json(target / 'map-set.json', manifest)
    write_json(staged / f'{name}.build.json', receipt)
    if os.path.lexists(args.out):
        raise FileExistsError(f'{args.out} appeared during the correction')
    staged.rename(args.out)


def run(args):
    receipt = read_json(args.map_dir.with_name(args.map_dir.name + '.build.json'))
    if receipt.get('fuel_access') or receipt['geometry_builder']['sha256'] != BUILDER_SHA256:
        raise ValueError('expected an original pinned fuel build and sibling receipt')
    rules = Path(resource_classes.__file__)
    verify_sha256(rules, file_sha256(rules), receipt['point_classifier']['sha256'])
    verify_sha256(args.pbf, file_sha256(args.pbf), receipt['source']['sha256'])
    geometry = load_builder(args.builder, BUILDER_SHA256)
    parent = None
    if args.out:
        if os.path.lexists(args.out) or args.out.resolve().is_relative_to(args.map_dir.resolve()):
            raise ValueError('--out must be fresh and outside the source map folder')
        args.out.parent.mkdir(parents=True, exist_ok=True)
        parent = args.out.parent
    with tempfile.TemporaryDirectory(prefix='.lastbook-fuel-', dir=parent) as temp:
        scratch = Path(temp)
        report, removed = audit_map(args.map_dir, args.pbf, receipt, geometry, scratch)
        if args.out and removed:
            write_replacement(args, geometry, receipt, report, removed, scratch)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('map_dir', type=Path, help='pinned map folder with its original sibling receipt')
    parser.add_argument('pbf', type=Path, help='same dated OSM extract used for the map')
    parser.add_argument('--builder', required=True, type=Path, help='local pinned Lastbook #80 builder')
    parser.add_argument('--out', type=Path, help='fresh output container; omit for read-only audit')
    args = parser.parse_args()
    try:
        print(json.dumps(run(args), indent=2))
    except (OSError, ValueError, KeyError, sqlite3.Error, argparse.ArgumentTypeError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
