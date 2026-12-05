"""Package and validate a local Lastbook map using Lastbook's archive rules."""

import argparse
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from build_region_pilot import file_sha256, verify_sha256


INSTALL_SHA256 = 'de9c61dca65b5f8a6f5ea23aaf77fa97a923f31bc0d138c293e2061b12df5fa2'
MANIFEST = 'map-set.json'


def installer_at(path):
    verify_sha256(path, file_sha256(path), INSTALL_SHA256)
    spec = spec_from_file_location('lastbook_install', path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def package_map(map_dir, archive, upstream_installer):
    if archive.resolve().is_relative_to(map_dir.resolve()):
        raise ValueError('Write the archive beside the map folder or to a separate folder')
    if os.path.lexists(archive):
        raise FileExistsError(f'{archive} already exists')
    install = installer_at(upstream_installer)
    manifest = install.check_map(map_dir)
    if not manifest['files'] or manifest.get('bytes') != sum(manifest['files'].values()):
        raise ValueError('The map manifest lists an incorrect payload size')
    receipt_path = map_dir.with_name(map_dir.name + '.build.json')
    receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
    if receipt['id'] != manifest['name'] or set(receipt['files']) != set(manifest['files']):
        raise ValueError('The map manifest and build receipt disagree')

    members = dict(manifest['files'])
    members[MANIFEST] = (map_dir / MANIFEST).stat().st_size
    manifest_hash = file_sha256(map_dir / MANIFEST)
    installed_bytes = sum(members.values())
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.lastbook-archive-', dir=archive.parent) as work:
        staged = Path(work) / archive.name
        with ZipFile(staged, 'x', compression=ZIP_DEFLATED, compresslevel=3) as zipped:
            for rel in sorted(members):
                zipped.write(map_dir / rel, rel)
        checked, _ = install.check_zip(staged, installed_bytes, install.map_member)
        if {info.filename: info.file_size for info, _ in checked} != members:
            raise ValueError('The archive member list does not match the map')
        with ZipFile(staged) as zipped:
            for rel in members:
                expected = manifest_hash if rel == MANIFEST else receipt['files'][rel]['sha256']
                with zipped.open(rel) as member:
                    observed = hashlib.file_digest(member, 'sha256').hexdigest()
                if observed != expected:
                    raise ValueError(f'{rel} archive member does not match its build SHA-256')
        if os.path.lexists(archive):
            raise FileExistsError(f'{archive} appeared during packaging')
        staged.rename(archive)
    return {'archive': str(archive.resolve()), 'bytes': archive.stat().st_size,
            'installed_bytes': installed_bytes, 'sha256': file_sha256(archive)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('map_dir', type=Path, help='map folder with sibling .build.json receipt')
    parser.add_argument('archive', type=Path, help='new map zip path')
    parser.add_argument('--lastbook-install', type=Path, required=True, help='pinned Lastbook engine/setup/install.py')
    args = parser.parse_args()
    try:
        report = package_map(args.map_dir.resolve(), args.archive, args.lastbook_install)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
