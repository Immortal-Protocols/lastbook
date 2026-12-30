"""Offline namespace contract. All installs below are synthetic and use disposable directories."""
import ast
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from engine import address_search
from engine.setup import manifest
from tools import region_namespace as ns

ROOT = Path(__file__).resolve().parents[2]
STATES = dict(zip(address_search.STATE_CODES, address_search.STATE_NAMES, strict=True))
COUNTRY_NAMES = {'CO': 'Colombia', 'GE': 'Georgia', 'GA': 'Gabon'}


def state(code):
    return {'maps': [{'id': code, 'kind': 'state'}],
            'address_indexes': [{'id': code, 'kind': 'state-addresses'}]}


def region(map_id, index_id, country, subdivision=None, scheme='fixture-1'):
    index = {'id': index_id, 'country': country, 'scheme': scheme}
    if subdivision:
        index['subdivision'] = subdivision
    return {'maps': [{'id': map_id, 'country': country, 'address_indexes': [index_id]}],
            'address_indexes': [index]}


def together(*catalogs):
    return {key: [row for catalog in catalogs for row in catalog[key]] for key in ('maps', 'address_indexes')}


class NamespaceTests(unittest.TestCase):
    def test_inventory_from_both_us_tables(self):
        # The publisher imports fcntl. Read its literal NAMES = dict(...) without running it.
        tree = ast.parse((ROOT / 'packaging/state_maps.py').read_text(encoding='utf-8'))
        names = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                     and getattr(n.targets[0], 'id', None) == 'NAMES')
        publisher = {kw.arg: ast.literal_eval(kw.value) for kw in names.keywords}
        self.assertEqual(publisher, STATES)
        self.assertEqual(len(STATES), 52)
        self.assertEqual(ns.US_CODES, STATES.keys())
        self.assertEqual(len(ns.COUNTRIES), 249)

        plan = json.loads((ROOT / 'docs/regions-global-overrides-proposed.json').read_bytes())
        countries = json.loads((ROOT / 'packaging/europe-countries.json').read_bytes())['countries']
        collisions = plan['us_code_collisions']
        for table in (publisher, STATES):
            overlap = table.keys() & ns.COUNTRIES
            self.assertEqual(overlap, collisions.keys())
            self.assertEqual(len(overlap), 27)
            self.assertEqual({k for k in overlap if table[k] == collisions[k]['iso']}, {'PR'})
            self.assertEqual({k: table[k] for k in overlap}, {k: v['us'] for k, v in collisions.items()})
            shared = {(code, c['iso'], title) for code, title in table.items()
                      for c in countries.values() if title.casefold() == c['title'].casefold()}
            self.assertEqual(shared, {('GA', 'GE', 'Georgia')})
            self.assertEqual(collisions['GA']['iso'], 'Gabon')

    def test_all_legacy_slots_reserved_even_in_a_later_catalog(self):
        for code in ns.US_CODES:
            installed = ns.validate_catalog(state(code))
            for key in installed:
                with self.subTest(code=code, key=key):
                    self.assertEqual(installed[key][code]['subdivision'], 'US-' + code)
                    foreign = {'id': code, 'country': code if code in ns.COUNTRIES else 'GE',
                               'scheme': 'fixture-1', 'address_indexes': []}
                    with self.assertRaises(ValueError):
                        ns.validate_catalog({key: [foreign]})
                    with self.assertRaises(ValueError):
                        ns.merge_registry(installed, {key: [foreign]})
        for entry in [{'id': 'CO', 'kind': 'country'}, {'id': 'CO', 'subdivision': 'US-CA'}]:
            with self.assertRaises(ValueError):
                ns.validate_catalog({'maps': [entry]})

    def test_country_and_subdivision_are_required_to_agree(self):
        for field, value in [('country', None), ('country', 'co'), ('country', 'ZZ'),
                             ('subdivision', 'DC'), ('subdivision', 'US-CO'), ('subdivision', 'CO-'),
                             ('subdivision', 'CO-dc'), ('scheme', ''), ('scheme', None)]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                row = region('country-co', 'CO-DC', 'CO', 'CO-DC')['address_indexes'][0]
                ns.validate_catalog({'address_indexes': [{**row, field: value}]})
        for name in ('GE', 'ge', 'GA-ALL', 'GE-', 'GE-../x', 'GE-x\\y', 'GE-1.', 'GE-' + 'a' * 49):
            with self.subTest(name=name), self.assertRaises(ValueError):
                ns.validate_catalog(region('eu-ge', name, 'GE'))

    def test_links_are_exact_and_scoped(self):
        catalog = together(region('eu-de', 'DE-BE', 'DE', 'DE-BE', 'de-1'), state('DE'))
        germany = catalog['maps'][0]
        catalog['address_indexes'].append({'id': 'DE-BY', 'country': 'DE', 'subdivision': 'DE-BY', 'scheme': 'de-1'})
        germany['address_indexes'] = ['DE-BY', 'DE-BE']
        maps = ns.validate_catalog(catalog)['maps']
        self.assertEqual(maps['eu-de']['address_indexes'], ['DE-BY', 'DE-BE'])
        self.assertEqual(maps['DE']['address_indexes'], ['DE'])
        germany['subdivision'] = 'DE-BE'
        for links in (['DE-BY'], ['DE'], ['DE-be'], ['DE-NW'], ['DE-BE', 'DE-BE'], 'DE-BE', None):
            with self.subTest(links=links), self.assertRaises(ValueError):
                germany['address_indexes'] = links
                ns.validate_catalog(catalog)
        germany['address_indexes'] = []
        self.assertEqual(ns.validate_catalog(catalog)['maps']['eu-de']['address_indexes'], [])
        del germany['address_indexes']
        with self.assertRaises(ValueError):
            ns.validate_catalog(catalog)

    def test_catalog_and_registry_refuse_duplicate_spellings(self):
        for first, second in [('CO', 'co'), ('DE-BE', 'de-be'), ('NL-FL', 'nl-fl'), ('PT-20w', 'PT-20W')]:
            for key in ('maps', 'address_indexes'):
                with self.subTest(key=key, name=first):
                    row = state(first)[key][0] if first == 'CO' else {
                        'id': first, 'country': first[:2], 'scheme': 'fixture-1', 'address_indexes': []}
                    installed = ns.validate_catalog({key: [row]})
                    other = {**row, 'id': second}
                    with self.assertRaisesRegex(ValueError, 'duplicate'):
                        ns.validate_catalog({key: [row, row]})
                    with self.assertRaisesRegex(ValueError, 'case alias'):
                        ns.validate_catalog({key: [row, other]})
                    with self.assertRaisesRegex(ValueError, 'case alias'):
                        ns.merge_registry(installed, {key: [other]})
                    self.assertEqual(list(installed[key]), [first])

    def test_registry_refuses_reassignment_with_identical_spelling(self):
        base = region('country-pt', 'PT-20w', 'PT', 'PT-20')
        registry = ns.validate_catalog(base)
        for key, change in [('maps', {'subdivision': 'PT-20'}), ('address_indexes', {'subdivision': 'PT-30'}),
                            ('address_indexes', {'scheme': 'another'})]:
            with self.subTest(key=key, change=change), self.assertRaises(ValueError):
                ns.merge_registry(registry, {key: [{**base[key][0], **change}]})

    def test_registry_checks_stored_keys_before_merging(self):
        for key in ('maps', 'address_indexes'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'registry key'):
                ns.merge_registry({key: {'co': {'id': 'CO'}}}, state('CO'))

    def test_only_legacy_maps_can_acquire_a_same_id_default(self):
        maps = [{'id': 'CO'}, {'id': 'DE-BE', 'country': 'DE', 'address_indexes': []}]
        indexes = [{'id': 'CO'}, {'id': 'DE-BE', 'country': 'DE', 'scheme': 'de-1'}]
        registry = ns.validate_catalog({'maps': maps})
        merged = ns.merge_registry(registry, {'address_indexes': indexes})
        self.assertEqual(merged['maps']['CO']['address_indexes'], ['CO'])
        self.assertEqual(merged['maps']['DE-BE']['address_indexes'], [])
        self.assertNotIn('address_indexes', registry['maps']['CO'])

    def test_legacy_feed_reaches_the_v1_reader_with_state_defaults_intact(self):
        old = together(state('CA'), state('TX'), state('CO'))
        old['address_indexes'][0]['title'] = 'California'
        mixed = together(old, region('country-co', 'CO-DC', 'CO', 'CO-DC'), region('eu-ge', 'GE-ALL', 'GE'))
        unfiltered = dict(mixed, version=1, published='2026-12-29')
        self.assertIsNone(manifest.validate(unfiltered))
        filtered = ns.legacy_catalog(unfiltered)
        self.assertEqual(filtered, dict(old, version=1, published='2026-12-29'))
        self.assertEqual(len(mixed['address_indexes']), 5)
        accepted = manifest.validate(filtered)
        self.assertIsNotNone(accepted)
        reader = manifest.Manifest(accepted, remote=None)
        self.assertEqual([entry['id'] for entry in reader.current['maps']], ['CA', 'TX', 'CO'])
        for entry in reader.current['maps']:
            self.assertEqual(reader.address_index(entry['id'])['id'], entry['id'])
        self.assertIsNone(reader.address_index('country-co'))
        self.assertIsNone(reader.address_index('GE-ALL'))


def read_db(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True))


def installed(geo):
    """Rediscover fixture identities from map receipts and SQLite metadata after each operation."""
    maps, indexes = [], []
    for path in (geo / 'maps').glob('*/map-set.json'):
        info = json.loads(path.read_bytes())
        if info.pop('name') != path.parent.name:
            raise ValueError('map receipt mismatch')
        maps.append(dict(info, id=path.parent.name))
    for path in (geo / 'addresses').glob('*.sqlite'):
        with read_db(path) as db:
            has_meta = db.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone()
            meta = dict(db.execute('SELECT key,value FROM meta')) if has_meta else {}
        entry = {'id': path.stem}
        if 'norm' in meta:
            entry['scheme'] = meta['norm']
        for field in ('country', 'subdivision'):
            if field in meta:
                entry[field] = meta[field]
        indexes.append(entry)
    return ns.validate_catalog({'maps': maps, 'address_indexes': indexes})


def install(geo, catalog, city):
    """Write a one-map, one-index release. State fixtures use pre-namespace files and receipts."""
    ns.check_staging(geo, ns.validate_catalog(catalog))
    ns.merge_registry(installed(geo), catalog)
    region_map, = catalog['maps']
    index, = catalog['address_indexes']
    name = index['id']
    unit = geo / 'maps' / region_map['id']
    path = geo / 'addresses' / (name + '.sqlite')
    receipt = path.with_suffix('.json')
    with tempfile.TemporaryDirectory(dir=geo.parent) as tmp:
        stage = Path(tmp)
        with closing(sqlite3.connect(stage / path.name)) as db, db:
            db.execute('CREATE TABLE addr(num,street,norm,city,state,zip,lat,lon)')
            db.execute("INSERT INTO addr VALUES ('12','Main','main',?,?,'',1.0,2.0)", (city, name))
            if 'country' in index:
                meta = {'country': index['country'], 'norm': index['scheme']}
                if 'subdivision' in index:
                    meta['subdivision'] = index['subdivision']
                db.execute('CREATE TABLE meta(key PRIMARY KEY,value)')
                db.executemany('INSERT INTO meta VALUES (?,?)', meta.items())
        digest = hashlib.sha256((stage / path.name).read_bytes()).hexdigest()
        data = {'files': {f'Lastbook-Addresses-{name}.zip': digest}}
        (stage / receipt.name).write_text(json.dumps(data), encoding='ascii')
        marker = dict(region_map, title=city)
        marker['name'] = marker.pop('id')
        (stage / 'map-set.json').write_text(json.dumps(marker), encoding='ascii')
        unit.mkdir(parents=True, exist_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        for dest in (path, receipt, unit / 'map-set.json'):
            (stage / dest.name).replace(dest)


def remove(geo, map_id, index_id=None, *, keep_shared=False):
    """Preflight surviving map links before removing explicit products; never glob by prefix."""
    registry = installed(geo)
    plan = ns.plan_removal(
        registry,
        map_ids=(map_id,) if map_id is not None else (),
        index_ids=(index_id,) if index_id is not None else (),
        keep_shared=keep_shared,
    )
    for mid in plan['maps']:
        unit = geo / 'maps' / registry['maps'][mid]['id']
        (unit / 'map-set.json').unlink()
        unit.rmdir()
    for iid in plan['address_indexes']:
        name = registry['address_indexes'][iid]['id']
        for suffix in ('.sqlite', '.json'):
            (geo / 'addresses' / (name + suffix)).unlink()
    return plan


def search(geo, query, **scope):
    # A tiny exact street lookup isolates routing from the production parsers and ranker.
    number, street, *tail = query.split(maxsplit=2)
    candidates = ns.search_indexes(installed(geo)['address_indexes'], *tail, schemes={'us', 'fixture-1'},
                                   state_names=STATES, country_names=COUNTRY_NAMES, **scope)
    hits = {}
    for name in candidates:
        with read_db(geo / 'addresses' / (name + '.sqlite')) as db:
            for city, in db.execute('SELECT city FROM addr WHERE num=? AND norm=?', (number, street.casefold())):
                hits[name] = city
    return hits


def snapshot(geo):
    return {path.relative_to(geo).as_posix(): path.read_bytes() for path in geo.rglob('*') if path.is_file()}


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.geo = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'derived/geo'
        self.geo.mkdir(parents=True)

    def test_existing_libraries_open_unchanged(self):
        for code in ('CA', 'TX', 'CO'):
            install(self.geo, state(code), STATES[code])
        before = snapshot(self.geo)
        for code in ('CA', 'TX', 'CO'):
            query = '12 Main ' + code
            self.assertEqual(search(self.geo, query), {code: STATES[code]})
            self.assertEqual(address_search.find_addresses(query, self.geo)[0]['detail'], STATES[code] + ', ' + code)
        self.assertEqual(snapshot(self.geo), before)

    def test_coexistence_across_upgrade_and_removal_in_either_order(self):
        for local, other, suffix in [
            ((state('CO'), 'Denver'), (region('country-co', 'CO-DC', 'CO', 'CO-DC'), 'Bogota'), 'CO'),
            ((state('GA'), 'Atlanta'), (region('eu-ge', 'GE-ALL', 'GE'), 'Tbilisi'), 'Georgia'),
        ]:
            for keep, change in [(local, other), (other, local)]:
                with self.subTest(keep=keep[1], change=change[1]):
                    geo = self.geo / keep[1]
                    query = '12 Main ' + suffix
                    keep_id = keep[0]['address_indexes'][0]['id']
                    index = change[0]['address_indexes'][0]
                    name = index['id']
                    map_id = change[0]['maps'][0]['id']
                    install(geo, *keep)
                    original = snapshot(geo)
                    install(geo, *change)
                    before = snapshot(geo)
                    self.assertEqual(len(before), 6)
                    self.assertEqual(search(geo, query), {keep_id: keep[1], name: change[1]})
                    for catalog, city in (local, other):
                        row = catalog['address_indexes'][0]
                        hits = search(geo, query, country=row.get('country', 'US'))
                        self.assertEqual(hits, {row['id']: city})
                    install(geo, change[0], 'Updated')
                    after = snapshot(geo)
                    self.assertEqual({k: after[k] for k in original}, original)
                    changed = {f'maps/{map_id}/map-set.json', f'addresses/{name}.sqlite', f'addresses/{name}.json'}
                    self.assertEqual({k for k in before if before[k] != after[k]}, changed)
                    self.assertEqual(search(geo, query), {keep_id: keep[1], name: 'Updated'})
                    remove(geo, map_id, name)
                    self.assertFalse((geo / 'maps' / map_id).exists())
                    self.assertEqual(snapshot(geo), original)
                    self.assertEqual(search(geo, query), {keep_id: keep[1]})

    def test_georgia_and_gabon(self):
        install(self.geo, state('GA'), 'Atlanta')
        install(self.geo, region('eu-ge', 'GE-ALL', 'GE'), 'Tbilisi')
        install(self.geo, region('country-ga', 'GA-ALL', 'GA'), 'Libreville')
        self.assertEqual(search(self.geo, '12 Main Georgia'), {'GA': 'Atlanta', 'GE-ALL': 'Tbilisi'})
        self.assertEqual(search(self.geo, '12 Main GA'), {'GA': 'Atlanta', 'GA-ALL': 'Libreville'})
        for suffix, name in [('US-GA', 'GA'), ('GE', 'GE-ALL'), ('Gabon', 'GA-ALL')]:
            self.assertEqual(list(search(self.geo, '12 Main ' + suffix)), [name])
        self.assertEqual(search(self.geo, '12 Main GA', country='GA'), {'GA-ALL': 'Libreville'})

    def test_qualified_us_file_and_unsupported_scheme(self):
        install(self.geo, region('US-CO', 'US-CO', 'US', 'US-CO', 'us'), 'Denver')
        install(self.geo, region('country-co', 'CO-DC', 'CO', 'CO-DC'), 'Bogota')
        install(self.geo, region('country-pt', 'PT-20w', 'PT', 'PT-20', 'unknown'), 'Azores')
        self.assertEqual(search(self.geo, '12 Main'), {'US-CO': 'Denver', 'CO-DC': 'Bogota'})
        self.assertEqual(search(self.geo, '12 Main CO', subdivision='US-CO'), {'US-CO': 'Denver'})
        self.assertEqual(search(self.geo, '12 Main Colorado'), {'US-CO': 'Denver'})
        self.assertEqual(search(self.geo, '12 Main CO-DC'), {'CO-DC': 'Bogota'})
        self.assertEqual(search(self.geo, '12 Main CO', country='CO', subdivision='US-CO'), {})

    def test_disk_spelling_is_checked_before_staging(self):
        for name in ('CO', 'DE-BE'):
            catalog = state(name) if name == 'CO' else region(name, name, 'DE', name)
            for i, relative in enumerate(('maps/{}', 'addresses/{}.sqlite', 'addresses/{}.json')):
                with self.subTest(name=name, path=relative):
                    geo = self.geo / f'{name}-{i}'
                    existing = geo / relative.format(name.lower())
                    existing.parent.mkdir(parents=True)
                    if relative.startswith('maps/'):
                        existing.mkdir()
                        existing = existing / 'marker'
                    existing.write_bytes(b'untouched')
                    before = snapshot(geo)
                    with self.assertRaisesRegex(ValueError, 'case alias'):
                        install(geo, catalog, 'Replacement')
                    self.assertEqual(snapshot(geo), before)

    def test_case_only_upgrade_preserves_the_installed_pair(self):
        install(self.geo, region('country-pt', 'PT-20w', 'PT', 'PT-20'), 'Original')
        before = snapshot(self.geo)
        with self.assertRaisesRegex(ValueError, 'case alias'):
            install(self.geo, region('country-pt', 'PT-20W', 'PT', 'PT-20'), 'Replacement')
        self.assertEqual(snapshot(self.geo), before)

    def test_partial_pair_blocks_upgrade(self):
        install(self.geo, state('CO'), 'Denver')
        (self.geo / 'addresses/CO.json').unlink()
        before = snapshot(self.geo)
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            install(self.geo, state('CO'), 'Updated')
        self.assertEqual(snapshot(self.geo), before)

    def test_shared_index_survives_removal_of_one_linked_map(self):
        install(self.geo, region('eu-de', 'DE-BE', 'DE', 'DE-BE'), 'Berlin')
        # Second map unit in Germany explicitly links the same installed DE-BE address index.
        second = {'maps': [{'id': 'DE-BE', 'country': 'DE', 'subdivision': 'DE-BE', 'address_indexes': ['DE-BE']}],
                  'address_indexes': [{'id': 'DE-BE', 'country': 'DE', 'subdivision': 'DE-BE', 'scheme': 'fixture-1'}]}
        install(self.geo, second, 'Berlin')
        before = snapshot(self.geo)
        with self.assertRaisesRegex(ValueError, 'still referenced'):
            remove(self.geo, 'eu-de', 'DE-BE')
        self.assertEqual(snapshot(self.geo), before)

        plan = remove(self.geo, 'eu-de', 'DE-BE', keep_shared=True)
        self.assertEqual(plan['maps'], ['eu-de'])
        self.assertEqual(plan['address_indexes'], [])
        self.assertEqual(plan['retained_indexes'], ['DE-BE'])
        self.assertFalse((self.geo / 'maps/eu-de').exists())
        surviving = installed(self.geo)
        self.assertEqual(list(surviving['maps']), ['DE-BE'])
        self.assertEqual(list(surviving['address_indexes']), ['DE-BE'])
        self.assertEqual(search(self.geo, '12 Main DE-BE'), {'DE-BE': 'Berlin'})


if __name__ == '__main__':
    unittest.main()
