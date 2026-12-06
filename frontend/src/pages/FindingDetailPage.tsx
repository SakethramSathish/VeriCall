import React, { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { CheckCircle2 } from 'lucide-react';
import { api } from '../api/client';
import { SeverityBadge, SourceTypeBadge, StatusBadge } from '../components/Badges';
import { ErrorView, LoadingView } from '../components/StateViews';

interface FindingDetailData {
  finding_id: string;
  call_id: string;
  verification_run_id: string;
  rule_id: string;
  source_type: string;
  severity: string;
  status: string;
  confidence: number | null;
  summary: string;
  explanation: string;
  reason_code: string;
  remediation: string;
  trigger_event_id: string | null;
  evidence_event_ids: string[];
  dedupe_key: string;
  created_at: string;
  policy_version: {
    id: string;
    version: string;
    status: string;
    content_hash: string;
  };
  evidence_events: Array<{
    event_id: string;
    sequence_no: number;
    event_type: string;
    actor: string;
    event_time: string;
    payload: Record<string, unknown>;
  }>;
  review_history: Array<{
    id: string;
    actor_user_id: string;
    prior_status: string;
    new_status: string;
    note: string;
    created_at: string;
  }>;
}

const NEXT_STATUSES: Record<string, string[]> = {
  OPEN: ['ACKNOWLEDGED', 'UNDER_REVIEW', 'CONFIRMED', 'FALSE_POSITIVE', 'RESOLVED'],
  ACKNOWLEDGED: ['UNDER_REVIEW', 'CONFIRMED', 'FALSE_POSITIVE', 'RESOLVED'],
  UNDER_REVIEW: ['CONFIRMED', 'FALSE_POSITIVE', 'RESOLVED'],
  CONFIRMED: ['RESOLVED'],
  FALSE_POSITIVE: ['UNDER_REVIEW'],
  RESOLVED: ['UNDER_REVIEW'],
  SUPERSEDED: [],
};

export const FindingDetailPage: React.FC = () => {
  const { findingId } = useParams();
  const [data, setData] = useState<FindingDetailData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [targetStatus, setTargetStatus] = useState('');
  const [note, setNote] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!findingId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.get<FindingDetailData>(`/findings/${findingId}`);
      setData(res.data);
      const allowed = NEXT_STATUSES[res.data.status] || [];
      if (allowed.length > 0) setTargetStatus(allowed[0]);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load finding');
    } finally {
      setLoading(false);
    }
  }, [findingId]);

  useEffect(() => {
    load();
  }, [load]);

  const handleReview = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!findingId || !targetStatus) return;
    setSubmitting(true);
    setSavedMsg(null);
    setError(null);
    try {
      await api.patch(`/findings/${findingId}/review`, { status: targetStatus, note });
      setSavedMsg(`Disposition updated to ${targetStatus} and recorded in audit trail.`);
      setNote('');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update finding');
    } finally {
      setSubmitting(false);
    }
  };

  if (loading && !data) return <LoadingView label="Loading finding evidence..." />;
  if (error && !data) return <ErrorView message={error} onRetry={load} />;
  if (!data) return null;

  const allowedTransitions = NEXT_STATUSES[data.status] || [];

  return (
    <div className="space-y-6">
      <div>
        <div className="text-xs text-slate-500">
          <Link to="/findings" className="hover:underline">
            Findings
          </Link>{' '}
          / <span className="font-mono">{data.finding_id}</span>
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-2.5">
          <h1 className="font-mono text-lg font-bold">{data.rule_id}</h1>
          <SeverityBadge severity={data.severity} />
          <SourceTypeBadge sourceType={data.source_type} />
          <StatusBadge status={data.status} />
        </div>
        <p className="mt-2 text-sm text-slate-700 dark:text-slate-200">{data.summary}</p>
      </div>

      {error && <ErrorView message={error} />}
      {savedMsg && (
        <div className="flex items-center gap-2 rounded border border-teal-500/40 bg-teal-500/10 px-3 py-2 text-xs text-teal-700 dark:text-teal-300">
          <CheckCircle2 className="h-4 w-4" />
          {savedMsg}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          {/* Explanation & Remediation */}
          <div className="rounded-lg border border-slate-200 bg-white p-4 text-xs dark:border-slate-800 dark:bg-navy-900">
            <h2 className="mb-2 font-semibold uppercase tracking-wider text-slate-500">
              Evaluation Metadata &amp; Remediation
            </h2>
            <dl className="grid grid-cols-2 gap-3">
              <div>
                <dt className="text-slate-400">Call Session</dt>
                <dd className="mt-0.5 font-mono font-semibold">
                  <Link to={`/calls/${data.call_id}`} className="text-teal-500 hover:underline">
                    {data.call_id}
                  </Link>
                </dd>
              </div>
              <div>
                <dt className="text-slate-400">Policy Version</dt>
                <dd className="mt-0.5 font-mono">
                  v{data.policy_version.version} ({data.policy_version.status})
                </dd>
              </div>
              <div>
                <dt className="text-slate-400">Reason Code</dt>
                <dd className="mt-0.5 font-mono">{data.reason_code}</dd>
              </div>
              <div>
                <dt className="text-slate-400">Confidence</dt>
                <dd className="mt-0.5 font-mono">{data.confidence !== null ? data.confidence.toFixed(2) : 'INCONCLUSIVE'}</dd>
              </div>
            </dl>
            <div className="mt-3 border-t border-slate-100 pt-3 dark:border-slate-800">
              <div className="font-semibold text-slate-500">Recommended Next Step / Remediation</div>
              <p className="mt-1 text-slate-700 dark:text-slate-300">{data.remediation}</p>
            </div>
            <div className="mt-2 font-mono text-[10px] text-slate-400">
              Dedupe Key: {data.dedupe_key} | Policy Hash: {data.policy_version.content_hash.slice(0, 16)}...
            </div>
          </div>

          {/* Evidence Events */}
          <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
            <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
              Linked Evidence Events ({data.evidence_events.length})
            </h2>
            <div className="space-y-2">
              {data.evidence_events.map((ev) => {
                const isTrigger = ev.event_id === data.trigger_event_id;
                return (
                  <div
                    key={ev.event_id}
                    className={`rounded border p-3 text-xs ${
                      isTrigger
                        ? 'border-rose-500/40 bg-rose-500/5'
                        : 'border-slate-200 dark:border-slate-800'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-bold">#{ev.sequence_no}</span>
                        <span className="font-mono font-semibold text-teal-500">{ev.event_type}</span>
                        {isTrigger && (
                          <span className="rounded bg-rose-500/20 px-1.5 py-0.5 text-[10px] font-bold text-rose-400">
                            TRIGGER EVENT
                          </span>
                        )}
                      </div>
                      <span className="font-mono text-[10px] text-slate-400">{ev.event_id}</span>
                    </div>
                    <pre className="mt-2 overflow-x-auto rounded bg-slate-100 p-2 font-mono text-[11px] dark:bg-navy-950">
                      {JSON.stringify(ev.payload, null, 2)}
                    </pre>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* Review Action & History */}
        <div className="space-y-4">
          <div className="rounded-lg border border-slate-200 bg-white p-4 text-xs dark:border-slate-800 dark:bg-navy-900">
            <h2 className="mb-3 font-semibold uppercase tracking-wider text-slate-500">
              Assign Reviewer Disposition
            </h2>
            {allowedTransitions.length === 0 ? (
              <p className="text-slate-500">
                This finding is in terminal state <strong className="font-mono">{data.status}</strong>.
              </p>
            ) : (
              <form onSubmit={handleReview} className="space-y-3">
                <div>
                  <label className="block text-[11px] font-medium text-slate-500">New Disposition</label>
                  <select
                    value={targetStatus}
                    onChange={(e) => setTargetStatus(e.target.value)}
                    className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-950"
                  >
                    {allowedTransitions.map((st) => (
                      <option key={st} value={st}>
                        {st}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] font-medium text-slate-500">Reviewer Note</label>
                  <textarea
                    rows={3}
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder="Document evidence verification rationale..."
                    className="mt-1 w-full rounded border border-slate-300 bg-transparent p-2 text-xs dark:border-slate-700"
                  />
                </div>
                <button
                  type="submit"
                  disabled={submitting}
                  className="w-full rounded bg-teal-600 px-3 py-2 text-xs font-semibold text-white hover:bg-teal-500 disabled:opacity-50"
                >
                  {submitting ? 'Recording...' : 'Record Disposition'}
                </button>
              </form>
            )}
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-4 text-xs dark:border-slate-800 dark:bg-navy-900">
            <h2 className="mb-3 font-semibold uppercase tracking-wider text-slate-500">
              Append-Only Review History ({data.review_history.length})
            </h2>
            {data.review_history.length === 0 ? (
              <p className="text-slate-500">No review actions recorded yet.</p>
            ) : (
              <div className="space-y-2">
                {data.review_history.map((r) => (
                  <div key={r.id} className="rounded border border-slate-200 p-2.5 dark:border-slate-800">
                    <div className="flex items-center justify-between font-mono text-[11px]">
                      <span>
                        {r.prior_status} → <strong>{r.new_status}</strong>
                      </span>
                      <span className="text-slate-400">{r.created_at.slice(0, 19)}Z</span>
                    </div>
                    <div className="mt-1 text-[11px] text-slate-500">Actor: {r.actor_user_id}</div>
                    {r.note && <p className="mt-1 text-slate-700 dark:text-slate-300">{r.note}</p>}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
