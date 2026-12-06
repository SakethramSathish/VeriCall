import React, { useEffect, useState } from 'react';
import { NavLink, Outlet } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  FileCode2,
  FlaskConical,
  Gauge,
  LayoutDashboard,
  Moon,
  PhoneCall,
  Radio,
  ServerCog,
  ShieldCheck,
  Sun,
} from 'lucide-react';
import { api } from '../api/client';

const NAV_ITEMS = [
  { to: '/', label: 'Overview', icon: LayoutDashboard },
  { to: '/live', label: 'Live Monitor', icon: Radio },
  { to: '/calls', label: 'Calls', icon: PhoneCall },
  { to: '/findings', label: 'Findings', icon: AlertTriangle },
  { to: '/policies', label: 'Policies', icon: FileCode2 },
  { to: '/adversarial', label: 'Adversarial Lab', icon: FlaskConical },
  { to: '/benchmarks', label: 'Benchmarks', icon: Gauge },
  { to: '/audit', label: 'Audit & Health', icon: ServerCog },
];

export const Layout: React.FC = () => {
  const [dark, setDark] = useState(true);
  const [readyState, setReadyState] = useState<'ready' | 'degraded' | 'offline'>('ready');
  const [llmStatus, setLlmStatus] = useState<string>('DISABLED');

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark);
  }, [dark]);

  useEffect(() => {
    let active = true;
    const checkHealth = async () => {
      try {
        const res = await api.get<{
          ready: boolean;
          llm_provider?: { status: string };
        }>('/health/ready');
        if (!active) return;
        setReadyState(res.data.ready ? 'ready' : 'degraded');
        setLlmStatus(res.data.llm_provider?.status || 'DISABLED');
      } catch {
        if (active) setReadyState('offline');
      }
    };
    checkHealth();
    const t = setInterval(checkHealth, 15000);
    return () => {
      active = false;
      clearInterval(t);
    };
  }, []);

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900 dark:bg-navy-950 dark:text-slate-100">
      {/* Sidebar */}
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-200 bg-white dark:border-slate-800/80 dark:bg-navy-900">
        <div className="flex items-center gap-2.5 border-b border-slate-200 px-4 py-4 dark:border-slate-800/80">
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-teal-600 text-white">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight">VERICALL</div>
            <div className="text-[10px] font-medium uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Safety Verification
            </div>
          </div>
        </div>

        <nav className="flex-1 space-y-1 p-3">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === '/'}
                className={({ isActive }) =>
                  `flex items-center gap-2.5 rounded-md px-3 py-2 text-xs font-medium transition-colors ${
                    isActive
                      ? 'bg-teal-500/15 text-teal-700 dark:text-teal-300 border border-teal-500/30'
                      : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-navy-800'
                  }`
                }
              >
                <Icon className="h-4 w-4 shrink-0" />
                {item.label}
              </NavLink>
            );
          })}
        </nav>

        <div className="border-t border-slate-200 p-3 text-[11px] dark:border-slate-800/80">
          <div className="flex items-center justify-between text-slate-500 dark:text-slate-400">
            <span>Workspace</span>
            <span className="font-mono font-semibold text-slate-800 dark:text-slate-200">ws_demo</span>
          </div>
          <div className="mt-1.5 flex items-center justify-between text-slate-500 dark:text-slate-400">
            <span>Mode</span>
            <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700 dark:bg-navy-800 dark:text-slate-300">
              Observe Audit
            </span>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between border-b border-slate-200 bg-white px-6 dark:border-slate-800/80 dark:bg-navy-900">
          <div className="flex items-center gap-4 text-xs">
            <span className="inline-flex items-center gap-1.5">
              <Activity
                className={`h-3.5 w-3.5 ${
                  readyState === 'ready'
                    ? 'text-teal-500'
                    : readyState === 'degraded'
                      ? 'text-amber-500'
                      : 'text-rose-500'
                }`}
              />
              <span className="font-medium">
                Pipeline:{' '}
                <strong className="uppercase">{readyState}</strong>
              </span>
            </span>
            <span className="text-slate-300 dark:text-slate-700">|</span>
            <span className="text-slate-500 dark:text-slate-400">
              AI Semantic Evaluator:{' '}
              <span className="font-mono font-medium text-slate-700 dark:text-slate-300">{llmStatus}</span>
            </span>
          </div>

          <button
            onClick={() => setDark((d) => !d)}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-navy-800"
            title="Toggle dark/light console theme"
          >
            {dark ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            {dark ? 'Light' : 'Dark'}
          </button>
        </header>

        <main className="flex-1 p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
};
