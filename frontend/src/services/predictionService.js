import { apiFetch, PIPELINE_API_URL } from '../utils/api';
import { responseError, requestSignal } from '../utils/requestPolicy.mjs';

const hasValue = (value) =>
  value !== "" && value !== null && value !== undefined;
async function request(path, params = {}, options = {}) {
  const query = new URLSearchParams(
    Object.entries(params).filter(([, value]) => hasValue(value)),
  );
  const response = await apiFetch(
    `${PIPELINE_API_URL}${path}${query.size ? `?${query}` : ""}`,
    {
      ...options,
      cache: "no-store",
      signal: requestSignal(options.signal),
    },
  );
  if (!response.ok) throw await responseError(response);
  return response.json();
}
export const predictionService = {
  getSportSchedule(sport, filters, signal) {
    return request(`/sport-schedule/${encodeURIComponent(sport)}`, filters, { signal });
  },
  getSportPerformance(sport, filters, signal) {
    return request(`/betting-intel/${encodeURIComponent(sport)}/settled-performance`, filters, { signal });
  },
  getBettingIntel(sport, signal) {
    return request(`/betting-intel${sport ? `/${encodeURIComponent(sport)}` : ''}`, {}, { signal });
  },
  getOperations(signal) {
    return request("/prediction-dashboard/operations", {}, { signal });
  },
  getPaperTrials(signal) {
    return request("/prediction-dashboard/paper-trials", {}, { signal });
  },
  getMatches(filters = {}, options = {}) {
    return request("/matches", filters, options);
  },
  getDashboard(filters, signal) {
    return request("/prediction-dashboard/fixtures", filters, { signal });
  },
  getHistory(filters, signal) {
    return request("/predictions/history-data", filters, { signal });
  },
  getAccuracy(filters, signal) {
    return request("/predictions/accuracy-data", filters, { signal });
  },
  getVersions(signal) {
    return request("/predictions/versions", {}, { signal });
  },
  getSportModels(signal) {
    return request("/sport-models", {}, { signal });
  },
  getSportModelTeams(filters, signal) {
    return request("/sport-models/teams", filters, { signal });
  },
  previewSportModel(body) {
    return request(
      "/sport-models/preview",
      {},
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(45000),
      },
    );
  },
};
