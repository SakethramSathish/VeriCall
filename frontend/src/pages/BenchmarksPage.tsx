import React, { useCallback, useEffect, useState } from 'react';
import { Download, Gauge, Play } from 'lucide-react';
import { api } from '../api/client';
import { StatusBadge } from '../components/Badges';
import { EmptyView, ErrorView, LoadingView } from '../components/StateViews';

interface BenchmarkRunRow {
  id: string;
  profile_name: string;
  status: string;
  git_sha: string;
  environment: Record<string, unknown>;
  configuration: Record<string, unknown>;
  result: {
    calls_generated: number;
    events_generated: number;
    events_processed: number;
    wall_time_seconds: number;
    throughput_events_per_sec: number;
    eval_latency_ms: { p50: number; p95: number; p99: number };
    ingest_latency_ms: { p50: number; p95: number; p99: number; sample_size: number };
    ingestion_failures: number;
    evaluation_errors: number;
    duplicate_events: number;
    resource_profile: { cpu_time_seconds: number; process_rss_mb: number };
  } | null;
  started_at: string;
}

export const BenchmarksPage: React.FC = () => {
  const [profiles, setProfiles] = useState<Record<string, { description: string; call_count: number; events_per_call: number }>>({});
  const [runs, setRuns] = useState<BenchmarkRunRow[]>([]);
  const [selectedProfile, setSelectedProfile] = useState('smoke');
  const [running, setRunning] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.get<{
        profiles: Record<string, { description: string; call_count: number; events_per_call: number }>;
        runs: BenchmarkRunRow[];
      }>('/benchmarks');
      setProfiles(res.data.profiles);
      setRuns(res.data.runs);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load benchmarks');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      const res = await api.post<{ benchmark_id: string; status: string }>('/benchmarks', {
        profile: selectedProfile,
        seed: 42,
      });
      if (res.data.status !== 'completed') {
        const bid = res.data.benchmark_id;
        for (let i = 0; i < 60; i++) {
          await new Promise((r) => setTimeout(r, 700));
          const b = await api.get<{ status: string }>(`/benchmarks/${bid}`);
          if (b.data.status === 'completed' || b.data.status === 'failed') break;
        }
      }
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Benchmark failed');
    } finally {
      setRunning(false);
    }
  };

  const downloadReport = (run: BenchmarkRunRow) => {
    const blob = new Blob([JSON.stringify(run, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `vericall_benchmark_${run.profile_name}_${run.id.slice(0, 8)}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  if (loading && runs.length === 0) return <LoadingView label="Loading measured benchmark history..." />;

  const latest = runs.find((r) => r.result !== null) || null;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold">Performance &amp; Capacity Benchmarks</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Measured throughput, P50/P95/P99 latency percentiles, and 100k-call daily workload validation.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={selectedProfile}
            onChange={(e) => setSelectedProfile(e.target.value)}
            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-900"
          >
            {Object.keys(profiles).map((p) => (
              <option key={p} value={p}>
                {p} ({profiles[p].call_count.toLocaleString()} calls)
              </option>
            ))}
          </select>
          <button
            onClick={handleRun}
            disabled={running}
            className="inline-flex items-center gap-1.5 rounded bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-500 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {running ? 'Benchmarking...' : 'Run Benchmark Profile'}
          </button>
        </div>
      </div>

      {error && <ErrorView message={error} onRetry={load} />}

      {latest && latest.result && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <Stat label="Measured Throughput" value={`${latest.result.throughput_events_per_sec} ev/s`} />
          <Stat label="Events Processed" value={latest.result.events_processed.toLocaleString()} />
          <Stat
            label="Eval Latency (P50/P95/P99)"
            value={`${latest.result.eval_latency_ms.p50} / ${latest.result.eval_latency_ms.p95} / ${latest.result.eval_latency_ms.p99} ms`}
          />
          <Stat
            label="Errors (Ingest / Eval)"
            value={`${latest.result.ingestion_failures} / ${latest.result.evaluation_errors}`}
          />
          <Stat
            label="Process RSS / CPU"
            value={`${latest.result.resource_profile.process_rss_mb} MB / ${latest.result.resource_profile.cpu_time_seconds}s`}
          />
        </div>
      )}

      {runs.length === 0 ? (
        <EmptyView
          title="No benchmark runs recorded yet"
          subtitle="Select a workload profile above and click Run Benchmark Profile to measure actual performance."
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-navy-900">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500 dark:border-slate-800 dark:bg-navy-950/60">
              <tr>
                <th className="px-3 py-2.5">Profile</th>
                <th className="px-3 py-2.5">Status</th>
                <th className="px-3 py-2.5">Calls / Events</th>
                <th className="px-3 py-2.5">Throughput</th>
                <th className="px-3 py-2.5">Eval P95 / P99</th>
                <th className="px-3 py-2.5">Git SHA</th>
                <th className="px-3 py-2.5">Report</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="px-3 py-2 font-mono font-semibold">
                    <span className="inline-flex items-center gap-1.5">
                      <Gauge className="h-3.5 w-3.5 text-teal-500" />
                      {r.profile_name}
                    </span>
                  </td>
                  <td className="px-3 py-2">
                    <StatusBadge status={r.status} />
                  </td>
                  <td className="px-3 py-2 font-mono">
                    {r.result
                      ? `${r.result.calls_generated.toLocaleString()} / ${r.result.events_processed.toLocaleString()}`
                      : '-'}
                  </td>
                  <td className="px-3 py-2 font-mono font-semibold">
                    {r.result ? `${r.result.throughput_events_per_sec} ev/s` : '-'}
                  </td>
                  <td className="px-3 py-2 font-mono">
                    {r.result ? `${r.result.eval_latency_ms.p95} / ${r.result.eval_latency_ms.p99} ms` : '-'}
                  </td>
                  <td className="px-3 py-2 font-mono text-[11px] text-slate-400">{r.git_sha}</td>
                  <td className="px-3 py-2">
                    {r.result && (
                      <button
                        onClick={() => downloadReport(r)}
                        className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] hover:bg-slate-100 dark:border-slate-700"
                      >
                        <Download className="h-3 w-3" /> JSON
                      </button>
                    )}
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

const Stat: React.FC<{ label: string; value: string }> = ({ label, value }) => (
  <div className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-navy-900">
    <div className="text-[11px] uppercase text-slate-500">{label}</div>
    <div className="mt-1 font-mono text-sm font-bold">{value}</div>
  </div>
);
