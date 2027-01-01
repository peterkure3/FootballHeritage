"""Auditable Nations League parsers. No website JavaScript is executed here."""
from datetime import datetime, timezone
import json
import math
import re
from urllib.parse import urljoin

COMPETITION = 'UEFA Nations League'
ALIASES = {'Turkey': 'Türkiye', 'Turkiye': 'Türkiye', 'Ireland': 'Republic of Ireland',
           'Bosnia & Herzegovina': 'Bosnia and Herzegovina', 'Czechia': 'Czech Republic',
           'Türki̇ye': 'Türkiye'}


def team(name: str) -> str:
    name = ' '.join(name.split())
    return ALIASES.get(name, name)


def selector(html: str):
    from scrapling.parser import Selector
    return Selector(html)


def text(node, css: str) -> str:
    return ' '.join(n.get_all_text() for n in node.css(css)).strip()


def flight_objects(html: str) -> list[dict]:
    """Decode Next flight JSON as data, never eval the script wrapper."""
    decoder = json.JSONDecoder()
    objects = []
    for script in selector(html).css('script::text').getall():
        prefix = 'self.__next_f.push('
        if not script.startswith(prefix):
            continue
        chunk = json.loads(script[len(prefix):].rstrip().removesuffix(';').removesuffix(')'))
        if len(chunk) != 2 or not isinstance(chunk[1], str):
            continue
        for match in re.finditer(r'\{', chunk[1]):
            try:
                obj, _ = decoder.raw_decode(chunk[1], match.start())
            except ValueError:
                continue
            if isinstance(obj, dict):
                objects.append(obj)
    return objects


def oddsportal(html: str, url: str, observed_at: str) -> dict:
    page = selector(html)
    if COMPETITION not in text(page, 'title'):
        raise ValueError('Unexpected OddsPortal competition page')
    events, odds, seen = [], [], set()
    displayed = {}
    for anchor in page.css('a[href]'):
        identifier = re.search(r'#([A-Za-z0-9]+)/?$',anchor.attrib['href'])
        if not identifier:
            continue
        values = anchor.parent.css('ul > li p::text').getall()
        if len(values) == 3:
            try:
                prices = list(map(float,values))
            except ValueError:
                continue
            if all(math.isfinite(v) and v > 1 for v in prices):
                displayed[identifier[1]] = prices
    pagination = None
    for obj in flight_objects(html):
        if {'pageCount', 'activePage', 'hasPagination'} <= obj.keys():
            pagination = obj
        if 'home-name' not in obj or obj.get('encodeEventId') in seen:
            continue
        if obj.get('tournament-name') != COMPETITION or obj.get('sport-id') != 1:
            raise ValueError('Cross-competition event in Nations League data')
        seen.add(obj['encodeEventId'])
        kickoff = datetime.fromtimestamp(obj['date-start-timestamp'], timezone.utc)
        row = {'provider_match_id': str(obj['encodeEventId']), 'competition': 'UNL',
               'home_team': team(obj['home-name']), 'away_team': team(obj['away-name']),
               'date': kickoff.isoformat(), 'source_url': urljoin(url, obj['url']),
               'data_source': 'oddsportal:nations-league', 'observed_at': observed_at,
               'stage': obj.get('tournament-stage-name'), 'venue': obj.get('venue'),
               'venue_country': obj.get('venueCountry'),
               'status': 'SCHEDULED' if obj.get('event-stage-name') == 'Scheduled' else 'UNVERIFIED'}
        # Accept ordinary regulation finals only. AET/PEN/awarded/abandoned stay unlabelled.
        if obj.get('event-stage-name') == 'Finished' and not obj.get('info') and kickoff < datetime.fromisoformat(observed_at):
            scores = [str(obj.get(key, '')) for key in ['homeResult', 'awayResult']]
            partial = re.fullmatch(r'(\d+):(\d+), (\d+):(\d+)', obj.get('partialresult') or '')
            if all(v.isdigit() for v in scores) and partial:
                hg, ag = map(int, scores)
                halves = list(map(int, partial.groups()))
                if hg == halves[0]+halves[2] and ag == halves[1]+halves[3]:
                    row.update(home_score=hg, away_score=ag, status='FINISHED')
        events.append(row)
        markets = obj.get('odds') or []
        if not markets and obj['encodeEventId'] in displayed:
            values = displayed[obj['encodeEventId']]
            odds.append({**{k:row[k] for k in ['provider_match_id','competition','date','home_team','away_team','source_url']},
                **dict(zip(['home_win','draw','away_win'],values)),
                'bookmaker':'oddsportal:displayed_best_across_books','observed_at':observed_at,
                'price_kind':'aggregated_best_prices', 'prematch_verified':row['status']=='SCHEDULED' and datetime.fromisoformat(observed_at)<kickoff})
        # Positions are explicit 0=home, 1=draw, 2=away in the 1|X|2 market.
        if obj.get('cols') != '1|X|2' or not markets or any(
                market.get('bettingTypeId') != 1 or market.get('scopeId') != 2 for market in markets):
            continue
        positions = markets[0].get('positionsWithProviders', {})
        providers = set.intersection(*(set(positions.get(str(i), {})) for i in range(3)))
        for provider in sorted(providers):
            prices = []
            for i in range(3):
                raw = positions[str(i)][provider].get('odds', {})
                value = raw[0] if isinstance(raw, list) and len(raw) == 1 else (
                    raw.get(str(i)) if isinstance(raw, dict) else None)
                prices.append(value)
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
                   not math.isfinite(v) or v <= 1 for v in prices):
                continue
            prematch = row['status'] == 'SCHEDULED' and datetime.fromisoformat(observed_at) < kickoff
            kind = 'observed_pre_match' if prematch else ('archive_observed_after_kickoff'
                    if row['status'] == 'FINISHED' else 'live_or_status_unverified')
            odds.append({**{k:row[k] for k in ['provider_match_id','competition','date','home_team','away_team','source_url']},
                         'bookmaker': 'oddsportal:' + provider,
                         **dict(zip(['home_win','draw','away_win'], prices)),
                         'observed_at': observed_at, 'prematch_verified': prematch,
                         'price_kind': kind})
    if not events:
        raise ValueError('No supported OddsPortal event records')
    return {'events': events, 'odds': odds, 'pagination': pagination}


def oddalerts(html: str, url: str, observed_at: str) -> dict:
    page = selector(html)
    title = text(page, 'title')
    if COMPETITION not in title:
        raise ValueError('Unexpected OddAlerts competition page')
    selected = text(page, '#competition-season-select option[selected]')
    season = re.search(r'(20\d{2})/20\d{2}', selected)
    if not season:
        raise ValueError('Missing verified season identity')
    start = int(season[1])
    events, odds = [], []
    # JSON-LD carries exact UTC times for upcoming fixtures. Historical cards are date-only.
    dates = {}
    for script in page.css('script[type="application/ld+json"]::text').getall():
        obj = json.loads(script)
        for item in obj.get('itemListElement', []):
            event = item.get('item', {})
            if isinstance(event, dict) and event.get('@type') == 'SportsEvent':
                dates[(team(event['homeTeam']['name']), team(event['awayTeam']['name']))] = event['startDate']
    for card in page.css('a.st-match'):
        names = [team(n.get_all_text()) for n in card.css('.st-match__teams > span')]
        if len(names) != 2:
            raise ValueError('Invalid team pair')
        when = text(card, '.st-match__when')
        match = re.search(r'\b(\d{1,2}) ([A-Z][a-z]{2})\b', when)
        if not match:
            continue  # Live cards have no reliable finished status.
        day = datetime.strptime(f'{match[1]} {match[2]} {start}', '%d %b %Y').replace(tzinfo=timezone.utc)
        if day.month < 6:
            day = day.replace(year=start+1)
        scores = card.css('.st-match__score > span::text').getall()
        row = {'competition': 'UNL', 'home_team': names[0], 'away_team': names[1],
               'date': dates.get(tuple(names), day.isoformat()), 'source_url': urljoin(url, card.attrib['href']),
               'data_source': 'oddalerts:nations-league:date-only', 'observed_at': observed_at,
               'season': start, 'status': 'SCHEDULED', 'time_precision': 'exact' if tuple(names) in dates else 'day'}
        if scores:
            # Group phase only: all group games occur in the starting calendar year.
            # Knockout cards alone do not prove regulation vs extra-time scores.
            if not when.endswith('FT') or day.year != start or day.month not in {6,9,10,11}:
                continue
            if len(scores) != 2 or not all(v.isdigit() for v in scores):
                raise ValueError('Invalid full-time score')
            if day.date() >= datetime.fromisoformat(observed_at).date():
                continue  # Conservative next-day availability for date-only scores.
            row.update(status='FINISHED', home_score=int(scores[0]), away_score=int(scores[1]))
        elif tuple(names) not in dates:
            continue  # Never fabricate an exact upcoming kickoff from displayed local time.
        events.append(row)
        prices = card.css('.st-match__probs b::text').getall()
        if len(prices) == 3:
            values = list(map(float, prices))
            if all(math.isfinite(v) and v > 1 for v in values):
                odds.append({**row, **dict(zip(['home_win','draw','away_win'], values)),
                    'bookmaker': 'oddalerts:best_across_books', 'price_kind': 'aggregated_best_prices',
                    'prematch_verified': row['status'] == 'SCHEDULED' and
                    datetime.fromisoformat(observed_at) < datetime.fromisoformat(row['date'])})
    seasons = [urljoin(url, n.attrib['value']) for n in page.css('#competition-season-select option')]
    return {'events': events, 'odds': odds, 'seasons': seasons}


def player_context(html: str, url: str, observed_at: str) -> dict:
    page = selector(html)
    players = {}
    for row in page.css('#players .lm-rank__row'):
        link = row.css('a.lm-rank__name')
        if not link:
            continue
        name = text(row, 'a.lm-rank__name')
        images = row.css('img::attr(alt)').getall()
        players[link[0].attrib['href']] = {'name': name, 'team': team(images[0]) if images else None,
            'source_url': urljoin(url, link[0].attrib['href'])}
    lineup_text = text(page, '#lineups')
    return {'source_url': url, 'observed_at': observed_at, 'players': list(players.values()),
            'squad_status': 'unverified_player_context', 'confirmed_squad': None,
            'lineup_status': 'unavailable' if "Lineups will appear" in lineup_text else 'requires_verification',
            'note': 'Player rankings are partial club-form context, not a national-team call-up list or confirmed XI.'}
