"""Loading the same odds file every day must not grow the odds table."""
import unittest

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from etl.load_to_db import parse_quote_times, upsert_odds


class OddsLoadTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', poolclass=StaticPool)
        self.now = pd.Timestamp.now(tz='UTC').floor('s')
        self.kickoff = (self.now + pd.Timedelta(days=1)).normalize() + pd.Timedelta(hours=15)
        with self.engine.begin() as connection:
            connection.execute(text('''CREATE TABLE matches (match_id INTEGER PRIMARY KEY, date TIMESTAMP,
                home_team TEXT, away_team TEXT, sport_type TEXT)'''))
            connection.execute(text('''CREATE TABLE odds (id INTEGER PRIMARY KEY, match_id INTEGER,
                bookmaker TEXT, home_win FLOAT, draw FLOAT, away_win FLOAT, updated_at TIMESTAMP)'''))
            connection.execute(text("INSERT INTO matches VALUES (1, :date, 'Arsenal', 'Chelsea', 'football')"),
                               {'date': self.kickoff.strftime('%Y-%m-%d %H:%M:%S')})

    def tearDown(self):
        self.engine.dispose()

    def quote(self, observed, **changes):
        return {'match_id': 'provider-id', 'home_team': 'Arsenal', 'away_team': 'Chelsea',
                'commence_time': self.kickoff.isoformat(), 'bookmaker': 'book', 'home_win': 2.0,
                'draw': 3.0, 'away_win': 4.0, 'updated_at': observed, **changes}

    def load(self, *quotes):
        upsert_odds(pd.DataFrame(list(quotes)), self.engine)
        with self.engine.connect() as connection:
            return connection.execute(text('SELECT bookmaker, home_win, updated_at FROM odds ORDER BY id')).all()

    def test_repeated_load_adds_only_new_quotes(self):
        first = self.quote(self.now.isoformat())
        self.assertEqual(len(self.load(first, first)), 1)
        self.assertEqual(len(self.load(first)), 1)
        rows = self.load(first, self.quote(self.now.isoformat(), bookmaker='other'),
                         self.quote((self.now + pd.Timedelta(minutes=5)).isoformat(), home_win=2.1))
        self.assertEqual([(row[0], row[1]) for row in rows], [('book', 2.0), ('other', 2.0), ('book', 2.1)])

    def test_old_and_undated_quotes_are_skipped(self):
        old = self.now - pd.Timedelta(days=8)
        self.assertEqual(self.load(self.quote(old.isoformat()), self.quote(old.strftime('%Y%m%d_%H%M%S')),
                                   self.quote(None), self.quote('unknown')), [])
        undated = self.quote(None)
        del undated['updated_at']
        self.assertEqual(self.load(undated), [])

    def test_fetch_stamp_is_stored_with_its_time(self):
        rows = self.load(self.quote(self.now.strftime('%Y%m%d_%H%M%S')))
        self.assertEqual(pd.Timestamp(rows[0][2]), self.now.tz_localize(None))

    def test_quote_times_accept_mixed_formats(self):
        parsed = parse_quote_times(pd.Series(['20251026_123906', '2025-10-26T14:00:00+02:00', None, 'x']))
        self.assertEqual(list(parsed[:2]), [pd.Timestamp('2025-10-26 12:39:06'), pd.Timestamp('2025-10-26 12:00:00')])
        self.assertTrue(parsed[2:].isna().all())


if __name__ == '__main__':
    unittest.main()
