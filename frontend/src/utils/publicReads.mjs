// Approved anonymous reads. Must match backend/contracts/public_reads.json.
export const PUBLIC_READS = [
  '/sports',
  '/sports/categories',
  '/pipeline/matches',
  '/pipeline/predictions/versions',
  '/pipeline/sport-models',
  '/pipeline/sport-models/teams',
  '/pipeline/sport-schedule/{sport}',
  '/pipeline/betting-intel/{sport}/settled-performance',
];

const patterns = PUBLIC_READS.map((path) => new RegExp(`/api/v1${path.replace(/\{[^}]+\}/g, '[^/]+')}$`));

export function isPublicRead(url, method = 'GET') {
  if (method.toUpperCase() !== 'GET') return false;
  const { pathname } = new URL(url, 'https://application.invalid');
  return patterns.some((pattern) => pattern.test(pathname));
}

/**
 * Send approved reads without credentials so the CDN can share them. With no
 * custom headers, the browser also skips the CORS preflight request.
 */
export async function readWithSharedCache(send, url, options, token) {
  if (!isPublicRead(url, options.method)) return send(url, options);
  const anonymous = { ...options };
  delete anonymous.headers;
  const response = await send(url, anonymous);
  // A feature can be limited to signed-in roles; those users get their own copy.
  return token && [401, 403].includes(response.status) ? send(url, options) : response;
}
