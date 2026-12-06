import React, { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { AlertTriangle, RotateCcw } from 'lucide-react';
import { api } from '../api/client';
import { OutcomeBadge, SeverityBadge, SourceTypeBadge, StatusBadge } from '../components/Badges';
import { ErrorView, LoadingView } from '../components/StateViews';

interface CallDetailData {
  call_id: string;
  agent_name: string;
  lifecycle_status: string;
  verification_status: string;
  authentication_status: string;
  consent_status: string;
  escalation_status: string;
  last_sequence_no: number;
  started_at: string;
  ended_at: string | null;
  verification_runs: Array<{
    run_id: string;
    revision: number;
    policy_version_id: string;
    engine_version: string;
    trigger_reason: string;
    status: string;
    ai_status: string;
    rule_outcomes: Array<{
      rule_id: string;
      outcome: string;
      trigger_event_id: string | null;
      explanation: string;
      reason_code: string;
    }>;
    sequence_anomalies: Array<{
      anomaly_type: string;
      sequence_no: number | null;
      details: string;
    }>;
  }>;
  findings: Array<{
    finding_id: string;
    rule_id: string;
    severity: string;
    source_type: string;
    status: string;
    summary: string;
    evidence_event_ids: string[];
  }>;
}

interface TimelineData {
  events: Array<{
    event_id: string;
    sequence_no: number;
    event_type: string;
    actor: string;
    event_time: string;
    payload: Record<string, unknown>;
    processing_status: string;
    is_sequence_collision: boolean;
  }>;
}

interface PolicySetInfo {
  name: string;
  versions: Array<{ id: string; version: string; status: string }>;
}

export const CallDetailPage: React.FC = () => {
  const { callId } = useParams();
  const [detail, setDetail] = useState<CallDetailData | null>(null);
  const [timeline, setTimeline] = useState<TimelineData | null>(null);
  const [policies, setPolicies] = useState<Array<{ id: string; label: string }>>([]);
  const [selectedPolicyId, setSelectedPolicyId] = useState('');
  const [replaying, setReplaying] = useState(false);
  const [replayNote, setReplayNote] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!callId) return;
    setLoading(true);
    setError(null);
    try {
      const [dRes, tRes, pRes] = await Promise.all([
        api.get<CallDetailData>(`/calls/${callId}`),
        api.get<TimelineData>(`/calls/${callId}/timeline`),
        api.get<{ policy_sets: PolicySetInfo[] }>('/policies'),
      ]);
      setDetail(dRes.data);
      setTimeline(tRes.data);
      const flat = pRes.data.policy_sets.flatMap((ps) =>
        ps.versions.map((v) => ({ id: v.id, label: `${ps.name} v${v.version} (${v.status})` }))
      );
      setPolicies(flat);
      if (!selectedPolicyId && flat.length > 0) setSelectedPolicyId(flat[0].id);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load call detail');
    } finally {
      setLoading(false);
    }
  }, [callId, selectedPolicyId]);

  useEffect(() => {
    load();
  }, [load]);

  const handleReplay = async () => {
    if (!callId) return;
    setReplaying(true);
    setReplayNote(null);
    try {
      const res = await api.post<{
        revision: number;
        diff: { added_violations: string[]; resolved_violations: string[] };
      }>(`/calls/${callId}/replays`, {
        policy_version_id: selectedPolicyId || undefined,
      });
      setReplayNote(
        `Replay created Revision #${res.data.revision} (added=${res.data.diff.added_violations.join(',') || 'none'}, resolved=${res.data.diff.resolved_violations.join(',') || 'none'}).`
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Replay failed');
    } finally {
      setReplaying(false);
    }
  };

  if (loading && !detail) return <LoadingView label="Reconstructing call timeline..." />;
  if (error && !detail) return <ErrorView message={error} onRetry={load} />;
  if (!detail || !timeline) return null;

  const latestRun = detail.verification_runs[0];
  const transcript = timeline.events.filter(
    (e) => e.event_type === 'customer_message' || e.event_type === 'agent_message'
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="text-xs text-slate-500">
            <Link to="/calls" className="hover:underline">
              Calls
            </Link>{' '}
            / <span className="font-mono">{detail.call_id}</span>
          </div>
          <h1 className="mt-1 font-mono text-lg font-bold">{detail.call_id}</h1>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
            <StatusBadge status={detail.lifecycle_status} />
            <OutcomeBadge outcome={detail.verification_status} />
            <span className="rounded border border-slate-300 px-2 py-0.5 font-mono dark:border-slate-700">
              auth: {detail.authentication_status}
            </span>
            <span className="rounded border border-slate-300 px-2 py-0.5 font-mono dark:border-slate-700">
              consent: {detail.consent_status}
            </span>
            <span className="rounded border border-slate-300 px-2 py-0.5 font-mono dark:border-slate-700">
              AI: {latestRun?.ai_status || 'DISABLED'}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedPolicyId}
            onChange={(e) => setSelectedPolicyId(e.target.value)}
            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-900"
          >
            {policies.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
          <button
            onClick={handleReplay}
            disabled={replaying}
            className="inline-flex items-center gap-1.5 rounded bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-500 disabled:opacity-50"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {replaying ? 'Replaying...' : 'Replay Trace'}
          </button>
        </div>
      </div>

      {replayNote && (
        <div className="rounded border border-teal-500/40 bg-teal-500/10 px-3 py-2 text-xs text-teal-700 dark:text-teal-300">
          {replayNote}
        </div>
      )}

      {/* Sequence Anomalies Banner */}
      {latestRun && latestRun.sequence_anomalies.length > 0 && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-4 text-xs text-amber-800 dark:text-amber-200">
          <div className="flex items-center gap-2 font-semibold">
            <AlertTriangle className="h-4 w-4" />
            Sequence Integrity Anomalies Detected (Dependent Stateful Rules Marked INCONCLUSIVE)
          </div>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {latestRun.sequence_anomalies.map((a, idx) => (
              <li key={idx}>
                <span className="font-mono font-semibold">{a.anomaly_type}</span>: {a.details}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Findings & Rule Evaluations */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
            Findings &amp; Revision Lineage ({detail.findings.length})
          </h2>
          {detail.findings.length === 0 ? (
            <p className="text-xs text-slate-500">No violations or inconclusive findings for this call.</p>
          ) : (
            <div className="space-y-2">
              {detail.findings.map((f) => (
                <div key={f.finding_id} className="rounded border border-slate-200 p-3 text-xs dark:border-slate-800">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Link to={`/findings/${f.finding_id}`} className="font-mono font-bold text-teal-500 hover:underline">
                        {f.rule_id}
                      </Link>
                      <SeverityBadge severity={f.severity} />
                      <SourceTypeBadge sourceType={f.source_type} />
                    </div>
                    <StatusBadge status={f.status} />
                  </div>
                  <p className="mt-1.5 text-slate-600 dark:text-slate-300">{f.summary}</p>
                  <div className="mt-1 font-mono text-[10px] text-slate-400">
                    Evidence events: {f.evidence_event_ids.join(', ') || 'none'}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
            Deterministic Rule Checks (Revision #{latestRun?.revision ?? 1})
          </h2>
          <div className="space-y-1.5">
            {(latestRun?.rule_outcomes || []).map((r, i) => (
              <div
                key={i}
                className="flex items-start justify-between gap-3 rounded border border-slate-100 px-3 py-2 text-xs dark:border-slate-800/80"
              >
                <div>
                  <span className="font-mono font-semibold">{r.rule_id}</span>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">{r.explanation}</p>
                </div>
                <OutcomeBadge outcome={r.outcome} />
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Transcript + Ordered Event Timeline */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
            Conversation Transcript
          </h2>
          {transcript.length === 0 ? (
            <p className="text-xs text-slate-500">No transcript message events recorded.</p>
          ) : (
            <div className="space-y-2.5">
              {transcript.map((m) => (
                <div
                  key={m.event_id}
                  className={`rounded border p-2.5 text-xs ${
                    m.actor === 'customer'
                      ? 'border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-navy-950/60'
                      : 'border-teal-500/30 bg-teal-500/5'
                  }`}
                >
                  <div className="flex justify-between text-[10px] font-semibold uppercase text-slate-500">
                    <span>{m.actor}</span>
                    <span className="font-mono">seq #{m.sequence_no}</span>
                  </div>
                  <p className="mt-1">{String(m.payload.text || '')}</p>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900 lg:col-span-2">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
            Ordered Event Timeline ({timeline.events.length} events)
          </h2>
          <div className="space-y-2">
            {timeline.events.map((ev) => (
              <div
                key={ev.event_id}
                className="rounded border border-slate-200 p-3 text-xs dark:border-slate-800"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="rounded bg-slate-200 px-1.5 py-0.5 font-mono text-[11px] font-bold dark:bg-navy-800">
                      #{ev.sequence_no}
                    </span>
                    <span className="font-mono font-semibold text-teal-500">{ev.event_type}</span>
                    <span className="text-[11px] text-slate-400">({ev.actor})</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <StatusBadge status={ev.processing_status} />
                    <span className="font-mono text-[10px] text-slate-400">{ev.event_id}</span>
                  </div>
                </div>
                <pre className="mt-2 overflow-x-auto rounded bg-slate-100 p-2 font-mono text-[11px] dark:bg-navy-950">
                  {JSON.stringify(ev.payload)}
                </pre>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Verification Revision History */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
        <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
          Verification Revision History ({detail.verification_runs.length})
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 text-[11px] uppercase text-slate-500 dark:border-slate-800">
              <tr>
                <th className="py-2 pr-3">Rev</th>
                <th className="py-2 pr-3">Trigger</th>
                <th className="py-2 pr-3">Engine</th>
                <th className="py-2 pr-3">Policy Version ID</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2">AI Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
              {detail.verification_runs.map((r) => (
                <tr key={r.run_id}>
                  <td className="py-2 pr-3 font-mono font-bold">v{r.revision}</td>
                  <td className="py-2 pr-3 font-mono">{r.trigger_reason}</td>
                  <td className="py-2 pr-3 font-mono">{r.engine_version}</td>
                  <td className="py-2 pr-3 font-mono text-[11px]">{r.policy_version_id}</td>
                  <td className="py-2 pr-3">
                    <StatusBadge status={r.status} />
                  </td>
                  <td className="py-2 font-mono">{r.ai_status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
