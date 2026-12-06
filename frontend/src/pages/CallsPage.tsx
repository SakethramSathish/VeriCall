import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpDown, Search } from 'lucide-react';
import { api } from '../api/client';
import { OutcomeBadge, StatusBadge } from '../components/Badges';
import { EmptyView, ErrorView, LoadingView } from '../components/StateViews';

interface CallRow {
  call_id: string;
  agent_id: string;
  agent_name: string;
  lifecycle_status: string;
  verification_status: string;
  authentication_status: string;
  consent_status: string;
  last_sequence_no: number;
  findings_count: number;
  started_at: string;
}

export const CallsPage: React.FC = () => {
  const [items, setItems] = useState<CallRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [verifFilter, setVerifFilter] = useState('');
  const [sortBy, setSortBy] = useState('started_at');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({
        page: String(page),
        page_size: '25',
        sort_by: sortBy,
        sort_dir: sortDir,
      });
      if (search.trim()) qs.set('search', search.trim());
      if (statusFilter) qs.set('lifecycle_status', statusFilter);
      if (verifFilter) qs.set('verification_status', verifFilter);

      const res = await api.get<{
        items: CallRow[];
        pagination: { total: number; total_pages: number };
      }>(`/calls?${qs.toString()}`);
      setItems(res.data.items);
      setTotal(res.data.pagination.total);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load calls');
    } finally {
      setLoading(false);
    }
  }, [page, search, statusFilter, verifFilter, sortBy, sortDir]);

  useEffect(() => {
    load();
  }, [load]);

  const toggleSort = (col: string) => {
    if (sortBy === col) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortBy(col);
      setSortDir('desc');
    }
  };

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold">Call Explorer</h1>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          Search reconstructed voice-agent call sessions, lifecycle states, and invariant outcomes.
        </p>
      </div>

      {/* Filter Bar */}
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-navy-900">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
          <input
            value={search}
            onChange={(e) => {
              setPage(1);
              setSearch(e.target.value);
            }}
            placeholder="Search by call_id..."
            className="w-full rounded border border-slate-300 bg-transparent py-1.5 pl-8 pr-3 text-xs dark:border-slate-700"
          />
        </div>
        <select
          value={statusFilter}
          onChange={(e) => {
            setPage(1);
            setStatusFilter(e.target.value);
          }}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-950"
        >
          <option value="">All Lifecycle States</option>
          <option value="OPEN">OPEN</option>
          <option value="FINALIZING">FINALIZING</option>
          <option value="CLOSED">CLOSED</option>
          <option value="INCOMPLETE">INCOMPLETE</option>
        </select>
        <select
          value={verifFilter}
          onChange={(e) => {
            setPage(1);
            setVerifFilter(e.target.value);
          }}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-navy-950"
        >
          <option value="">All Verification Verdicts</option>
          <option value="VERIFIED">VERIFIED</option>
          <option value="VIOLATIONS_DETECTED">VIOLATIONS_DETECTED</option>
          <option value="INCONCLUSIVE">INCONCLUSIVE</option>
          <option value="PENDING">PENDING</option>
        </select>
      </div>

      {error && <ErrorView message={error} onRetry={load} />}
      {loading && items.length === 0 ? (
        <LoadingView />
      ) : items.length === 0 ? (
        <EmptyView title="No matching calls found" subtitle="Adjust filters or ingest synthetic calls." />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-navy-900">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500 dark:border-slate-800 dark:bg-navy-950/60">
              <tr>
                <th className="px-3 py-2.5">
                  <button onClick={() => toggleSort('external_call_id')} className="inline-flex items-center gap-1">
                    Call ID <ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
                <th className="px-3 py-2.5">Agent</th>
                <th className="px-3 py-2.5">Lifecycle</th>
                <th className="px-3 py-2.5">
                  <button onClick={() => toggleSort('verification_status')} className="inline-flex items-center gap-1">
                    Verification <ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
                <th className="px-3 py-2.5">Auth</th>
                <th className="px-3 py-2.5">Consent</th>
                <th className="px-3 py-2.5">Findings</th>
                <th className="px-3 py-2.5">
                  <button onClick={() => toggleSort('started_at')} className="inline-flex items-center gap-1">
                    Started (UTC) <ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
              {items.map((c) => (
                <tr key={c.call_id} className="hover:bg-slate-50 dark:hover:bg-navy-800/50">
                  <td className="px-3 py-2 font-mono font-semibold">
                    <Link to={`/calls/${c.call_id}`} className="text-teal-500 hover:underline">
                      {c.call_id}
                    </Link>
                  </td>
                  <td className="px-3 py-2">{c.agent_name}</td>
                  <td className="px-3 py-2">
                    <StatusBadge status={c.lifecycle_status} />
                  </td>
                  <td className="px-3 py-2">
                    <OutcomeBadge outcome={c.verification_status} />
                  </td>
                  <td className="px-3 py-2 font-mono">{c.authentication_status}</td>
                  <td className="px-3 py-2 font-mono">{c.consent_status}</td>
                  <td className="px-3 py-2 font-mono font-semibold">{c.findings_count}</td>
                  <td className="px-3 py-2 font-mono text-[11px] text-slate-500">{c.started_at.slice(0, 19)}Z</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="flex items-center justify-between border-t border-slate-200 px-3 py-2 text-xs text-slate-500 dark:border-slate-800">
            <span>Total calls: {total}</span>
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
