// Structured errors let Query distinguish recovery from retries that add load.
export async function responseError(response) {
  let body;
  try { body = await response.json(); } catch { /* HTML/proxy errors have no JSON contract. */ }
  const message = typeof body?.detail === 'string' ? body.detail
    : body?.error?.message ?? body?.message ?? (typeof body?.error === 'string' ? body.error : `Request failed (${response.status})`);
  const error = new Error(message);
  error.status = response.status;
  error.code = body?.error?.code;
  return error;
}

export function retryPublicRead(failures, error) {
  if (failures >= 1 || ['AbortError', 'TimeoutError'].includes(error?.name)
      || error?.code === 'PUBLICATION_PENDING') return false;
  return error?.status == null || [408, 500, 502, 503, 504].includes(error.status);
}

export function requestSignal(signal, timeoutMs = 65000) {
  const deadline = AbortSignal.timeout(timeoutMs);
  return signal ? AbortSignal.any([signal, deadline]) : deadline;
}
