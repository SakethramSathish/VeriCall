import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Play, RefreshCw, Upload } from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '../api/client';
import { SeverityBadge, SourceTypeBadge, StatusBadge } from '../components/Badges';
import { EmptyView, ErrorView, LoadingView } from '../components/StateViews';

interface OverviewData {
  window_hours: number;
  kpis: {
    total_calls_received: number;
    total_calls_verified: number;
    open_findings: number;
    critical_findings: number;
    high_findings: number;
    inconclusive_calls: number;
    violation_rate_pct: number;
    total_events_ingested: number;
    queue_backlog: number;
    measured_throughput_eps: number | null;
  };
  worker_health: Array<{
    worker_id: string;
    component_type: string;
    status: string;
    last_heartbeat_at: string;
  }>;
  findings_by_rule: Array<{ rule_id: string; count: number }>;
  findings_by_severity: Array<{ severity: string; count: number }>;
  timeseries: Array<{ bucket: string; calls: number; violations: number; inconclusive: number }>;
  recent_incidents: Array<{
    finding_id: string;
    call_id: string;
    rule_id: string;
    severity: string;
    source_type: string;
    status: string;
    summary: string;
    created_at: string;
  }>;
  agents: Array<{ agent_id: string; name: string }>;
}

export const OverviewPage: React.FC = () => {
  const [data, setData] = useState<OverviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [agentFilter, setAgentFilter] = useState('');
  const [windowHours, setWindowHours] = useState(24);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [simRunning, setSimRunning] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({ window_hours: String(windowHours) });
      if (agentFilter) qs.set('agent_id', agentFilter);
      const res = await api.get<OverviewData>(`/dashboard/overview?${qs.toString()}`);
      setData(res.data);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load overview');
    } finally {
      setLoading(false);
    }
  }, [agentFilter, windowHours]);

  useEffect(() => {
    load();
  }, [load]);

  const handleRunSample = async () => {
    setSimRunning(true);
    setActionMsg(null);
    try {
      const res = await api.post<{ simulation_id: string }>('/simulations', {
        call_count: 25,
        events_per_call: 8,
        seed: Math.floor(Date.now() % 10000),
        process_immediately: true,
      });
      const simId = res.data.simulation_id;
      for (let i = 0; i < 30; i++) {
        await new Promise((r) => setTimeout(r, 400));
        const st = await api.get<{ status: string; generated_calls: number }>(`/simulations/${simId}`);
        if (st.data.status === 'completed') {
          setActionMsg(`Simulation ${simId.slice(0, 8)} completed (${st.data.generated_calls} calls verified).`);
          await load();
          break;
        }
        if (st.data.status === 'failed') {
          setError('Simulation job failed on backend.');
          break;
        }
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Simulation failed');
    } finally {
      setSimRunning(false);
    }
  };

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setActionMsg(null);
    try {
      const res = await api.upload<{
        ingestion_batch_id: string;
        accepted_count: number;
        rejected_count: number;
      }>('/uploads/traces', file);
      setActionMsg(
        `Batch ${res.data.ingestion_batch_id.slice(0, 8)}: accepted=${res.data.accepted_count}, rejected=${res.data.rejected_count}`
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed');
    } finally {
      e.target.value = '';
    }
  };

  if (loading && !data) return <LoadingView label="Loading safety verification overview..." />;
  if (error && !data) return <ErrorView message={error} onRetry={load} />;
  if (!data) return null;

  const { kpis } = data;

  return (
    <div className="space-y-6">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold tracking-tight">Safety Operations Overview</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Deterministic invariant verification &amp; evidence audit telemetry (Window: last {data.window_hours}h)
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={agentFilter}
            onChange={(e) => setAgentFilter(e.target.value)}
            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-900"
          >
            <option value="">All Agents</option>
            {data.agents.map((a) => (
              <option key={a.agent_id} value={a.agent_id}>
                {a.name}
              </option>
            ))}
          </select>
          <select
            value={windowHours}
            onChange={(e) => setWindowHours(Number(e.target.value))}
            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-900"
          >
            <option value={24}>Last 24h</option>
            <option value={168}>Last 7d</option>
            <option value={720}>Last 30d</option>
          </select>
          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-navy-900 dark:hover:bg-navy-800">
            <Upload className="h-3.5 w-3.5 text-teal-500" />
            Upload Trace
            <input type="file" accept=".jsonl,.ndjson,.json,.csv" className="hidden" onChange={handleUpload} />
          </label>
          <button
            onClick={handleRunSample}
            disabled={simRunning}
            className="inline-flex items-center gap-1.5 rounded bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-500 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {simRunning ? 'Simulating...' : 'Run Sample Batch'}
          </button>
          <button
            onClick={load}
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1.5 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-navy-800"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {error && <ErrorView message={error} onRetry={load} />}
      {actionMsg && (
        <div className="rounded border border-teal-500/40 bg-teal-500/10 px-3 py-2 text-xs text-teal-700 dark:text-teal-300">
          {actionMsg}
        </div>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-5">
        <KpiCard label="Calls Received" value={kpis.total_calls_received} sub={`Last ${data.window_hours}h`} />
        <KpiCard
          label="Calls Verified"
          value={kpis.total_calls_verified}
          sub={`${kpis.total_events_ingested} events`}
        />
        <KpiCard
          label="Open Findings"
          value={kpis.open_findings}
          sub={`Critical: ${kpis.critical_findings} | High: ${kpis.high_findings}`}
          accent={kpis.critical_findings > 0 ? 'rose' : 'teal'}
        />
        <KpiCard
          label="Violation Rate"
          value={`${kpis.violation_rate_pct}%`}
          sub={`Denominator: ${kpis.total_calls_verified} verified calls`}
          accent={kpis.violation_rate_pct > 0 ? 'amber' : 'teal'}
        />
        <KpiCard
          label="Queue / Throughput"
          value={kpis.measured_throughput_eps !== null ? `${kpis.measured_throughput_eps} ev/s` : `${kpis.queue_backlog} queued`}
          sub={`Queue lag backlog: ${kpis.queue_backlog} | Inconclusive: ${kpis.inconclusive_calls}`}
        />
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900 lg:col-span-2">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Call Verification &amp; Violation Trend (UTC Hour Buckets, N={kpis.total_calls_received} calls)
            </h2>
          </div>
          {data.timeseries.length === 0 ? (
            <EmptyView title="No call activity in window" subtitle="Run a sample simulation or upload traces to inspect timeline trends." />
          ) : (
            <div className="h-60 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={data.timeseries}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#334155" opacity={0.25} />
                  <XAxis dataKey="bucket" tick={{ fontSize: 11 }} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0F172A',
                      borderColor: '#334155',
                      fontSize: 12,
                      color: '#F8FAFC',
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey="calls" name="Total Calls" fill="#0D9488" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="violations" name="Calls w/ Violations" fill="#E11D48" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="inconclusive" name="Inconclusive" fill="#D97706" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Findings by Invariant Rule (N={data.findings_by_rule.reduce((a, b) => a + b.count, 0)})
          </h2>
          {data.findings_by_rule.length === 0 ? (
            <EmptyView title="No findings recorded" subtitle="All verified events passed active policy invariants." />
          ) : (
            <div className="h-60 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={data.findings_by_rule} layout="vertical">
                  <CartesianGrid strokeDasharray="3 3" stroke="#334155" opacity={0.25} />
                  <XAxis type="number" tick={{ fontSize: 11 }} />
                  <YAxis dataKey="rule_id" type="category" width={85} tick={{ fontSize: 10 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0F172A',
                      borderColor: '#334155',
                      fontSize: 12,
                      color: '#F8FAFC',
                    }}
                  />
                  <Bar dataKey="count" name="Findings" fill="#14B8A6" radius={[0, 3, 3, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      {/* Recent Incidents & Worker Health */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900 lg:col-span-2">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Recent Findings
            </h2>
            <Link to="/findings" className="text-xs font-medium text-teal-500 hover:underline">
              View all findings →
            </Link>
          </div>
          {data.recent_incidents.length === 0 ? (
            <EmptyView title="No recent incidents" subtitle="Trigger a simulation or upload a trace file to populate findings." />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 text-[11px] uppercase text-slate-500 dark:border-slate-800">
                  <tr>
                    <th className="py-2 pr-3">Rule</th>
                    <th className="py-2 pr-3">Severity</th>
                    <th className="py-2 pr-3">Source</th>
                    <th className="py-2 pr-3">Call</th>
                    <th className="py-2 pr-3">Status</th>
                    <th className="py-2">Summary</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                  {data.recent_incidents.map((inc) => (
                    <tr key={inc.finding_id} className="hover:bg-slate-50 dark:hover:bg-navy-800/50">
                      <td className="py-2 pr-3 font-mono font-semibold">
                        <Link to={`/findings/${inc.finding_id}`} className="text-teal-500 hover:underline">
                          {inc.rule_id}
                        </Link>
                      </td>
                      <td className="py-2 pr-3">
                        <SeverityBadge severity={inc.severity} />
                      </td>
                      <td className="py-2 pr-3">
                        <SourceTypeBadge sourceType={inc.source_type} />
                      </td>
                      <td className="py-2 pr-3 font-mono">
                        <Link to={`/calls/${inc.call_id}`} className="hover:underline">
                          {inc.call_id}
                        </Link>
                      </td>
                      <td className="py-2 pr-3">
                        <StatusBadge status={inc.status} />
                      </td>
                      <td className="max-w-xs truncate py-2 text-slate-600 dark:text-slate-300">
                        {inc.summary}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Worker &amp; Dispatcher Heartbeats
          </h2>
          {data.worker_health.length === 0 ? (
            <EmptyView title="No active heartbeats" subtitle="Start dispatcher/worker services or run a batch." />
          ) : (
            <div className="space-y-2">
              {data.worker_health.map((w) => (
                <div
                  key={w.worker_id}
                  className="flex items-center justify-between rounded border border-slate-200 px-3 py-2 text-xs dark:border-slate-800"
                >
                  <div>
                    <div className="font-mono font-medium">{w.worker_id}</div>
                    <div className="text-[11px] text-slate-500">{w.component_type}</div>
                  </div>
                  <StatusBadge status={w.status} />
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

const KpiCard: React.FC<{
  label: string;
  value: string | number;
  sub: string;
  accent?: 'teal' | 'rose' | 'amber';
}> = ({ label, value, sub, accent = 'teal' }) => {
  const accentBorder =
    accent === 'rose'
      ? 'border-l-rose-500'
      : accent === 'amber'
        ? 'border-l-amber-500'
        : 'border-l-teal-500';
  return (
    <div
      className={`rounded-lg border border-l-4 border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900 ${accentBorder}`}
    >
      <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500 dark:text-slate-400">
        {label}
      </div>
      <div className="mt-1 text-2xl font-bold tabular-nums">{value}</div>
      <div className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">{sub}</div>
    </div>
  );
};
