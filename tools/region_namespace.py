"""Offline reference for docs/REGION-NAMESPACING.md. No Setup imports or library writes."""
import re
from pathlib import Path


# Frozen independently of the two runtime/build tables, compared in test_region_namespace.
US_CODES = frozenset("""
AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE
NV NH NJ NM NY NC ND OH OK OR PA PR RI SC SD TN TX UT VT VA WA WV WI WY
""".split())

# ISO 3166-1 alpha-2 snapshot pinned by inventory.iso_codes in regions-global-overrides-proposed.json.
COUNTRIES = frozenset("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS
BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE
EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM
HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC
LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA
NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW
SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO
TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
""".split())


def _claim(spellings, name):
    """Compare strings, even on a case-sensitive host. Keep the exact published spelling."""
    if not isinstance(name, str) or not name:
        raise ValueError('missing or invalid ID')
    prior = spellings.setdefault(name.casefold(), name)
    if prior != name:
        raise ValueError(f'case alias: {prior} and {name}')


def _entry(raw, *, is_map):
    """Resolve old state metadata in memory only. New IDs have a country-qualified spelling."""
    name = raw['id']
    entry = dict(raw)
    if name in US_CODES:
        kinds = ('state',) if is_map else ('state', 'state-addresses')
        expected = {'country': 'US', 'subdivision': 'US-' + name}
        if not is_map:
            expected['scheme'] = 'us'
        if entry.get('kind', 'state') not in kinds or any(entry.get(k, v) != v for k, v in expected.items()):
            raise ValueError(f'reserved state ID: {name}')
        return {**entry, **expected}

    country = entry.get('country')
    sub = entry.get('subdivision')
    if not isinstance(country, str) or country not in COUNTRIES:
        raise ValueError(f'invalid country for {name}')
    if sub is not None:
        if not isinstance(sub, str) or not re.fullmatch(country + r'-[A-Z0-9]{1,3}', sub):
            raise ValueError(f'invalid subdivision for {name}')
        if country == 'US' and sub[3:] not in US_CODES:
            raise ValueError(f'unknown US state for {name}')
    regional = re.fullmatch(country + r'-[A-Za-z0-9_]{1,48}', name)
    country_map = is_map and re.fullmatch(r'(country|eu|na)-' + country.lower(), name)
    if not regional and not country_map:
        raise ValueError(f'expected a qualified ID for {country}: {name}')
    if is_map and 'address_indexes' not in entry:
        raise ValueError(f'missing address_indexes for {name}')
    if not is_map and (not isinstance(entry.get('scheme'), str) or not entry['scheme'].strip()):
        raise ValueError(f'missing normalization scheme for {name}')
    return entry


def _merge(key, existing, incoming):
    if not isinstance(existing, dict) or not isinstance(incoming, list):
        raise ValueError(f'invalid {key} collection')
    entries, spellings = {}, {}
    for name, row in existing.items():
        _claim(spellings, name)
        if not isinstance(row, dict) or row.get('id') != name:
            raise ValueError(f'registry key does not match ID: {name}')
        entries[name] = _entry(row, is_map=key == 'maps')
    seen = set()
    for row in incoming:
        name = row.get('id') if isinstance(row, dict) else None
        _claim(spellings, name)
        if name in seen:
            raise ValueError(f'duplicate {key} ID: {name}')
        seen.add(name)
        entry = _entry(row, is_map=key == 'maps')
        old = entries.get(name)
        if old and any(old.get(k) != entry.get(k) for k in ('country', 'subdivision', 'scheme')):
            raise ValueError(f'changed identity for {name}')
        entries[name] = entry
    return entries


def merge_registry(registry, catalog):
    """Return a new registry keyed by exact IDs. Only the same product can update an occupied slot."""
    if not isinstance(registry, dict) or not isinstance(catalog, dict):
        raise ValueError('expected a registry and catalog')
    result = {key: _merge(key, registry.get(key, {}), catalog.get(key, []))
              for key in ('address_indexes', 'maps')}

    indexes = result['address_indexes']
    for name, region in result['maps'].items():
        # Missing links are allowed only on legacy state maps.
        if 'address_indexes' not in region and name in indexes:
            region['address_indexes'] = [name]
        links = region.get('address_indexes', [])
        if (not isinstance(links, list) or not all(isinstance(link, str) for link in links)
                or len(set(links)) != len(links)):
            raise ValueError(f'invalid address_indexes for {name}')
        for link in links:
            index = indexes.get(link)
            if not index or index['country'] != region['country'] or (
                    region.get('subdivision') and index.get('subdivision') != region['subdivision']):
                raise ValueError(f'invalid address index for {name}: {link}')
    return result


def validate_catalog(catalog):
    """Validate the namespace portion of a complete catalog, including exact map links."""
    return merge_registry({}, catalog)


def legacy_catalog(catalog):
    """Publisher-side v1 view. Keep the original state payloads, packs and models."""
    validate_catalog(catalog)
    view = dict(catalog, version=1)
    for key in ('maps', 'address_indexes'):
        view[key] = [row for row in catalog.get(key, []) if row['id'] in US_CODES]
    return view


def check_staging(geo, registry):
    """Preflight candidate names against directory entries before creating or replacing files."""
    for key, folder in (('maps', 'maps'), ('address_indexes', 'addresses')):
        spellings = {}
        for name in registry[key]:
            _claim(spellings, name)
        root = Path(geo) / folder
        if not root.exists():
            continue
        files = set()
        for path in root.iterdir():
            if key == 'maps':
                _claim(spellings, path.name)
            elif path.suffix.casefold() in ('.sqlite', '.json'):
                _claim(spellings, path.stem)
                if path.suffix != path.suffix.casefold():
                    raise ValueError(f'noncanonical extension: {path.name}')
                files.add(path.name)
        if key == 'address_indexes':
            for name in registry[key]:
                if (name + '.sqlite' in files) != (name + '.json' in files):
                    raise ValueError(f'incomplete address pair for {name}')


def plan_removal(registry, *, map_ids=(), index_ids=(), keep_shared=False):
    """Preflight explicit removals so a shared address index is never deleted out from under a surviving map."""
    maps = registry.get('maps', {})
    indexes = registry.get('address_indexes', {})
    drop_maps = list(dict.fromkeys(map_ids))
    drop_indexes = list(dict.fromkeys(index_ids))
    for name in drop_maps:
        if name not in maps:
            raise ValueError(f'unknown map ID: {name}')
    for name in drop_indexes:
        if name not in indexes:
            raise ValueError(f'unknown address index ID: {name}')
    surviving = {name: row for name, row in maps.items() if name not in drop_maps}
    referenced = {}
    for map_name, row in surviving.items():
        for link in row.get('address_indexes', []):
            referenced.setdefault(link, []).append(map_name)
    remove_indexes, retained = [], []
    for name in drop_indexes:
        holders = referenced.get(name)
        if holders:
            if keep_shared:
                retained.append(name)
                continue
            joined = ', '.join(sorted(holders))
            raise ValueError(f'address index {name} is still referenced by surviving map(s): {joined}')
        remove_indexes.append(name)
    return {'maps': drop_maps, 'address_indexes': remove_indexes, 'retained_indexes': retained}


def search_indexes(indexes, qualifier='', *, country=None, subdivision=None, schemes, state_names, country_names):
    """Select all eligible IDs before ranking. A text qualifier can have more than one reading."""
    for name, index in indexes.items():
        cc, sub = index['country'], index.get('subdivision')
        if index['scheme'] not in schemes:
            continue
        if (country is not None and cc != country) or (subdivision is not None and sub != subdivision):
            continue
        labels = [cc, country_names.get(cc, '')]
        if sub:
            labels.append(sub)
            if cc == 'US':
                labels.extend((sub[3:], state_names.get(sub[3:], '')))
        if not qualifier or qualifier.casefold() in {label.casefold() for label in labels}:
            yield name
