import React, { useState, useEffect, useRef, lazy, Suspense } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useParams, useNavigate } from 'react-router-dom';
import LoginPage from './pages/LoginPage';
import VerifyOtpPage from './pages/VerifyOtpPage';
import CookieConsentBanner from './components/common/CookieConsentBanner';
import AppLayout from './components/layout/AppLayout';
import { getCurrentPersona, getRoleHome, isAuthenticated, getToken, validateSession, purgeLegacyLocalSessionKeys } from './api';

const EmployeePage = lazy(() => import('./pages/EmployeePage'));
const ManagerPage = lazy(() => import('./pages/ManagerPage'));
const HRPage = lazy(() => import('./pages/HRPage'));
const CloseRunPage = lazy(() => import('./pages/CloseRunPage'));
const AuditLogPage = lazy(() => import('./pages/AuditLogPage'));
const DataImportPage = lazy(() => import('./pages/DataImportPage'));
const DutiesHubPage = lazy(() => import('./pages/DutiesHubPage'));
const DutyDetailPage = lazy(() => import('./pages/DutyDetailPage'));
const PrivacyPolicyPage = lazy(() => import('./pages/legal/PrivacyPolicyPage'));
const TermsOfUsePage = lazy(() => import('./pages/legal/TermsOfUsePage'));
const CookiePolicyPage = lazy(() => import('./pages/legal/CookiePolicyPage'));
const ContactPage = lazy(() => import('./pages/legal/ContactPage'));

function SessionValidatingScreen() {
  return (
    <div className="min-h-screen app-gradient-bg flex items-center justify-center p-6">
      <div className="glass-panel px-6 py-4 rounded-2xl text-xs font-semibold text-slate-600 dark:text-slate-300 flex items-center gap-3 shadow-lg">
        <span className="w-3 h-3 rounded-full bg-[var(--accent)] animate-pulse" />
        <span>Verifying session...</span>
      </div>
    </div>
  );
}

function HomeRedirect({ authChecking, persona, serverError }) {
  if (authChecking) return <SessionValidatingScreen />;
  if (!isAuthenticated() || !persona?.role) {
    return <Navigate to="/login" replace state={serverError ? { serverError } : undefined} />;
  }
  return <Navigate to={getRoleHome(persona.role)} replace />;
}

function LoginRouteGuard({ authChecking, persona, children }) {
  if (authChecking) return <SessionValidatingScreen />;
  if (isAuthenticated() && persona?.role) {
    return <Navigate to={getRoleHome(persona.role)} replace />;
  }
  return children;
}

function RoleRouteGuard({ allowedRoles, authChecking, persona, serverError, children }) {
  if (authChecking) return <SessionValidatingScreen />;
  if (!isAuthenticated() || !persona?.role) {
    return <Navigate to="/login" replace state={serverError ? { serverError } : undefined} />;
  }

  if (!allowedRoles.includes(persona.role)) {
    const home = getRoleHome(persona.role);
    return <Navigate to={home} replace state={{ roleNotice: "That page is not available for your role" }} />;
  }

  return children;
}

function DutyRouteGuard({ authChecking, persona, serverError, children }) {
  if (authChecking) return <SessionValidatingScreen />;
  if (!isAuthenticated() || !persona?.role) {
    return <Navigate to="/login" replace state={serverError ? { serverError } : undefined} />;
  }
  const { dutyKey } = useParams();

  if (persona.role === 'ic_member' && dutyKey && dutyKey !== 'posh') {
    return <Navigate to="/duties" replace state={{ roleNotice: "That page is not available for your role" }} />;
  }
  return children;
}

function AuthEventBridge({ onUnauthorized }) {
  const navigate = useNavigate();
  useEffect(() => {
    function handleUnauthorized(e) {
      if (onUnauthorized) onUnauthorized();
      navigate('/login', {
        replace: true,
        state: e?.detail?.message ? { serverError: e.detail.message } : undefined,
      });
    }
    window.addEventListener('hr_auth_unauthorized', handleUnauthorized);
    return () => window.removeEventListener('hr_auth_unauthorized', handleUnauthorized);
  }, [navigate, onUnauthorized]);
  return null;
}

export default function App() {
  const [persona, setPersona] = useState(() => {
    purgeLegacyLocalSessionKeys();
    return getCurrentPersona();
  });
  const [authChecking, setAuthChecking] = useState(() => Boolean(getToken()));
  const [serverError, setServerError] = useState(null);
  const lastValidatedRef = useRef(0);

  async function runSessionValidation(isInitial = false) {
    if (isInitial && !getToken()) {
      await validateSession();
      setPersona(null);
      setAuthChecking(false);
      return;
    }
    const res = await validateSession();
    lastValidatedRef.current = Date.now();
    if (res.valid) {
      setPersona(res.persona);
      setServerError(null);
    } else {
      setPersona(null);
      setServerError(res.reason === 'unreachable' ? res.message : null);
    }
    if (isInitial) {
      setAuthChecking(false);
    }
  }

  useEffect(() => {
    runSessionValidation(true);

    function syncPersona() {
      setPersona(getCurrentPersona());
    }

    function handleVisibilityOrFocus() {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
      if (!getToken()) return;
      if (Date.now() - lastValidatedRef.current < 5000) return;
      runSessionValidation(false);
    }

    window.addEventListener('hr_auth_change', syncPersona);
    window.addEventListener('hr_auth_logout', syncPersona);
    window.addEventListener('focus', handleVisibilityOrFocus);
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibilityOrFocus);
    }

    return () => {
      window.removeEventListener('hr_auth_change', syncPersona);
      window.removeEventListener('hr_auth_logout', syncPersona);
      window.removeEventListener('focus', handleVisibilityOrFocus);
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', handleVisibilityOrFocus);
      }
    };
  }, []);

  function handlePersonaChange(newPersona) {
    setPersona(newPersona);
  }

  return (
    <BrowserRouter>
      <AuthEventBridge onUnauthorized={() => setPersona(null)} />
      <Suspense fallback={<SessionValidatingScreen />}>
        <Routes>
          {/* Home route: redirects to /login when unauthenticated, else the authenticated user's role home */}
          <Route
            path="/"
            element={<HomeRedirect authChecking={authChecking} persona={persona} serverError={serverError} />}
          />

          {/* Public Authentication Shell Routes */}
          <Route
            path="/login"
            element={
              <LoginRouteGuard authChecking={authChecking} persona={persona}>
                <LoginPage />
              </LoginRouteGuard>
            }
          />
          <Route path="/verify" element={<VerifyOtpPage />} />
          <Route path="/verify-otp" element={<VerifyOtpPage />} />

          {/* Public Legal & Transparency Routes */}
          <Route path="/privacy" element={<PrivacyPolicyPage />} />
          <Route path="/terms" element={<TermsOfUsePage />} />
          <Route path="/cookies" element={<CookiePolicyPage />} />
          <Route path="/contact" element={<ContactPage />} />

          {/* Protected Application Shell Routes wrapped by AppLayout */}
          <Route
            element={
              <AppLayout
                key={persona?.id || 'anon'}
                title="Month-End HR Self-Audit Assistant"
                onPersonaChange={handlePersonaChange}
              />
            }
          >
            <Route
              path="/employee"
              element={
                <RoleRouteGuard allowedRoles={['employee']} authChecking={authChecking} persona={persona} serverError={serverError}>
                  <EmployeePage key={persona?.id} />
                </RoleRouteGuard>
              }
            />
            <Route
              path="/manager"
              element={
                <RoleRouteGuard allowedRoles={['manager']} authChecking={authChecking} persona={persona} serverError={serverError}>
                  <ManagerPage key={persona?.id} />
                </RoleRouteGuard>
              }
            />
            <Route
              path="/hr"
              element={
                <RoleRouteGuard allowedRoles={['hr_admin', 'hr']} authChecking={authChecking} persona={persona} serverError={serverError}>
                  <HRPage key={persona?.id} />
                </RoleRouteGuard>
              }
            />
            <Route
              path="/close-run"
              element={
                <RoleRouteGuard allowedRoles={['hr_admin', 'hr']} authChecking={authChecking} persona={persona} serverError={serverError}>
                  <CloseRunPage key={persona?.id} />
                </RoleRouteGuard>
              }
            />
            <Route
              path="/duties"
              element={
                <RoleRouteGuard allowedRoles={['employee', 'manager', 'hr_admin', 'hr', 'ic_member']} authChecking={authChecking} persona={persona} serverError={serverError}>
                  <DutiesHubPage key={persona?.id} />
                </RoleRouteGuard>
              }
            />
            <Route
              path="/duties/:dutyKey"
              element={
                <DutyRouteGuard authChecking={authChecking} persona={persona} serverError={serverError}>
                  <DutyDetailPage key={persona?.id} />
                </DutyRouteGuard>
              }
            />
            <Route
              path="/data-import"
              element={
                <RoleRouteGuard allowedRoles={['hr_admin', 'hr']} authChecking={authChecking} persona={persona} serverError={serverError}>
                  <DataImportPage key={persona?.id} />
                </RoleRouteGuard>
              }
            />
            <Route
              path="/audit-log"
              element={
                <RoleRouteGuard allowedRoles={['manager', 'hr_admin', 'hr']} authChecking={authChecking} persona={persona} serverError={serverError}>
                  <AuditLogPage key={persona?.id} />
                </RoleRouteGuard>
              }
            />
          </Route>

          {/* Fallback: Unknown URLs navigate to role home if authenticated, else /login */}
          <Route
            path="*"
            element={<HomeRedirect authChecking={authChecking} persona={persona} serverError={serverError} />}
          />
        </Routes>
      </Suspense>

      {/* Global DPDP Act 2023 Compliant Cookie & Privacy Consent Banner */}
      <CookieConsentBanner />
    </BrowserRouter>
  );
}
