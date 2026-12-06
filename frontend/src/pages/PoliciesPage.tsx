import React, { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Lock, Plus, ShieldCheck } from 'lucide-react';
import { api } from '../api/client';
import { StatusBadge } from '../components/Badges';
import { ErrorView, LoadingView } from '../components/StateViews';

interface PolicyVersionInfo {
  id: string;
  version: string;
  status: string;
  content_hash: string;
  change_note: string;
  rules_json: { rules: Array<Record<string, unknown>> };
  validation_result: Record<string, unknown> | null;
  published_at: string | null;
  published_by: string | null;
}

interface PolicySetInfo {
  id: string;
  name: string;
  description: string;
  versions: PolicyVersionInfo[];
}

export const PoliciesPage: React.FC = () => {
  const [policySets, setPolicySets] = useState<PolicySetInfo[]>([]);
  const [selected, setSelected] = useState<PolicyVersionInfo | null>(null);
  const [draftVersion, setDraftVersion] = useState('1.1.0');
  const [draftNote, setDraftNote] = useState('Updated tool allowlist parameters');
  const [editorJson, setEditorJson] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.get<{ policy_sets: PolicySetInfo[] }>('/policies');
      setPolicySets(res.data.policy_sets);
      const firstVer = res.data.policy_sets[0]?.versions[0] || null;
      if (firstVer) {
        setSelected(firstVer);
        setEditorJson(JSON.stringify(firstVer.rules_json.rules, null, 2));
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load policies');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleSelectVersion = (v: PolicyVersionInfo) => {
    setSelected(v);
    setEditorJson(JSON.stringify(v.rules_json.rules, null, 2));
    setFeedback(null);
    setError(null);
  };

  const handleCreateDraft = async () => {
    setError(null);
    setFeedback(null);
    try {
      const rules = JSON.parse(editorJson);
      const res = await api.post<{ policy_version_id: string; version: string }>('/policies', {
        policy_set_name: 'voice_agent_safety',
        version: draftVersion,
        rules,
        change_note: draftNote,
      });
      setFeedback(`Created DRAFT policy version v${res.data.version}.`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to create draft');
    }
  };

  const handleSaveDraft = async () => {
    if (!selected) return;
    setError(null);
    setFeedback(null);
    try {
      const rules = JSON.parse(editorJson);
      await api.patch(`/policies/${selected.id}`, { rules, change_note: draftNote });
      setFeedback(`Updated DRAFT v${selected.version}.`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to update draft');
    }
  };

  const handleValidate = async (id: string) => {
    setError(null);
    setFeedback(null);
    try {
      const res = await api.post<{ status: string; validation: { passed: boolean; rule_count: number } }>(
        `/policies/${id}/validate`
      );
      setFeedback(
        `Validation ${res.data.validation.passed ? 'PASSED' : 'FAILED'} (${res.data.validation.rule_count} rules checked).`
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Validation failed');
    }
  };

  const handlePublish = async (id: string) => {
    setError(null);
    setFeedback(null);
    try {
      const res = await api.post<{ version: string; content_hash: string }>(`/policies/${id}/publish`);
      setFeedback(`Published immutable v${res.data.version} (hash ${res.data.content_hash.slice(0, 12)}...).`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Publish failed');
    }
  };

  if (loading && policySets.length === 0) return <LoadingView label="Loading declarative policy registry..." />;
  if (error && policySets.length === 0) return <ErrorView message={error} onRetry={load} />;

  const isImmutable = selected?.status === 'PUBLISHED' || selected?.status === 'RETIRED';

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold">Declarative Policy Registry</h1>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          Schema-validated safety invariants with immutable published versions. Arbitrary code execution is prohibited.
        </p>
      </div>

      {error && <ErrorView message={error} />}
      {feedback && (
        <div className="flex items-center gap-2 rounded border border-teal-500/40 bg-teal-500/10 px-3 py-2 text-xs text-teal-700 dark:text-teal-300">
          <CheckCircle2 className="h-4 w-4" />
          {feedback}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* Version List */}
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">Policy Versions</h2>
          {policySets.map((ps) => (
            <div key={ps.id} className="space-y-2">
              <div className="text-xs font-semibold">{ps.name}</div>
              {ps.versions.map((v) => (
                <button
                  key={v.id}
                  onClick={() => handleSelectVersion(v)}
                  className={`w-full rounded border p-2.5 text-left text-xs transition-colors ${
                    selected?.id === v.id
                      ? 'border-teal-500 bg-teal-500/10'
                      : 'border-slate-200 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-navy-800'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="inline-flex items-center gap-1 font-mono font-bold">
                      {v.status === 'PUBLISHED' && <Lock className="h-3 w-3 text-teal-500" />}
                      v{v.version}
                    </span>
                    <StatusBadge status={v.status} />
                  </div>
                  <div className="mt-1 truncate text-[11px] text-slate-500">{v.change_note || 'No change note'}</div>
                  <div className="mt-1 font-mono text-[10px] text-slate-400">
                    hash: {v.content_hash.slice(0, 14)}...
                  </div>
                </button>
              ))}
            </div>
          ))}
        </div>

        {/* Declarative Editor & Workflow */}
        <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-navy-900 lg:col-span-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs">
              <span className="font-mono font-bold">v{selected?.version}</span>
              {selected && <StatusBadge status={selected.status} />}
              {isImmutable && (
                <span className="inline-flex items-center gap-1 text-[11px] text-amber-500">
                  <Lock className="h-3 w-3" /> Immutable (create a new draft to modify)
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {selected && !isImmutable && (
                <>
                  <button
                    onClick={handleSaveDraft}
                    className="rounded border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-100 dark:border-slate-700"
                  >
                    Save Draft
                  </button>
                  <button
                    onClick={() => handleValidate(selected.id)}
                    className="inline-flex items-center gap-1 rounded border border-teal-500/40 px-2.5 py-1 text-xs font-medium text-teal-500 hover:bg-teal-500/10"
                  >
                    <ShieldCheck className="h-3.5 w-3.5" /> Validate Fixtures
                  </button>
                  <button
                    onClick={() => handlePublish(selected.id)}
                    className="rounded bg-teal-600 px-3 py-1 text-xs font-semibold text-white hover:bg-teal-500"
                  >
                    Publish Immutable
                  </button>
                </>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <input
              value={draftVersion}
              onChange={(e) => setDraftVersion(e.target.value)}
              placeholder="New draft version (e.g. 1.1.0)"
              className="rounded border border-slate-300 bg-transparent px-2.5 py-1.5 font-mono text-xs dark:border-slate-700"
            />
            <input
              value={draftNote}
              onChange={(e) => setDraftNote(e.target.value)}
              placeholder="Change note..."
              className="rounded border border-slate-300 bg-transparent px-2.5 py-1.5 text-xs dark:border-slate-700 sm:col-span-2"
            />
          </div>

          <textarea
            rows={16}
            value={editorJson}
            onChange={(e) => setEditorJson(e.target.value)}
            className="w-full rounded border border-slate-300 bg-slate-50 p-3 font-mono text-[11px] dark:border-slate-700 dark:bg-navy-950"
          />

          <div className="flex items-center justify-between">
            <span className="text-[11px] text-slate-400">
              Validated against Pydantic declarative schema + allowlisted fields/operators.
            </span>
            <button
              onClick={handleCreateDraft}
              className="inline-flex items-center gap-1.5 rounded bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-700 dark:bg-teal-700 dark:hover:bg-teal-600"
            >
              <Plus className="h-3.5 w-3.5" /> Create New Draft From Editor
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
