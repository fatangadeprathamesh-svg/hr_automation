import React, { useState, useEffect } from 'react';
import { Outlet, useLocation, useNavigate, Navigate } from 'react-router-dom';
import Sidebar from './Sidebar';
import TopBar from './TopBar';
import Footer from './Footer';
import { AlertCircle, X, RefreshCw } from 'lucide-react';
import { isAuthenticated, checkBackendHealth } from '../../api';

export default function AppLayout({ title = 'Month-End HR Self-Audit Assistant', onPersonaChange = null }) {
  const location = useLocation();
  const navigate = useNavigate();
  const [roleNotice, setRoleNotice] = useState(location.state?.roleNotice || null);
  const [seedStatus, setSeedStatus] = useState(null);

  if (!isAuthenticated()) {
    return <Navigate to="/login" replace />;
  }

  useEffect(() => {
    let active = true;
    let timer = null;

    async function pollSeed() {
      const health = await checkBackendHealth();
      if (!active) return;
      const st = health?.seed_status;
      if (st && st.state === 'seeding') {
        setSeedStatus(st);
        timer = setTimeout(pollSeed, 1500);
      } else {
        setSeedStatus((prev) => {
          if (prev && prev.state === 'seeding' && st?.state === 'ready') {
            window.dispatchEvent(new CustomEvent('hr_seed_ready'));
          }
          return st?.state === 'seeding' ? st : null;
        });
      }
    }

    pollSeed();
    const onSeedStarted = () => pollSeed();
    window.addEventListener('hr_seed_started', onSeedStarted);
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
      window.removeEventListener('hr_seed_started', onSeedStarted);
    };
  }, []);

  useEffect(() => {
    if (location.state?.roleNotice) {
      setRoleNotice(location.state.roleNotice);
      // Clear React Router's state immediately so it does not persist across navigations
      navigate(location.pathname, { replace: true, state: {} });
      const timer = setTimeout(() => {
        setRoleNotice(null);
      }, 5000);
      return () => clearTimeout(timer);
    }
  }, [location.pathname, location.state]);

  return (
    <div className="min-h-screen app-gradient-bg flex flex-col justify-between">
      {/* Desktop Left Rail Sidebar (fixed floating pill) */}
      <Sidebar />

      {/* Main Content Area: symmetrically padded on left and right for perfect viewport centering */}
      <div className="flex-1 min-w-0 flex flex-col justify-between py-6 px-4 sm:px-6 md:pl-28 md:pr-28 lg:pl-32 lg:pr-32 pb-24 md:pb-8 w-full">
        <div className="max-w-7xl w-full mx-auto">
          <TopBar title={title} onPersonaChange={onPersonaChange} />

          {/* Background startup / demo data seeding banner */}
          {seedStatus?.state === 'seeding' && (
            <div className="mb-6 rounded-2xl border border-blue-500/30 bg-blue-500/10 dark:bg-blue-500/15 p-4 text-xs text-blue-800 dark:text-blue-200 shadow-sm space-y-2">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 font-semibold">
                  <RefreshCw className="w-4 h-4 shrink-0 animate-spin text-blue-600 dark:text-blue-400" />
                  <span>Preparing demo data...</span>
                  {seedStatus.phase && seedStatus.phase !== 'Preparing demo data...' && (
                    <span className="font-normal text-blue-700/80 dark:text-blue-300/80">
                      ({seedStatus.phase})
                    </span>
                  )}
                </div>
                <span className="font-mono text-[11px] font-bold">
                  {seedStatus.total_rows > 0
                    ? `${(seedStatus.processed_rows || 0).toLocaleString()} / ${seedStatus.total_rows.toLocaleString()} rows (${Math.round(seedStatus.progress_pct || 0)}%)`
                    : `${Math.round(seedStatus.progress_pct || 5)}%`}
                </span>
              </div>
              <div className="w-full h-1.5 bg-blue-200/60 dark:bg-blue-900/60 rounded-full overflow-hidden">
                <div
                  className="h-full bg-blue-600 dark:bg-blue-400 transition-all duration-300"
                  style={{ width: `${Math.min(100, Math.max(5, seedStatus.progress_pct || 5))}%` }}
                />
              </div>
            </div>
          )}

          {/* Role access restriction banner */}
          {roleNotice && (
            <div className="mb-6 rounded-2xl border border-amber-500/30 bg-amber-500/10 dark:bg-amber-500/15 p-4 text-xs font-semibold text-amber-700 dark:text-amber-300 flex items-center justify-between shadow-sm">
              <div className="flex items-center gap-2">
                <AlertCircle className="w-4 h-4 shrink-0 text-amber-600 dark:text-amber-400" />
                <span>{roleNotice}</span>
              </div>
              <button
                type="button"
                onClick={() => setRoleNotice(null)}
                className="text-amber-600 dark:text-amber-400 hover:opacity-75 transition-opacity"
                aria-label="Dismiss notice"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          )}

          <main>
            <Outlet />
          </main>
        </div>
        <div className="max-w-7xl w-full mx-auto mt-auto">
          <Footer />
        </div>
      </div>
    </div>
  );
}
