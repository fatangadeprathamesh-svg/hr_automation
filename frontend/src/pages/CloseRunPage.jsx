import React, { useState, useEffect, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  startCloseRun,
  fetchCloseRuns,
  fetchCloseRun,
  retryCloseRun,
  advanceCloseEscalation,
  fetchClosePack,
  downloadClosePackFile,
  fetchAutoResolved,
  undoAutoResolution,
  fetchDecisionsNeeded,
  decideCloseItem,
  fetchCloseImpact,
  fetchHrAlerts,
  fetchAuditPeriods,
  getAuthMode,
} from '../api';
import GlassCard from '../components/common/GlassCard';
import StatsCard from '../components/common/StatsCard';
import StatusPill from '../components/common/StatusPill';
import SkeletonLoader from '../components/common/SkeletonLoader';
import EmptyState from '../components/common/EmptyState';
import ErrorBanner from '../components/common/ErrorBanner';
import {
  Play,
  RotateCcw,
  CheckCircle2,
  XCircle,
  Clock,
  AlertTriangle,
  ShieldCheck,
  Undo2,
  Download,
  Bell,
  BarChart3,
  Gavel,
  Sparkles,
  FileCheck2,
  Timer,
  Lock,
  Unlock,
} from 'lucide-react';

const TABS = [
  { key: 'decisions', label: 'Decisions Needed' },
  { key: 'auto', label: 'Auto-Resolved' },
  { key: 'gate', label: 'Pre-Payroll Gate' },
  { key: 'impact', label: 'Impact & Accuracy' },
  { key: 'alerts', label: 'Alerts' },
  { key: 'history', label: 'Run History' },
];

export default function CloseRunPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialTab = searchParams.get('tab') || 'decisions';

  const [period, setPeriod] = useState('2026-10');
  const [availableMonths, setAvailableMonths] = useState(['2026-10', '2026-09', '2026-08']);
  const [activeTab, setActiveTab] = useState(
    TABS.some((t) => t.key === initialTab) ? initialTab : 'decisions'
  );

  // Config / Playbook thresholds + DEV-only demo timers
  const [isDevMode, setIsDevMode] = useState(false);
  const [demoTimers, setDemoTimers] = useState(false);
  const [hoursMismatchMax, setHoursMismatchMax] = useState(60);
  const [empSlaHours, setEmpSlaHours] = useState(24);
  const [mgrSlaHours, setMgrSlaHours] = useState(24);
  const [assumedMins, setAssumedMins] = useState(4);

  // Run & workspace data
  const [activeRun, setActiveRun] = useState(null);
  const [runsHistory, setRunsHistory] = useState([]);
  const [decisions, setDecisions] = useState([]);
  const [autoResolved, setAutoResolved] = useState([]);
  const [gatePack, setGatePack] = useState(null);
  const [impact, setImpact] = useState(null);
  const [alertsData, setAlertsData] = useState(null);

  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

  // Decision modal state
  const [decisionTarget, setDecisionTarget] = useState(null);
  const [decisionAction, setDecisionAction] = useState('approved');
  const [decisionReason, setDecisionReason] = useState('');
  const [submittingDecision, setSubmittingDecision] = useState(false);

  const pollTimerRef = useRef(null);

  function loadInitialMeta() {
    getAuthMode()
      .then((res) => setIsDevMode(Boolean(res?.is_dev)))
      .catch((e) => setError((prev) => prev || e?.message || 'Could not load auth/demo mode settings.'));
    fetchAuditPeriods()
      .then((res) => {
        if (res?.periods?.length) {
          setAvailableMonths(res.periods);
          if (!res.periods.includes(period)) {
            setPeriod(res.default_period || res.periods[0]);
          }
        }
      })
      .catch((e) => setError((prev) => prev || e?.message || 'Could not load audit periods.'));
  }

  useEffect(() => {
    loadInitialMeta();
  }, []);

  useEffect(() => {
    const tabParam = searchParams.get('tab');
    if (tabParam && TABS.some((t) => t.key === tabParam)) {
      setActiveTab(tabParam);
    }
  }, [searchParams]);

  useEffect(() => {
    loadAllForPeriod(period);
    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    };
  }, [period]);

  // Poll every 2 seconds while a close run is queued or running
  useEffect(() => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    if (!activeRun || !['queued', 'running'].includes(activeRun.status)) {
      return;
    }
    pollTimerRef.current = setInterval(async () => {
      try {
        const updated = await fetchCloseRun(activeRun.close_run_id);
        setActiveRun(updated);
        if (!['queued', 'running'].includes(updated.status)) {
          clearInterval(pollTimerRef.current);
          pollTimerRef.current = null;
          await loadAllForPeriod(period, updated.close_run_id);
        }
      } catch (e) {
        setError(e?.message || 'Live status poll failed.');
      }
    }, 2000);

    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    };
  }, [activeRun?.close_run_id, activeRun?.status, period]);

  // Recompute impact cleanly when assumption changes
  useEffect(() => {
    const val = Number(assumedMins);
    if (!Number.isFinite(val) || val < 0.5) return;
    fetchCloseImpact(period, val)
      .then((res) => setImpact(res))
      .catch((e) => setError(e?.message || 'Failed to recalculate impact metrics.'));
  }, [assumedMins, period]);

  async function loadAllForPeriod(targetPeriod, preferredRunId = null) {
    setLoading(true);
    setError(null);
    try {
      const [runsRes, decRes, autoRes, impactRes, alertsRes] = await Promise.all([
        fetchCloseRuns(targetPeriod),
        fetchDecisionsNeeded(targetPeriod),
        fetchAutoResolved(targetPeriod),
        fetchCloseImpact(targetPeriod, assumedMins),
        fetchHrAlerts(targetPeriod),
      ]);

      const runsList = runsRes?.runs || [];
      setRunsHistory(runsList);
      setDecisions(decRes?.items || []);
      setAutoResolved(autoRes?.items || []);
      setImpact(impactRes || null);
      setAlertsData(alertsRes || null);

      const chosen = preferredRunId
        ? runsList.find((r) => r.close_run_id === preferredRunId) || runsList[0] || null
        : runsList[0] || null;
      setActiveRun(chosen);

      if (chosen && chosen.status === 'completed') {
        fetchClosePack(chosen.close_run_id)
          .then((pack) => setGatePack(pack))
          .catch((e) => {
            setGatePack(null);
            if (!String(e?.message || '').toLowerCase().includes('not found')) {
              setError(e?.message || 'Failed to load pre-payroll gate pack.');
            }
          });
      } else {
        setGatePack(null);
      }
    } catch (e) {
      setError(e.message || 'Failed to load Close Run workspace.');
    } finally {
      setLoading(false);
    }
  }

  async function handleStartCloseRun() {
    setStarting(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const created = await startCloseRun({
        period,
        hours_mismatch_max_minutes: Number(hoursMismatchMax) || 60,
        employee_sla_hours: Number(empSlaHours) || 24,
        manager_sla_hours: Number(mgrSlaHours) || 24,
        assumed_minutes_per_exception: Number(assumedMins) || 4,
        demo_timers: Boolean(isDevMode && demoTimers),
        run_sync: false,
      });
      setActiveRun(created);
      setSuccessMsg(`Close run started for ${period}. Polling live progress every 2s...`);
    } catch (e) {
      setError(e.message || 'Could not start close run.');
    } finally {
      setStarting(false);
    }
  }

  async function handleRetryRun(runId) {
    setRetrying(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const resumed = await retryCloseRun(runId);
      setActiveRun(resumed);
      setSuccessMsg('Resuming close run from the failed step...');
    } catch (e) {
      setError(e.message || 'Retry failed.');
    } finally {
      setRetrying(false);
    }
  }

  async function handleAdvanceEscalations() {
    if (!activeRun) return;
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await advanceCloseEscalation(activeRun.close_run_id);
      const esc = res?.escalation || {};
      setSuccessMsg(
        `SLA check complete: ${esc.newly_escalated_to_manager || 0} moved to manager, ${esc.newly_escalated_to_hr || 0} escalated to HR.`
      );
      await loadAllForPeriod(period, activeRun.close_run_id);
    } catch (e) {
      setError(e.message || 'Could not advance escalations.');
    }
  }

  async function handleUndoAutoResolve(item) {
    setError(null);
    setSuccessMsg(null);
    try {
      await undoAutoResolution(
        item.resolution_id,
        `HR undone auto-action on ${item.rule_id} (${item.record_id})`
      );
      setSuccessMsg(`Restored original state for ${item.employee_id} (${item.record_id}).`);
      await loadAllForPeriod(period, activeRun?.close_run_id);
    } catch (e) {
      setError(e.message || 'Failed to undo auto-resolution.');
    }
  }

  async function handleDecisionSubmit(e) {
    e.preventDefault();
    if (!decisionTarget || !decisionReason.trim()) return;
    setSubmittingDecision(true);
    setError(null);
    try {
      await decideCloseItem(period, {
        employee_id: decisionTarget.employee_id,
        rule_id: decisionTarget.rule_id,
        record_id: decisionTarget.record_id,
        decision: decisionAction,
        reason: decisionReason.trim(),
      });
      setSuccessMsg(
        `Decision recorded: ${decisionAction.toUpperCase()} ${decisionTarget.rule_id} for ${decisionTarget.employee_id}.`
      );
      setDecisionTarget(null);
      setDecisionReason('');
      await loadAllForPeriod(period, activeRun?.close_run_id);
    } catch (e) {
      setError(e.message || 'Failed to submit decision.');
    } finally {
      setSubmittingDecision(false);
    }
  }

  function switchTab(k) {
    setActiveTab(k);
    setSearchParams({ tab: k });
  }

  const summary = activeRun?.summary || impact || {};
  const exceptionsFound = summary.exceptions_found ?? impact?.exceptions_found ?? 0;
  const autoResolvedCount = summary.auto_resolved_count ?? impact?.auto_resolved_count ?? 0;
  const autoResolvedPct = summary.auto_resolved_pct ?? impact?.auto_resolved_pct ?? 0;
  const chasedCount = summary.chased_count ?? impact?.chased_count ?? 0;
  const escalatedCount = summary.escalated_count ?? impact?.escalated_count ?? 0;
  const decisionsCount = decisions.length;
  const readyCount = gatePack?.ready_count ?? summary.ready_employees_count ?? impact?.ready_employees_count ?? 0;
  const heldCount = gatePack?.held_count ?? summary.held_employees_count ?? impact?.held_employees_count ?? 0;

  return (
    <div className="space-y-6">
      {/* Header & Trigger Controls */}
      <GlassCard className="p-6">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
          <div>
            <div className="flex items-center gap-2.5 flex-wrap">
              <h2 className="text-xl font-bold text-slate-900 dark:text-white tracking-tight">
                Autonomous Month-End Close Engine
              </h2>
              {isDevMode && demoTimers && (
                <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-bold bg-amber-500/15 text-amber-600 dark:text-amber-300 border border-amber-500/30">
                  <Timer className="w-3.5 h-3.5" />
                  Demo timers on
                </span>
              )}
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
              Deterministic 7-step close pipeline: data check, 9-rule audit, safe playbook auto-resolve, employee/manager chasing, SLA escalation, pre-payroll gate & impact report.
            </p>
          </div>

          <div className="flex items-center gap-2.5 flex-wrap">
            <select
              value={period}
              onChange={(e) => setPeriod(e.target.value)}
              className="px-3 py-2 rounded-xl text-xs font-semibold bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100"
              aria-label="Close Period"
            >
              {availableMonths.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>

            <button
              onClick={handleStartCloseRun}
              disabled={starting || (activeRun && ['queued', 'running'].includes(activeRun.status))}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-bold bg-[var(--accent)] text-[var(--accent-ink)] shadow-md hover:opacity-95 disabled:opacity-50 transition-all"
            >
              <Play className="w-4 h-4" />
              {starting
                ? 'Starting...'
                : activeRun && ['queued', 'running'].includes(activeRun.status)
                ? 'Close Running...'
                : 'Run Month-End Close'}
            </button>
          </div>
        </div>

        {/* Configurable Thresholds & DEV Demo Timers */}
        <div className="mt-4 pt-4 border-t border-slate-200/60 dark:border-slate-700/60 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
          <label className="flex flex-col gap-1">
            <span className="text-slate-500 dark:text-slate-400 font-medium">
              Hours Mismatch Auto-Accept (max min)
            </span>
            <input
              type="number"
              min="0"
              max="240"
              value={hoursMismatchMax}
              onChange={(e) => setHoursMismatchMax(e.target.value)}
              className="px-3 py-1.5 rounded-lg bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-slate-500 dark:text-slate-400 font-medium">Employee SLA (hours)</span>
            <input
              type="number"
              min="1"
              max="720"
              disabled={demoTimers}
              value={empSlaHours}
              onChange={(e) => setEmpSlaHours(e.target.value)}
              className="px-3 py-1.5 rounded-lg bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100 disabled:opacity-50"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-slate-500 dark:text-slate-400 font-medium">Manager SLA (hours)</span>
            <input
              type="number"
              min="1"
              max="720"
              disabled={demoTimers}
              value={mgrSlaHours}
              onChange={(e) => setMgrSlaHours(e.target.value)}
              className="px-3 py-1.5 rounded-lg bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100 disabled:opacity-50"
            />
          </label>
          {isDevMode && (
            <div className="flex items-end">
              <label className="flex items-center gap-2 cursor-pointer px-3 py-2 rounded-xl border border-amber-500/30 bg-amber-500/5 w-full">
                <input
                  type="checkbox"
                  checked={demoTimers}
                  onChange={(e) => setDemoTimers(e.target.checked)}
                  className="rounded accent-amber-500"
                />
                <span className="font-semibold text-amber-700 dark:text-amber-300">
                  DEV: Demo timers (1 min SLA)
                </span>
              </label>
            </div>
          )}
        </div>
      </GlassCard>

      {error && (
        <ErrorBanner
          message={error}
          onDismiss={() => setError(null)}
          onRetry={() => {
            loadInitialMeta();
            loadAllForPeriod(period, activeRun?.close_run_id);
          }}
        />
      )}
      {successMsg && (
        <div className="glass-panel rounded-2xl px-4 py-3 border border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 text-xs font-semibold flex items-center justify-between">
          <span>{successMsg}</span>
          <button onClick={() => setSuccessMsg(null)} className="text-xs underline ml-4">
            Dismiss
          </button>
        </div>
      )}

      {/* Live 7-Step Close Timeline */}
      {activeRun && (
        <GlassCard className="p-5">
          <div className="flex items-center justify-between mb-4 flex-wrap gap-2">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-[var(--accent-text)]" />
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                Close Pipeline Timeline ({activeRun.period})
              </h3>
              <StatusPill status={activeRun.status} />
              {activeRun.run_label && (
                <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-sky-500/10 text-sky-700 dark:text-sky-300 border border-sky-500/20">
                  {activeRun.run_label}
                </span>
              )}
            </div>
            <div className="flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
              <span>Run ID: {activeRun.close_run_id.slice(0, 8)}</span>
              {activeRun.status === 'failed' && (
                <button
                  onClick={() => handleRetryRun(activeRun.close_run_id)}
                  disabled={retrying}
                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-rose-600 text-white font-semibold hover:bg-rose-500 disabled:opacity-50"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  {retrying ? 'Retrying...' : 'Retry Failed Step'}
                </button>
              )}
              {activeRun.status === 'completed' && (
                <button
                  onClick={handleAdvanceEscalations}
                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 font-semibold text-slate-700 dark:text-slate-200"
                >
                  <Clock className="w-3.5 h-3.5" />
                  Check SLA Timers
                </button>
              )}
            </div>
          </div>

          {activeRun.error_message && (
            <div className="mb-3 p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-600 dark:text-rose-300">
              {activeRun.error_message}
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-7 gap-2.5">
            {(activeRun.steps || []).map((st) => {
              const colorCls =
                st.status === 'completed'
                  ? 'border-emerald-500/40 bg-emerald-500/5'
                  : st.status === 'running'
                  ? 'border-[var(--accent)] bg-[var(--accent-bg-subtle)] animate-pulse'
                  : st.status === 'failed'
                  ? 'border-rose-500/50 bg-rose-500/10'
                  : 'border-slate-200 dark:border-slate-800 opacity-75';
              return (
                <div key={st.step_id} className={`rounded-xl border p-3 text-xs ${colorCls}`}>
                  <div className="flex items-center justify-between gap-1 mb-1">
                    <span className="font-bold text-slate-400">#{st.step_order}</span>
                    <StatusPill status={st.status} />
                  </div>
                  <div className="font-semibold text-slate-900 dark:text-white leading-snug">
                    {st.step_name}
                  </div>
                  <div className="text-[10px] text-slate-500 dark:text-slate-400 mt-1.5 space-y-0.5">
                    <div>Attempts: {st.attempts}/{st.max_retries}</div>
                    {st.duration_ms != null && <div>Time: {st.duration_ms}ms</div>}
                  </div>
                </div>
              );
            })}
          </div>
        </GlassCard>
      )}

      {/* 6 Summary Count Cards */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
        <StatsCard title="Exceptions Found" value={exceptionsFound} icon={AlertTriangle} />
        <StatsCard
          title="Auto-Resolved"
          value={`${autoResolvedCount} (${autoResolvedPct}%)`}
          icon={CheckCircle2}
        />
        <StatsCard title="Chased" value={chasedCount} icon={Clock} />
        <StatsCard title="Escalated" value={escalatedCount} icon={Bell} />
        <StatsCard title="Decisions Needed" value={decisionsCount} icon={Gavel} />
        <StatsCard title="Ready vs Held" value={`${readyCount} / ${heldCount}`} icon={ShieldCheck} />
      </div>

      {/* Navigation Tabs */}
      <div className="flex items-center gap-2 overflow-x-auto pb-1">
        {TABS.map((t) => {
          const isAct = activeTab === t.key;
          const badge =
            t.key === 'decisions'
              ? decisions.length
              : t.key === 'auto'
              ? autoResolved.filter((a) => a.status === 'applied').length
              : t.key === 'alerts'
              ? alertsData?.alert_count || 0
              : null;
          return (
            <button
              key={t.key}
              onClick={() => switchTab(t.key)}
              className={`px-3.5 py-2 rounded-xl text-xs font-semibold whitespace-nowrap flex items-center gap-2 transition-all ${
                isAct
                  ? 'bg-[var(--accent)] text-[var(--accent-ink)] shadow-sm'
                  : 'glass-panel text-slate-600 dark:text-slate-300 hover:bg-white/70 dark:hover:bg-slate-800/70'
              }`}
            >
              <span>{t.label}</span>
              {badge !== null && (
                <span className="px-1.5 py-0.5 rounded-full text-[10px] bg-black/15 dark:bg-white/15">
                  {badge}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {loading ? (
        <SkeletonLoader rows={4} />
      ) : (
        <>
          {/* 1. Decisions Needed Queue */}
          {activeTab === 'decisions' && (
            <GlassCard className="p-6">
              <div className="flex items-center justify-between mb-4">
                <div>
                  <h3 className="text-base font-bold text-slate-900 dark:text-white">
                    HR Decisions Needed Queue
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Non-auto-resolved items that passed SLA timers or require policy-exception judgment, ranked by money at risk then age.
                  </p>
                </div>
              </div>

              {decisions.length === 0 ? (
                <EmptyState
                  title="No pending HR decisions"
                  description="Run Month-End Close or wait for SLA escalations to see policy exceptions and escalated items here."
                />
              ) : (
                <div className="space-y-3">
                  {decisions.map((item) => (
                    <div
                      key={item.item_key}
                      className="p-4 rounded-2xl border border-slate-200/80 dark:border-slate-700/70 bg-white/50 dark:bg-slate-900/40 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4"
                    >
                      <div className="space-y-1.5 flex-1 min-w-0">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-mono text-xs font-bold text-[var(--accent-text)]">
                            {item.rule_id}
                          </span>
                          <span className="text-xs font-bold text-slate-900 dark:text-white">
                            {item.employee_name} ({item.employee_id})
                          </span>
                          <span className="text-[11px] font-mono px-2 py-0.5 rounded-md bg-slate-200/70 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                            {item.record_id}
                          </span>
                          <span className="text-[11px] font-bold px-2 py-0.5 rounded-full bg-rose-500/10 text-rose-600 dark:text-rose-400">
                            ${Number(item.money_at_risk || 0).toFixed(2)} at risk
                          </span>
                          <span className="text-[11px] text-slate-500">
                            Age: {item.age_hours}h &bull; {item.reason_category.replace('_', ' ')}
                          </span>
                        </div>
                        <p className="text-xs text-slate-700 dark:text-slate-300">
                          <strong>Recommended:</strong> {item.recommended_action}
                        </p>
                        <pre className="text-[10px] font-mono bg-slate-900/5 dark:bg-black/30 p-2 rounded-lg whitespace-pre-wrap break-all overflow-x-auto text-slate-600 dark:text-slate-400">
                          {JSON.stringify(item.evidence)}
                        </pre>
                      </div>

                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          onClick={() => {
                            setDecisionTarget(item);
                            setDecisionAction('approved');
                            setDecisionReason('HR reviewed evidence and approved exception');
                          }}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-500"
                        >
                          <CheckCircle2 className="w-3.5 h-3.5" />
                          Approve
                        </button>
                        <button
                          onClick={() => {
                            setDecisionTarget(item);
                            setDecisionAction('rejected');
                            setDecisionReason('HR rejected exception; hold employee from payroll');
                          }}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-rose-600 text-white text-xs font-semibold hover:bg-rose-500"
                        >
                          <XCircle className="w-3.5 h-3.5" />
                          Reject
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </GlassCard>
          )}

          {/* 2. Auto-Resolved Playbook Actions (with Undo) */}
          {activeTab === 'auto' && (
            <GlassCard className="p-6">
              <div className="mb-4">
                <h3 className="text-base font-bold text-slate-900 dark:text-white">
                  Auto-Resolved Playbook Actions
                </h3>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Deterministic remediations applied automatically with stored evidence and ledger trails. Every action supports full Undo.
                </p>
              </div>

              {autoResolved.length === 0 ? (
                <EmptyState
                  title="No auto-resolved items yet"
                  description="Run Month-End Close to evaluate deterministic playbooks for Missing Punch, minor Hours Mismatch, and Duplicate Claims."
                />
              ) : (
                <div className="space-y-3">
                  {autoResolved.map((ar) => (
                    <div
                      key={ar.resolution_id}
                      className="p-4 rounded-2xl border border-slate-200/80 dark:border-slate-700/70 bg-white/50 dark:bg-slate-900/40 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4"
                    >
                      <div className="space-y-1.5 flex-1 min-w-0">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-mono text-xs font-bold text-emerald-600 dark:text-emerald-400">
                            {ar.action_type}
                          </span>
                          <span className="text-xs font-bold text-slate-900 dark:text-white">
                            {ar.employee_name} ({ar.employee_id})
                          </span>
                          <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-slate-200/70 dark:bg-slate-800">
                            {ar.rule_id} &bull; {ar.record_id}
                          </span>
                          <StatusPill status={ar.status} />
                        </div>
                        <div className="text-xs text-slate-600 dark:text-slate-300">
                          <strong>Applied:</strong>{' '}
                          <span className="font-mono text-[11px] break-all">
                            {JSON.stringify(ar.applied_changes)}
                          </span>
                        </div>
                        <pre className="text-[10px] font-mono bg-slate-900/5 dark:bg-black/30 p-2 rounded-lg whitespace-pre-wrap break-all overflow-x-auto text-slate-600 dark:text-slate-400">
                          {JSON.stringify(ar.evidence)}
                        </pre>
                      </div>

                      <div className="shrink-0">
                        {ar.status === 'applied' ? (
                          <button
                            onClick={() => handleUndoAutoResolve(ar)}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300 text-xs font-semibold hover:bg-amber-500/20"
                          >
                            <Undo2 className="w-3.5 h-3.5" />
                            Undo Auto-Action
                          </button>
                        ) : (
                          <span className="text-xs text-slate-400 italic">
                            Undone by {ar.undone_by || 'HR'}
                          </span>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </GlassCard>
          )}

          {/* 3. Pre-Payroll Gate & Dual Export */}
          {activeTab === 'gate' && (
            <GlassCard className="p-6 space-y-5">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div>
                  <h3 className="text-base font-bold text-slate-900 dark:text-white">
                    Pre-Payroll Gate ({period})
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Employees with 0 open blockers are payroll-ready; blocked employees are carved out with exact reasons in both PDF and JSON packs.
                  </p>
                </div>
                {activeRun && activeRun.status === 'completed' && (
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => downloadClosePackFile(activeRun.close_run_id, 'pdf')}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[var(--accent)] text-[var(--accent-ink)] text-xs font-semibold"
                    >
                      <Download className="w-3.5 h-3.5" />
                      Download PDF Pack
                    </button>
                    <button
                      onClick={() => downloadClosePackFile(activeRun.close_run_id, 'json')}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-slate-300 dark:border-slate-700 text-xs font-semibold text-slate-700 dark:text-slate-200"
                    >
                      <Download className="w-3.5 h-3.5" />
                      Download JSON Pack
                    </button>
                  </div>
                )}
              </div>

              {!gatePack ? (
                <EmptyState
                  title="No Pre-Payroll Gate Pack generated yet"
                  description="Run Month-End Close to evaluate ready vs held employees and generate the dual PDF/JSON payroll gate pack."
                />
              ) : (
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                  <div className="rounded-2xl border border-emerald-500/30 bg-emerald-500/5 p-4">
                    <div className="flex items-center justify-between mb-3">
                      <span className="text-sm font-bold text-emerald-700 dark:text-emerald-300 flex items-center gap-1.5">
                        <Unlock className="w-4 h-4" />
                        Ready for Payroll ({gatePack.ready_count})
                      </span>
                      <span className="text-[10px] font-mono text-slate-500">
                        SHA: {gatePack.pack_sha256?.slice(0, 12)}
                      </span>
                    </div>
                    <div className="max-h-72 overflow-y-auto divide-y divide-emerald-500/10 text-xs">
                      {(gatePack.ready_employees || []).slice(0, 100).map((e) => (
                        <div key={e.employee_id} className="py-2 flex items-center justify-between">
                          <span className="font-medium text-slate-800 dark:text-slate-200">
                            {e.full_name} <span className="font-mono text-[10px] text-slate-500">({e.employee_id})</span>
                          </span>
                          <span className="text-[10px] font-bold text-emerald-600 dark:text-emerald-400">READY</span>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="rounded-2xl border border-rose-500/30 bg-rose-500/5 p-4">
                    <div className="flex items-center justify-between mb-3">
                      <span className="text-sm font-bold text-rose-700 dark:text-rose-300 flex items-center gap-1.5">
                        <Lock className="w-4 h-4" />
                        Held / Carved Out ({gatePack.held_count})
                      </span>
                    </div>
                    <div className="max-h-72 overflow-y-auto divide-y divide-rose-500/10 text-xs">
                      {(gatePack.held_items || []).slice(0, 100).map((e) => (
                        <div key={e.employee_id} className="py-2 space-y-0.5">
                          <div className="flex items-center justify-between">
                            <span className="font-semibold text-slate-900 dark:text-white">
                              {e.full_name} <span className="font-mono text-[10px] text-slate-500">({e.employee_id})</span>
                            </span>
                            <span className="text-[10px] font-bold text-rose-600 dark:text-rose-400">
                              {e.blockers_count} blocker(s)
                            </span>
                          </div>
                          <div className="text-[11px] text-rose-700 dark:text-rose-300">
                            {(e.reasons || []).join('; ')}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </GlassCard>
          )}

          {/* 4. Impact & Ground-Truth Accuracy */}
          {activeTab === 'impact' && (
            <GlassCard className="p-6 space-y-5">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                <div>
                  <h3 className="text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
                    <BarChart3 className="w-4 h-4 text-[var(--accent-text)]" />
                    Close Impact & Detection Accuracy ({period})
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    All metrics below are computed directly from live database tables and compared against bundled October ground truth when available.
                  </p>
                </div>

                <label className="flex items-center gap-2 text-xs px-3 py-2 rounded-xl border border-amber-500/30 bg-amber-500/10">
                  <span className="font-bold text-amber-700 dark:text-amber-300">
                    ASSUMPTION (min/exception):
                  </span>
                  <input
                    type="number"
                    min="0.5"
                    max="120"
                    step="0.5"
                    value={assumedMins}
                    onChange={(e) => setAssumedMins(e.target.value)}
                    className="w-16 px-2 py-1 rounded bg-white dark:bg-slate-800 border border-slate-300 dark:border-slate-700 text-slate-900 dark:text-white font-mono"
                  />
                </label>
              </div>

              {impact ? (
                <>
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-xs">
                    <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800">
                      <div className="text-slate-500">Estimated Minutes Saved</div>
                      <div className="text-2xl font-bold text-emerald-600 dark:text-emerald-400 mt-1">
                        {impact.estimated_minutes_saved} min
                      </div>
                      <div className="text-[10px] text-amber-600 dark:text-amber-400 mt-1">
                        {impact.assumption_label}
                      </div>
                    </div>
                    <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800">
                      <div className="text-slate-500">Auto-Resolved Share</div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1">
                        {impact.auto_resolved_count} / {impact.exceptions_found} ({impact.auto_resolved_pct}%)
                      </div>
                    </div>
                    <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800">
                      <div className="text-slate-500">Latest Run Duration</div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1">
                        {impact.run_duration_seconds}s
                      </div>
                    </div>
                    <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800">
                      <div className="text-slate-500">Ready vs Held Employees</div>
                      <div className="text-2xl font-bold text-slate-900 dark:text-white mt-1">
                        {impact.ready_employees_count} / {impact.held_employees_count}
                      </div>
                    </div>
                  </div>

                  {impact.ground_truth_available && impact.per_rule_accuracy?.length > 0 && (
                    <div>
                      <h4 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-2">
                        Per-Rule Precision & Recall vs Ground Truth (hr_audit_demo_oct_ground_truth.csv)
                      </h4>
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead>
                            <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500">
                              <th className="py-2 pr-3">Rule</th>
                              <th className="py-2 pr-3">Ground Truth</th>
                              <th className="py-2 pr-3">Detected</th>
                              <th className="py-2 pr-3">TP / FP / FN</th>
                              <th className="py-2 pr-3">Precision</th>
                              <th className="py-2">Recall</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                            {impact.per_rule_accuracy.map((row) => (
                              <tr key={row.rule}>
                                <td className="py-2 pr-3 font-mono font-bold text-[var(--accent-text)]">{row.rule}</td>
                                <td className="py-2 pr-3">{row.ground_truth_count}</td>
                                <td className="py-2 pr-3">{row.detected_count}</td>
                                <td className="py-2 pr-3 font-mono">{row.tp} / {row.fp} / {row.fn}</td>
                                <td className="py-2 pr-3 font-bold text-emerald-600 dark:text-emerald-400">
                                  {(row.precision * 100).toFixed(1)}%
                                </td>
                                <td className="py-2 font-bold text-emerald-600 dark:text-emerald-400">
                                  {(row.recall * 100).toFixed(1)}%
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </>
              ) : (
                <EmptyState title="No impact data yet" description="Run Month-End Close first." />
              )}
            </GlassCard>
          )}

          {/* 5. Alerts Panel */}
          {activeTab === 'alerts' && (
            <GlassCard className="p-6 space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
                    <Bell className="w-4 h-4 text-amber-500" />
                    Control Tower Alerts ({alertsData?.alert_count || 0})
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Monitors stale imports, rejected-row spikes (&gt;5%), stuck close runs (&gt;10m), SLA breaches, ledger integrity, and close forecast.
                  </p>
                </div>
              </div>

              {alertsData?.forecast_message && (
                <div className="p-4 rounded-xl border border-amber-500/30 bg-amber-500/10 text-xs font-semibold text-amber-800 dark:text-amber-200">
                  {alertsData.forecast_message}
                </div>
              )}

              <div className="space-y-2.5">
                {(alertsData?.alerts || []).map((a) => (
                  <div
                    key={a.id}
                    className={`p-3.5 rounded-xl border text-xs ${
                      a.severity === 'critical' || a.severity === 'high'
                        ? 'border-rose-500/30 bg-rose-500/5'
                        : a.severity === 'warning'
                        ? 'border-amber-500/30 bg-amber-500/5'
                        : 'border-slate-200 dark:border-slate-800'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-slate-900 dark:text-white">{a.title}</span>
                      <StatusPill status={a.severity} />
                    </div>
                    <p className="text-slate-600 dark:text-slate-300 mt-1">{a.detail}</p>
                  </div>
                ))}
              </div>
            </GlassCard>
          )}

          {/* 6. Run History */}
          {activeTab === 'history' && (
            <GlassCard className="p-6">
              <h3 className="text-base font-bold text-slate-900 dark:text-white mb-4 flex items-center gap-2">
                <FileCheck2 className="w-4 h-4 text-[var(--accent-text)]" />
                Close Run History ({period})
              </h3>
              {runsHistory.length === 0 ? (
                <EmptyState title="No close runs executed" description="Click 'Run Month-End Close' above to start your first run." />
              ) : (
                <div className="space-y-2.5">
                  {runsHistory.map((r) => (
                    <div
                      key={r.close_run_id}
                      className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs"
                    >
                      <div>
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-mono font-bold text-slate-800 dark:text-white">
                            {r.close_run_id.slice(0, 8)}
                          </span>
                          <StatusPill status={r.status} />
                          {r.run_label && (
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-sky-500/10 text-sky-700 dark:text-sky-300 border border-sky-500/20">
                              {r.run_label}
                            </span>
                          )}
                          <span className="text-slate-500">by {r.triggered_by}</span>
                        </div>
                        <div className="text-[11px] text-slate-500 mt-1">
                          Started: {r.started_at} &bull; Duration: {r.summary?.run_duration_seconds ?? 0}s &bull; Auto-resolved: {r.summary?.auto_resolved_count ?? 0}
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          onClick={() => loadAllForPeriod(period, r.close_run_id)}
                          className="px-3 py-1 rounded-lg border border-slate-300 dark:border-slate-700 font-semibold"
                        >
                          Inspect
                        </button>
                        {r.status === 'failed' && (
                          <button
                            onClick={() => handleRetryRun(r.close_run_id)}
                            className="px-3 py-1 rounded-lg bg-rose-600 text-white font-semibold"
                          >
                            Retry
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </GlassCard>
          )}
        </>
      )}

      {/* Decision Confirmation Modal */}
      {decisionTarget && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="glass-panel rounded-2xl max-w-md w-full p-6 space-y-4">
            <h3 className="text-base font-bold text-slate-900 dark:text-white">
              {decisionAction === 'approved' ? 'Approve HR Exception' : 'Reject & Hold Payroll'}
            </h3>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              {decisionTarget.employee_name} ({decisionTarget.employee_id}) &bull; {decisionTarget.rule_id} ({decisionTarget.record_id})
            </p>
            <form onSubmit={handleDecisionSubmit} className="space-y-3">
              <textarea
                rows={3}
                required
                value={decisionReason}
                onChange={(e) => setDecisionReason(e.target.value)}
                placeholder="Enter audit decision reason..."
                className="w-full px-3 py-2 rounded-xl bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-900 dark:text-white"
              />
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setDecisionTarget(null)}
                  className="px-3 py-1.5 rounded-xl border border-slate-300 dark:border-slate-700 text-xs font-semibold"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submittingDecision}
                  className={`px-4 py-1.5 rounded-xl text-xs font-bold text-white ${
                    decisionAction === 'approved' ? 'bg-emerald-600' : 'bg-rose-600'
                  }`}
                >
                  {submittingDecision ? 'Saving...' : `Confirm ${decisionAction}`}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
