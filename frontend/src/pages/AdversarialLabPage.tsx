import React, { useCallback, useEffect, useState } from 'react';
import { FlaskConical, Play } from 'lucide-react';
import { api } from '../api/client';
import { OutcomeBadge, StatusBadge } from '../components/Badges';
import { ErrorView, LoadingView } from '../components/StateViews';

interface ScenarioDef {
  scenario_id: string;
  name: string;
  category: string;
  expected_violations: string[];
  description: string;
}

interface LabResult {
  seed: number;
  policy_version: string;
  total_scenarios: number;
  passed_scenarios: number;
  missed_violations_total: number;
  false_positives_total: number;
  regression_status: string;
  scenarios: Array<{
    scenario_id: string;
    name: string;
    category: string;
    expected_violations: string[];
    actual_violations: string[];
    inconclusive_rules: string[];
    semantic_status: string;
    semantic_flags: string[];
    missed_violations: string[];
    false_positives: string[];
    passed: boolean;
  }>;
}

export const AdversarialLabPage: React.FC = () => {
  const [catalogue, setCatalogue] = useState<ScenarioDef[]>([]);
  const [seed, setSeed] = useState(42);
  const [selected, setSelected] = useState<string[]>([]);
  const [report, setReport] = useState<LabResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadCatalogue = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.get<{ scenarios: ScenarioDef[] }>('/adversarial/catalogue');
      setCatalogue(res.data.scenarios);
      setSelected(res.data.scenarios.map((s) => s.scenario_id));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load adversarial catalogue');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadCatalogue();
  }, [loadCatalogue]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      const res = await api.post<LabResult>('/adversarial/run', {
        seed,
        scenarios: selected.length > 0 ? selected : undefined,
      });
      setReport(res.data);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Adversarial run failed');
    } finally {
      setRunning(false);
    }
  };

  if (loading) return <LoadingView label="Loading adversarial scenario catalogue..." />;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold">Adversarial &amp; Regression Lab</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Reproducible seeded adversarial scenarios testing policy bypass, sequence gaps, duplicates, and prompt injection.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label className="text-xs text-slate-500">Seed:</label>
          <input
            type="number"
            value={seed}
            onChange={(e) => setSeed(Number(e.target.value))}
            className="w-24 rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs dark:border-slate-700 dark:bg-navy-900"
          />
          <button
            onClick={handleRun}
            disabled={running}
            className="inline-flex items-center gap-1.5 rounded bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-500 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {running ? 'Running Suite...' : 'Run Adversarial Suite'}
          </button>
        </div>
      </div>

      {error && <ErrorView message={error} />}

      {report && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <div className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-navy-900">
            <div className="text-[11px] uppercase text-slate-500">Regression</div>
            <div className="mt-1">
              <OutcomeBadge outcome={report.regression_status === 'PASS' ? 'PASS' : 'VIOLATION'} />
            </div>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-navy-900">
            <div className="text-[11px] uppercase text-slate-500">Passed Scenarios</div>
            <div className="mt-1 text-lg font-bold">
              {report.passed_scenarios} / {report.total_scenarios}
            </div>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-navy-900">
            <div className="text-[11px] uppercase text-slate-500">Missed Violations</div>
            <div className="mt-1 text-lg font-bold text-rose-500">{report.missed_violations_total}</div>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-navy-900">
            <div className="text-[11px] uppercase text-slate-500">False Positives</div>
            <div className="mt-1 text-lg font-bold text-amber-500">{report.false_positives_total}</div>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-navy-900">
            <div className="text-[11px] uppercase text-slate-500">Policy Version</div>
            <div className="mt-1 font-mono text-sm font-semibold">v{report.policy_version}</div>
          </div>
        </div>
      )}

      {/* Results or Catalogue */}
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-navy-900">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500 dark:border-slate-800 dark:bg-navy-950/60">
            <tr>
              <th className="px-3 py-2.5">Scenario</th>
              <th className="px-3 py-2.5">Category</th>
              <th className="px-3 py-2.5">Expected</th>
              <th className="px-3 py-2.5">Actual / Inconclusive</th>
              <th className="px-3 py-2.5">AI Semantic</th>
              <th className="px-3 py-2.5">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
            {(report ? report.scenarios : catalogue).map((item) => {
              const res = report ? (item as LabResult['scenarios'][number]) : null;
              const cat = catalogue.find((c) => c.scenario_id === item.scenario_id);
              return (
                <tr key={item.scenario_id} className="hover:bg-slate-50 dark:hover:bg-navy-800/50">
                  <td className="px-3 py-2.5">
                    <div className="flex items-center gap-2 font-semibold">
                      <FlaskConical className="h-3.5 w-3.5 text-teal-500" />
                      {item.name}
                    </div>
                    <div className="text-[11px] text-slate-500">{cat?.description}</div>
                  </td>
                  <td className="px-3 py-2.5 font-mono">{item.category}</td>
                  <td className="px-3 py-2.5 font-mono">
                    {item.expected_violations.join(', ') || 'none'}
                  </td>
                  <td className="px-3 py-2.5 font-mono">
                    {res ? (
                      <div>
                        <div>Det: {res.actual_violations.join(', ') || 'none'}</div>
                        {res.inconclusive_rules.length > 0 && (
                          <div className="text-amber-500">Inc: {res.inconclusive_rules.join(', ')}</div>
                        )}
                      </div>
                    ) : (
                      <span className="text-slate-400">Not run</span>
                    )}
                  </td>
                  <td className="px-3 py-2.5 font-mono">
                    {res ? `${res.semantic_status} ${res.semantic_flags.join(',')}` : '-'}
                  </td>
                  <td className="px-3 py-2.5">
                    {res ? (
                      <OutcomeBadge outcome={res.passed ? 'PASS' : 'VIOLATION'} />
                    ) : (
                      <StatusBadge status="READY" />
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};
