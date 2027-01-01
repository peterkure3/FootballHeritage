// API utility for secure communication with the Rust betting backend
import { apiBase, productionApiBase } from './apiUrl';
import { publishedFetch } from './publishedFetch.mjs';
import { readWithSharedCache } from './publicReads.mjs';
import { responseError } from './requestPolicy.mjs';
export const API_BASE_URL = import.meta.env.PROD
  ? productionApiBase(import.meta.env.VITE_API_URL)
  : apiBase(import.meta.env.VITE_API_URL || "http://localhost:8888");
export const PIPELINE_API_URL = `${API_BASE_URL}/pipeline`;

const STORAGE_KEY = "token";
const send = (url, options) => publishedFetch(fetch, url, options);

export function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers);
  const token = tokenManager.getToken();
  if (token) headers.set('Authorization', `Bearer ${token}`);
  return readWithSharedCache(send, url, { ...options, headers, credentials: 'omit' }, token);
}

// Token management
export const tokenManager = {
  setToken: (token) => {
    sessionStorage.setItem(STORAGE_KEY, token);
  },

  getToken: () => {
    return sessionStorage.getItem(STORAGE_KEY);
  },

  removeToken: () => {
    sessionStorage.removeItem(STORAGE_KEY);
  },
};

// Request helper with automatic auth headers
export const makeRequest = async (endpoint, options = {}) => {
  const token = tokenManager.getToken();

  const headers = {
    "Content-Type": "application/json",
    ...options.headers,
  };

  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const config = {
    ...options,
    headers,
    mode: "cors",
    credentials: "omit",
  };

  try {
    const response = await readWithSharedCache(send, `${API_BASE_URL}${endpoint}`, config, token);

    // Handle 401 Unauthorized
    if (response.status === 401 && endpoint !== "/auth/login" && endpoint !== "/auth/register") {
      tokenManager.removeToken();
      window.location.href = `/login?returnTo=${encodeURIComponent(window.location.pathname + window.location.search + window.location.hash)}`;
      throw new Error("Unauthorized - please login again");
    }

    if (!response.ok) throw await responseError(response);

    // Parse response
    const contentType = response.headers.get("content-type");
    let data;

    if (contentType && contentType.includes("application/json")) {
      data = await response.json();
    } else {
      data = await response.text();
    }

    return data;
  } catch (error) {
    // Network errors or other issues
    if (error.message.includes("Failed to fetch")) {
      throw new Error("Network error - please check your connection");
    }
    throw error;
  }
};

// Build a query string from a params object, skipping empty values
const buildQuery = (params = {}) => {
  const qs = new URLSearchParams();
  Object.entries(params || {}).forEach(([k, v]) => {
    if (v === undefined || v === null || v === "") return;
    qs.set(k, String(v));
  });
  return qs.toString() ? `?${qs.toString()}` : "";
};

// API endpoints
export const api = {
  // Authentication
  register: async (email, password, firstName, lastName, dateOfBirth) => {
    const response = await makeRequest("/auth/register", {
      method: "POST",
      body: JSON.stringify({
        email,
        password,
        first_name: firstName,
        last_name: lastName,
        date_of_birth: dateOfBirth,
      }),
    });

    if (response.token) {
      tokenManager.setToken(response.token);
    }

    return response;
  },

  login: async (email, password) => {
    const response = await makeRequest("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });

    if (response.token) {
      tokenManager.setToken(response.token);
    }

    return response;
  },

  logout: async () => {
    const token = tokenManager.getToken();
    if (!token) return;
    const response = await fetch(`${API_BASE_URL}/auth/logout`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      credentials: 'omit',
      keepalive: true,
      signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) throw new Error('Session revocation failed');
  },

  // User data
  getUser: async () => {
    return await makeRequest("/user/profile", {
      method: "GET",
    });
  },

  // Wallet operations
  deposit: async (amount) => {
    return await makeRequest("/wallet/deposit", {
      method: "POST",
      body: JSON.stringify({ amount }),
    });
  },

  withdraw: async (amount) => {
    return await makeRequest("/wallet/withdraw", {
      method: "POST",
      body: JSON.stringify({ amount }),
    });
  },

  // Betting operations
  getOdds: async () => {
    return await makeRequest("/betting/events", {
      method: "GET",
    });
  },

  placeBet: async (eventId, amount, odds, type) => {
    return await makeRequest("/betting/bets", {
      method: "POST",
      body: JSON.stringify({
        event_id: eventId,
        amount,
        odds,
        type,
      }),
    });
  },

  getBetsHistory: async () => {
    return await makeRequest("/betting/bets", {
      method: "GET",
    });
  },

  // Sports data
  getSports: async () => {
    return await makeRequest("/sports", {
      method: "GET",
    });
  },

  getSportsCategories: async () => {
    return await makeRequest("/sports/categories", {
      method: "GET",
    });
  },

  getDeviggedOdds: async (params = {}) => {
    return await makeRequest(`/intelligence/devigged-odds${buildQuery(params)}`, {
      method: "GET",
    });
  },

  getEvBets: async (params = {}) => {
    return await makeRequest(`/intelligence/ev-bets${buildQuery(params)}`, {
      method: "GET",
    });
  },

  getArbitrage: async (params = {}) => {
    return await makeRequest(`/intelligence/arbitrage${buildQuery(params)}`, {
      method: "GET",
    });
  },

  refreshIntelligence: async () => {
    return await makeRequest("/intelligence/refresh", {
      method: "POST",
    });
  },

  aiPicks: {
    generate: async (filters = {}) => makeRequest("/ai-picks/generate", {
      method: "POST",
      body: JSON.stringify(filters),
    }),
    list: async () => makeRequest("/ai-picks", { method: "GET" }),
    get: async (id) => makeRequest(`/ai-picks/${id}`, { method: "GET" }),
    chat: async (payload) => makeRequest("/ai-picks/chat", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
    conversations: async () => makeRequest("/ai-picks/conversations", { method: "GET" }),
    conversation: async (id) => makeRequest(`/ai-picks/conversations/${id}`, { method: "GET" }),
  },
};

// Input sanitization utilities
export const sanitize = {
  email: (email) => {
    return email.trim().toLowerCase().replace(/[<>]/g, "");
  },

  amount: (amount) => {
    const parsed = parseFloat(amount);
    return isNaN(parsed) ? 0 : Math.max(0, Math.round(parsed * 100) / 100);
  },

  text: (text) => {
    return text.replace(/[<>'"]/g, "").trim();
  },
};

export default api;
