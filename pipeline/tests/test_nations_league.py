"""Source scope, settlement semantics and honest missing-data checks."""
from datetime import datetime, timezone
import importlib.util
import json
import unittest

from etl.nations_league import oddalerts, oddsportal, player_context, team
from football_competitions import canonical_competition, PUBLIC_LEAGUES


def portal_page(event: dict) -> str:
    flight = '1:' + json.dumps({'events': [event]})
    return '<title>UEFA Nations League</title><script>self.__next_f.push(' + json.dumps([1, flight]) + ')</script>'


@unittest.skipUnless(importlib.util.find_spec('scrapling'), 'Optional source parser tests require requirements-scraping.txt')
class NationsLeagueTests(unittest.TestCase):
    def setUp(self):
        self.observed = '2026-11-14T12:00:00+00:00'
        self.event = {'id': 1, 'encodeEventId': 'abc', 'tournament-name': 'UEFA Nations League',
            'sport-id': 1, 'home-name': 'Ireland', 'away-name': 'Turkey',
            'date-start-timestamp': int(datetime(2026,11,15,19,45,tzinfo=timezone.utc).timestamp()),
            'event-stage-name': 'Scheduled', 'url': '/football/h2h/ireland/turkey/#abc', 'cols': '1|X|2',
            'odds': [{'bettingTypeId':1, 'scopeId':2, 'positionsWithProviders': {'0': {'3': {'odds': [2.5]}},
                '1': {'3': {'odds': {'1': 3.2}}}, '2': {'3': {'odds': {'2': 2.8}}}}}]}

    def parse(self, changes=None, observed=None):
        return oddsportal(portal_page({**self.event, **(changes or {})}),
                          'https://www.oddsportal.com/football/europe/uefa-nations-league/', observed or self.observed)

    def test_competition_aliases_and_country_scope(self):
        for alias in ['UNL','soccer_uefa_nations_league','Europe - UEFA Nations League']:
            self.assertEqual(canonical_competition(alias, 'Europe'), 'UEFA Nations League')
        self.assertIsNone(canonical_competition('UEFA Nations League', 'England'))
        self.assertIn(('Europe','UEFA Nations League'), PUBLIC_LEAGUES)

    def test_explicit_team_aliases(self):
        self.assertEqual(team('Turkey'), 'Türkiye')
        self.assertEqual(team('Ireland'), 'Republic of Ireland')
        self.assertEqual(team('Northern Ireland'), 'Northern Ireland')

    def test_prices_preserve_same_book_and_position(self):
        row = self.parse()['odds'][0]
        self.assertEqual([row[k] for k in ['home_win','draw','away_win']], [2.5,3.2,2.8])
        self.assertEqual(row['bookmaker'], 'oddsportal:3')
        self.assertTrue(row['prematch_verified'])

    def test_after_kickoff_prices_never_become_prematch(self):
        row = self.parse(observed='2026-11-16T00:00:00+00:00')['odds'][0]
        self.assertFalse(row['prematch_verified'])

    def test_requires_complete_same_book_triplet(self):
        self.event['odds'][0]['positionsWithProviders']['2'] = {'4': {'odds': {'2': 3.0}}}
        self.assertEqual(self.parse()['odds'], [])

    def test_other_market_periods_are_not_full_time_prices(self):
        self.event['odds'][0]['scopeId'] = 1
        self.assertEqual(self.parse()['odds'], [])

    def test_displayed_best_prices_are_labelled_as_aggregates(self):
        self.event['odds'] = []
        html = portal_page(self.event)+'<div><a href="/football/h2h/ireland/turkey/#abc">Ireland Turkey</a><ul><li><p>2.5</p></li><li><p>3.2</p></li><li><p>2.8</p></li></ul></div>'
        row = oddsportal(html,'https://www.oddsportal.com/',self.observed)['odds'][0]
        self.assertEqual(row['price_kind'],'aggregated_best_prices')
        self.assertEqual(row['bookmaker'],'oddsportal:displayed_best_across_books')

    def test_validates_regulation_halves(self):
        changes = {'event-stage-name':'Finished','homeResult':'2','awayResult':'1','partialresult':'1:0, 1:1'}
        self.assertEqual(self.parse(changes, '2026-11-16T00:00:00+00:00')['events'][0]['status'], 'FINISHED')
        changes['partialresult'] = '1:0, 0:1, 1:0'
        self.assertEqual(self.parse(changes)['events'][0]['status'], 'UNVERIFIED')

    def test_penalties_awarded_and_incomplete_scores_are_excluded(self):
        for changes in [{'event-stage-name':'After Penalties'}, {'event-stage-name':'Awarded'},
                        {'event-stage-name':'Finished','homeResult':'2','awayResult':'1','partialresult':None}]:
            self.assertEqual(self.parse(changes)['events'][0]['status'], 'UNVERIFIED')

    def test_cross_competition_payload_rejected(self):
        with self.assertRaises(ValueError):
            self.parse({'tournament-name': 'UEFA Champions League'})

    def test_future_finished_result_is_not_a_training_label(self):
        row = self.parse({'event-stage-name':'Finished','homeResult':'2','awayResult':'1',
                          'partialresult':'1:0, 1:1'})['events'][0]
        self.assertEqual(row['status'], 'UNVERIFIED')

    def test_challenge_page_is_not_empty_success(self):
        with self.assertRaises(ValueError):
            oddsportal('<title>Just a moment</title>', 'https://www.oddsportal.com/', self.observed)

    def test_player_rankings_are_not_a_confirmed_squad(self):
        row = player_context('<section id="lineups">Lineups will appear here</section>', 'https://www.oddalerts.com/', self.observed)
        self.assertIsNone(row['confirmed_squad'])
        self.assertEqual(row['lineup_status'], 'unavailable')

    def test_oddalerts_group_scores_only_and_no_fabricated_kickoff(self):
        base = '<title>UEFA Nations League</title><select id="competition-season-select"><option selected value="/fixtures">2024/2025</option></select>'
        def card(day, when='FT'):
            return '<a class="st-match" href="/match"><span class="st-match__when">'+day+' '+when+'</span><span class="st-match__teams"><span>Spain</span><span>England</span></span><span class="st-match__score"><span>2</span><span>1</span></span></a>'
        parsed = oddalerts(base+card('10 Sep')+card('10 Mar')+card('10 Oct','AET'), 'https://www.oddalerts.com/', self.observed)
        self.assertEqual(len(parsed['events']), 1)
        self.assertEqual(parsed['events'][0]['date'], '2024-09-10T00:00:00+00:00')


if __name__ == '__main__':
    unittest.main()
