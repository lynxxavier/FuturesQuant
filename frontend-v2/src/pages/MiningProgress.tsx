import { useEffect, useState } from 'react';
import {
  Activity, AlertCircle, CheckCircle2, Clock, Cpu, Inbox, Loader2,
  PauseCircle, Sparkles, Trophy, XCircle, Zap,
} from 'lucide-react';
import type { LiveProgress, MiningStep, ResearchState } from '@/services/api';

type Props = {
  runId: string;
  stage: string;
  status: string;
  message: string;
  live?: LiveProgress;
  supervision?: ResearchState;
  onCancel?: () => void;
  compact?: boolean;
};

const statusInfo: Record<string, { label: string; cls: string }> = {
  running: { label: '运行中', cls: 'bg-blue-500/10 text-blue-600 dark:text-blue-400' },
  completed: { label: '已完成', cls: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400' },
  paused: { label: '已暂停', cls: 'bg-amber-500/10 text-amber-600 dark:text-amber-400' },
  stopped: { label: '未入选', cls: 'bg-muted text-muted-foreground' },
  failed: { label: '失败', cls: 'bg-red-500/10 text-red-600 dark:text-red-400' },
  cancelled: { label: '已取消', cls: 'bg-muted text-muted-foreground' },
};

const stageLabels: Record<string, string> = {
  futures_agent: 'QuantaAlpha 因子挖掘',
  futures_research: '因子研究诊断',
  futures_gm: '掘金收益回测',
  futures_sync: '掘金日线同步',
  futures_fundamentals: '掘金基本面同步（仓单 / 席位）',
  futures_preparation: '数据与合约准备',
  futures_simulation: '本地撮合诊断',
};

const trialStatusMeta: Record<string, { label: string; cls: string }> = {
  evaluated: { label: '已评估', cls: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' },
  rejected: { label: '已拒绝', cls: 'bg-rose-500/10 text-rose-700 dark:text-rose-300' },
  duplicate: { label: '重复跳过', cls: 'bg-muted text-muted-foreground' },
};

const decisionActions: Record<string, string> = {
  CONTINUE: '继续', REDIRECT: '调整方向', ACCEPT: '批准冻结', STOP: '叫停', REJECT: '拒绝',
};

function fmtDuration(seconds: number) {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(rem)}` : `${pad(m)}:${pad(rem)}`;
}

const fmt = (v: number | null | undefined, d = 4) => v == null ? '—' : v.toFixed(d);
const fmtSigned = (v: number | null | undefined, d = 4) => v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(d);

function StepIcon({ status }: { status: MiningStep['status'] }) {
  if (status === 'done') return <CheckCircle2 size={14} className="shrink-0 text-emerald-600" />;
  if (status === 'active') return <Loader2 size={14} className="shrink-0 animate-spin text-blue-600" />;
  if (status === 'waiting') return <Inbox size={14} className="shrink-0 animate-pulse text-amber-600" />;
  if (status === 'paused') return <PauseCircle size={14} className="shrink-0 text-amber-600" />;
  if (status === 'failed' || status === 'stopped' || status === 'cancelled') {
    return <XCircle size={14} className="shrink-0 text-rose-400" />;
  }
  return <span className="h-2.5 w-2.5 shrink-0 rounded-full border border-slate-300 bg-background" />;
}

export function MiningProgress({
  runId, stage, status, message, live, supervision, onCancel, compact = false,
}: Props) {
  const baseElapsed = live?.elapsed_seconds ?? 0;
  const [tick, setTick] = useState(0);

  useEffect(() => {
    setTick(0);
    if (status !== 'running') return;
    const id = window.setInterval(() => setTick(t => t + 1), 1000);
    return () => window.clearInterval(id);
  }, [status, baseElapsed, runId]);

  const elapsed = status === 'running' ? baseElapsed + tick : baseElapsed;
  const percent = live?.percent ?? (status === 'completed' ? 100 : 10);
  const badge = statusInfo[status] || statusInfo.running;
  const isAgent = stage === 'futures_agent';
  const accepted = supervision?.accepted;
  const best = live?.best_trial;
  const inbox = live?.pending_inbox;
  const steps = live?.steps || [];
  const trials = live?.trials || [];
  const requests = live?.requests || [];
  const decisions = supervision?.decisions || [];

  const barColor =
    status === 'completed' ? 'bg-gradient-to-r from-emerald-500 to-teal-500'
    : status === 'failed' ? 'bg-gradient-to-r from-rose-500 to-red-500'
    : status === 'paused' || inbox ? 'bg-gradient-to-r from-amber-500 to-orange-500'
    : 'bg-gradient-to-r from-indigo-600 via-sky-500 to-emerald-500';

  return <div className={'wb-subcard mt-4 space-y-4 p-4 text-sm ' + (compact ? 'border border-border/60' : '')}>
    {/* Header & progress bar */}
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Activity size={16} className={status === 'running' ? 'animate-pulse text-blue-600' : 'text-primary'} />
          <span className="font-semibold">{stageLabels[stage] || stage}</span>
          <span className={'inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium ' + badge.cls}>
            {status === 'running' && <span className="h-1.5 w-1.5 rounded-full bg-current animate-ping" />}
            {badge.label}
          </span>
          <span className="font-mono text-xs text-muted-foreground">{runId.slice(0, 12)}</span>
        </div>
        <div className="flex items-center gap-3 text-xs">
          <span className="inline-flex items-center gap-1 tabular-nums text-muted-foreground">
            <Clock size={13} />耗时 {fmtDuration(elapsed)}
          </span>
          <span className="font-semibold tabular-nums text-foreground">{percent}%</span>
          {status === 'running' && onCancel && (
            <button type="button" onClick={onCancel}
              className="rounded-md border border-border bg-background px-2.5 py-1 text-xs font-medium hover:bg-muted">
              取消任务
            </button>
          )}
        </div>
      </div>

      <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
        <div className={'h-full rounded-full transition-all duration-500 ' + barColor}
          style={{ width: `${Math.min(100, Math.max(2, percent))}%` }} />
      </div>

      <p role="status" className="text-xs text-muted-foreground break-words">
        当前状态：<span className="font-medium text-foreground">{message || '准备中'}</span>
      </p>
    </div>

    {/* Antigravity inbox waiting banner */}
    {inbox && status === 'running' && (
      <div className="flex flex-wrap items-start gap-2.5 rounded-[12px] bg-amber-500/10 p-3 text-xs text-amber-800 dark:text-amber-200">
        <Inbox size={16} className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" />
        <div className="min-w-0 flex-1 space-y-1">
          <div className="font-semibold">
            正在等待强模型（Antigravity）审阅「{inbox.step}」
            <span className="ml-2 font-mono font-normal opacity-80">请求 {inbox.id}</span>
          </div>
          <p>任务已自动暂停在此审查节点，请在 Antigravity 对话中发送“处理强模型请求”，回复后将自动继续。</p>
          {inbox.error && <p className="text-red-600 dark:text-red-400">上次回复校验提示：{inbox.error}</p>}
        </div>
      </div>
    )}

    {/* Pipeline stepper */}
    {steps.length > 0 && (
      <div className="flex flex-wrap items-center gap-1.5">
        {steps.map((step, idx) => (
          <div key={step.key} className="flex items-center gap-1.5">
            <div className={'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs ' + (
              step.status === 'active' ? 'bg-blue-500/10 font-medium text-blue-600 dark:text-blue-400'
              : step.status === 'waiting' ? 'bg-amber-500/10 font-medium text-amber-600 dark:text-amber-400'
              : step.status === 'done' ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400'
              : step.status === 'failed' || step.status === 'stopped' ? 'bg-red-500/10 text-red-600 dark:text-red-400'
              : 'bg-muted text-muted-foreground'
            )}>
              <StepIcon status={step.status} />
              <span>{step.label}</span>
              {step.detail && <span className="text-[11px] opacity-80">· {step.detail}</span>}
            </div>
            {idx < steps.length - 1 && <span className="text-muted-foreground/40">→</span>}
          </div>
        ))}
      </div>
    )}

    {/* KPI cards + dual budget bars (for agent mining) */}
    {isAgent && live && (
      <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-lg border border-border/70 bg-background p-3">
          <div className="text-xs text-muted-foreground">挖掘轮次与候选</div>
          <div className="mt-1 text-base font-semibold tabular-nums">
            第 {live.current_round || 0} / {live.total_rounds || 3} 轮
          </div>
          <div className="mt-0.5 text-xs text-muted-foreground tabular-nums">
            已评估 {live.evaluated_trials} / 预计 {live.expected_trials} 个
            {live.rejected_trials > 0 ? `（拒绝/重复 ${live.rejected_trials}）` : ''}
          </div>
        </div>

        <div className="rounded-lg border border-border/70 bg-background p-3">
          <div className="flex items-center gap-1 text-xs text-muted-foreground">
            <Trophy size={12} className="text-amber-500" />当前最优开发 RankIC
          </div>
          <div className="mt-1 text-base font-semibold tabular-nums">
            {best ? fmtSigned(best.quality) : '—'}
          </div>
          <div className="mt-0.5 truncate text-xs text-muted-foreground">
            {best ? `${best.candidate} · ${best.name}` : '等待首个候选完成验证'}
          </div>
        </div>

        {supervision?.usage?.supervisor && (() => {
          const u = supervision.usage.supervisor;
          const pct = Math.min(100, Math.round(100 * u.calls / Math.max(1, u.max_calls)));
          return <div className="rounded-lg border border-border/70 bg-background p-3">
            <div className="flex items-center justify-between text-xs">
              <span className="inline-flex items-center gap-1 text-muted-foreground"><Sparkles size={12} />强模型</span>
              <span className="tabular-nums font-medium">{u.calls} / {u.max_calls} 次</span>
            </div>
            <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted">
              <div className="h-full rounded-full bg-primary" style={{ width: `${pct}%` }} />
            </div>
            <div className="mt-1 text-[11px] text-muted-foreground tabular-nums">
              {supervision.model} · {u.tokens.toLocaleString()} / {u.max_tokens.toLocaleString()} tok
            </div>
          </div>;
        })()}

        {supervision?.usage?.worker && (() => {
          const u = supervision.usage.worker;
          const pct = Math.min(100, Math.round(100 * u.calls / Math.max(1, u.max_calls)));
          return <div className="rounded-lg border border-border/70 bg-background p-3">
            <div className="flex items-center justify-between text-xs">
              <span className="inline-flex items-center gap-1 text-muted-foreground"><Cpu size={12} />WorkBuddy</span>
              <span className="tabular-nums font-medium">{u.calls} / {u.max_calls} 次</span>
            </div>
            <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted">
              <div className="h-full rounded-full bg-teal-600" style={{ width: `${pct}%` }} />
            </div>
            <div className="mt-1 text-[11px] text-muted-foreground tabular-nums">
              {supervision.worker} · {u.tokens.toLocaleString()} / {u.max_tokens.toLocaleString()} tok
              {supervision.reused > 0 ? ` · 复用 ${supervision.reused}` : ''}
            </div>
          </div>;
        })()}
      </div>
    )}

    {/* Two-column live details: evaluated trials + AI call timeline */}
    {isAgent && (trials.length > 0 || requests.length > 0 || decisions.length > 0) && (
      <div className="grid gap-3 lg:grid-cols-[1.5fr_1fr]">
        {/* Live candidate trials */}
        <div className="min-w-0 rounded-lg border border-border/70 bg-background p-3">
          <div className="mb-2 flex items-center justify-between text-xs">
            <span className="font-semibold">候选因子实时验证进度（{trials.length}）</span>
            <span className="text-muted-foreground">按生成顺序 · 仅开发验证集</span>
          </div>
          {trials.length === 0 ? (
            <p className="py-3 text-xs text-muted-foreground">尚无候选完成评估，等待 WorkBuddy 生成并训练首个候选…</p>
          ) : (
            <div className="max-h-72 space-y-2 overflow-auto pr-1">
              {trials.map(t => {
                const tm = trialStatusMeta[t.status] || { label: t.status, cls: 'bg-muted text-muted-foreground' };
                const isWinner = accepted && accepted === t.candidate;
                const isBest = best && best.candidate === t.candidate;
                return <div key={t.candidate + '-' + t.round}
                  className={'rounded-md border p-2 text-xs ' + (isWinner ? 'border-emerald-500 bg-emerald-500/5' : isBest ? 'border-blue-400/70 bg-blue-500/5' : 'border-border/60')}>
                  <div className="flex flex-wrap items-center justify-between gap-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px]">R{t.round}</span>
                      <span className="font-semibold">{t.candidate}</span>
                      <span className="text-muted-foreground">{t.name}</span>
                      <span className={'rounded px-1.5 py-0.5 text-[10px] font-medium ' + tm.cls}>{tm.label}</span>
                      {t.hard_gates && (
                        <span
                          title={t.hard_gates.failed_reasons?.join('；') || '全部程序硬统计门槛已通过'}
                          className={'rounded px-1.5 py-0.5 text-[10px] font-medium ' + (
                            t.hard_gates.passed
                              ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                              : 'bg-amber-500/10 text-amber-700 dark:text-amber-300'
                          )}
                        >
                          {t.hard_gates.passed ? '硬门槛通过' : '硬门槛未过'}
                        </span>
                      )}
                      {isWinner && <span className="rounded bg-emerald-600 px-1.5 py-0.5 text-[10px] font-medium text-white">已批准</span>}
                      {t.cache_hit && <span className="inline-flex items-center gap-0.5 rounded bg-muted px-1 py-0.5 text-[10px] text-muted-foreground"><Zap size={10} />缓存</span>}
                    </div>
                    {t.quality != null && (
                      <span className="tabular-nums font-semibold">
                        RankIC {fmtSigned(t.quality)}
                        {t.paired_ic_delta != null && <span className={'ml-1.5 font-normal ' + (t.paired_ic_delta >= 0 ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400')}>
                          ({fmtSigned(t.paired_ic_delta)})
                        </span>}
                      </span>
                    )}
                  </div>
                  {t.expressions.length > 0 && (
                    <div className="mt-1 space-y-0.5">
                      {t.expressions.map((expr, i) => (
                        <code key={i} className="block break-all rounded bg-muted/60 px-1.5 py-0.5 text-[11px] text-foreground/85">{expr}</code>
                      ))}
                    </div>
                  )}
                  {(t.first_half_ic != null || t.rank_ic_days != null || t.incremental_ic != null || t.t_stat != null || t.reason) && (
                    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground tabular-nums">
                      {t.rank_ic_days != null && <span>有效日 {t.rank_ic_days}</span>}
                      {t.t_stat != null && <span>t={fmt(t.t_stat, 2)}</span>}
                      {t.incremental_ic != null && <span>正交增量 {fmtSigned(t.incremental_ic, 4)}</span>}
                      {t.cost_adj_sharpe != null && <span>扣费夏普 {fmt(t.cost_adj_sharpe, 2)}</span>}
                      {t.daily_turnover != null && <span>日换手 {(t.daily_turnover * 100).toFixed(1)}%</span>}
                      {t.roll_day_return_share != null && <span>换月占比 {(t.roll_day_return_share * 100).toFixed(0)}%</span>}
                      {t.first_half_ic != null && t.second_half_ic != null && (
                        <span>筛/确 {fmt(t.first_half_ic, 3)} / {fmt(t.second_half_ic, 3)}</span>
                      )}
                      {t.ic_decay && Object.values(t.ic_decay).some(v => v != null) && (
                        <span>
                          衰减 {(['1d', '5d', '10d', '20d'] as const)
                            .filter(k => t.ic_decay?.[k] != null)
                            .map(k => `${k}:${fmt(t.ic_decay?.[k], 3)}`)
                            .join(' ')}
                        </span>
                      )}
                      {t.reason && <span className="text-rose-600 dark:text-rose-400">原因：{t.reason}</span>}
                    </div>
                  )}
                </div>;
              })}
            </div>
          )}
        </div>

        {/* AI call timeline + supervisor decisions */}
        <div className="min-w-0 space-y-3 rounded-lg border border-border/70 bg-background p-3">
          <div>
            <div className="mb-2 flex items-center justify-between text-xs">
              <span className="font-semibold">模型调用轨迹（{requests.length}）</span>
              <span className="text-muted-foreground">强模型 / WorkBuddy</span>
            </div>
            {requests.length === 0 ? (
              <p className="text-xs text-muted-foreground">尚未发起模型调用。</p>
            ) : (
              <ol className="max-h-44 space-y-1.5 overflow-auto pr-1 text-xs">
                {requests.map((req, i) => (
                  <li key={i} className="flex items-center justify-between gap-2 rounded bg-muted/40 px-2 py-1">
                    <span className="flex min-w-0 items-center gap-1.5">
                      {req.status === 'ok' ? <CheckCircle2 size={12} className="shrink-0 text-emerald-600" />
                        : req.status === 'pending' ? <Loader2 size={12} className="shrink-0 animate-spin text-blue-600" />
                        : <AlertCircle size={12} className="shrink-0 text-rose-400" />}
                      <span className={'shrink-0 rounded px-1 py-0.5 text-[10px] font-medium ' + (req.role === 'supervisor' ? 'bg-primary/15 text-primary' : 'bg-teal-500/15 text-teal-700 dark:text-teal-300')}>
                        {req.role === 'supervisor' ? '强模型' : 'WorkBuddy'}
                      </span>
                      <span className="truncate">{req.step}</span>
                    </span>
                    <span className="shrink-0 tabular-nums text-[11px] text-muted-foreground">
                      {req.tokens.toLocaleString()} tok{req.estimated ? ' (估)' : ''}
                    </span>
                  </li>
                ))}
              </ol>
            )}
          </div>

          {decisions.length > 0 && (
            <div className="border-t border-border pt-2.5">
              <div className="mb-1.5 text-xs font-semibold">强模型审查决策</div>
              <div className="max-h-48 space-y-2 overflow-auto pr-1 text-xs">
                {decisions.map((item, idx) => (
                  <div key={item.step + idx} className="space-y-0.5 border-l-2 border-primary/50 pl-2.5">
                    <div className="font-medium">
                      {item.step}
                      {item.action && <span className="ml-1.5 rounded bg-primary/10 px-1.5 py-0.5 text-[11px] text-primary">
                        {decisionActions[item.action] || item.action} {item.candidate || ''}
                      </span>}
                    </div>
                    <p className="text-muted-foreground">{item.hypothesis || item.reason}</p>
                    {item.focus && <p className="text-[11px] text-foreground/80">下轮重点：{item.focus}</p>}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    )}
  </div>;
}
