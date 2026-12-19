import { useMemo, useState } from 'react';
import { Calculator, RefreshCw } from 'lucide-react';
import type { FuturesProfile, SupervisorTokenStats } from '@/services/api';

type Props = {
  stats?: SupervisorTokenStats;
  profile?: FuturesProfile;
  onRefresh: () => void;
  onInspectRun: (runId: string) => void;
};

const numInput = 'mt-1 block h-8 w-full rounded-lg border border-border bg-background px-2.5 text-xs tabular-nums text-foreground focus:border-foreground/40 focus:outline-none focus:ring-2 focus:ring-ring/30';

function fmtInt(n: number | null | undefined) {
  return n == null ? '—' : Math.round(n).toLocaleString('zh-CN');
}

export function SupervisorTokenPanel({ stats, profile, onRefresh, onInspectRun }: Props) {
  const isLocalAgent = profile?.supervisor?.protocol === 'agent';
  const maxTokens = profile?.config.agent.supervisor_max_tokens ?? 30000;
  const summary = stats?.summary;
  const byStep = stats?.by_step ?? [];
  const netRuns = useMemo(() => (stats?.runs ?? []).filter(r => !r.superseded), [stats?.runs]);

  const observedAvg = summary?.supervisor_avg_tokens_per_run || 4500;
  const [plannedRuns, setPlannedRuns] = useState(1);
  const [perRunTokens, setPerRunTokens] = useState(observedAvg);
  const [pricePerM, setPricePerM] = useState(isLocalAgent ? 0 : 4);

  const calc = useMemo(() => {
    const single = Math.max(0, perRunTokens);
    const total = single * Math.max(1, plannedRuns);
    const cost = (total / 1_000_000) * Math.max(0, pricePerM);
    const ratio = maxTokens > 0 ? Math.min(100, Math.round((single / maxTokens) * 100)) : 0;
    const recommended = Math.max(4000, Math.ceil((single * 1.35) / 1000) * 1000);
    return { single, total, cost, ratio, recommended, tight: single > maxTokens * 0.85 };
  }, [perRunTokens, plannedRuns, pricePerM, maxTokens]);

  return (
    <section className="wb-panel space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Calculator size={15} className="text-foreground" />
          <h3 className="text-sm font-semibold text-foreground">强模型 Tokens 计算</h3>
          <span className="text-[11px] text-muted-foreground">
            {isLocalAgent
              ? `当前：${profile?.supervisor?.model || 'Antigravity'} · 本机交接（不额外计 API 费）`
              : `当前：${profile?.supervisor?.model || '独立强模型'}`}
          </span>
        </div>
        <button type="button" onClick={onRefresh}
          className="inline-flex items-center gap-1 rounded-lg border border-border bg-background px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground">
          <RefreshCw size={12} />刷新
        </button>
      </div>

      {/* Key metrics strip */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <div className="wb-subcard relative overflow-hidden py-2.5">
          <span aria-hidden="true" className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-indigo-500 to-blue-400" />
          <div className="text-[11px] text-muted-foreground">累计强模型 Tokens</div>
          <div className="mt-1 text-lg font-bold tabular-nums text-indigo-600 dark:text-indigo-400">
            {fmtInt(summary?.supervisor_total_tokens ?? 0)}
          </div>
          <div className="text-[11px] text-muted-foreground tabular-nums">
            {summary?.supervisor_total_calls ?? 0} 次调用 · {summary?.total_runs ?? 0} 任务
          </div>
        </div>

        <div className="wb-subcard relative overflow-hidden py-2.5">
          <span aria-hidden="true" className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-emerald-500 to-teal-400" />
          <div className="text-[11px] text-muted-foreground">单次挖掘实测均耗</div>
          <div className="mt-1 text-lg font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
            {fmtInt(summary?.supervisor_avg_tokens_per_run ?? 0)}
          </div>
          <div className="truncate text-[11px] text-muted-foreground tabular-nums">
            {byStep.filter(s => s.calls > 0).map(s => `${s.step.slice(0, 2)} ${fmtInt(s.avg_tokens)}`).join(' · ') || '暂无分步记录'}
          </div>
        </div>

        <div className="wb-subcard relative overflow-hidden py-2.5">
          <span aria-hidden="true" className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-violet-500 to-indigo-400" />
          <div className="text-[11px] text-muted-foreground">预计 {plannedRuns} 次任务消耗</div>
          <div className="mt-1 text-lg font-bold tabular-nums text-foreground">
            {fmtInt(calc.total)}
          </div>
          <div className="text-[11px] text-muted-foreground tabular-nums">
            预算占比 {calc.ratio}% · 建议上限 {fmtInt(calc.recommended)}
          </div>
        </div>

        <div className="wb-subcard relative overflow-hidden py-2.5">
          <span aria-hidden="true" className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-amber-500 to-orange-400" />
          <div className="text-[11px] text-muted-foreground">预计费用</div>
          <div className="mt-1 text-lg font-bold tabular-nums text-amber-600 dark:text-amber-400">
            {pricePerM === 0 ? '¥0.00' : `¥${calc.cost.toFixed(4)}`}
          </div>
          <div className="text-[11px] text-muted-foreground">
            {pricePerM === 0 ? '本机免费交接' : `按 ¥${pricePerM} / 1M Token`}
          </div>
        </div>
      </div>

      {/* Compact inline calculator */}
      <div className="wb-subcard space-y-2.5">
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-[1fr_1fr_1fr_auto] sm:items-end">
          <label className="text-[11px] font-medium text-muted-foreground">单次任务 Tokens
            <input type="number" min={0} step={500} className={numInput} value={perRunTokens}
              onChange={e => setPerRunTokens(Math.max(0, Number(e.target.value) || 0))} />
          </label>
          <label className="text-[11px] font-medium text-muted-foreground">计划任务数
            <input type="number" min={1} max={100} step={1} className={numInput} value={plannedRuns}
              onChange={e => setPlannedRuns(Math.max(1, Number(e.target.value) || 1))} />
          </label>
          <label className="text-[11px] font-medium text-muted-foreground">综合单价 (¥ / 1M)
            <input type="number" min={0} step={0.5} className={numInput} value={pricePerM}
              onChange={e => setPricePerM(Math.max(0, Number(e.target.value) || 0))} />
          </label>
          <div className="col-span-2 flex flex-wrap gap-1.5 sm:col-span-1">
            <button type="button" onClick={() => setPerRunTokens(observedAvg)}
              className="h-8 rounded-lg bg-muted px-2.5 text-xs font-medium text-foreground hover:bg-accent">
              用实测均值
            </button>
            <button type="button" onClick={() => setPricePerM(0)}
              className="h-8 rounded-lg bg-muted px-2.5 text-xs text-muted-foreground hover:text-foreground">
              免费 (0)
            </button>
            <button type="button" onClick={() => setPricePerM(4)}
              className="h-8 rounded-lg bg-muted px-2.5 text-xs text-muted-foreground hover:text-foreground">
              ¥4/M
            </button>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <div className="h-2 flex-1 overflow-hidden rounded-full bg-secondary">
            <div className={'h-full rounded-full transition-all duration-300 ' + (calc.tight ? 'bg-gradient-to-r from-amber-500 to-rose-500' : 'bg-gradient-to-r from-indigo-500 via-sky-500 to-emerald-500')}
              style={{ width: `${Math.min(100, Math.max(3, calc.ratio))}%` }} />
          </div>
          <span className={'shrink-0 text-[11px] tabular-nums ' + (calc.tight ? 'text-amber-600 dark:text-amber-400' : 'text-muted-foreground')}>
            {fmtInt(calc.single)} / {fmtInt(maxTokens)} 上限
          </span>
        </div>

        {netRuns.length > 0 && (
          <details className="pt-1 text-xs">
            <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
              查看最近 {Math.min(6, netRuns.length)} 次强模型实测明细
            </summary>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full whitespace-nowrap text-left text-xs">
                <thead>
                  <tr className="border-b border-border text-muted-foreground">
                    <th className="py-1.5 pr-3 font-medium">运行 ID</th>
                    <th className="py-1.5 pr-3 font-medium">强模型</th>
                    <th className="py-1.5 pr-3 font-medium">立项 / 中期 / 终审</th>
                    <th className="py-1.5 font-medium">合计</th>
                  </tr>
                </thead>
                <tbody>
                  {netRuns.slice(0, 6).map(r => (
                    <tr key={r.run_id} className="border-b border-border/60 last:border-0 tabular-nums">
                      <td className="py-1.5 pr-3 font-mono">
                        <button type="button" className="text-blue-600 hover:underline dark:text-blue-400" onClick={() => onInspectRun(r.run_id)}>
                          {r.run_id.slice(0, 12)}
                        </button>
                      </td>
                      <td className="py-1.5 pr-3 font-mono text-muted-foreground">{r.model}</td>
                      <td className="py-1.5 pr-3 text-muted-foreground">
                        {fmtInt(r.step_tokens['立项'] ?? 0)} / {fmtInt(r.step_tokens['中期审查'] ?? 0)} / {fmtInt(r.step_tokens['最终审查'] ?? 0)}
                      </td>
                      <td className="py-1.5 font-medium text-foreground">{fmtInt(r.supervisor_tokens)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </div>
    </section>
  );
}
