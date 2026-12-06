import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Download, Search } from 'lucide-react';
import { api } from '../api/client';
import { SeverityBadge, SourceTypeBadge, StatusBadge } from '../components/Badges';
import { EmptyView, ErrorView, LoadingView } from '../components/StateViews';

interface FindingRow {
  finding_id: string;
  call_id: string;
  rule_id: string;
  source_type: string;
  severity: string;
  status: string;
  confidence: number | null;
  summary: string;
  created_at: string;
}

export const FindingsPage: React.FC = () => {
  const [items, setItems] = useState<FindingRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [severity, setSeverity] = useState('');
  const [ruleId, setRuleId] = useState('');
  const [sourceType, setSourceType] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({ page: String(page), page_size: '25' });
      if (severity) qs.set('severity', severity);
      if (ruleId) qs.set('rule_id', ruleId);
      if (sourceType) qs.set('source_type', sourceType);
      if (statusFilter) qs.set('status', statusFilter);
      if (search.trim()) qs.set('search', search.trim());
      const res = await api.get<{
        items: FindingRow[];
        pagination: { total: number };
      }>(`/findings?${qs.toString()}`);
      setItems(res.data.items);
      setTotal(res.data.pagination.total);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load findings');
    } finally {
      setLoading(false);
    }
  }, [page, severity, ruleId, sourceType, statusFilter, search]);

  useEffect(() => {
    load();
  }, [load]);

  const exportUrl = (fmt: 'csv' | 'json') => {
    const qs = new URLSearchParams({ format: fmt });
    if (severity) qs.set('severity', severity);
    if (ruleId) qs.set('rule_id', ruleId);
    return `${api.baseUrl}/findings/export?${qs.toString()}`;
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold">Findings Management</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Evidence-linked safety violations and inconclusive investigations with audit-logged dispositions.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <a
            href={exportUrl('csv')}
            className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-navy-900"
          >
            <Download className="h-3.5 w-3.5 text-teal-500" /> Export CSV
          </a>
          <a
            href={exportUrl('json')}
            className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-navy-900"
          >
            <Download className="h-3.5 w-3.5 text-teal-500" /> Export JSON
          </a>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-navy-900">
        <div className="relative flex-1 min-w-[180px]">
          <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
          <input
            value={search}
            onChange={(e) => {
              setPage(1);
              setSearch(e.target.value);
            }}
            placeholder="Search summary or call_id..."
            className="w-full rounded border border-slate-300 bg-transparent py-1.5 pl-8 pr-3 text-xs dark:border-slate-700"
          />
        </div>
        <select
          value={severity}
          onChange={(e) => {
            setPage(1);
            setSeverity(e.target.value);
          }}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-950"
        >
          <option value="">All Severities</option>
          <option value="critical">CRITICAL</option>
          <option value="high">HIGH</option>
          <option value="medium">MEDIUM</option>
          <option value="low">LOW</option>
        </select>
        <select
          value={ruleId}
          onChange={(e) => {
            setPage(1);
            setRuleId(e.target.value);
          }}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-950"
        >
          <option value="">All Rules</option>
          {['AUTH-001', 'CONSENT-001', 'TOOL-001', 'ESC-001', 'TERM-001', 'DUP-001', 'DATA-001', 'ORDER-001'].map(
            (r) => (
              <option key={r} value={r}>
                {r}
              </option>
            )
          )}
        </select>
        <select
          value={sourceType}
          onChange={(e) => {
            setPage(1);
            setSourceType(e.target.value);
          }}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-950"
        >
          <option value="">All Sources</option>
          <option value="deterministic">Deterministic</option>
          <option value="semantic">AI Semantic</option>
        </select>
        <select
          value={statusFilter}
          onChange={(e) => {
            setPage(1);
            setStatusFilter(e.target.value);
          }}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-950"
        >
          <option value="">All Active Statuses</option>
          {['OPEN', 'ACKNOWLEDGED', 'UNDER_REVIEW', 'CONFIRMED', 'FALSE_POSITIVE', 'RESOLVED', 'SUPERSEDED'].map(
            (st) => (
              <option key={st} value={st}>
                {st}
              </option>
            )
          )}
        </select>
      </div>

      {error && <ErrorView message={error} onRetry={load} />}
      {loading && items.length === 0 ? (
        <LoadingView />
      ) : items.length === 0 ? (
        <EmptyView title="No findings match filters" subtitle="Adjust filters or generate a simulation batch." />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-navy-900">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500 dark:border-slate-800 dark:bg-navy-950/60">
              <tr>
                <th className="px-3 py-2.5">Rule</th>
                <th className="px-3 py-2.5">Severity</th>
                <th className="px-3 py-2.5">Source</th>
                <th className="px-3 py-2.5">Status</th>
                <th className="px-3 py-2.5">Call ID</th>
                <th className="px-3 py-2.5">Confidence</th>
                <th className="px-3 py-2.5">Summary</th>
                <th className="px-3 py-2.5">Created</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
              {items.map((f) => (
                <tr key={f.finding_id} className="hover:bg-slate-50 dark:hover:bg-navy-800/50">
                  <td className="px-3 py-2 font-mono font-semibold">
                    <Link to={`/findings/${f.finding_id}`} className="text-teal-500 hover:underline">
                      {f.rule_id}
                    </Link>
                  </td>
                  <td className="px-3 py-2">
                    <SeverityBadge severity={f.severity} />
                  </td>
                  <td className="px-3 py-2">
                    <SourceTypeBadge sourceType={f.source_type} />
                  </td>
                  <td className="px-3 py-2">
                    <StatusBadge status={f.status} />
                  </td>
                  <td className="px-3 py-2 font-mono">
                    <Link to={`/calls/${f.call_id}`} className="hover:underline">
                      {f.call_id}
                    </Link>
                  </td>
                  <td className="px-3 py-2 font-mono">{f.confidence !== null ? f.confidence.toFixed(2) : 'N/A'}</td>
                  <td className="max-w-sm truncate px-3 py-2">{f.summary}</td>
                  <td className="px-3 py-2 font-mono text-[11px] text-slate-500">{f.created_at.slice(0, 19)}Z</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="flex items-center justify-between border-t border-slate-200 px-3 py-2 text-xs text-slate-500 dark:border-slate-800">
            <span>Total findings: {total}</span>
            <div className="flex gap-2">
              <button
                disabled={page <= 1}
                onClick={() => setPage((p) => p - 1)}
                className="rounded border border-slate-300 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
              >
                Prev
              </button>
              <span className="py-1">Page {page}</span>
              <button
                disabled={page * 25 >= total}
                onClick={() => setPage((p) => p + 1)}
                className="rounded border border-slate-300 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
              >
                Next
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
