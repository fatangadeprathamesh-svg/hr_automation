import React from 'react';
import { AlertOctagon, RefreshCw, X } from 'lucide-react';

export default function ErrorBanner({ message, onDismiss = null, onRetry = null, retryLabel = 'Retry' }) {
  if (!message) return null;

  return (
    <div className="rounded-xl border border-rose-200 dark:border-rose-800 bg-rose-50 dark:bg-rose-950/40 p-4 mb-4 flex items-center justify-between gap-3 text-rose-800 dark:text-rose-200">
      <div className="flex items-center gap-3 min-w-0">
        <AlertOctagon className="w-5 h-5 text-rose-600 dark:text-rose-400 shrink-0" />
        <span className="text-sm font-medium break-words">{message}</span>
      </div>
      <div className="flex items-center gap-2 shrink-0">
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-xs font-semibold transition-colors focus-visible:ring-2 focus-visible:ring-rose-500"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            <span>{retryLabel}</span>
          </button>
        )}
        {onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            className="text-rose-500 hover:text-rose-700 dark:hover:text-rose-300 p-1 rounded-lg focus-visible:ring-2 focus-visible:ring-rose-500"
            aria-label="Dismiss error"
          >
            <X className="w-4 h-4" />
          </button>
        )}
      </div>
    </div>
  );
}
