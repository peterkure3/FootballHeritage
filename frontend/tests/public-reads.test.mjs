import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { PUBLIC_READS, isPublicRead, readWithSharedCache } from '../src/utils/publicReads.mjs';
import { publishedFetch } from '../src/utils/publishedFetch.mjs';

const api = 'https://api.test/api/v1';
const signedIn = { headers: { Authorization: 'Bearer secret', 'Content-Type': 'application/json' } };

test('browser and backend approve the same reads', async () => {
  const contract = await readFile(new URL('../../backend/contracts/public_reads.json', import.meta.url), 'utf8');
  assert.deepEqual(PUBLIC_READS, JSON.parse(contract));
});

test('prices, accounts and writes are never anonymous shared reads', () => {
  assert.ok(isPublicRead(`${api}/pipeline/sport-schedule/nba?start_date=2026-12-25`));
  for (const path of ['/me/features', '/wallet/balance', '/betting/odds', '/pipeline/betting-intel/nba', '/pipeline/best-value-bets']) {
    assert.equal(isPublicRead(api + path), false, path);
  }
  assert.equal(isPublicRead(`${api}/pipeline/matches`, 'POST'), false);
});

test('shared reads send no token or custom header', async () => {
  const seen = [];
  const send = (url, options) => publishedFetch(async (_url, config) => { seen.push([...config.headers.keys()]); return Response.json({}); }, url, options);
  await readWithSharedCache(send, `${api}/pipeline/matches?limit=100`, signedIn, 'secret');
  assert.deepEqual(seen, [[]]);
});

test('a role-restricted read falls back to the signed-in request', async () => {
  const seen = [];
  const send = async (_url, options) => { seen.push(Boolean(options.headers)); return new Response('{}', { status: options.headers ? 200 : 403 }); };
  assert.equal((await readWithSharedCache(send, `${api}/sports`, signedIn, 'secret')).status, 200);
  assert.deepEqual(seen, [false, true]);
  assert.equal((await readWithSharedCache(send, `${api}/sports`, {}, null)).status, 403);
});

test('private reads keep their credentials', async () => {
  let options;
  await readWithSharedCache(async (_url, config) => { options = config; return Response.json({}); }, `${api}/me/features`, signedIn, 'secret');
  assert.equal(options.headers.Authorization, 'Bearer secret');
});
