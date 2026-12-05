import unittest
from unittest.mock import Mock

from resource_classes import classify_point


class ResourceClassesTest(unittest.TestCase):
    def classify(self, tags, fallback=None):
        return classify_point(tags, lambda _: fallback)

    def test_public_water_sources_keep_their_physical_class(self):
        cases = [
            ({'amenity': 'drinking_water'}, 'drinking_water'),
            ({'amenity': 'drinking_water', 'seasonal': 'yes', 'water_source': 'main'},
             'drinking_water'),
            ({'amenity': 'fountain', 'fountain': 'drinking'}, 'drinking_water'),
            ({'man_made': 'drinking_fountain'}, 'drinking_water'),
            ({'man_made': 'water_tap', 'drinking_water': 'yes'}, 'drinking_water'),
            ({'man_made': 'water_tap'}, 'water_point'),
            ({'amenity': 'water_point'}, 'water_point'),
            ({'man_made': 'water_well', 'emergency': 'drinking_water'}, 'water_well'),
            ({'natural': 'spring'}, 'spring'),
            ({'natural': 'spring', 'amenity': 'drinking_water'}, 'spring'),
            ({'emergency': 'drinking_water', 'amenity': 'drinking_water'}, 'water_point'),
        ]
        for tags, expected in cases:
            with self.subTest(tags=tags):
                self.assertEqual(self.classify(tags), expected)

    def test_unknown_or_restricted_water_does_not_get_a_drinking_pin(self):
        restrictions = [
            {'drinking_water': 'no'},
            {'drinking_water': 'conditional'},
            {'drinking_water': 'boil'},
            {'drinking_water:legal': 'no'},
            {'drinking_water:conditional': 'no @ (Nov-Mar)'},
            {'access': 'private'},
            {'access': 'customers'},
            {'foot': 'no'},
            {'access:conditional': 'no @ (Nov-Mar)'},
            {'disused': 'yes'},
            {'disused:amenity': 'drinking_water'},
        ]
        for restriction in restrictions:
            with self.subTest(restriction=restriction):
                tags = {'amenity': 'drinking_water', **restriction}
                self.assertEqual(self.classify(tags, 'drinking_water'), 'water_point')
        self.assertEqual(self.classify({'natural': 'spring', 'drinking_water': 'no'}), 'water_point')
        self.assertEqual(self.classify({'man_made': 'water_well', 'access': 'private'}), 'water_point')
        self.assertIsNone(self.classify({'disused:amenity': 'drinking_water'}))

    def test_emergency_water_and_decorative_fountains_do_not_become_taps(self):
        self.assertEqual(self.classify({'emergency': 'water_tank', 'amenity': 'drinking_water'}),
                         'water_tank')
        self.assertIsNone(self.classify({'emergency': 'fire_hydrant', 'amenity': 'drinking_water'}))
        self.assertEqual(self.classify({'amenity': 'fountain', 'drinking_water': 'yes'}, 'drinking_water'),
                         'fountain')
        self.assertEqual(self.classify({'amenity': 'toilets', 'drinking_water': 'yes'}, 'toilet'),
                         'toilet')

    def test_shelters_and_ambulance_stations_keep_their_intended_meaning(self):
        cases = [
            ({'amenity': 'shelter', 'shelter_type': 'weather_shelter'}, 'shelter'),
            ({'amenity': 'shelter', 'name': 'Rotunda'}, 'shelter'),
            ({'amenity': 'shelter'}, None),
            ({'amenity': 'shelter', 'shelter_type': 'picnic_shelter'}, None),
            ({'amenity': 'shelter', 'shelter_type': 'public_transport'}, None),
            ({'amenity': 'shelter', 'highway': 'bus_stop', 'name': 'Station'}, None),
            ({'tourism': 'wilderness_hut'}, 'shelter'),
            ({'emergency': 'ambulance_station'}, 'ambulance_station'),
        ]
        for tags, expected in cases:
            with self.subTest(tags=tags):
                self.assertEqual(self.classify(tags, 'shelter'), expected)

    def test_existing_service_classes_and_prescriptions(self):
        cases = [
            ({'amenity': 'veterinary'}, 'veterinary'),
            ({'healthcare': 'doctor'}, 'doctors'),
            ({'amenity': 'hospital'}, 'hospital'),
            ({'amenity': 'police'}, 'police'),
            ({'shop': 'convenience'}, 'convenience'),
            ({'tourism': 'camp_site'}, 'camp_site'),
            ({'amenity': 'pharmacy'}, 'pharmacy'),
        ]
        for tags, point_class in cases:
            with self.subTest(tags=tags):
                upstream = Mock(return_value=point_class)
                self.assertEqual(classify_point(tags, upstream), point_class)
                upstream.assert_called_once_with(tags)
        self.assertIsNone(self.classify({'shop': 'chemist'}, 'chemist'))
        self.assertEqual(self.classify({'amenity': 'pharmacy', 'shop': 'chemist'}, 'pharmacy'),
                         'pharmacy')

    def test_assembly_points_keep_their_own_class(self):
        self.assertEqual(self.classify({'emergency': 'assembly_point'}), 'assembly_point')
        self.assertEqual(
            self.classify({'emergency': 'assembly_point', 'amenity': 'hospital'}, 'hospital'),
            'hospital',
        )


if __name__ == '__main__':
    unittest.main()
