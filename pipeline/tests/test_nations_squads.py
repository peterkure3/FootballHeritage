"""Official roster identity and missing-data checks."""
import importlib.util
import unittest

from etl.fetch_nations_squads import parse_squad


@unittest.skipUnless(importlib.util.find_spec('scrapling'), 'Optional source parser tests require requirements-scraping.txt')
class SquadTests(unittest.TestCase):
    def html(self, duplicate=False):
        rows = []
        for i in range(11):
            identifier = 0 if duplicate else i
            rows.append(f'<pk-table-row class="row--squadlist"><a title="Player {i}" href="/uefanationsleague/teams/players/{identifier}--player/"></a><pk-table-cell column-key="matches">-</pk-table-cell></pk-table-row>')
        return '<h1>England UEFA Nations League 2027</h1><h2>Goalkeepers</h2><pk-table class="table--squadlist">'+''.join(rows)+'</pk-table>'

    def test_official_roster_is_not_a_match_lineup(self):
        data = parse_squad(self.html(),'https://www.uefa.com/','2026-11-16T00:00:00+00:00')
        self.assertEqual(data['season_end_year'],2027)
        self.assertEqual(len(data['players']),11)
        self.assertFalse(data['confirmed_match_lineup'])
        self.assertIsNone(data['players'][0]['matches'])

    def test_duplicate_ids_and_empty_squads_rejected(self):
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            parse_squad(self.html(True),'https://www.uefa.com/','2026-11-16T00:00:00+00:00')
        with self.assertRaises(ValueError):
            parse_squad('<h1>England UEFA Nations League 2027</h1>','https://www.uefa.com/','2026-11-16T00:00:00+00:00')
