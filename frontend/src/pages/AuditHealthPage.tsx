import React, { useCallback, useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api } from '../api/client';
import { StatusBadge } from '../components/Badges';
import { EmptyView, ErrorView, LoadingView } from '../components/StateViews';

interface ReadyData {
  ready: boolean;
  postgres: { ok: boolean; error: string | null };
  redis: { ok: boolean; error: string | null; stream_length: number };
  dispatcher: { healthy: boolean };
  worker: { healthy: boolean };
  heartbeats: Array<{
    worker_id: string;
    component_type: string;
    status: string;
    age_seconds: number;
  }>;
  llm_provider: { provider: string; model: string; status: string };
}

interface AuditData {
  pending_outbox_count: number;
  audit_log: Array<{
    id: string;
    actor_id: string;
    action: string;
    target_type: string;
    target_id: string;
    request_id: string;
    created_at: string;
  }>;
  failed_batches: Array<{
    id: string;
    source_name: string;
    status: string;
    accepted_count: number;
    rejected_count: number;
    created_at: string;
  }>;
  dead_letter_events: Array<{
    id: string;
    event_id: string | null;
    call_id: string | null;
    error_message: string;
    traceback_hash: string;
    retry_count: number;
    status: string;
  }>;
}

export const AuditHealthPage: React.FC = () => {
  const [ready, setReady] = useState<ReadyData | null>(null);
  const [audit, setAudit] = useState<AuditData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [rRes, aRes] = await Promise.all([
        api.get<ReadyData>('/health/ready'),
        api.get<AuditData>('/audit'),
      ]);
      setReady(rRes.data);
      setAudit(aRes.data);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load health & audit state');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  if (loading && !audit) return <LoadingView label="Loading system health and immutable audit trail..." />;
  if (error && !audit) return <ErrorView message={error} onRetry={load} />;

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold">Audit Trail &amp; System Health</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Infrastructure readiness, queue backlog, dead-letter messages, failed batches, and append-only audit logs.
          </p>
        </div>
        <button
          onClick={load}
          className="inline-flex items-center gap-1 rounded border border-slate-300 px-3 py-1.5 text-xs hover:bg-slate-100 dark:border-slate-700"
        >
          <RefreshCw className="h-3.5 w-3.5" /> Refresh
        </button>
      </div>

      {ready && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <HealthCard title="PostgreSQL" ok={ready.postgres.ok} detail={ready.postgres.error || 'Connected'} />
          <HealthCard
            title="Redis Streams"
            ok={ready.redis.ok}
            detail={`Stream len: ${ready.redis.stream_length}`}
          />
          <HealthCard
            title="Outbox Pending"
            ok={(audit?.pending_outbox_count ?? 0) < 100}
            detail={`${audit?.pending_outbox_count ?? 0} rows`}
          />
          <HealthCard
            title="Workers / Dispatcher"
            ok={ready.worker.healthy || ready.dispatcher.healthy}
            detail={`${ready.heartbeats.length} heartbeats`}
          />
          <HealthCard
            title="AI Semantic Provider"
            ok={ready.llm_provider.status !== 'UNAVAILABLE_NO_KEY'}
            detail={`${ready.llm_provider.provider} (${ready.llm_provider.status})`}
          />
        </div>
      )}

      {/* Failed Batches & DLQ */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
            Quarantined / Partial-Failure Batches ({audit?.failed_batches.length ?? 0})
          </h2>
          {!audit || audit.failed_batches.length === 0 ? (
            <EmptyView title="No failed batches" subtitle="All ingested batches passed schema validation." />
          ) : (
            <div className="space-y-2 text-xs">
              {audit.failed_batches.map((b) => (
                <div key={b.id} className="flex items-center justify-between rounded border border-slate-200 p-2.5 dark:border-slate-800">
                  <div>
                    <div className="font-mono font-semibold">{b.source_name}</div>
                    <div className="text-[11px] text-slate-500">
                      Accepted: {b.accepted_count} | Rejected: {b.rejected_count}
                    </div>
                  </div>
                  <StatusBadge status={b.status} />
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
            Dead-Letter Poison Messages ({audit?.dead_letter_events.length ?? 0})
          </h2>
          {!audit || audit.dead_letter_events.length === 0 ? (
            <EmptyView title="Dead-letter queue empty" subtitle="No poison messages exceeded retry limits." />
          ) : (
            <div className="space-y-2 text-xs">
              {audit.dead_letter_events.map((d) => (
                <div key={d.id} className="rounded border border-rose-500/30 p-2.5">
                  <div className="flex justify-between font-mono">
                    <span>{d.event_id || d.id}</span>
                    <span>retries: {d.retry_count}</span>
                  </div>
                  <p className="mt-1 text-rose-500">{d.error_message}</p>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Immutable Audit Log */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
        <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
          Append-Only System Audit Log
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 text-[11px] uppercase text-slate-500 dark:border-slate-800">
              <tr>
                <th className="py-2 pr-3">Timestamp (UTC)</th>
                <th className="py-2 pr-3">Action</th>
                <th className="py-2 pr-3">Actor</th>
                <th className="py-2 pr-3">Target</th>
                <th className="py-2">Request ID</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
              {(audit?.audit_log || []).map((a) => (
                <tr key={a.id}>
                  <td className="py-2 pr-3 font-mono text-[11px] text-slate-500">{a.created_at.slice(0, 19)}Z</td>
                  <td className="py-2 pr-3 font-mono font-semibold text-teal-500">{a.action}</td>
                  <td className="py-2 pr-3 font-mono">{a.actor_id}</td>
                  <td className="py-2 pr-3 font-mono">
                    {a.target_type}: {a.target_id}
                  </td>
                  <td className="py-2 font-mono text-[11px] text-slate-400">{a.request_id}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};

const HealthCard: React.FC<{ title: string; ok: boolean; detail: string }> = ({ title, ok, detail }) => (
  <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs dark:border-slate-800 dark:bg-navy-900">
    <div className="flex items-center justify-between">
      <span className="font-semibold">{title}</span>
      <span
        className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
          ok ? 'bg-teal-500/15 text-teal-500' : 'bg-rose-500/15 text-rose-500'
        }`}
      >
        {ok ? 'OK' : 'ISSUE'}
      </span>
    </div>
    <div className="mt-1 font-mono text-[11px] text-slate-500">{detail}</div>
  </div>
);
