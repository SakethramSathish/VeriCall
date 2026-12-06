import React from 'react';
import { AlertCircle, Inbox, Loader2, RefreshCw } from 'lucide-react';

export const LoadingView: React.FC<{ label?: string }> = ({ label = 'Loading verification data...' }) => (
  <div className="flex flex-col items-center justify-center rounded-lg border border-slate-200 bg-white p-10 text-slate-500 dark:border-slate-800 dark:bg-navy-900 dark:text-slate-400">
    <Loader2 className="mb-2 h-6 w-6 animate-spin text-teal-500" />
    <span className="text-sm">{label}</span>
  </div>
);

export const ErrorView: React.FC<{ message: string; onRetry?: () => void }> = ({ message, onRetry }) => (
  <div className="flex items-center justify-between rounded-lg border border-rose-500/40 bg-rose-500/10 p-4 text-rose-700 dark:text-rose-300">
    <div className="flex items-center gap-3">
      <AlertCircle className="h-5 w-5 shrink-0" />
      <div>
        <p className="text-sm font-semibold">Backend Request Failed</p>
        <p className="text-xs opacity-90">{message}</p>
      </div>
    </div>
    {onRetry && (
      <button
        onClick={onRetry}
        className="inline-flex items-center gap-1.5 rounded border border-rose-500/40 px-3 py-1.5 text-xs font-medium hover:bg-rose-500/20"
      >
        <RefreshCw className="h-3.5 w-3.5" /> Retry
      </button>
    )}
  </div>
);

export const EmptyView: React.FC<{ title: string; subtitle: string; action?: React.ReactNode }> = ({
  title,
  subtitle,
  action,
}) => (
  <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-slate-300 bg-white/60 p-10 text-center dark:border-slate-800 dark:bg-navy-900/60">
    <Inbox className="mb-2 h-8 w-8 text-slate-400" />
    <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-200">{title}</h3>
    <p className="mt-1 max-w-md text-xs text-slate-500 dark:text-slate-400">{subtitle}</p>
    {action && <div className="mt-4">{action}</div>}
  </div>
);
