#!/usr/bin/env python3
"""Build a Lastbook pilot map from a local OpenStreetMap extract."""

import argparse
import hashlib
import json
import multiprocessing
import os
import re
import tempfile
from contextlib import ExitStack
from pathlib import Path
from types import ModuleType

import resource_classes
from region_geometry_spill import configure_spill


BUILDER_SOURCE = (
    'https://raw.githubusercontent.com/AngryAnt3201/lastbook/'
    'de997abc9ad75fba742e11cd2cdb28d076ac08ba/tools/build_region_map.py'
)
BUILDER_SHA256 = '9cfa60ea680098aa6498358a64f1c59e8819f9c754fc22e315154d7a56df57ce'


def checksum_arg(value):
    if not re.fullmatch(r'[a-fA-F0-9]{64}', value):
        raise argparse.ArgumentTypeError('expected 64 hexadecimal characters')
    return value.lower()


def file_sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_sha256(path, actual, expected):
    if actual != expected:
        raise ValueError(f'{path} has SHA-256 {actual}, expected {expected}')


def load_builder(path, expected):
    source = path.read_bytes()
    actual = hashlib.sha256(source).hexdigest()
    verify_sha256(path, actual, expected)
    geometry = ModuleType('lastbook_region_geometry')
    geometry.__file__ = str(path)
    exec(compile(source, str(path), 'exec'), geometry.__dict__)
    upstream_classifier = geometry.poi_class

    def classify(tags):
        return resource_classes.classify_point(tags, upstream_classifier)

    geometry.poi_class = classify
    return geometry


def build_staged(args, scratch):
    geometry = load_builder(args.builder, args.builder_sha256)
    args.id = geometry.region_id(args.id)
    box = geometry.bbox(args.bbox)
    west, south, east, north = box
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError('--bbox must be within WGS84 longitude and latitude ranges')
    if not args.name.strip():
        raise ValueError('--name must contain a region name')
    if args.boundary is not None and args.boundary <= 0:
        raise ValueError('--boundary must be a positive OpenStreetMap relation ID')

    staged = scratch / 'output'
    with ExitStack() as resources:
        if args.disk_backed:
            configure_spill(geometry, scratch, resources)
        report = geometry.build(args, box, staged / args.id)
    if args.source_sha256:
        verify_sha256(args.pbf, report['source']['sha256'], args.source_sha256)

    report['geometry_builder'] = {'file': args.builder.name, 'sha256': args.builder_sha256}
    if args.builder_sha256 == BUILDER_SHA256:
        report['geometry_builder']['source'] = BUILDER_SOURCE
    report['geometry_storage'] = 'disk' if args.disk_backed else 'memory'
    rules_path = Path(resource_classes.__file__)
    report['point_classifier'] = {'file': rules_path.name, 'sha256': file_sha256(rules_path)}
    (staged / f'{args.id}.build.json').write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8'
    )
    return report


def build_disk_staged(args, scratch):
    # libosmium retains the named index's file descriptor. Use a child so
    # Windows releases that descriptor before the parent removes scratch.
    worker = multiprocessing.get_context('spawn').Process(target=build_staged, args=(args, scratch))
    worker.start()
    try:
        worker.join()
        if worker.exitcode:
            raise OSError(f'disk-backed geometry build exited with status {worker.exitcode}')
    finally:
        if worker.is_alive():
            worker.terminate()
            worker.join()
        worker.close()
    report = scratch / 'output' / f'{args.id}.build.json'
    return json.loads(report.read_text(encoding='utf-8'))


def build_pilot(args):
    if os.path.lexists(args.out):
        raise FileExistsError(f'{args.out} already exists. Choose a fresh --out path.')
    if not args.pbf.is_file():
        raise FileNotFoundError(f'{args.pbf} must be a local extract file')
    if args.source_sha256:
        verify_sha256(args.pbf, file_sha256(args.pbf), args.source_sha256)
    if args.disk_backed and args.builder_sha256 != BUILDER_SHA256:
        raise ValueError('--disk-backed requires the pinned Lastbook #80 builder')

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.lastbook-pilot-', dir=args.out.parent) as scratch:
        scratch = Path(scratch).resolve()
        report = build_disk_staged(args, scratch) if args.disk_backed else build_staged(args, scratch)
        if os.path.lexists(args.out):
            raise FileExistsError(f'{args.out} appeared during the build. Choose a fresh --out path.')
        (scratch / 'output').rename(args.out)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pbf', type=Path, help='local OpenStreetMap extract')
    parser.add_argument('--builder', type=Path, required=True, help='local pinned build_region_map.py')
    parser.add_argument('--builder-sha256', type=checksum_arg, default=BUILDER_SHA256,
                        help='expected digest of the supplied builder (default: Lastbook PR #80 pin)')
    parser.add_argument('--source-sha256', type=checksum_arg, help='expected digest of the local extract')
    parser.add_argument('--id', required=True, help='Lastbook region folder ID, such as DE-SL')
    parser.add_argument('--name', required=True, help='region name, such as Saarland')
    parser.add_argument('--bbox', required=True, help='west,south,east,north in WGS84 degrees')
    parser.add_argument('--boundary', type=int, help='OpenStreetMap boundary relation for place labels')
    parser.add_argument('--disk-backed', action='store_true', help='spill features and node index to scratch disk')
    parser.add_argument('--out', required=True, type=Path, help='fresh container for the map folder and receipt')
    parser.set_defaults(prefer='local', no_buildings=False)
    args = parser.parse_args()
    try:
        report = build_pilot(args)
    except (OSError, ValueError, argparse.ArgumentTypeError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
