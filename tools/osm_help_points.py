"""Which OpenStreetMap features become help points, and of which class: one set of rules for every builder.

A builder that reads raw OpenStreetMap tags (from a .osm.pbf) imports this module instead of keeping its own
copy, so a fix or a new class lands in every map at once. The cases in app/tests/fixtures/osm_help_points.json
pin the rules down; app/tests/test_osm_help_points.py checks them.

The class has to say what the thing is, not what it is nearest to: an ambulance station is not a fire
station, and a firefighting water tank is not drinking water. Classes the map has no layer for
(`water_tank`, `water_point`, `ambulance_station`) are kept in the data anyway: a layer can be added
later, but a wrong class cannot be taken back once somebody is looking for a drink.

`classify` says why a feature was kept or left out. A rule starting `skip:` is a written decision to leave a
feature out; `NO_RULE` means no rule looks at its tags. `poi_class` gives only the class. `details` gives the
facts a help point carries beside its class: today only a hospital's emergency department (`er`, #419).

Raw tags these rules read, beyond the main key: `drinking_water` (on `amenity=drinking_water`), `shelter_type`
and `name` (on `amenity=shelter`), `emergency` (on `amenity=hospital`, for `er`). A Geofabrik GeoPackage carries only `fclass` and `name`, so builders that
start from one (tools/build_map.py, tools/build_places_gpkg.py) cannot apply them.
"""
from typing import NamedTuple, Optional

AMENITY = {'hospital', 'clinic', 'doctors', 'dentist', 'pharmacy', 'police', 'fire_station',
           'shelter', 'toilets', 'fuel', 'ranger_station', 'community_centre', 'social_facility',
           'water_point'}
EMERGENCY = ('ambulance_station', 'water_tank')
SHOP = {'supermarket', 'convenience', 'hardware', 'doityourself'}
TOURISM = ('alpine_hut', 'wilderness_hut', 'camp_site')
REFUGE = ('weather_shelter', 'basic_hut')
NO_RULE = 'no rule'


class Verdict(NamedTuple):
    cls: Optional[str]  # the `cls` value the map draws, or None
    rule: str           # the rule that decided


def classify(tags):
    """The class and the rule that decided it, for a mapping of tags (a dict or an osmium TagList)."""
    a = tags.get('amenity')
    if a == 'drinking_water':
        # `drinking_water=no` on a tap or water point means exactly that: it is water, not a drink.
        if tags.get('drinking_water') == 'no':
            return Verdict('water_point', 'amenity=drinking_water + drinking_water=no')
        return Verdict('drinking_water', 'amenity=drinking_water')
    if a in AMENITY:
        if a == 'shelter':
            # amenity=shelter is a bus shelter in much of the world. A real refuge is either tagged as one,
            # or carries a name; an anonymous shelter with no type is street furniture.
            kind = tags.get('shelter_type')
            if kind in REFUGE:
                return Verdict('shelter', 'amenity=shelter + shelter_type')
            if kind:
                return Verdict(None, f'skip: shelter_type={kind}')
            if not tags.get('name'):
                return Verdict(None, 'skip: unnamed shelter')
            return Verdict('shelter', 'amenity=shelter + name')
        return Verdict(a, 'amenity')
    e = tags.get('emergency')
    if e in EMERGENCY:
        return Verdict(e, 'emergency')
    s = tags.get('shop')
    if s in SHOP:
        return Verdict('supermarket' if s in ('supermarket', 'convenience') else s, 'shop')
    t = tags.get('tourism')
    if t in TOURISM:
        return Verdict('camp_site' if t == 'camp_site' else 'shelter', 'tourism')
    return Verdict(None, NO_RULE)


def poi_class(tags):
    """The `cls` value the map draws, or None."""
    return classify(tags).cls


ER = ('yes', 'no')  # a hospital's emergency department: confirmed, or explicitly none. Absent = unknown.


def details(tags):
    """The facts a help point carries beside its class, as {field: value}; a field the tags don't settle is absent.

    `er`: whether a hospital has an emergency department. Only an explicit `emergency=yes` or `emergency=no` on
    `amenity=hospital` counts. A missing tag, or any other value, is unknown, never no: most hospitals are not
    tagged, and a hospital pin alone does not confirm an emergency department. tools/build_places_civic.py writes
    the same values from HIFLD, which can confirm one but never says none.
    """
    if tags.get('amenity') != 'hospital':
        return {}
    er = (tags.get('emergency') or '').strip().lower()
    return {'er': er} if er in ER else {}
