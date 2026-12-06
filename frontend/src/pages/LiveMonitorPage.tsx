import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Pause, Play, Radio, RefreshCw } from 'lucide-react';
import { api } from '../api/client';
import { OutcomeBadge, StatusBadge } from '../components/Badges';
import { EmptyView, ErrorView, LoadingView } from '../components/StateViews';

interface RecentEventItem {
  event_id: string;
  call_id: string;
  agent_id: string;
  agent_name: string;
  sequence_no: number;
  event_type: string;
  actor: string;
  event_time: string;
  ingested_at: string;
  processing_state: string;
  verification_status: string;
  is_sequence_collision: boolean;
}

export const LiveMonitorPage: React.FC = () => {
  const [items, setItems] = useState<RecentEventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [lastUpdated, setLastUpdated] = useState<string>('');

  const load = useCallback(async () => {
    try {
      const res = await api.get<{ items: RecentEventItem[] }>('/events/recent?limit=75');
      setItems(res.data.items);
      setLastUpdated(new Date().toISOString());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to fetch live events');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    if (!autoRefresh) return;
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [load, autoRefresh]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold">Live Event Stream Monitor</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Real-time immutable event ingestion, outbox processing state, and per-call verification status.
          </p>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 rounded border border-slate-200 px-2.5 py-1 dark:border-slate-700">
            <Radio className={`h-3.5 w-3.5 ${autoRefresh ? 'text-teal-500' : 'text-slate-400'}`} />
            {autoRefresh ? 'Polling (4s)' : 'Paused'}
            {lastUpdated && <span className="font-mono text-[10px] text-slate-400">· {lastUpdated.slice(11, 19)}Z</span>}
          </span>
          <button
            onClick={() => setAutoRefresh((a) => !a)}
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-navy-800"
          >
            {autoRefresh ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            {autoRefresh ? 'Pause' : 'Resume'}
          </button>
          <button
            onClick={load}
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-navy-800"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
        </div>
      </div>

      {error && <ErrorView message={error} onRetry={load} />}
      {loading && items.length === 0 ? (
        <LoadingView label="Fetching recent structured events..." />
      ) : items.length === 0 ? (
        <EmptyView
          title="No events ingested yet"
          subtitle="Ingest events via REST, JSONL upload, or run a synthetic simulation from Overview."
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-navy-900">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500 dark:border-slate-800 dark:bg-navy-950/60">
              <tr>
                <th className="px-3 py-2.5">Received (UTC)</th>
                <th className="px-3 py-2.5">Call ID</th>
                <th className="px-3 py-2.5">Seq</th>
                <th className="px-3 py-2.5">Agent</th>
                <th className="px-3 py-2.5">Event Type</th>
                <th className="px-3 py-2.5">Processing</th>
                <th className="px-3 py-2.5">Call Verdict</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
              {items.map((ev) => (
                <tr key={ev.event_id} className="hover:bg-slate-50 dark:hover:bg-navy-800/50">
                  <td className="px-3 py-2 font-mono text-[11px] text-slate-500">{ev.ingested_at.slice(0, 19)}Z</td>
                  <td className="px-3 py-2 font-mono font-medium">
                    <Link to={`/calls/${ev.call_id}`} className="text-teal-500 hover:underline">
                      {ev.call_id}
                    </Link>
                  </td>
                  <td className="px-3 py-2 font-mono">
                    #{ev.sequence_no}
                    {ev.is_sequence_collision && (
                      <span className="ml-1 rounded bg-rose-500/20 px-1 text-[10px] text-rose-400">COLLISION</span>
                    )}
                  </td>
                  <td className="px-3 py-2">{ev.agent_name}</td>
                  <td className="px-3 py-2 font-mono">{ev.event_type}</td>
                  <td className="px-3 py-2">
                    <StatusBadge status={ev.processing_state} />
                  </td>
                  <td className="px-3 py-2">
                    <OutcomeBadge outcome={ev.verification_status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
