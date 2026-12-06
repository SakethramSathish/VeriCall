import React from 'react';
import { AlertTriangle, Bot, CheckCircle2, HelpCircle, ShieldAlert, ShieldCheck } from 'lucide-react';

export const SeverityBadge: React.FC<{ severity: string }> = ({ severity }) => {
  const s = (severity || 'medium').toLowerCase();
  const styles: Record<string, string> = {
    critical:
      'bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/40',
    high: 'bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/40',
    medium: 'bg-sky-500/15 text-sky-700 dark:text-sky-300 border-sky-500/40',
    low: 'bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-500/40',
  };
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${
        styles[s] || styles.medium
      }`}
    >
      <ShieldAlert className="h-3 w-3" />
      {s}
    </span>
  );
};

export const SourceTypeBadge: React.FC<{ sourceType: string }> = ({ sourceType }) => {
  const isAi = sourceType === 'semantic';
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-medium ${
        isAi
          ? 'bg-violet-500/15 text-violet-700 dark:text-violet-300 border-violet-500/40'
          : 'bg-teal-500/15 text-teal-700 dark:text-teal-300 border-teal-500/40'
      }`}
    >
      {isAi ? <Bot className="h-3 w-3" /> : <ShieldCheck className="h-3 w-3" />}
      {isAi ? 'AI Semantic' : 'Deterministic'}
    </span>
  );
};

export const OutcomeBadge: React.FC<{ outcome: string }> = ({ outcome }) => {
  const o = (outcome || 'PENDING').toUpperCase();
  const map: Record<string, { cls: string; icon: React.ReactNode }> = {
    PASS: {
      cls: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/40',
      icon: <CheckCircle2 className="h-3 w-3" />,
    },
    VERIFIED: {
      cls: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/40',
      icon: <CheckCircle2 className="h-3 w-3" />,
    },
    VIOLATION: {
      cls: 'bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/40',
      icon: <AlertTriangle className="h-3 w-3" />,
    },
    VIOLATIONS_DETECTED: {
      cls: 'bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/40',
      icon: <AlertTriangle className="h-3 w-3" />,
    },
    INCONCLUSIVE: {
      cls: 'bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/40',
      icon: <HelpCircle className="h-3 w-3" />,
    },
    NOT_APPLICABLE: {
      cls: 'bg-slate-500/10 text-slate-500 dark:text-slate-400 border-slate-500/30',
      icon: null,
    },
  };
  const cfg = map[o] || {
    cls: 'bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-500/30',
    icon: null,
  };
  return (
    <span className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-semibold ${cfg.cls}`}>
      {cfg.icon}
      {o}
    </span>
  );
};

export const StatusBadge: React.FC<{ status: string }> = ({ status }) => {
  const s = (status || '').toUpperCase();
  const cls =
    s === 'CONFIRMED' || s === 'OPEN'
      ? 'bg-rose-500/10 text-rose-600 dark:text-rose-300 border-rose-500/30'
      : s === 'RESOLVED' || s === 'PUBLISHED' || s === 'COMPLETED' || s === 'HEALTHY' || s === 'CLOSED'
        ? 'bg-teal-500/15 text-teal-700 dark:text-teal-300 border-teal-500/30'
        : s === 'SUPERSEDED' || s === 'FALSE_POSITIVE' || s === 'RETIRED'
          ? 'bg-slate-500/15 text-slate-600 dark:text-slate-400 border-slate-500/30'
          : 'bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30';
  return (
    <span className={`inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-medium ${cls}`}>
      {s}
    </span>
  );
};
