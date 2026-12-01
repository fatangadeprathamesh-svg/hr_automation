import assert from 'node:assert';

class MemoryStorage {
  constructor() {
    this.store = {};
  }
  getItem(key) {
    return this.store[key] !== undefined ? this.store[key] : null;
  }
  setItem(key, value) {
    this.store[key] = String(value);
  }
  removeItem(key) {
    delete this.store[key];
  }
  clear() {
    this.store = {};
  }
}

global.localStorage = new MemoryStorage();
global.sessionStorage = new MemoryStorage();

const dispatchedEvents = [];
global.window = {
  dispatchEvent: (evt) => {
    dispatchedEvents.push(evt.type || evt);
  },
};
global.CustomEvent = class CustomEvent {
  constructor(type, opts = {}) {
    this.type = type;
    this.detail = opts.detail;
  }
};

// Pre-seed legacy localStorage keys (simulating an earlier build's leftover session)
localStorage.setItem('hr_auth_token', 'STALE_LEGACY_TOKEN');
localStorage.setItem('hr_current_persona', JSON.stringify({ id: 'EMP0001', role: 'employee' }));

const api = await import('./src/api.js');

console.log('--- Running Session & Auth Isolation Unit Tests ---');

// 1. Legacy localStorage session keys purged immediately on load, no auto-login
assert.strictEqual(localStorage.getItem('hr_auth_token'), null, 'Legacy localStorage token must be purged on load');
assert.strictEqual(localStorage.getItem('hr_current_persona'), null, 'Legacy localStorage persona must be purged on load');
assert.strictEqual(api.isAuthenticated(), false, 'Fresh session must start unauthenticated');
assert.strictEqual(api.getToken(), null, 'Fresh session token must be null');
console.log('✓ Test 1: Legacy localStorage keys purged on load; no auto-login');

// 2. getRoleHome maps every role strictly and never defaults to /employee
assert.strictEqual(api.getRoleHome('employee'), '/employee');
assert.strictEqual(api.getRoleHome('manager'), '/manager');
assert.strictEqual(api.getRoleHome('hr_admin'), '/hr');
assert.strictEqual(api.getRoleHome('hr'), '/hr');
assert.strictEqual(api.getRoleHome('ic_member'), '/duties');
assert.strictEqual(api.getRoleHome(null), '/login');
assert.strictEqual(api.getRoleHome('unknown_role'), '/login');
console.log('✓ Test 2: getRoleHome strictly isolates roles and defaults to /login');

// 3. setToken & setPersona write ONLY to sessionStorage, never localStorage, and setPersona does NOT mint tokens
api.setToken('REAL_JWT_TOKEN_XYZ');
api.setPersona({ id: 'EMP0002', name: 'Bob Manager', email: 'bob@company.com', role: 'manager' });
assert.strictEqual(sessionStorage.getItem('hr_auth_token'), 'REAL_JWT_TOKEN_XYZ');
assert.strictEqual(localStorage.getItem('hr_auth_token'), null, 'Token must never be stored in localStorage');
assert.strictEqual(localStorage.getItem('hr_current_persona'), null, 'Persona must never be stored in localStorage');
assert.strictEqual(api.getToken(), 'REAL_JWT_TOKEN_XYZ', 'setPersona must preserve the real JWT token');
assert.strictEqual(api.isAuthenticated(), true);
console.log('✓ Test 3: Session uses sessionStorage only without minting dev tokens');

// 4. validateSession clears everything on 401 (expired/tampered token)
global.fetch = async (url) => {
  if (url.endsWith('/api/auth/me')) {
    return { ok: false, status: 401, json: async () => ({ detail: 'Token invalid' }) };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};
const invalidRes = await api.validateSession();
assert.strictEqual(invalidRes.valid, false);
assert.strictEqual(invalidRes.reason, 'invalid_token');
assert.strictEqual(api.isAuthenticated(), false, 'Tampered/expired token must clear session');
assert.strictEqual(sessionStorage.getItem('hr_auth_token'), null);
console.log('✓ Test 4: Expired/tampered token fails /api/auth/me and clears session');

// 5. validateSession clears everything & returns unreachable message when backend is down
api.setToken('SOME_TOKEN');
api.setPersona({ id: 'EMP0001', role: 'employee', name: 'Alice' });
global.fetch = async () => {
  throw new TypeError('fetch failed');
};
const offlineRes = await api.validateSession();
assert.strictEqual(offlineRes.valid, false);
assert.strictEqual(offlineRes.reason, 'unreachable');
assert.ok(offlineRes.message.includes('Cannot reach the server'));
assert.strictEqual(api.isAuthenticated(), false);
console.log('✓ Test 5: Unreachable backend clears session and surfaces server-unreachable message');

// 6. validateSession succeeds when /api/auth/me returns 200 and updates authoritative role
api.setToken('VALID_JWT');
api.setPersona({ id: 'EMP0004', role: 'employee', name: 'Tampered Role' });
global.fetch = async (url) => {
  if (url.endsWith('/api/auth/me')) {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        actor_id: 'EMP0004',
        full_name: 'Irene IC Member',
        email: 'irene@company.com',
        role: 'ic_member',
        department: 'Internal Committee',
      }),
    };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};
const okRes = await api.validateSession();
assert.strictEqual(okRes.valid, true);
assert.strictEqual(api.getCurrentPersona().role, 'ic_member', 'Server role must override client persona');
console.log('✓ Test 6: Valid token verifies via /api/auth/me and reconciles server role');

// 7. 401/403 from apiFetch clears session, caches, and dispatches hr_auth_unauthorized
global.fetch = async (url) => {
  if (url.endsWith('/api/audit/hr-metrics')) {
    return {
      ok: false,
      status: 403,
      headers: { get: () => 'application/json' },
      json: async () => ({ detail: 'Operation not permitted' }),
    };
  }
  return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => ({}) };
};
dispatchedEvents.length = 0;
let caught403 = false;
try {
  await api.apiFetch('/api/audit/hr-metrics');
} catch (err) {
  caught403 = err.isAuthFailure && err.status === 403;
}
assert.strictEqual(caught403, true);
assert.strictEqual(api.isAuthenticated(), false, '403 must clear session');
assert.ok(dispatchedEvents.includes('hr_auth_unauthorized'), 'Must notify router to redirect to /login');
console.log('✓ Test 7: 403 API response clears session and triggers /login redirect');

// 8. logout() clears token, persona, caches, and dispatches hr_auth_logout
api.setToken('VALID_JWT_2');
api.setPersona({ id: 'EMP0001', role: 'employee', name: 'Alice' });
global.fetch = async () => ({ ok: true, status: 200, json: async () => ({ success: true }) });
dispatchedEvents.length = 0;
await api.logout();
assert.strictEqual(api.isAuthenticated(), false);
assert.strictEqual(api.getToken(), null);
assert.strictEqual(api.getCurrentPersona(), null);
assert.ok(dispatchedEvents.includes('hr_auth_logout'));
console.log('✓ Test 8: Sign out clears session, memory, and triggers logout cleanup');

console.log('All 8 Session & Auth Isolation Tests Passed Successfully!');
