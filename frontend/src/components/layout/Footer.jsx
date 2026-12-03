import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Cookie } from 'lucide-react';
import { SITE_CONFIG } from '../../siteConfig';
import { openCookiePreferences } from '../../utils/cookieConsent';
import { getAuthMode } from '../../api';

export default function Footer({ className = '' }) {
  const [isDevMode, setIsDevMode] = useState(false);

  useEffect(() => {
    let active = true;
    getAuthMode()
      .then((res) => {
        if (active) setIsDevMode(Boolean(res?.is_dev));
      })
      .catch(() => {
        if (active) setIsDevMode(false);
      });
    return () => { active = false; };
  }, []);

  return (
    <footer
      className={`mt-12 pt-6 pb-6 border-t border-slate-200/70 dark:border-slate-800/70 text-xs text-slate-500 dark:text-slate-400 w-full transition-colors ${className}`}
      role="contentinfo"
      aria-label="Site footer"
    >
      <div className="flex flex-col md:flex-row items-center justify-between gap-4">
        {/* Left: Copyright & Prototype Notice */}
        <div className="flex flex-col items-center md:items-start gap-1 text-center md:text-left">
          <p className="font-medium text-slate-700 dark:text-slate-300">
            &copy; {SITE_CONFIG.year} {SITE_CONFIG.ownerName}. All rights reserved.
          </p>
          <p className="text-[11px] text-slate-400 dark:text-slate-500 flex flex-wrap items-center gap-2">
            {isDevMode && (
              <>
                <span className="px-2 py-0.5 rounded-full bg-amber-500/10 text-amber-700 dark:text-amber-300 border border-amber-500/30 font-medium">
                  Demo sandbox - synthetic data - resets on restart
                </span>
                <span aria-hidden="true">&bull;</span>
              </>
            )}
            <span>{SITE_CONFIG.hackathonNote}</span>
          </p>
        </div>

        {/* Right: Legal Links & Cookie Settings */}
        <nav
          className="flex flex-wrap items-center justify-center gap-x-5 gap-y-2 text-xs"
          aria-label="Legal and cookie navigation"
        >
          <Link
            to="/privacy"
            className="hover:text-[var(--accent-text)] transition-colors focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:outline-none rounded-md px-1 py-0.5"
          >
            Privacy Policy
          </Link>
          <span className="text-slate-300 dark:text-slate-700" aria-hidden="true">&bull;</span>
          <Link
            to="/terms"
            className="hover:text-[var(--accent-text)] transition-colors focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:outline-none rounded-md px-1 py-0.5"
          >
            Terms of Use
          </Link>
          <span className="text-slate-300 dark:text-slate-700" aria-hidden="true">&bull;</span>
          <Link
            to="/cookies"
            className="hover:text-[var(--accent-text)] transition-colors focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:outline-none rounded-md px-1 py-0.5"
          >
            Cookie Policy
          </Link>
          <span className="text-slate-300 dark:text-slate-700" aria-hidden="true">&bull;</span>
          <Link
            to="/contact"
            className="hover:text-[var(--accent-text)] transition-colors focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:outline-none rounded-md px-1 py-0.5"
          >
            Contact
          </Link>
          <span className="text-slate-300 dark:text-slate-700" aria-hidden="true">&bull;</span>
          <button
            type="button"
            onClick={openCookiePreferences}
            className="inline-flex items-center gap-1 font-medium text-[var(--accent-text)] hover:text-[var(--accent-hover)] transition-colors focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:outline-none rounded-md px-1 py-0.5"
            aria-label="Open cookie preferences modal"
          >
            <Cookie className="w-3.5 h-3.5" />
            Cookie settings
          </button>
        </nav>
      </div>
    </footer>
  );
}
