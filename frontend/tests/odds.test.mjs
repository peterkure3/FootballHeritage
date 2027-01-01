import test from 'node:test';
import assert from 'node:assert/strict';
import { americanPayout, americanToDecimal, decimalToAmerican, legReference, normalizeBets, parlayPayload } from '../src/utils/odds.mjs';

test('American odds pay the stake plus profit', () => {
  assert.equal(americanPayout(100, 150), 250);
  assert.equal(americanPayout('110', '-110').toFixed(2), '210.00');
  assert.equal(americanPayout(10, 1.91), 0);
  assert.equal(americanToDecimal('abc'), null);
  for (const odds of [150, 100, -200]) assert.equal(decimalToAmerican(americanToDecimal(odds)), odds);
});

test('bet history matches stored statuses and uses the stored return', () => {
  const [won, old] = normalizeBets([
    { status: 'WON', amount: '10', odds: '-110', potential_win: '19.09' },
    { status: 'LOST', amount: 10, odds: 150 },
  ]);
  assert.deepEqual([won.status, won.payout], ['won', '19.09']);
  assert.deepEqual([old.status, old.payout], ['lost', 25]);
});

test('parlay legs carry a real event or match ID and never an invented one', () => {
  const id = '3f2504e0-4f89-41d3-9a0c-0305e82c3301';
  assert.deepEqual(legReference(id), { event_id: id });
  assert.deepEqual(legReference(4242), { match_id: 4242 });
  assert.deepEqual(legReference('4242'), { match_id: 4242 });
  for (const bad of [undefined, null, '', 0, 'abc', 1.5]) assert.equal(legReference(bad), null);
  const leg = { event_id: 4242, team: 'Home', odds: '-110', win_prob: '55', bet_type: 'MONEYLINE', selection: 'HOME' };
  assert.deepEqual(parlayPayload([leg], '10'), {
    bets: [{ match_id: 4242, team: 'Home', odds: -110, win_prob: 0.55, bet_type: 'MONEYLINE', selection: 'HOME' }],
    stake: 10,
  });
  assert.throws(() => parlayPayload([{ ...leg, event_id: undefined }], 10), /No game found for Home/);
});
