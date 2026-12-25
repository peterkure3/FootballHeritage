import test from 'node:test';
import assert from 'node:assert/strict';
import { requestSignal, responseError, retryPublicRead } from '../src/utils/requestPolicy.mjs';

test('retains structured failures and does not amplify auth, validation or pending errors', async () => {
  const error = await responseError(Response.json({ error: { code: 'PUBLICATION_PENDING', message: 'Still preparing' } }, { status: 503 }));
  assert.equal(error.message, 'Still preparing');
  assert.equal(error.status, 503);
  assert.equal(retryPublicRead(0, error), false);
  for (const status of [400, 401, 403, 404, 422, 429]) assert.equal(retryPublicRead(0, { status }), false);
  assert.equal(retryPublicRead(0, { status: 503 }), true);
  assert.equal(retryPublicRead(1, { status: 503 }), false);
});

test('deadline remains active when the query supplies a cancellation signal', async () => {
  const controller = new AbortController();
  const signal = requestSignal(controller.signal, 10);
  await new Promise(resolve => setTimeout(resolve, 20));
  assert.equal(signal.aborted, true);
  assert.equal(signal.reason.name, 'TimeoutError');
  const cancelled = requestSignal(controller.signal);
  controller.abort();
  assert.equal(cancelled.aborted, true);
  assert.equal(retryPublicRead(0, signal.reason), false);
});
