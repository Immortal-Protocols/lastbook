"""Classify German map resources before the Lastbook pack drops raw OSM tags.

Use Lastbook's existing point classes. Its drinking-water layer shows taps,
not live availability, and its spring and well layers describe untested water.
Water points and firefighting tanks can stay in the pack without appearing as
ordinary drinking-water taps.
"""

from collections.abc import Callable
from typing import Protocol


class Tags(Protocol):
    def get(self, key: str) -> str | None: ...


# Missing access tags do not establish opening hours. OSM's dedicated
# drinking_water amenity already describes a drinking-water source.
PUBLIC_ACCESS = {None, '', 'yes', 'permissive', 'designated'}
REFUGE_TYPES = {'weather_shelter', 'basic_hut'}
HUT_TYPES = {'alpine_hut', 'wilderness_hut'}


def _water_kind(tags: Tags, amenity: str | None, emergency: str | None) -> str | None:
    structure = tags.get('man_made')
    if structure == 'water_well' or (structure == 'pump' and emergency == 'drinking_water'):
        return 'water_well'
    if tags.get('natural') == 'spring':
        return 'spring'
    if emergency == 'drinking_water' or amenity == 'water_point':
        return 'water_point'
    if amenity == 'drinking_water':
        return 'drinking_water'
    if amenity == 'fountain' and tags.get('fountain') in {'drinking', 'bubbler'}:
        return 'drinking_water'
    if structure == 'drinking_fountain':
        return 'drinking_water'
    if structure == 'water_tap':
        return 'drinking_water' if tags.get('drinking_water') == 'yes' else 'water_point'
    return None


def _water_restricted(tags: Tags) -> bool:
    return (
        tags.get('drinking_water') not in {None, '', 'yes'}
        or tags.get('drinking_water:legal') == 'no'
        or bool(tags.get('drinking_water:conditional'))
        or any(tags.get(key) not in PUBLIC_ACCESS for key in ('access', 'foot'))
        or any(tags.get(key) for key in ('access:conditional', 'foot:conditional'))
        or any(tags.get(key) == 'yes' for key in ('disused', 'abandoned'))
        or tags.get('disused:amenity') == 'drinking_water'
        or tags.get('abandoned:amenity') == 'drinking_water'
    )


def classify_point(tags: Tags, upstream_classifier: Callable[[Tags], str | None]) -> str | None:
    """Preserve the regional builder's other classes and override resource ambiguities."""
    amenity = tags.get('amenity')
    emergency = tags.get('emergency')
    if emergency in {'water_tank', 'ambulance_station'}:
        return emergency
    if emergency == 'fire_hydrant':
        return None

    water_kind = _water_kind(tags, amenity, emergency)
    if water_kind is not None:
        return 'water_point' if _water_restricted(tags) else water_kind
    if amenity == 'fountain':
        return 'fountain'

    if amenity == 'shelter':
        # Follow Lastbook's merged #63 shelter rule and leave transit and
        # picnic structures out when those uses are explicit in the record.
        if (tags.get('public_transport') or tags.get('highway') == 'bus_stop'
                or tags.get('railway') == 'platform' or tags.get('tourism') == 'picnic_site'):
            return None
        shelter_type = tags.get('shelter_type')
        if shelter_type in REFUGE_TYPES or (not shelter_type and tags.get('name')):
            return 'shelter'
        return None
    if tags.get('tourism') in HUT_TYPES:
        return 'shelter'

    point_class = upstream_classifier(tags)
    # In German OSM data shop=chemist is a drugstore. The current Lastbook
    # Pharmacy layer combines the chemist and pharmacy classes.
    if point_class == 'chemist' and tags.get('shop') == 'chemist':
        return None
    if point_class is None and emergency == 'assembly_point':
        return 'assembly_point'
    return point_class
