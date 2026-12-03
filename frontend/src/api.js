// Unified API & Mock Service Layer for Month-End HR Self-Audit Assistant

const getApiBase = () => {
  let envBase = import.meta?.env?.VITE_API_BASE;
  if (envBase) {
    if (!envBase.startsWith("http://") && !envBase.startsWith("https://")) {
      envBase = `https://${envBase}`;
    }
    return envBase.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined") {
    const saved = localStorage.getItem("HR_API_BASE");
    if (saved) return saved.replace(/\/+$/, "");
    const loc = window.location;
    if (loc && loc.origin && loc.origin !== "null") {
      const isViteDev =
        (loc.hostname === "localhost" || loc.hostname === "127.0.0.1") &&
        loc.port === "3000";
      if (!isViteDev) {
        return loc.origin.replace(/\/+$/, "");
      }
    }
  }
  return "http://127.0.0.1:8000";
};

export const API_BASE = getApiBase();

// In Phase 5, real API calls are enabled by default, connecting to FastAPI + SQLite/PostgreSQL
export let USE_MOCK = false;

export function setUseMock(val) {
  USE_MOCK = Boolean(val);
}

// Pre-seeded test personas matching system spec
export const PERSONAS = {
  EMP0001: {
    id: "EMP0001",
    name: "Alice Employee",
    email: "alice@company.com",
    role: "employee",
    department: "Engineering",
    avatar: "https://images.unsplash.com/photo-1494790108377-be9c29b29330?w=150",
  },
  EMP0002: {
    id: "EMP0002",
    name: "Bob Manager",
    email: "bob@company.com",
    role: "manager",
    department: "Management",
    avatar: "https://images.unsplash.com/photo-1472099645785-5658abf4ff4e?w=150",
  },
  EMP0003: {
    id: "EMP0003",
    name: "Carol HR Admin",
    email: "carol@company.com",
    role: "hr_admin",
    department: "Human Resources",
    avatar: "https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=150",
  },
  EMP0004: {
    id: "EMP0004",
    name: "Irene IC Member",
    email: "irene@company.com",
    role: "ic_member",
    department: "Internal Committee",
    avatar: "https://images.unsplash.com/photo-1573496359142-b8d87734a5a2?w=150",
  },
};

// Aliases for backward compatibility
PERSONAS.EMP001 = PERSONAS.EMP0001;
PERSONAS.MGR001 = PERSONAS.EMP0002;
PERSONAS.HR001 = PERSONAS.EMP0003;
PERSONAS.IC001 = PERSONAS.EMP0004;

export function getRoleHome(role) {
  switch (role) {
    case "employee":
      return "/employee";
    case "manager":
      return "/manager";
    case "hr":
    case "hr_admin":
      return "/hr";
    case "ic_member":
      return "/duties";
    default:
      return "/login";
  }
}

// Tab-scoped session state (sessionStorage + memory only; never persisted in localStorage)
let currentPersona = null;
let currentToken = null;
let _periodsCache = null;
let _periodsCacheTime = 0;

function hasSessionStorage() {
  return typeof sessionStorage !== "undefined";
}

function hasLocalStorage() {
  return typeof localStorage !== "undefined";
}

export function purgeLegacyLocalSessionKeys() {
  if (!hasLocalStorage()) return;
  try {
    localStorage.removeItem("hr_auth_token");
    localStorage.removeItem("hr_current_persona");
  } catch (_) {}
}

// Purge any leftover tokens/personas from earlier localStorage builds immediately on load
purgeLegacyLocalSessionKeys();

export function invalidatePeriodsCache() {
  _periodsCache = null;
  _periodsCacheTime = 0;
}

export function invalidateAllCaches() {
  invalidatePeriodsCache();
  mockFlagsState = [...initialMockFlags];
}

function dispatchAuthEvent(eventName, detail = {}) {
  if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
    try {
      window.dispatchEvent(new CustomEvent(eventName, { detail }));
    } catch (_) {}
  }
}

// Helper to check preferences consent
function canPersistPreferences() {
  if (!hasLocalStorage()) return false;
  try {
    const raw = localStorage.getItem('hr_cookie_consent');
    if (!raw) return false;
    const parsed = JSON.parse(raw);
    return Boolean(parsed?.choices?.preferences);
  } catch (_) {
    return false;
  }
}

// Initialize theme from storage (prefers persistent if allowed, else session; dark is default)
export function getSavedTheme() {
  try {
    const fromLocal = hasLocalStorage() ? localStorage.getItem("hr_theme") : null;
    const fromSession = hasSessionStorage() ? sessionStorage.getItem("hr_theme") : null;
    return fromLocal || fromSession || "dark";
  } catch (_) {
    return "dark";
  }
}

export function saveTheme(theme) {
  try {
    if (canPersistPreferences()) {
      localStorage.setItem("hr_theme", theme);
    } else {
      if (hasSessionStorage()) sessionStorage.setItem("hr_theme", theme);
      if (hasLocalStorage()) localStorage.removeItem("hr_theme");
    }
  } catch (_) {}

  if (typeof document !== "undefined") {
    if (theme === "dark") {
      document.documentElement.classList.add("dark");
    } else {
      document.documentElement.classList.remove("dark");
    }
  }
}

export function setPersona(persona) {
  purgeLegacyLocalSessionKeys();
  if (persona && persona.role) {
    currentPersona = persona;
    if (hasSessionStorage()) {
      try {
        sessionStorage.setItem("hr_current_persona", JSON.stringify(persona));
      } catch (_) {}
    }
    dispatchAuthEvent("hr_auth_change", { authenticated: Boolean(getToken()), persona });
  } else {
    currentPersona = null;
    if (hasSessionStorage()) {
      try {
        sessionStorage.removeItem("hr_current_persona");
      } catch (_) {}
    }
    setToken(null);
    dispatchAuthEvent("hr_auth_change", { authenticated: false, persona: null });
  }
}

export function getCurrentPersona() {
  if (currentPersona) return currentPersona;
  if (!hasSessionStorage()) return null;
  try {
    const saved = sessionStorage.getItem("hr_current_persona");
    if (saved) {
      const parsed = JSON.parse(saved);
      if (parsed && parsed.role) {
        currentPersona = parsed;
        return currentPersona;
      }
    }
  } catch (_) {}
  return null;
}

export function setToken(token) {
  purgeLegacyLocalSessionKeys();
  currentToken = token || null;
  if (!hasSessionStorage()) return;
  try {
    if (token) {
      sessionStorage.setItem("hr_auth_token", token);
    } else {
      sessionStorage.removeItem("hr_auth_token");
    }
  } catch (_) {}
}

export function getToken() {
  if (currentToken) return currentToken;
  if (!hasSessionStorage()) return null;
  try {
    const stored = sessionStorage.getItem("hr_auth_token");
    if (stored) {
      currentToken = stored;
      return currentToken;
    }
  } catch (_) {}
  return null;
}

export function isAuthenticated() {
  const token = getToken();
  const persona = getCurrentPersona();
  return Boolean(token && persona && persona.role);
}

export function clearSession({ reason = "logout" } = {}) {
  currentToken = null;
  currentPersona = null;
  invalidateAllCaches();
  purgeLegacyLocalSessionKeys();
  if (hasSessionStorage()) {
    try {
      sessionStorage.removeItem("hr_auth_token");
      sessionStorage.removeItem("hr_current_persona");
    } catch (_) {}
  }
  dispatchAuthEvent("hr_auth_logout", { reason });
  dispatchAuthEvent("hr_auth_change", { authenticated: false, persona: null, reason });
}

export async function switchPersonaSession(persona) {
  if (!persona || !persona.id || !persona.role) return;
  invalidateAllCaches();
  const devToken = `DEV_TOKEN_${persona.id}_${persona.role}`;
  setToken(devToken);
  setPersona(persona);
}

export function getAuthHeaders(token = null, persona = null) {
  const headers = { "Content-Type": "application/json" };
  const effectiveToken = token || getToken();
  if (effectiveToken) {
    headers["Authorization"] = `Bearer ${effectiveToken}`;
  }
  return headers;
}

export function handleAuthHttpFailure(status, detail = "") {
  if (status === 401 || status === 403) {
    const msg =
      status === 401
        ? `Authentication required (401): ${detail || "Session invalid or expired"}`
        : `Forbidden (403): ${detail || "You do not have permission to perform this action"}`;
    clearSession({ reason: status === 401 ? "unauthorized" : "forbidden" });
    dispatchAuthEvent("hr_auth_unauthorized", { status, message: msg });
    const err = new Error(msg);
    err.isAuthFailure = true;
    err.status = status;
    notifyApiError(err);
    throw err;
  }
}

let lastApiError = null;
const apiErrorListeners = new Set();

export function getLastApiError() {
  return lastApiError;
}

export function subscribeApiError(listener) {
  apiErrorListeners.add(listener);
  return () => apiErrorListeners.delete(listener);
}

function notifyApiError(err) {
  lastApiError = { message: err?.message || String(err), time: Date.now() };
  apiErrorListeners.forEach((fn) => {
    try { fn(lastApiError); } catch (_) {}
  });
}

export async function checkBackendHealth() {
  try {
    const res = await fetch(`${API_BASE}/api/health`, {
      headers: { "Accept": "application/json" },
    });
    if (!res.ok) {
      notifyApiError(new Error(`Health check returned status ${res.status}`));
      return { online: false, status: res.status };
    }
    const data = await res.json();
    return { online: true, ...data };
  } catch (err) {
    notifyApiError(err);
    return { online: false, error: err.message };
  }
}

export async function apiFetch(path, options = {}) {
  const url = path.startsWith("http://") || path.startsWith("https://")
    ? path
    : `${API_BASE}${path.startsWith("/") ? "" : "/"}${path}`;

  const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  const defaultHeaders = getAuthHeaders();
  if (isFormData) {
    delete defaultHeaders["Content-Type"];
  }

  const mergedHeaders = {
    ...defaultHeaders,
    ...(options.headers || {}),
  };

  const fetchOptions = {
    ...options,
    headers: mergedHeaders,
    credentials: options.credentials || "include",
  };

  let res;
  try {
    res = await fetch(url, fetchOptions);
  } catch (networkErr) {
    const err = new Error(`Cannot reach the server at ${API_BASE}. Is the backend running? (${networkErr.message})`);
    notifyApiError(err);
    throw err;
  }

  if (!res.ok) {
    let detail = "";
    try {
      const errData = await res.json();
      detail = errData.detail || errData.message || JSON.stringify(errData);
    } catch (_) {
      try {
        detail = await res.text();
      } catch (_) {
        detail = res.statusText;
      }
    }

    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status, detail);
    }
    const err = new Error(`Server returned ${res.status}: ${detail || res.statusText}`);
    notifyApiError(err);
    throw err;
  }

  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    return res.json();
  }
  return res;
}

// -------------------------------------------------------------
// MOCK DATA GENERATOR & PERSISTENCE
// -------------------------------------------------------------

const initialMockFlags = [
  {
    id: "FLAG-2026-10-01",
    rule_id: "missing_punch",
    rule_name: "Missing Out-Punch",
    severity: "BLOCKING",
    status: "Open",
    date: "2026-10-14",
    title: "Missing Badge Out-Punch",
    description: "Morning badge-in registered at 09:00 AM EST with no closing badge-out recorded at turnstile.",
    evidence: "punch_in: 2026-10-14T09:00:00-05:00, punch_out: null, device: Turnstile-North-02",
    record_version: 1,
    policy_version: "2026.10.v1",
  },
  {
    id: "FLAG-2026-10-02",
    rule_id: "hours_mismatch",
    rule_name: "Hours Mismatch",
    severity: "BLOCKING",
    status: "Awaiting Manager",
    date: "2026-10-18",
    title: "Timesheet Exceeds Badge Access Hours",
    description: "Timesheet recorded 9.5 hours, but physical badge access indicates 7.0 hours (variance of 2.5h exceeds policy tolerance of 30 min).",
    evidence: "timesheet_hours: 9.50, badge_hours: 7.00, variance: +2.50h",
    record_version: 2,
    policy_version: "2026.10.v1",
  },
  {
    id: "FLAG-2026-10-03",
    rule_id: "missing_receipt",
    rule_name: "Missing Expense Receipt",
    severity: "WARNING",
    status: "Open",
    date: "2026-10-21",
    title: "Receipt Not Attached for Claim > $25",
    description: "Expense claim for client lunch ($84.50) is missing an itemized tax receipt image attachment.",
    evidence: "claim_id: EXP-2026-10-848, amount: $84.50, category: Meals, receipt_url: null",
    record_version: 1,
    policy_version: "2026.10.v1",
  },
  {
    id: "FLAG-2026-10-04",
    rule_id: "missing_punch",
    rule_name: "Missing In-Punch",
    severity: "RESOLVED",
    status: "Resolved",
    date: "2026-10-08",
    title: "Remote Work Adjustment Approved",
    description: "Punches were absent due to approved WFH status; manager signed off on timesheet adjustment.",
    evidence: "wfh_request_id: WFH-9921, approved_by: MGR001",
    record_version: 3,
    policy_version: "2026.10.v1",
  },
];

let mockFlagsState = [...initialMockFlags];

const mockAuditLogs = [
  {
    sequence_id: 104,
    event_id: "evt_9a41c0e3",
    timestamp: "2026-10-28T09:15:22Z",
    actor_id: "MGR001",
    actor_role: "manager",
    action_type: "APPROVE_CORRECTION",
    target_entity: "corrections",
    target_id: "CORR-883",
    current_hash: "3b8a4f91c9e830f6b4e7a2b9104c8f25879a61e3892740bc189d20c57801be92",
    prev_hash: "e7c2a1059f81bc9e47209148d8214fa70b91e7c5301824a91b849204c9e83120",
    verified: true,
  },
  {
    sequence_id: 103,
    event_id: "evt_8f31b209",
    timestamp: "2026-10-27T16:40:11Z",
    actor_id: "EMP001",
    actor_role: "employee",
    action_type: "SUBMIT_CORRECTION",
    target_entity: "corrections",
    target_id: "CORR-883",
    current_hash: "e7c2a1059f81bc9e47209148d8214fa70b91e7c5301824a91b849204c9e83120",
    prev_hash: "d41d8cd98f00b204e9800998ecf8427e00000000000000000000000000000000",
    verified: true,
  },
  {
    sequence_id: 102,
    event_id: "evt_7e20a114",
    timestamp: "2026-10-26T18:00:00Z",
    actor_id: "SYSTEM_AUDIT_ENGINE",
    actor_role: "system",
    action_type: "EVALUATE_RULES",
    target_entity: "audit_runs",
    target_id: "RUN-2026-10-ALL",
    current_hash: "d41d8cd98f00b204e9800998ecf8427e00000000000000000000000000000000",
    prev_hash: "8c91b849204c9e83120e7c2a1059f81bc9e47209148d8214fa70b91e7c530182",
    verified: true,
  },
  {
    sequence_id: 101,
    event_id: "evt_6d10f993",
    timestamp: "2026-10-26T17:45:00Z",
    actor_id: "N8N_WORKFLOW_A",
    actor_role: "service",
    action_type: "INGEST_SOURCE_FEED",
    target_entity: "source_imports",
    target_id: "FEED-ATT-OCT2026",
    current_hash: "8c91b849204c9e83120e7c2a1059f81bc9e47209148d8214fa70b91e7c530182",
    prev_hash: "0000000000000000000000000000000000000000000000000000000000000000",
    verified: true,
  },
];

// -------------------------------------------------------------
// AUTHENTICATION APIS
// -------------------------------------------------------------

export async function getAuthMode() {
  try {
    const res = await fetch(`${API_BASE}/api/auth/mode`, {
      credentials: "include",
    });
    if (res.ok) {
      return await res.json();
    }
  } catch (_) {}
  return { is_dev: false };
}

export async function login({ email, password, fullName = "", isSignUp = false }) {
  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 350));
    let persona = PERSONAS.EMP001;
    if (email.toLowerCase().includes("bob") || email.toLowerCase().includes("manager")) {
      persona = PERSONAS.MGR001;
    } else if (email.toLowerCase().includes("carol") || email.toLowerCase().includes("hr")) {
      persona = PERSONAS.HR001;
    }
    return {
      success: true,
      message: isSignUp ? "Account created. Verification code sent." : "One-time passcode sent to your email.",
      email,
      dev_code: "123456",
      is_dev: true,
      isDev: true,
      persona,
    };
  }

  try {
    const endpoint = isSignUp ? `${API_BASE}/api/auth/register` : `${API_BASE}/api/auth/login`;
    const payload = isSignUp
      ? { email, password, full_name: fullName || email.split("@")[0], role: "employee" }
      : { email, password };

    const res = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify(payload),
    });

    if (res.ok) {
      return await res.json();
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const apiErr = new Error(err.detail || "Authentication failed.");
    apiErr.isApiError = true;
    throw apiErr;
  } catch (e) {
    if (e.isApiError) {
      throw e;
    }
    throw new Error(`Cannot reach the server at ${API_BASE}. Is the backend running?`);
  }
}

export async function verifyOtp({ email, code }) {
  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 400));
    if (code !== "123456") {
      throw new Error("Invalid verification code. Please check and try again.");
    }

    let persona = PERSONAS.EMP001;
    if (email && (email.toLowerCase().includes("bob") || email.toLowerCase().includes("manager"))) {
      persona = PERSONAS.MGR001;
    } else if (email && (email.toLowerCase().includes("carol") || email.toLowerCase().includes("hr"))) {
      persona = PERSONAS.HR001;
    } else if (email && email.toLowerCase().includes("irene")) {
      persona = PERSONAS.EMP0004;
    }

    invalidateAllCaches();
    const token = `DEV_TOKEN_${persona.id}_${persona.role}`;
    setToken(token);
    setPersona(persona);

    return {
      success: true,
      token,
      persona,
      role: persona.role,
    };
  }

  try {
    const res = await fetch(`${API_BASE}/api/auth/verify-otp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({ email, code }),
    });

    if (res.ok) {
      const data = await res.json();
      invalidateAllCaches();
      if (data.token) {
        setToken(data.token);
      }
      if (data.persona) {
        setPersona(data.persona);
      }
      return data;
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const apiErr = new Error(err.detail || "Invalid verification code.");
    apiErr.isApiError = true;
    throw apiErr;
  } catch (e) {
    if (e.isApiError) {
      throw e;
    }
    throw new Error(`Cannot reach the server at ${API_BASE}. Is the backend running?`);
  }
}

export async function resendOtp({ email }) {
  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 300));
    return {
      success: true,
      message: "A new verification code has been sent to your email.",
      email,
      is_dev: true,
      dev_code: "123456",
    };
  }

  try {
    const res = await fetch(`${API_BASE}/api/auth/resend-otp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({ email }),
    });

    if (res.ok) {
      return await res.json();
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const apiErr = new Error(err.detail || "Unable to resend OTP at this time.");
    apiErr.isApiError = true;
    throw apiErr;
  } catch (e) {
    if (e.isApiError) {
      throw e;
    }
    throw new Error(`Cannot reach the server at ${API_BASE}. Is the backend running?`);
  }
}

export async function googleSignIn({ credential }) {
  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 400));
    const persona = PERSONAS.EMP001;
    invalidateAllCaches();
    const token = `DEV_TOKEN_${persona.id}_${persona.role}`;
    setToken(token);
    setPersona(persona);
    return { success: true, token, persona, role: persona.role };
  }

  try {
    const res = await fetch(`${API_BASE}/api/auth/google`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({ credential }),
    });

    if (res.ok) {
      const data = await res.json();
      invalidateAllCaches();
      if (data.token) {
        setToken(data.token);
      }
      if (data.persona) {
        setPersona(data.persona);
      }
      return data;
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const apiErr = new Error(err.detail || "Google Sign-In failed.");
    apiErr.isApiError = true;
    throw apiErr;
  } catch (e) {
    if (e.isApiError) {
      throw e;
    }
    throw new Error(`Cannot reach the server at ${API_BASE}. Is the backend running?`);
  }
}

export async function logout() {
  clearSession({ reason: "logout" });
  try {
    await fetch(`${API_BASE}/api/auth/logout`, {
      method: "POST",
      credentials: "include",
    });
  } catch (_) {}
}

export async function validateSession() {
  purgeLegacyLocalSessionKeys();
  const token = getToken();
  if (!token) {
    clearSession({ reason: "no_token" });
    // Ensure any stale httpOnly cookie from a closed browser tab cannot survive
    try {
      fetch(`${API_BASE}/api/auth/logout`, { method: "POST", credentials: "include" }).catch(() => {});
    } catch (_) {}
    return { valid: false, reason: "no_token" };
  }

  try {
    const res = await fetch(`${API_BASE}/api/auth/me`, {
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      credentials: "include",
    });

    if (!res.ok) {
      clearSession({ reason: res.status === 401 || res.status === 403 ? "unauthorized" : "invalid_session" });
      try {
        fetch(`${API_BASE}/api/auth/logout`, { method: "POST", credentials: "include" }).catch(() => {});
      } catch (_) {}
      return { valid: false, reason: "invalid_token", status: res.status };
    }

    const me = await res.json();
    const existing = getCurrentPersona();
    const verifiedPersona = {
      id: me.actor_id,
      name: me.full_name || existing?.name || me.actor_id,
      email: me.email || existing?.email || "",
      role: me.role,
      department: me.department || existing?.department || "",
    };
    setPersona(verifiedPersona);
    return { valid: true, persona: verifiedPersona, me };
  } catch (err) {
    clearSession({ reason: "unreachable" });
    const message = `Cannot reach the server at ${API_BASE}. Is the backend running?`;
    notifyApiError(new Error(message));
    return { valid: false, reason: "unreachable", message };
  }
}

export async function getAuthMe() {
  try {
    const res = await fetch(`${API_BASE}/api/auth/me`, {
      headers: getAuthHeaders(),
      credentials: "include",
    });
    if (res.ok) {
      return await res.json();
    }
  } catch (_) {}
  return null;
}

// Reset or resolve mock flags for live interactive demo
export function resolveAllBlockersDemo() {
  mockFlagsState = mockFlagsState.map((f) => ({
    ...f,
    status: "Resolved",
    severity: "RESOLVED",
  }));
}

export function resetFlagsDemo() {
  mockFlagsState = JSON.parse(JSON.stringify(initialMockFlags));
}

// -------------------------------------------------------------
// EMPLOYEE APIS
// -------------------------------------------------------------

export async function fetchReadiness(period = "2026-10", refresh = false) {
  try {
    const refreshParam = refresh ? "&refresh=true" : "";
    const res = await fetch(`${API_BASE}/employees/me/readiness?period=${period}${refreshParam}`, {
      headers: getAuthHeaders(),
      credentials: "include",
    });
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    if (res.ok) {
      const data = await res.json();
      if (data.is_linked === false) {
        return {
          is_linked: false,
          has_data: false,
          has_evaluated: false,
          message: data.message || "Your account is not linked to an employee record yet. Import the master CSV or ask HR.",
          period: data.period || period,
          readiness_percentage: null,
          blocking_count: 0,
          warning_count: 0,
          resolved_count: 0,
          can_submit: false,
          feed_status: "EMPTY",
          flags: [],
          trend_history: [],
          issues_by_type: [],
        };
      }

      if (data.has_data === false) {
        return {
          is_linked: true,
          has_data: false,
          has_evaluated: false,
          employee_id: data.employee_id,
          employee_name: data.employee_name,
          message: data.message || "No imported records found for your account.",
          period: data.period || period,
          readiness_percentage: null,
          blocking_count: 0,
          warning_count: 0,
          resolved_count: 0,
          can_submit: false,
          feed_status: "EMPTY",
          flags: [],
          trend_history: [],
          issues_by_type: [],
        };
      }

      const allFlags = (data.blocking_issues || []).concat(data.warnings || []);
      const score = data.readiness_score !== null && data.readiness_score !== undefined
        ? Math.round(data.readiness_score)
        : null;

      const issuesByType = (data.category_breakdown || []).map(cb => ({
        type: cb.category,
        count: cb.count,
      }));

      const trendHistory = (data.trend_history || []).map(th => ({
        month: th.month,
        score: th.readiness,
        blockers: th.blockers,
        warnings: th.warnings,
      }));

      return {
        is_linked: true,
        has_data: true,
        has_evaluated: Boolean(data.has_evaluated),
        period: data.period,
        employee_id: data.employee_id,
        employee_name: data.employee_name,
        readiness_percentage: score,
        blocking_count: data.blocking_count || 0,
        warning_count: data.warning_count || 0,
        resolved_count: data.resolved_count || 0,
        can_submit: Boolean(data.submission_allowed),
        feed_status: data.data_health === "complete" ? "COMPLETE" : "INCOMPLETE",
        flags: allFlags.map(f => ({
          id: f.flag_id,
          record_id: f.record_id,
          rule_id: f.rule_id,
          rule_name: (f.rule_id || 'issue').replace(/_/g, ' '),
          severity: (f.severity || 'warning').toUpperCase(),
          status: f.severity === 'blocking' ? 'Open' : 'Warning',
          date: f.evidence?.work_date || f.evidence?.conflict_date || f.evidence?.claim_date || '',
          title: (f.rule_id || 'issue').replace(/_/g, ' '),
          description: f.suggested_action || f.rule_id || '',
          evidence: JSON.stringify(f.evidence || {}),
          rawEvidence: f.evidence || {},
          record_version: 1,
          policy_version: f.policy_version,
        })),
        trend_history: trendHistory,
        issues_by_type: issuesByType,
      };
    }
  } catch (e) {
    if (e.isAuthFailure) throw e;
    console.warn("Backend API offline or error loading readiness:", e);
  }

  // Authentic empty unlinked state when API is unreachable or error occurs
  return {
    is_linked: false,
    has_data: false,
    has_evaluated: false,
    message: "Cannot reach server or account is not linked to an employee record yet.",
    period,
    employee_id: currentPersona?.id || null,
    readiness_percentage: null,
    blocking_count: 0,
    warning_count: 0,
    resolved_count: 0,
    can_submit: false,
    feed_status: "EMPTY",
    flags: [],
    trend_history: [],
    issues_by_type: [],
  };
}

export async function submitCorrection(payload) {
  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 300));
    mockFlagsState = mockFlagsState.map((f) => {
      if (f.id === payload.flag_id) {
        return {
          ...f,
          status: "Awaiting Manager",
          record_version: (f.record_version || 1) + 1,
          proposed_value: payload.proposed_value,
          employee_reason: payload.employee_reason,
        };
      }
      return f;
    });

    return {
      success: true,
      correction_id: `CORR-${Math.floor(1000 + Math.random() * 9000)}`,
      flag_id: payload.flag_id,
      status: "pending_manager",
      message: "Correction submitted for manager review.",
    };
  }

  try {
    const res = await fetch(`${API_BASE}/corrections`, {
      method: "POST",
      headers: getAuthHeaders(),
      credentials: "include",
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      return res.json();
    }
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to submit correction");
  } catch (e) {
    if (e.isAuthFailure) throw e;
    throw e;
  }
}

export async function submitMonthEnd(period = "2026-10") {
  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 400));
    const blockers = mockFlagsState.filter((f) => f.severity === "BLOCKING" && f.status !== "Resolved");
    if (blockers.length > 0) {
      throw new Error(`Submission Gate Rejected: Found ${blockers.length} unresolved blocking issue(s). All blockers must be corrected before submission.`);
    }
    return {
      success: true,
      snapshot_id: `SNAP-${Math.random().toString(36).substring(2, 9).toUpperCase()}`,
      period,
      status: "submitted",
      frozen_at: new Date().toISOString(),
      message: "Month-end audit successfully frozen and submitted for HR sign-off.",
    };
  }

  try {
    const res = await fetch(`${API_BASE}/submissions`, {
      method: "POST",
      headers: getAuthHeaders(),
      credentials: "include",
      body: JSON.stringify({ period }),
    });
    if (res.ok) {
      return res.json();
    }
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Submission gate failed");
  } catch (e) {
    if (e.isAuthFailure) throw e;
    throw e;
  }
}

// -------------------------------------------------------------
// MANAGER APIS
// -------------------------------------------------------------

export async function fetchPendingCorrections() {
  const fallbackMock = {
    pending_count: 2,
    average_approval_days: 1.4,
    approvals_per_week: [
      { week: "W1", count: 4 },
      { week: "W2", count: 7 },
      { week: "W3", count: 5 },
      { week: "W4", count: 8 },
    ],
    items: [
      {
        correction_id: "CORR-883",
        employee_id: "EMP001",
        employee_name: "Alice Employee",
        flag_id: "FLAG-2026-10-02",
        rule_id: "hours_mismatch",
        rule_name: "Hours Mismatch",
        claimed_difference: "+2.5 Hours",
        employee_reason: "Attended client discovery onsite session from 13:00 to 15:30. Badge-out was bypassed via visitor pass at client headquarters.",
        record_version: 2,
        submitted_at: "2026-10-27T16:40:00Z",
      },
      {
        correction_id: "CORR-904",
        employee_id: "EMP004",
        employee_name: "David Developer",
        flag_id: "FLAG-2026-10-05",
        rule_id: "missing_punch",
        rule_name: "Missing Out-Punch",
        claimed_difference: "Punched out 17:30",
        employee_reason: "Turnstile gate 3 did not chime on departure. Security log confirms exit at 17:31.",
        record_version: 1,
        submitted_at: "2026-10-28T10:15:00Z",
      },
    ],
  };

  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 250));
    return fallbackMock;
  }

  try {
    const data = await apiFetch('/corrections/pending');
    const list = Array.isArray(data) ? data : (data.items || []);
    const mappedItems = list.map((c) => ({
      correction_id: c.correction_id,
      employee_id: c.employee_id,
      employee_name: c.employee_name || c.employee_id,
      flag_id: c.flag_id || "FLAG-CORR",
      rule_id: c.entity_name || "correction",
      rule_name: (c.entity_name || "Correction").replace(/_/g, " "),
      claimed_difference: c.proposed_data ? JSON.stringify(c.proposed_data) : "",
      employee_reason: c.employee_reason,
      record_version: c.original_record_version || 1,
      submitted_at: c.requested_at || new Date().toISOString(),
    }));

    return {
      pending_count: mappedItems.length,
      average_approval_days: 0,
      approvals_per_week: [
        { week: "Week 1", approvals: 0 },
        { week: "Week 2", approvals: 0 },
        { week: "Week 3", approvals: 0 },
        { week: "Week 4", approvals: 0 },
      ],
      items: mappedItems,
    };
  } catch (e) {
    if (e.isAuthFailure) throw e;
    console.warn("Could not fetch manager queue:", e);
    return {
      pending_count: 0,
      average_approval_days: 0,
      approvals_per_week: [],
      items: [],
    };
  }
}

export async function decideCorrection(correctionId, decision, managerReason) {
  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 300));
    if (decision === "approved") {
      mockFlagsState = mockFlagsState.map((f) => {
        if (f.id === "FLAG-2026-10-02") {
          return { ...f, status: "Resolved", severity: "RESOLVED" };
        }
        return f;
      });
    }
    return {
      success: true,
      correction_id: correctionId,
      decision,
      manager_reason: managerReason,
      updated_record_version: 3,
      message: `Correction ${decision} successfully.`,
    };
  }

  try {
    const res = await fetch(`${API_BASE}/corrections/${correctionId}/decision`, {
      method: "POST",
      headers: getAuthHeaders(),
      credentials: "include",
      body: JSON.stringify({ decision, manager_reason: managerReason }),
    });
    if (res.ok) {
      return res.json();
    }
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Decision failed");
  } catch (e) {
    if (e.isAuthFailure) throw e;
    throw e;
  }
}

// -------------------------------------------------------------
// HR ADMIN APIS
// -------------------------------------------------------------

export async function fetchHRMetrics(period = "2026-10") {
  const getMockForPeriod = (p) => {
    if (p === "2026-09") {
      return {
        period: "2026-09",
        submitted_count: 28,
        pending_count: 2,
        total_employees: 30,
        open_blockers: 1,
        average_readiness: 96.4,
        average_resolve_days: 1.3,
        submission_donut: [
          { name: "Submitted", value: 28, fill: "#10B981" },
          { name: "Pending", value: 2, fill: "#D4A84B" },
        ],
        issues_by_rule: [
          { rule: "Missing Punch", count: 6, blockers: 2, warnings: 4 },
          { rule: "Hours Mismatch", count: 4, blockers: 1, warnings: 3 },
          { rule: "Missing Receipt", count: 5, blockers: 0, warnings: 5 },
          { rule: "Leave Overlap", count: 1, blockers: 1, warnings: 0 },
          { rule: "Unapproved OT", count: 0, blockers: 0, warnings: 0 },
        ],
        top_recurring_issues: [
          { rank: 1, rule: "Missing Out-Punch on Fridays", frequency: 6, impact: "Medium" },
          { rank: 2, rule: "Expense Claims Over $25 Missing Invoice", frequency: 5, impact: "Medium" },
          { rank: 3, rule: "Timesheet vs Access Badge > 30m", frequency: 4, impact: "High" },
          { rank: 4, rule: "Annual Leave Overlap with Work Hours", frequency: 1, impact: "High" },
          { rank: 5, rule: "Overtime Missing Pre-Approval", frequency: 0, impact: "Low" },
        ],
      };
    }
    if (p === "2026-08") {
      return {
        period: "2026-08",
        submitted_count: 26,
        pending_count: 4,
        total_employees: 30,
        open_blockers: 5,
        average_readiness: 88.5,
        average_resolve_days: 2.1,
        submission_donut: [
          { name: "Submitted", value: 26, fill: "#10B981" },
          { name: "Pending", value: 4, fill: "#D4A84B" },
        ],
        issues_by_rule: [
          { rule: "Missing Punch", count: 11, blockers: 7, warnings: 4 },
          { rule: "Hours Mismatch", count: 8, blockers: 5, warnings: 3 },
          { rule: "Missing Receipt", count: 9, blockers: 3, warnings: 6 },
          { rule: "Leave Overlap", count: 4, blockers: 4, warnings: 0 },
          { rule: "Unapproved OT", count: 3, blockers: 2, warnings: 1 },
        ],
        top_recurring_issues: [
          { rank: 1, rule: "Missing Out-Punch on Fridays", frequency: 11, impact: "High" },
          { rank: 2, rule: "Expense Claims Over $25 Missing Invoice", frequency: 9, impact: "Medium" },
          { rank: 3, rule: "Timesheet vs Access Badge > 30m", frequency: 8, impact: "High" },
          { rank: 4, rule: "Annual Leave Overlap with Work Hours", frequency: 4, impact: "High" },
          { rank: 5, rule: "Overtime Missing Pre-Approval", frequency: 3, impact: "Medium" },
        ],
      };
    }
    // Default: October 2026
    return {
      period: "2026-10",
      submitted_count: 24,
      pending_count: 6,
      total_employees: 30,
      open_blockers: 4,
      average_readiness: 91.2,
      average_resolve_days: 1.8,
      submission_donut: [
        { name: "Submitted", value: 24, fill: "#10B981" },
        { name: "Pending", value: 6, fill: "#D4A84B" },
      ],
      issues_by_rule: [
        { rule: "Missing Punch", count: 14, blockers: 9, warnings: 5 },
        { rule: "Hours Mismatch", count: 9, blockers: 7, warnings: 2 },
        { rule: "Missing Receipt", count: 7, blockers: 2, warnings: 5 },
        { rule: "Leave Overlap", count: 3, blockers: 3, warnings: 0 },
        { rule: "Unapproved OT", count: 2, blockers: 1, warnings: 1 },
      ],
      top_recurring_issues: [
        { rank: 1, rule: "Missing Out-Punch on Fridays", frequency: 14, impact: "High" },
        { rank: 2, rule: "Timesheet vs Access Badge > 30m", frequency: 9, impact: "High" },
        { rank: 3, rule: "Expense Claims Over $25 Missing Invoice", frequency: 7, impact: "Medium" },
        { rank: 4, rule: "Annual Leave Overlap with Work Hours", frequency: 3, impact: "High" },
        { rank: 5, rule: "Overtime Missing Pre-Approval", frequency: 2, impact: "Medium" },
      ],
    };
  };

  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 200));
    return getMockForPeriod(period);
  }

  try {
    const data = await apiFetch(`/api/audit/hr-metrics?period=${period}`);
    return data;
  } catch (e) {
    if (e.isAuthFailure) throw e;
    console.warn("Could not fetch real HR metrics:", e);
    try {
      const list = await apiFetch(`/submissions?period=${period}`);
      const items = Array.isArray(list) ? list : [];
      const submitted = items.filter((s) => s.status === "submitted" || s.status === "approved").length;
      return {
        period,
        submitted_count: submitted,
        pending_count: Math.max(0, items.length - submitted),
        total_employees: items.length,
        open_blockers: 0,
        average_readiness: items.length > 0 ? Math.round((submitted / items.length) * 100) : 100,
        average_resolve_days: 1.2,
        submission_donut: [
          { name: "Submitted", value: submitted, fill: "#10B981" },
          { name: "Pending", value: Math.max(0, items.length - submitted), fill: "#D4A84B" },
        ],
        issues_by_rule: [],
        top_recurring_issues: [],
      };
    } catch (_) {
      return {
        period,
        submitted_count: 0,
        pending_count: 0,
        total_employees: 0,
        open_blockers: 0,
        average_readiness: 100,
        average_resolve_days: 1.2,
        submission_donut: [
          { name: "Submitted", value: 0, fill: "#10B981" },
          { name: "Pending", value: 0, fill: "#D4A84B" },
        ],
        issues_by_rule: [],
        top_recurring_issues: [],
      };
    }
  }
}

export async function fetchManagerMetrics(period = "2026-10") {
  return await apiFetch(`/api/audit/manager-metrics?period=${period}`);
}

export async function fetchSyncStatus() {
  return await apiFetch("/api/sync/status");
}

export async function retryUpload(uploadId) {
  return await apiFetch(`/api/uploads/${uploadId}/retry`, {
    method: "POST",
  });
}

export async function fetchSubmissions(period = "2026-10") {
  try {
    const list = await apiFetch(`/submissions?period=${period}`);
    const items = Array.isArray(list) ? list : [];
    return items.map((p) => ({
      snapshot_id: p.snapshot_id,
      employee_id: p.employee_id,
      employee_name: p.frozen_data?.employee?.full_name || p.employee_id,
      department: p.frozen_data?.employee?.department || "General",
      period: p.period,
      readiness_score: p.frozen_data?.audit_summary?.blocking_count === 0 ? 100 : 85,
      status: p.status,
      submitted_at: p.submitted_at,
      policy_version: p.policy_version,
      hr_decision: p.hr_decision,
      hr_return_reason: p.hr_return_reason,
    }));
  } catch (e) {
    if (e.isAuthFailure) throw e;
    console.warn("Could not fetch submissions:", e);
    return [];
  }
}

export async function decideSubmission(snapshotId, decision, hrReason, assignedOwner = null) {
  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 300));
    return {
      success: true,
      snapshot_id: snapshotId,
      status: decision,
      hr_decision: decision,
      hr_reason: hrReason,
      assigned_owner: assignedOwner,
      message: `Submission pack ${decision} successfully.`,
    };
  }

  try {
    const res = await fetch(`${API_BASE}/submissions/${snapshotId}/hr-decision`, {
      method: "POST",
      headers: getAuthHeaders(),
      credentials: "include",
      body: JSON.stringify({
        decision,
        hr_reason: hrReason,
        assigned_owner: assignedOwner,
      }),
    });
    if (res.ok) {
      return res.json();
    }
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Decision failed");
  } catch (e) {
    if (e.isAuthFailure) throw e;
    throw e;
  }
}

export async function createExportPack(snapshotId, exportType = "PDF_JSON_PACK") {
  if (USE_MOCK) {
    await new Promise((r) => setTimeout(r, 450));
    return {
      export_run_id: `EXP-RUN-${Math.floor(10000 + Math.random() * 90000)}`,
      snapshot_id: snapshotId,
      pack_pdf_uri: `/storage/exports/hr_audit_${snapshotId}.pdf`,
      pack_json_uri: `/storage/exports/hr_audit_${snapshotId}.json`,
      status: "completed",
      is_replayed: false,
      message: "Frozen snapshot rendered into dual PDF and JSON export pack.",
    };
  }

  try {
    const res = await fetch(`${API_BASE}/exports`, {
      method: "POST",
      headers: getAuthHeaders(),
      credentials: "include",
      body: JSON.stringify({
        snapshot_id: snapshotId,
        export_type: exportType,
        destination_system: "payroll_staging",
      }),
    });
    if (res.ok) {
      return res.json();
    }
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to generate export");
  } catch (e) {
    if (e.isAuthFailure) throw e;
    throw e;
  }
}

export async function downloadExportFile(exportRunId, fileType = "pdf") {
  const token = getToken();
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  const res = await fetch(`${API_BASE}/exports/${encodeURIComponent(exportRunId)}/download/${encodeURIComponent(fileType)}`, {
    headers,
    credentials: "include",
  });
  if (res.status === 401 || res.status === 403) {
    handleAuthHttpFailure(res.status);
  }
  if (!res.ok) {
    throw new Error(`Failed to download ${fileType.toUpperCase()} export file.`);
  }
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `hr_audit_${exportRunId}.${fileType}`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.URL.revokeObjectURL(url);
}

// -------------------------------------------------------------
// AUDIT LOG APIS
// -------------------------------------------------------------

export async function fetchAuditLog() {
  return apiFetch('/api/audit-events');
}

export async function verifyLedgerIntegrity() {
  return apiFetch('/api/audit-events/verify-integrity');
}

export async function rerunAudit(period = null) {
  invalidatePeriodsCache();
  const q = period ? `?period=${encodeURIComponent(period)}` : '';
  return apiFetch(`/api/audit/re-run${q}`, {
    method: 'POST',
  });
}

export async function fetchAuditPeriods(forceRefresh = false) {
  const now = Date.now();
  if (!forceRefresh && _periodsCache && (now - _periodsCacheTime < 30000)) {
    return _periodsCache;
  }
  try {
    const data = await apiFetch('/api/audit/periods');
    _periodsCache = data;
    _periodsCacheTime = now;
    return data;
  } catch (e) {
    if (e.isAuthFailure) throw e;
    if (_periodsCache) return _periodsCache;
    return { periods: ['2026-10'], default_period: '2026-10' };
  }
}

export async function resetAllDataApi() {
  invalidatePeriodsCache();
  return apiFetch('/api/admin/reset-data', {
    method: 'POST',
  });
}

// -------------------------------------------------------------
// PHASE 9: AI EXPLAINERS & ASSISTIVE DRAFTING (PROVIDER-AGNOSTIC)
// -------------------------------------------------------------

export async function explainFlagAI(flag) {
  const evObj = flag.rawEvidence || (typeof flag.evidence === "object" ? flag.evidence : (() => {
    try { return JSON.parse(flag.evidence); } catch (_) { return { text: flag.evidence }; }
  })());
  const payload = {
    flag_id: flag.flag_id || flag.id,
    rule_id: flag.rule_id,
    rule_version: flag.rule_version || "1.0",
    policy_version: flag.policy_version || "POLICY-2026.1",
    evidence: evObj,
    severity: flag.severity || "warning",
    outcome: flag.status || "fail",
  };

  if (!USE_MOCK) {
    try {
      const res = await fetch(`${API_BASE}/api/ai/explain-flag`, {
        method: "POST",
        headers: getAuthHeaders(),
        credentials: "include",
        body: JSON.stringify(payload),
      });
      if (res.status === 401 || res.status === 403) {
        handleAuthHttpFailure(res.status);
      }
      if (res.ok) {
        return await res.json();
      }
    } catch (e) {
      if (e.isAuthFailure) throw e;
      console.warn("AI explainer backend offline, using client fallback:", e);
    }
  }

  // Resilient fallback explainer
  return {
    rule_id: flag.rule_id,
    title: flag.title || `Compliance Flag: ${flag.rule_id}`,
    policy_version: flag.policy_version || "POLICY-2026.1",
    severity: flag.severity || "warning",
    is_blocking: flag.severity === "blocking",
    policy_summary: "Company policy requires paired daily punches, timesheet alignment within 30m, and receipts for claims >= $25.",
    explanation: flag.description || `Rule ${flag.rule_id} detected a discrepancy requiring review before payroll close.`,
    suggested_action: "Submit a correction request proposing verified times or attach substantiating receipt documentation.",
    disclaimer: "AI-generated, review before use",
    provider: "deterministic_template",
  };
}

export async function draftCorrectionAI(flag, userNotes = "") {
  const evObj = flag.rawEvidence || (typeof flag.evidence === "object" ? flag.evidence : (() => {
    try { return JSON.parse(flag.evidence); } catch (_) { return { text: flag.evidence }; }
  })());
  const payload = {
    flag_id: flag.flag_id || flag.id,
    rule_id: flag.rule_id,
    rule_version: flag.rule_version || "1.0",
    policy_version: flag.policy_version || "POLICY-2026.1",
    evidence: evObj,
    user_notes: userNotes,
  };

  if (!USE_MOCK) {
    try {
      const res = await fetch(`${API_BASE}/api/ai/draft-correction`, {
        method: "POST",
        headers: getAuthHeaders(),
        credentials: "include",
        body: JSON.stringify(payload),
      });
      if (res.status === 401 || res.status === 403) {
        handleAuthHttpFailure(res.status);
      }
      if (res.ok) {
        return await res.json();
      }
    } catch (e) {
      if (e.isAuthFailure) throw e;
      console.warn("AI correction draft backend offline, using client fallback:", e);
    }
  }

  const isHours = (flag.rule_id || "").toLowerCase().includes("hours");
  const isPunch = (flag.rule_id || "").toLowerCase().includes("punch");
  const isReceipt = (flag.rule_id || "").toLowerCase().includes("receipt");

  let suggestedVal = "8.0 Hours";
  let reasonText = "Requesting manager review and approval to align month-end audit records with verified time worked.";

  if (isPunch) {
    suggestedVal = "Clock-out: 17:30 (Eastern)";
    reasonText = `Concluded daily working hours at 17:30. Turnstile badge sensor did not record badge swipe on exit. ${userNotes ? `Additional context: ${userNotes}` : ""}`;
  } else if (isHours) {
    suggestedVal = "8.0 Billable Hours";
    reasonText = `Worked on customer deliverables during offsite meeting. Badge entry reflects partial building presence. ${userNotes ? `Details: ${userNotes}` : "Requesting alignment with timesheet."}`;
  } else if (isReceipt) {
    suggestedVal = "Attach invoice image";
    reasonText = `Itemized receipt image attached for business expenditure. ${userNotes || "Legitimate client entertainment expense."}`;
  }

  return {
    rule_id: flag.rule_id,
    policy_version: flag.policy_version || "POLICY-2026.1",
    proposed_value: suggestedVal,
    draft_reason: reasonText,
    disclaimer: "AI-generated, review before use",
    provider: "deterministic_template",
  };
}

// -------------------------------------------------------------
// MASTER HR CSV UPLOAD & RECORDS SERVICE
// -------------------------------------------------------------

export async function uploadMasterCsv(file, { replaceAll = false } = {}) {
  if (!USE_MOCK) {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("replace_all", replaceAll ? "true" : "false");
    return await apiFetch('/api/uploads', {
      method: "POST",
      body: formData,
    });
  }

  return {
    upload_id: `mock-upload-${Date.now()}`,
    filename: file.name,
    status: "done",
    sha256: "mock_sha256_hash",
    duplicate_warning: false,
    message: "File ingested in mock mode.",
  };
}

export async function loadThreeMonthDemo() {
  return await apiFetch('/api/uploads/load-demo-3month', {
    method: "POST",
  });
}

export async function getUploadStatus(uploadId) {
  if (!USE_MOCK) {
    const res = await fetch(`${API_BASE}/api/uploads/${uploadId}`, {
      headers: getAuthHeaders(),
      credentials: "include",
    });
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    if (!res.ok) {
      throw new Error(`Failed to fetch upload status: HTTP ${res.status}`);
    }
    return await res.json();
  }

  return {
    id: uploadId,
    filename: "master_hr.csv",
    status: "done",
    total_rows: 1250,
    accepted_rows: 1245,
    rejected_rows: 5,
    duration_seconds: 0.85,
    rows_per_second: 1470.5,
    duplicate_warning: false,
  };
}

export async function getRejectedRows(uploadId) {
  if (!USE_MOCK) {
    const res = await fetch(`${API_BASE}/api/uploads/${uploadId}/rejected`, {
      headers: getAuthHeaders(),
      credentials: "include",
    });
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    if (!res.ok) {
      throw new Error(`Failed to fetch rejected rows: HTTP ${res.status}`);
    }
    return await res.json();
  }

  return {
    upload_id: uploadId,
    rejected_count: 2,
    rejected_rows: [
      { row_num: 12, record_id: "ERR-012", reason: "hours_total 26.0 must be between 0 and 24", raw_preview: "ERR-012,timesheet,..." },
      { row_num: 45, record_id: "ERR-045", reason: "end_date (2026-10-01) cannot be before start_date (2026-10-05)", raw_preview: "ERR-045,leave_request,..." },
    ],
  };
}

export async function downloadRejectedRowsCsv(uploadId) {
  const token = getToken();
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  const url = `${API_BASE}/api/uploads/${uploadId}/rejected?format=csv`;

  const res = await fetch(url, {
    headers,
    credentials: "include",
  });

  if (res.status === 401 || res.status === 403) {
    handleAuthHttpFailure(res.status);
  }
  if (!res.ok) {
    throw new Error("Failed to download rejected rows CSV.");
  }

  const blob = await res.blob();
  const downloadUrl = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = downloadUrl;
  a.download = `rejected_rows_${uploadId}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(downloadUrl);
}

export async function getUploadHistory(limit = 50) {
  if (!USE_MOCK) {
    const res = await fetch(`${API_BASE}/api/uploads?limit=${limit}`, {
      headers: getAuthHeaders(),
      credentials: "include",
    });
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    if (res.ok) {
      return await res.json();
    }
  }

  return {
    uploads: [
      {
        id: "mock-upl-1",
        filename: "master_hr_october.csv",
        uploaded_at: new Date().toISOString(),
        status: "done",
        total_rows: 5000,
        accepted_rows: 4995,
        rejected_rows: 5,
        duration_seconds: 0.63,
        rows_per_second: 7936.5,
        duplicate_warning: false,
      }
    ]
  };
}

export async function getMasterRecords(params = {}) {
  if (!USE_MOCK) {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") {
        query.append(k, v);
      }
    });

    const res = await fetch(`${API_BASE}/api/records?${query.toString()}`, {
      headers: getAuthHeaders(),
      credentials: "include",
    });
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    if (res.ok) {
      return await res.json();
    }
  }

  return {
    items: [],
    total: 0,
    page: 1,
    page_size: params.page_size || 50,
    total_pages: 1,
  };
}

export async function getMasterStats() {
  if (!USE_MOCK) {
    const res = await fetch(`${API_BASE}/api/stats`, {
      headers: getAuthHeaders(),
      credentials: "include",
    });
    if (res.status === 401 || res.status === 403) {
      handleAuthHttpFailure(res.status);
    }
    if (res.ok) {
      return await res.json();
    }
  }

  return {
    total_records: 0,
    by_record_type: {
      employee_profile: 0,
      leave_request: 0,
      leave_balance: 0,
      timesheet: 0,
      training: 0,
      engagement_survey: 0,
      applicant: 0,
    },
    totals: {
      leave_days_total: 0,
      timesheet_hours_total: 0,
      unapproved_timesheets: 0,
      employees_count: 0,
      applicants_count: 0,
    }
  };
}

export async function fetchHrAiSummary(period = "2026-10") {
  if (!USE_MOCK) {
    try {
      const res = await fetch(`${API_BASE}/api/ai/hr-summary`, {
        method: "POST",
        headers: getAuthHeaders(),
        credentials: "include",
        body: JSON.stringify({ period }),
      });
      if (res.status === 401 || res.status === 403) {
        handleAuthHttpFailure(res.status);
      }
      if (res.ok) {
        return await res.json();
      }
    } catch (e) {
      if (e.isAuthFailure) throw e;
      console.warn("AI HR summary backend offline, using client fallback:", e);
    }
  }

  return {
    period,
    executive_summary: `Month-End Self-Audit Executive Briefing for cycle ${period}. Across 30 audited employees, 24 (80.0%) are fully clear of compliance discrepancies. Currently, 6 employees have open blockers requiring manager sign-off or document uploads prior to payroll cutoff.`,
    readiness_rate: "80.0%",
    total_employees_audited: 30,
    clean_employees_count: 24,
    employees_with_blockers: 6,
    key_insights: [
      "High self-audit readiness: 80% of audited employees have zero blocking compliance flags.",
      "Missing receipts for claims >= $25 represent the most frequent month-end blocker.",
      "Badge-to-timesheet variance concentrated around travel and offsite client work days.",
      "All upstream imports verified tamper-evident with cryptographic hash chain ledger.",
    ],
    top_discrepancies: [
      { rule_id: "MISSING_RECEIPT", count: 12, description: "Claims >= $25 missing itemized receipt images" },
      { rule_id: "HOURS_MISMATCH", count: 9, description: "Badge swipe presence vs timesheet variance > 30m" },
      { rule_id: "MISSING_PUNCH", count: 7, description: "Incomplete clock-in or clock-out punches" },
    ],
    recommended_actions: [
      "Send reminder notification to employees with missing receipts before payroll freeze cutoff.",
      "Prompt managers with open correction requests to review pending queue (SLA: under 48 hours).",
      "Check expiration dates for compliance documents expiring within the next 30 days.",
    ],
    surveillance_notice: "Strictly statistical overview; screen monitoring, keystroke tracking, and productivity scoring are prohibited by design.",
    disclaimer: "AI-generated, review before use",
    provider: "deterministic_template",
  };
}

// ===========================================================================
// HR Duties Engine API Services
// ===========================================================================

export async function fetchDutiesHub() {
  return apiFetch('/api/duties');
}

export async function fetchDutyDetail(dutyKey) {
  return apiFetch(`/api/duties/${dutyKey}`);
}

export async function fetchDutyTasks(dutyKey, status = null) {
  const q = status ? `?status=${encodeURIComponent(status)}` : '';
  return apiFetch(`/api/duties/${dutyKey}/tasks${q}`);
}

export async function decideDutyTask(dutyKey, taskId, decision, decisionNote = "", expectedVersion = null) {
  return apiFetch(`/api/duties/${dutyKey}/tasks/${taskId}/decide`, {
    method: "POST",
    body: JSON.stringify({
      decision,
      decision_note: decisionNote,
      expected_version: expectedVersion,
    }),
  });
}

export async function triggerDutyBotRun(dutyKey) {
  return apiFetch(`/api/duties/${dutyKey}/bot-run`, {
    method: "POST",
  });
}

export async function submitDutyLeaveRequest(leaveData) {
  return apiFetch('/api/duties/attendance_leave/request-leave', {
    method: "POST",
    body: JSON.stringify(leaveData),
  });
}

export async function submitPoshComplaint(complaintData) {
  return apiFetch('/api/duties/posh/intake', {
    method: "POST",
    body: JSON.stringify(complaintData),
  });
}

export async function fetchPoshRecord(caseNumber) {
  return apiFetch(`/api/duties/posh/records/${caseNumber}`);
}

export async function fetchPoshAnnualReport(year = 2026) {
  return apiFetch(`/api/duties/posh/annual-report?year=${year}`);
}

export async function searchPolicies(q) {
  return apiFetch(`/api/duties/policies_records/search?q=${encodeURIComponent(q)}`);
}

export async function triggerAIDraft(dutyKey, context) {
  return apiFetch(`/api/duties/${dutyKey}/ai-draft`, {
    method: "POST",
    body: JSON.stringify({ context }),
  });
}

// ===========================================================================
// Autonomous Month-End Close Run Engine API Services (HR Admin Only)
// ===========================================================================

export async function startCloseRun(payload) {
  return apiFetch('/api/close-runs', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function fetchCloseRuns(period = null) {
  const q = period ? `?period=${encodeURIComponent(period)}` : '';
  return apiFetch(`/api/close-runs${q}`);
}

export async function fetchCloseRun(closeRunId) {
  return apiFetch(`/api/close-runs/${encodeURIComponent(closeRunId)}`);
}

export async function retryCloseRun(closeRunId) {
  return apiFetch(`/api/close-runs/${encodeURIComponent(closeRunId)}/retry`, {
    method: 'POST',
  });
}

export async function advanceCloseEscalation(closeRunId) {
  return apiFetch(`/api/close-runs/${encodeURIComponent(closeRunId)}/advance-escalation`, {
    method: 'POST',
  });
}

export async function fetchClosePack(closeRunId) {
  return apiFetch(`/api/close-runs/${encodeURIComponent(closeRunId)}/pack`);
}

export async function downloadClosePackFile(closeRunId, fileType = 'pdf') {
  const token = getToken();
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  const res = await fetch(
    `${API_BASE}/api/close-runs/${encodeURIComponent(closeRunId)}/export/${encodeURIComponent(fileType)}`,
    { headers, credentials: 'include' }
  );
  if (res.status === 401 || res.status === 403) {
    handleAuthHttpFailure(res.status);
  }
  if (!res.ok) {
    throw new Error(`Failed to download close pack ${fileType.toUpperCase()} file.`);
  }
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `close_pack_${closeRunId.slice(0, 8)}.${fileType}`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.URL.revokeObjectURL(url);
}

export async function fetchAutoResolved(period) {
  return apiFetch(`/api/close-runs/period/${encodeURIComponent(period)}/auto-resolved`);
}

export async function undoAutoResolution(resolutionId, reason = 'HR manual undo') {
  return apiFetch(`/api/auto-resolutions/${encodeURIComponent(resolutionId)}/undo`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  });
}

export async function fetchDecisionsNeeded(period) {
  return apiFetch(`/api/close-runs/period/${encodeURIComponent(period)}/decisions`);
}

export async function decideCloseItem(period, payload) {
  return apiFetch(`/api/close-runs/period/${encodeURIComponent(period)}/decisions`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function fetchCloseImpact(period, assumedMinutes = 4.0) {
  return apiFetch(
    `/api/close-runs/period/${encodeURIComponent(period)}/impact?assumed_minutes=${encodeURIComponent(assumedMinutes)}`
  );
}

export async function fetchHrAlerts(period = '2026-10', staleHours = 24.0) {
  return apiFetch(
    `/api/alerts?period=${encodeURIComponent(period)}&stale_hours=${encodeURIComponent(staleHours)}`
  );
}
