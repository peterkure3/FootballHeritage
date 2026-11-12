// Run with k6; default is deliberately small and loopback only.
import http from 'k6/http';
import { check, fail, sleep } from 'k6';
import { Rate, Counter } from 'k6/metrics';

const base = __ENV.BASE_URL || 'http://127.0.0.1:8888';
const web = __ENV.WEB_URL || 'http://127.0.0.1:5173';
const scenario = __ENV.SCENARIO || 'mixed';
const names = ['homepage', 'sports', 'predictions', 'cache_hit', 'cache_miss', 'dashboard',
  'login', 'best_picks', 'live', 'mixed', 'spike', 'database_unavailable'];
if (!names.includes(scenario)) throw new Error('Unknown scenario');
for (const url of [base, web]) {
  if (!/^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/.test(url)) {
    throw new Error('This harness only permits loopback. Use an explicitly reviewed staging copy for remote tests.');
  }
}
const dataReady = new Rate('data_ready');
const cacheHits = new Counter('verified_edge_hits');
const pending = new Counter('publication_pending');
export const options = {
  scenarios: { visitors: scenario === 'spike'
    ? { executor: 'ramping-vus', startVUs: 1, stages: [{ duration: '5s', target: 5 }, { duration: '10s', target: 5 }, { duration: '5s', target: 0 }] }
    : { executor: 'constant-vus', vus: 2, duration: '20s' } },
  thresholds: scenario === 'database_unavailable' ? { checks: ['rate==1'] } : {
    checks: ['rate==1'],
    http_req_failed: ['rate<0.05'], http_req_duration: ['p(95)<2000'], data_ready: ['rate>0.95'],
  },
};
const prefix = '/api/v1/pipeline';
function get(path, auth = false, origin = base) {
  if (auth && !__ENV.TEST_TOKEN) fail('Supply a disposable local TEST_TOKEN');
  const response = http.get(origin + path, { timeout: '10s', redirects: 0,
    headers: auth ? { Authorization: `Bearer ${__ENV.TEST_TOKEN}` } : {},
    tags: { workload: scenario, endpoint: path.split('?')[0] } });
  record(response);
  check(response, { 'data is ready': result => result.status === 200 });
}
function record(response) {
  dataReady.add(response.status === 200);
  pending.add(Number(response.status === 202));
  cacheHits.add(Number(response.headers['X-Vercel-Cache'] === 'HIT'));
}
function login() {
  if (__ENV.ALLOW_AUTH_WRITES !== 'true' || !__ENV.TEST_EMAIL || !__ENV.TEST_PASSWORD) fail('Login requires explicit local test credentials and ALLOW_AUTH_WRITES=true');
  const result = http.post(base + '/api/v1/auth/login', JSON.stringify({ email: __ENV.TEST_EMAIL, password: __ENV.TEST_PASSWORD }), { headers: { 'Content-Type': 'application/json' }, timeout: '10s', redirects: 0 });
  record(result);
  check(result, { 'login accepted or bounded': value => [200, 429].includes(value.status) });
}
function databaseUnavailable() {
  const live = http.get(base + '/health', { redirects: 0 });
  const ready = http.get(base + '/ready', { redirects: 0 });
  check(live, { 'process remains live': value => value.status === 200 });
  check(ready, { 'readiness reports database outage': value => value.status === 503 });
}
const workloads = {
  homepage: () => get('/', false, web),
  sports: () => get(`${prefix}/sport-schedule/nba`),
  predictions: () => get(`${prefix}/betting-intel/nba/settled-performance?days=30&page=1&page_size=10&result_filter=all`),
  cache_hit: () => get(`${prefix}/sport-schedule/nba`),
  cache_miss: () => get(`${prefix}/betting-intel/nba/settled-performance?days=30&page=${2 + (__ITER % 3)}&page_size=10&result_filter=all`),
  dashboard: () => { get('/api/v1/user/profile', true); get('/api/v1/betting/bets', true); },
  best_picks: () => get(`${prefix}/best-value-bets`),
  live: () => { get('/api/v1/betting/events'); sleep(10); },
  login,
  database_unavailable: databaseUnavailable,
  mixed: () => browse(['homepage', 'sports', 'predictions', 'best_picks'][__ITER % 4]),
};
function browse(kind) { (workloads[kind] ?? workloads.mixed)(); }
export default function () { browse(scenario); sleep(3 + Math.random() * 4); }
