import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import {
  Activity, ArrowRight, CalendarDays, Cpu, Database,
  FlaskConical, HardDrive, Layers, RefreshCw, Search, Sparkles,
} from 'lucide-react';
import { BrandIcon } from '@/components/layout/BrandIcon';
import type { NavSection } from '@/components/layout/Layout';
import { DataInventoryPanel } from './DataInventoryPanel';
import { ExternalFundamentalsCard } from './ExternalFundamentalsCard';
import { FactorLibrary } from './FactorLibrary';
import { MiningProgress } from './MiningProgress';
import { budgetOf, ResearchReview, ResearchSetup } from './ResearchSupervisor';
import { SupervisorTokenPanel } from './SupervisorTokenPanel';
import { WindowSlider, initialWindow, windowKey, windowProblem, inCalendar } from './WindowSlider';
import type { AgentBudget, FactorLibrarySummary, ResearchWindow, SupervisorTokenStats } from '@/services/api';
import {
  cancelFutures, fetchFuturesFactors, fetchFuturesProfile, fetchFuturesRun, fetchFuturesRuns,
  fetchFuturesTask, fetchFuturesTasks, fetchFuturesTokens, futuresFileUrl, startFutures,
} from '@/services/api';
import type { FuturesFactor, FuturesMode, FuturesProfile, FuturesRun, FuturesRunSummary, FuturesTask } from '@/services/api';

const EquityChart = lazy(() => import('./EquityChart'));

const DEFAULT_PROFILE = 'configs/futures.formal.yaml';
const PILOT_PROFILE = 'configs/futures.yaml';

const MODES: [FuturesMode, string][] = [
  ['sync', '同步至今日日线'], ['fundamentals', '同步掘金仓单'], ['akshare_fundamentals', '同步 AkShare 现货/基差/库存'],
  ['agent', 'QuantaAlpha 挖掘'], ['gm', '掘金收益回测'],
  ['research', '因子诊断'], ['prepare', '检查合约映射'], ['simulation', '本地撮合诊断'],
];
const WORDS: Record<string, string> = {
  paused: '已暂停', stopped: '未入选', running: '运行中', completed: '完成', failed: '失败', cancelled: '已取消',
  open: '开仓', close: '平仓', close_today: '平今', close_yesterday: '平昨', buy: '买', sell: '卖',
  filled: '成交', partially_filled: '部分成交', expired: '过期', rejected: '拒绝',
  cross_sectional: '横截面多空', time_series: '时间序列', calendar_spread: '跨期价差',
  day_open: '下一日盘开盘', next_open: '下一可用时段开盘',
  contracts: '合约主表', bars: '日线', sessions: '交易日历', rules: '历史规则', openings: '时段开盘', cash_settlements: '现金交割结算价',
};
const TABLES: [string, string, Record<string, string>][] = [
  ['gm_fills', '掘金成交', { created_at: '回报时间', symbol: '合约', side: '方向', position_effect: '开平', volume: '手数', price: '成交价', commission: '手续费' }],
  ['gm_orders', '掘金委托', { day: '信号日', symbol: '合约', side: '方向', action: '开平', lots: '手数' }],
  ['simulation_fills', '成交', { trade_date: '交易日', contract_id: '合约', offset: '开平', side: '方向', lots: '手数', price: '成交价', fee: '手续费', slippage: '滑点' }],
  ['simulation_orders', '订单', { trade_date: '交易日', contract_id: '合约', requested_lots: '委托', filled_lots: '成交', status: '状态', reason: '原因' }],
  ['simulation_positions', '持仓', { trade_date: '交易日', contract_id: '合约', lots: '手数', settlement_price: '结算价', margin: '保证金' }],
  ['simulation_contract_pnl', '多空贡献', { trade_date: '交易日', contract_id: '合约', long_net_pnl: '多头贡献', short_net_pnl: '空头贡献', net_pnl: '净盈亏' }],
  ['simulation_risk_events', '风控', { trade_date: '交易日', contract_id: '合约', event: '事件', detail: '明细' }],
  ['universe', '选约', { trade_date: '交易日', product_id: '品种', previous_target: '旧合约', target_contract: '目标合约', decision_reason: '原因' }],
  ['coverage', '覆盖', { trade_date: '交易日', exchange: '交易所', input_contracts: '行情合约', eligible_products: '合格品种', missing_rules: '规则缺口' }],
];
const FILES: Record<string, string> = {
  frozen_plan: '冻结方案', v1_frozen: '历史冻结方案', config: '生效配置', folds: '训练分段', simulation_orders: '订单', simulation_fills: '成交', simulation_positions: '持仓', settlement: '结算',
  simulation_equity: '权益', simulation_contract_pnl: '多空贡献', simulation_risk_events: '风控', simulation_report: '模拟报告', test_report: '封存测试',
  gm_report: '掘金报告', gm_orders: '掘金委托', gm_fills: '掘金成交', gm_equity: '掘金权益',
  native_library: 'QuantaAlpha 因子库', trajectory_pool: '演化轨迹', predictions: '预测分数',
  validation_report: '验证报告', agent_report: '候选报告', universe: '合约映射', coverage: '覆盖统计',
};

const card = 'wb-panel';
const subtle = 'inline-flex items-center justify-center gap-1.5 rounded-[11px] border border-border/80 bg-card px-3 py-1.5 text-xs font-medium text-foreground shadow-sm transition-all duration-150 hover:border-indigo-500/40 hover:bg-accent/60 hover:text-indigo-700 dark:hover:text-indigo-300 disabled:opacity-40';
const primaryBtn = 'fq-btn-primary';
const input = 'mt-1.5 block h-9 w-full rounded-[10px] border border-border/85 bg-card px-3 text-sm text-foreground placeholder:text-muted-foreground shadow-sm transition focus:border-indigo-500/60 focus:outline-none focus:ring-2 focus:ring-indigo-500/20';

type StatTone = 'neutral' | 'success' | 'warning' | 'info' | 'accent';
const TONE_TEXT: Record<StatTone, string> = {
  neutral: 'text-foreground',
  success: 'text-emerald-600 dark:text-emerald-400',
  warning: 'text-amber-600 dark:text-amber-400',
  info: 'text-sky-600 dark:text-sky-400',
  accent: 'text-indigo-600 dark:text-indigo-400',
};
const TONE_BADGE: Record<StatTone, string> = {
  neutral: 'bg-secondary text-foreground ring-1 ring-border/70',
  success: 'bg-emerald-500/12 text-emerald-600 ring-1 ring-emerald-500/20 dark:text-emerald-400',
  warning: 'bg-amber-500/12 text-amber-600 ring-1 ring-amber-500/20 dark:text-amber-400',
  info: 'bg-sky-500/12 text-sky-600 ring-1 ring-sky-500/20 dark:text-sky-400',
  accent: 'bg-indigo-500/12 text-indigo-600 ring-1 ring-indigo-500/20 dark:text-indigo-400',
};
const TONE_BAR: Record<StatTone, string> = {
  neutral: 'from-slate-400/50 to-slate-300/10',
  success: 'from-emerald-500 to-teal-400',
  warning: 'from-amber-500 to-orange-400',
  info: 'from-sky-500 to-indigo-400',
  accent: 'from-indigo-500 to-violet-500',
};

function StatCard({
  label, value, hint, icon: Icon, tone = 'neutral', hintTone,
}: {
  label: string; value: string | number; hint: string;
  icon: typeof Activity; tone?: StatTone; hintTone?: StatTone;
}) {
  return (
    <div className="fq-stat-card min-h-[92px] sm:min-h-[100px]">
      <span aria-hidden="true" className={'pointer-events-none absolute inset-x-0 top-0 h-[2.5px] bg-gradient-to-r ' + TONE_BAR[tone]} />
      <div className="flex items-start justify-between gap-2">
        <span className="truncate text-[11px] font-medium text-muted-foreground">{label}</span>
        <span className={'grid h-7 w-7 shrink-0 place-items-center rounded-[9px] ' + TONE_BADGE[tone]}>
          <Icon className="h-3.5 w-3.5" />
        </span>
      </div>
      <div className={'mt-2 text-xl font-bold tracking-[-0.03em] tabular-nums sm:text-2xl ' + TONE_TEXT[tone]}>
        {value}
      </div>
      <div className={'mt-1.5 truncate text-[11px] ' + (hintTone ? TONE_TEXT[hintTone] : 'text-muted-foreground')}>
        {hint}
      </div>
    </div>
  );
}

function PageHeader({ title, description, actions }: { title: string; description: string; actions?: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <div className="space-y-1">
        <div className="flex items-center gap-2">
          <span aria-hidden="true" className="h-5 w-1 rounded-full bg-gradient-to-b from-indigo-500 to-violet-500" />
          <h2 className="text-xl font-bold tracking-[-0.02em] text-foreground">{title}</h2>
        </div>
        <p className="pl-3 text-xs text-muted-foreground">{description}</p>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

function amount(value: unknown, percent = false) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return percent ? (value * 100).toFixed(3) + '%' : value.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
}
function display(value: unknown) {
  return typeof value === 'string' ? (WORDS[value] ?? value) : amount(value);
}
function stageName(stage: string) {
  return MODES.find(([mode]) => stage === 'futures_' + (mode === 'prepare' ? 'preparation' : mode))?.[1] ?? stage;
}
function todayIso() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}
function profileShortName(p: string) {
  return p.split(/[\\/]/).pop() || p;
}
function navigate(target: Exclude<NavSection, 'workbuddy'> | 'workbuddy') {
  window.location.hash = target;
}

type ResultProps = { run: FuturesRun; profile: string; restore?: () => void };
function ResultPanel({ run, profile, restore }: ResultProps) {
  const interval = run.manifest.research_window || run.reports.config;
  const phases = [...new Set(run.equity.map(point => point.phase))];
  const [phase, setPhase] = useState(phases.includes('test') ? 'test' : 'validation');
  const visible = TABLES.filter(([key]) => run.tables[key]);
  const [table, setTable] = useState(visible[0]?.[0] ?? '');
  const chosen = visible.find(([key]) => key === table);
  const points = run.equity.filter(point => point.phase === phase);
  const stats = run.reports.simulation_report?.[phase];
  const gm = run.reports.gm_report;
  const audit = gm?.next_open_audit;
  const agent = run.reports.agent_report;
  const rows = run.tables[table]?.rows.filter(row => !row.phase || row.phase === phase) ?? [];
  return <section className={card + ' space-y-5'}>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h3 className="text-sm font-semibold text-foreground">{stageName(run.manifest.stage)}结果</h3>
        <p className="mt-0.5 break-all font-mono text-xs text-muted-foreground">{run.manifest.run_id}</p>
      </div>
      {phases.length > 0 && (
        <div className="flex gap-1 rounded-lg bg-background p-0.5 border border-border/70">
          {phases.map(id => <button key={id} type="button"
            className={'rounded-md px-2.5 py-1 text-xs font-medium transition ' + (phase === id ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground')}
            aria-pressed={phase === id} onClick={() => setPhase(id)}>{id === 'test' ? '封存测试' : '开发验证'}</button>)}
        </div>
      )}
    </div>
    {interval?.train_end && interval.validation_end && interval.test_end &&
      <div className="wb-subcard flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs tabular-nums text-muted-foreground">
        <span className="font-medium text-foreground">生效区间</span>
        <span>训练 {interval.start_date || '首个交易日'} 至 {interval.train_end}</span>
        <span>验证截止 {interval.validation_end}</span>
        {interval.review_end && <span>旧版复核截止 {interval.review_end}</span>}
        {interval.horizon && <span className="rounded-md bg-muted px-1.5 py-0.5 font-medium text-foreground">预测 {interval.horizon} 日</span>}
        <span>{run.manifest.stage === 'futures_agent' || (interval.horizon && run.manifest.stage !== 'futures_gm') ? '预留测试截止' : '测试截止'} {interval.test_end}</span>
        {restore && <button type="button" className="ml-auto font-medium text-blue-600 hover:underline dark:text-blue-400" onClick={restore}>应用此区间并重挖</button>}
      </div>}
    {run.manifest.error && <p role="alert" className="break-all text-sm text-destructive">{run.manifest.error}</p>}
    {run.liveProgress && <MiningProgress
      compact
      runId={run.manifest.run_id}
      stage={run.manifest.stage}
      status={run.manifest.status}
      message={run.manifest.progress?.message || ''}
      live={run.liveProgress}
      supervision={run.manifest.supervision}
    />}
    {run.manifest.supervision && <ResearchReview state={run.manifest.supervision} />}
    {['paused', 'stopped'].includes(run.manifest.status) &&
      <p className="text-xs text-muted-foreground">{run.manifest.progress?.message}</p>}
    {gm && <div className="space-y-2.5 text-sm">
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          ['掘金区间收益', amount(gm.indicator.pnl_ratio, true)], ['最大回撤', amount(gm.indicator.max_drawdown, true)],
          ['成交笔数', amount(gm.fill_count)], ['拒单笔数', amount(gm.rejections)],
        ].map(([key, val]) => <div key={key} className="wb-subcard">
          <dt className="text-[11px] text-muted-foreground">{key}</dt><dd className="mt-1.5 text-lg font-semibold tracking-[-0.02em] tabular-nums text-foreground">{val}</dd>
        </div>)}
      </dl>
      <p className={audit && audit.matched === gm.fill_count && gm.fill_count && !gm.rejections ? 'text-xs text-emerald-600 dark:text-emerald-400' : 'text-xs text-amber-600 dark:text-amber-400'}>
        {audit ? '次日开盘加滑点核价相符 ' + audit.matched + ' 笔，缺少行情 ' + audit.missing + ' 笔，价格不符 ' + audit.different + ' 笔。' : '缺少核价记录。'}
        回报时间由掘金标记，日线无法还原盘中成交时刻。
      </p>
      {gm.order_audit && <p className={gm.equity_verified && gm.order_audit.unmatched_groups === 0 ? 'text-xs text-muted-foreground' : 'text-xs text-amber-600 dark:text-amber-400'}>
        委托 {gm.order_audit.requested_lots} 手，成交 {gm.order_audit.filled_lots} 手，手数不符 {gm.order_audit.unmatched_groups} 组。
        期末权益与掘金收益{gm.equity_verified ? '一致' : '不符'}。
      </p>}
    </div>}
    {run.manifest.formal_review && <div className="wb-subcard text-xs text-foreground">
      强模型终审 · <b className={run.manifest.formal_review.status === 'approved' ? 'text-emerald-600 dark:text-emerald-400' : ''}>
        {run.manifest.formal_review.status === 'approved' ? '已通过并冻结' : run.manifest.formal_review.status === 'rejected' ? '未通过' : '待终审'}
      </b>
      {run.manifest.formal_review.frozen_at && ' · ' + new Date(run.manifest.formal_review.frozen_at).toLocaleString('zh-CN')}
      {!!run.manifest.formal_review.prior_use?.length && ' · 该时段曾参与研究'}
    </div>}
    {agent && <p className="text-xs text-muted-foreground">开发集入选候选 <b className="text-foreground">{agent.selection}</b> · {agent.selection_metric} <b className="tabular-nums text-foreground">{amount(agent.trials.find(t => t.candidate === agent.selection)?.quality)}</b></p>}
    {stats && <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
      {[
        ['期末权益', amount(stats.equity_end)], ['毛收益', amount(stats.gross_return, true)],
        ['扣费净收益', amount(stats.net_return, true)], ['最大回撤', amount(stats.max_drawdown, true)],
        ['手续费', amount(stats.fees)], ['滑点成本', amount(stats.slippage)],
        ['多头净盈亏', amount(stats.long_net_pnl)], ['空头净盈亏', amount(stats.short_net_pnl)],
      ].map(([label, value]) => <div key={label} className="wb-subcard">
        <dt className="text-[11px] text-muted-foreground">{label}</dt>
        <dd className="mt-1.5 font-semibold tabular-nums text-foreground">{value}</dd>
      </div>)}
    </dl>}
    {points.length > 0 && <>
      <Suspense fallback={<div className="h-[280px] text-sm text-muted-foreground">正在加载权益曲线…</div>}>
        <EquityChart points={points} gm={Boolean(gm)} />
      </Suspense>
      <p className="text-xs text-muted-foreground">{gm ? '期末权益 ' + amount(points[points.length - 1].equity) : '期末保证金 ' + amount(points[points.length - 1].margin)} · 可用资金 {amount(points[points.length - 1].available_cash)}</p>
    </>}
    {chosen && <div className="wb-subcard space-y-3">
      <div className="flex flex-wrap gap-1.5">
        {visible.map(([key, label]) => <button type="button"
          className={'rounded-md px-2.5 py-1 text-xs font-medium transition ' + (table === key ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground hover:text-foreground')}
          key={key} onClick={() => setTable(key)}>{label}</button>)}
      </div>
      {rows.length ? <div className="max-h-72 overflow-auto"><table className="w-full text-left text-xs">
        <thead className="sticky top-0 border-b bg-background"><tr>
          {Object.entries(chosen[2]).map(([column, label]) => <th scope="col" key={column} className="whitespace-nowrap px-3 py-2 font-medium text-muted-foreground">{label}</th>)}
        </tr></thead>
        <tbody>{rows.map((row, index) => <tr key={index} className="border-b border-border/60 last:border-0 tabular-nums">
          {Object.keys(chosen[2]).map(column => <td key={column} className="whitespace-nowrap px-3 py-2">
            {column === 'trade_date' ? String(row[column] ?? '—').slice(0, 10) : display(row[column])}</td>)}
        </tr>)}</tbody>
      </table></div> : <p className="text-xs text-muted-foreground">暂无{chosen[1]}记录。</p>}
    </div>}
    <div className="flex flex-wrap gap-x-4 gap-y-2 text-xs">
      {Object.keys(run.manifest.files ?? {}).filter(key => FILES[key]).map(key =>
        <a className="text-blue-600 hover:underline dark:text-blue-400" key={key} href={futuresFileUrl(profile, run.manifest.run_id, key)}>下载{FILES[key]}</a>)}
    </div>
  </section>;
}

type PageProps = {
  section: Exclude<NavSection, 'workbuddy'>;
  onRunningChange?: (running: boolean) => void;
};

export function FuturesPage({ section, onRunningChange }: PageProps) {
  const [draft, setDraft] = useState(() => localStorage.getItem('fq-formal-profile') || DEFAULT_PROFILE);
  const [path, setPath] = useState(draft);
  const [revision, refresh] = useState(0);
  const [reload, loadAgain] = useState(0);
  const [dates, setDates] = useState<ResearchWindow>();
  const [loadedKey, setLoadedKey] = useState('');
  const [windowMessage, setWindowMessage] = useState('');
  const [profile, setProfile] = useState<FuturesProfile>();

  // Backtest sub-mode ('gm' | 'research' | 'simulation')
  const [backtestMode, setBacktestMode] = useState<'gm' | 'research' | 'simulation'>('gm');
  const [winner, setWinner] = useState('');
  const [agentMode, setAgentMode] = useState<'single' | 'semi_auto'>();
  const [budget, setBudget] = useState<AgentBudget>();
  const [resumeFrom, setResumeFrom] = useState('');
  const [direction, setDirection] = useState('');
  const [sectorScope, setSectorScope] = useState<string>('commodity');
  const [start, setStart] = useState('2017-01-01');
  const [end, setEnd] = useState(() => todayIso());

  // Runs state (both window-compatible and all historical runs)
  const [runs, setRuns] = useState<FuturesRunSummary[]>([]);
  const [allRuns, setAllRuns] = useState<FuturesRunSummary[]>([]);
  const [runScope, setRunScope] = useState<'window' | 'all'>('all');
  const [runStageFilter, setRunStageFilter] = useState<string>('all');
  const [runQuery, setRunQuery] = useState('');

  const [task, setTask] = useState<FuturesTask>();
  const [activeId, setActiveId] = useState(() => localStorage.getItem('quanta-futures-task') || '');
  const [runId, setRunId] = useState(() => localStorage.getItem('quanta-futures-run') || '');
  const [run, setRun] = useState<FuturesRun>();
  const [factors, setFactors] = useState<FuturesFactor[]>([]);
  const [factorSummary, setFactorSummary] = useState<FactorLibrarySummary>();
  const [tokenStats, setTokenStats] = useState<SupervisorTokenStats>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const onError = (err: unknown) => setError(err instanceof Error ? err.message : String(err));
  const selectRun = (id: string) => {
    setRunId(id);
    if (id) localStorage.setItem('quanta-futures-run', id);
    else localStorage.removeItem('quanta-futures-run');
  };

  useEffect(() => {
    onRunningChange?.(task?.status === 'running');
  }, [task?.status, onRunningChange]);

  useEffect(() => {
    let live = true;
    setRun(undefined);
    if (runId) {
      void fetchFuturesRun(path, runId).then(result => { if (live) setRun(result.data); })
        .catch(err => { if (live) onError(err); });
    }
    return () => { live = false; };
  }, [path, runId]);

  useEffect(() => {
    let live = true;
    setProfile(undefined);
    setDates(undefined);
    setRuns([]);
    setAllRuns([]);
    setLoadedKey('');
    setWindowMessage('');
    void fetchFuturesProfile(path).then(settings => {
      if (!live || !settings.data) return;
      setProfile(settings.data);
      if (settings.data.config.formal) {
        setStart(settings.data.config.formal.warmup_start);
      } else if (settings.data.config.start_date) {
        setStart(settings.data.config.start_date);
      }
      setEnd(todayIso());
      if (settings.data.config.data_version.startsWith('gm-daily-') && backtestMode === 'simulation') {
        setBacktestMode('gm');
      }
      setDates(initialWindow(settings.data, true));
    }).catch(err => { if (live) onError(err); });
    return () => { live = false; };
  }, [path, reload]);

  const key = windowKey(dates);
  const snapshot = profile?.configSha256;
  useEffect(() => {
    if (!snapshot) return;
    let live = true;
    const timer = window.setTimeout(() => {
      void Promise.all([fetchFuturesRuns(path, key), fetchFuturesRuns(path)]).then(([compat, total]) => {
        if (!live) return;
        setRuns(compat.data?.runs ?? []);
        setAllRuns(total.data?.runs ?? []);
        setLoadedKey(key);
      }).catch(err => { if (live) onError(err); });
    }, 180);
    return () => { live = false; window.clearTimeout(timer); };
  }, [path, key, revision, snapshot]);

  useEffect(() => {
    let live = true;
    void fetchFuturesFactors(path).then(library => {
      if (!live) return;
      setFactors(library.data?.factors ?? []);
      setFactorSummary(library.data?.summary);
    }).catch(err => { if (live) onError(err); });
    void fetchFuturesTokens(path).then(res => {
      if (live && res.data) setTokenStats(res.data);
    }).catch(() => undefined);
    return () => { live = false; };
  }, [path, revision]);

  useEffect(() => {
    if (activeId) return;
    let live = true;
    void fetchFuturesTasks().then(res => {
      if (!live) return;
      const running = res.data?.tasks?.find(item => item.status === 'running');
      if (running) {
        setTask(running);
        setActiveId(running.taskId);
        localStorage.setItem('quanta-futures-task', running.taskId);
      }
    }).catch(() => undefined);
    return () => { live = false; };
  }, [activeId]);

  useEffect(() => {
    if (!activeId) return;
    let live = true;
    let timer: number;
    async function poll() {
      try {
        const current = (await fetchFuturesTask(activeId)).data?.task;
        if (!live || !current) return;
        setTask(current);
        if (current.config?.researchWindow && current.status === 'running') setDates(current.config.researchWindow);
        if (current.status === 'running') {
          timer = window.setTimeout(poll, 900);
          return;
        }
        if (current.status === 'paused' || current.status === 'stopped') {
          selectRun(current.taskId);
          setWinner('');
          setResumeFrom(current.status === 'paused' ? current.taskId : '');
          setAgentMode('semi_auto');
        }
        if (current.status === 'completed') {
          setResumeFrom('');
          if (current.stage === 'futures_sync' && current.result?.config) {
            const next = current.result.config;
            setAgentMode(undefined); setBudget(undefined);
            setDraft(next); setPath(next); selectRun(''); setWinner(''); setResumeFrom('');
            localStorage.setItem('fq-formal-profile', next);
          } else if (current.stage === 'futures_fundamentals' || current.stage === 'futures_akshare_fundamentals') {
            loadAgain(value => value + 1);
          } else {
            selectRun(current.taskId);
            if (current.stage === 'futures_agent') { setWinner(current.taskId); }
          }
        }
        if (live) refresh(value => value + 1);
      } catch (err) {
        if (live) onError(err);
      }
      if (live) {
        localStorage.removeItem('quanta-futures-task');
        setActiveId('');
      }
    }
    void poll();
    return () => { live = false; window.clearTimeout(timer); };
  }, [activeId]);

  const config = profile?.config;
  const roles = config?.formal ? 'semi_auto' : agentMode ?? config?.agent.mode ?? 'single';
  const supervised = roles === 'semi_auto';
  const limits = budget ?? (config && budgetOf(config.agent));
  const invalidSupervisorSetup = supervised && (!profile?.supervisor?.ready || !limits ||
    Object.values(limits).some(n => !Number.isSafeInteger(n) || n < 1));
  const locked = busy || Boolean(activeId);
  const miningProblem = profile && dates ? windowProblem(profile, dates, supervised, 'agent') : '';
  const backtestProblem = profile && dates ? windowProblem(profile, dates, false, backtestMode) : '';
  const compatible = loadedKey === key ? runs : [];
  const paused = compatible.filter(item => item.can_resume);
  const replayable = compatible.filter(item => item.can_replay);

  function loadProfilePath(nextPath: string) {
    const clean = nextPath.trim() || DEFAULT_PROFILE;
    setDraft(clean);
    setPath(clean);
    loadAgain(value => value + 1);
    refresh(value => value + 1);
    setError('');
    setAgentMode(undefined); setBudget(undefined); setResumeFrom(''); setWinner('');
    if (clean !== path) { selectRun(''); setDirection(''); }
    localStorage.setItem('fq-formal-profile', clean);
  }

  function adjust(next: ResearchWindow) {
    if (!profile || locked || (!profile.config.formal && next.horizon !== undefined) || !inCalendar(profile.tradingDays, next, !!profile.config.formal)) return;
    if (winner || resumeFrom) setWindowMessage('日期已调整，原候选或续跑任务已取消选择。请重新核对任务。');
    setDates(next); setWinner(''); setResumeFrom(''); setError('');
    try { localStorage.setItem('fq-window-v2-' + profile.configSha256, JSON.stringify(next)); } catch { /* Session only */ }
  }

  function dispatch(targetMode: FuturesMode, overrideEnd?: string) {
    setBusy(true); setError(''); setWindowMessage('');
    const usesWindow = (targetMode !== 'prepare' || !!config?.formal)
      && targetMode !== 'sync' && targetMode !== 'fundamentals' && targetMode !== 'akshare_fundamentals';
    const syncEnd = overrideEnd || end || todayIso();
    void startFutures(path, targetMode, {
      ...(usesWindow ? { researchWindow: dates, profileSha256: profile?.configSha256 } : {}),
      ...(targetMode === 'sync' ? { start, end: syncEnd }
        : targetMode === 'gm' ? { winnerRun: winner || undefined }
        : targetMode === 'agent' ? {
          direction: supervised && resumeFrom ? undefined : direction.trim() || undefined,
          sectors: sectorScope === 'all' ? undefined : [sectorScope],
          agentMode: roles, resumeFrom: supervised && resumeFrom ? resumeFrom : undefined,
          agentBudget: supervised ? limits : undefined,
        } : {}),
    }).then(result => {
      if (result.data) {
        setTask(result.data.task); setActiveId(result.data.taskId);
        localStorage.setItem('quanta-futures-task', result.data.taskId);
      }
    }).catch(onError).finally(() => setBusy(false));
  }

  const archiveDates = run?.manifest.research_window ?? run?.reports.config;
  const canRestore = !locked && profile?.tradingDays && run?.manifest.data_version === config?.data_version &&
    (config?.formal || archiveDates?.horizon === undefined) && inCalendar(profile.tradingDays, archiveDates, !!config?.formal) &&
    (!config?.formal || (archiveDates.start_date >= config.start_date! &&
      archiveDates.test_end <= [config.test_end!, profile.tradingDays[profile.tradingDays.length - 1] || ''].sort()[1]));

  const filteredRuns = useMemo(() => {
    const base = runScope === 'window' ? compatible : allRuns;
    const q = runQuery.trim().toLowerCase();
    return base.filter(item => {
      if (runStageFilter !== 'all' && item.stage !== runStageFilter) return false;
      if (!q) return true;
      return item.run_id.toLowerCase().includes(q)
        || item.data_version.toLowerCase().includes(q)
        || stageName(item.stage).toLowerCase().includes(q);
    });
  }, [runScope, compatible, allRuns, runStageFilter, runQuery]);

  const profileChip = (
    <button type="button" onClick={() => navigate('data')}
      className="inline-flex items-center gap-1.5 rounded-full bg-muted px-3 py-1.5 text-xs text-muted-foreground transition hover:text-foreground">
      <HardDrive className="h-3.5 w-3.5" />
      <span className="font-mono">{profileShortName(path)}</span>
      <span className="text-[10px] opacity-70">· 切换</span>
    </button>
  );

  const sliderBlock = (problemText: string, forMining: boolean) => (
    profile ? (
      dates && inCalendar(profile.tradingDays, dates, !!profile.config.formal)
        ? <WindowSlider profile={profile} value={dates} onChange={adjust} disabled={locked} problem={problemText} mining={forMining} />
        : <p role="alert" className="w-full rounded-[14px] bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-300">
            {profile.calendarError || '至少需要三个交易日才能划分训练、验证和测试集。'} 请在「数据配置」中同步掘金日线或切换快照。
          </p>
    ) : null
  );

  const taskBanner = task && (
    <MiningProgress
      runId={task.taskId}
      stage={task.stage}
      status={task.status}
      message={task.progress.message}
      live={task.liveProgress}
      supervision={task.supervision}
      onCancel={task.status === 'running' ? () => {
        void cancelFutures(task.taskId).then(result => setTask(result.data?.task)).catch(onError);
      } : undefined}
    />
  );

  const activeTopFactors = useMemo(
    () => factors.filter(f => f.status !== 'archived').slice(0, 4),
    [factors],
  );

  return <div className="mx-auto max-w-7xl space-y-5 px-4 pb-16 sm:px-6 md:px-8">
    {error && <div role="alert" className="flex items-center justify-between gap-2 rounded-[14px] bg-red-500/10 px-4 py-3 text-xs text-red-600 dark:text-red-400">
      <span className="break-all">{error}</span>
      <button type="button" className="shrink-0 underline" onClick={() => setError('')}>关闭</button>
    </div>}

    {/* ==================== 1. 总览 ==================== */}
    {section === 'overview' && <>
      <section className="fq-hero p-5 sm:p-6">
        <div className="relative z-10 flex flex-col justify-between gap-5 lg:flex-row lg:items-center">
          <div className="flex items-start gap-4">
            <BrandIcon className="h-12 w-12 shrink-0 rounded-[14px] shadow-lg shadow-black/35 ring-1 ring-white/20 sm:h-14 sm:w-14" />
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-bold tracking-[-0.02em] text-white sm:text-xl">
                  FuturesQuant 全市场期货多因子研究台
                </h2>
                <span className="rounded-full bg-white/12 px-2.5 py-0.5 text-[11px] font-medium text-indigo-100 ring-1 ring-white/20">
                  {config?.formal ? '正式研究模式' : '短期试点模式'}
                </span>
              </div>
              <p className="max-w-2xl text-xs leading-relaxed text-slate-300">
                双模型协同把 Tokens 花在刀刃上：强模型定方向、复盘纠偏与终审，快模型翻译模板，本地 0-Token 引擎执行硬统计门槛与掘金按持有期实盘回测。
              </p>
              <div className="flex flex-wrap items-center gap-2 pt-1 text-[11px] text-slate-200/90">
                <span className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-0.5 ring-1 ring-white/15">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                  {config ? `${config.exchanges.length} 大交易所 · ${profile?.tradingDays.length.toLocaleString('zh-CN') ?? '—'} 交易日` : '加载快照中…'}
                </span>
                <span className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-0.5 ring-1 ring-white/15">
                  <span className="h-1.5 w-1.5 rounded-full bg-amber-300" />
                  {profile?.supervisor?.ready ? `强模型就绪 · ${profile.supervisor.protocol === 'agent' ? 'Antigravity' : profile.supervisor.model}` : '强模型待配置'}
                </span>
                {config && (
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-0.5 font-mono ring-1 ring-white/15">
                    {profileShortName(path)}
                  </span>
                )}
              </div>
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => navigate('mining')}
              className="inline-flex h-9 items-center gap-1.5 rounded-[11px] bg-white px-4 text-xs font-semibold text-indigo-950 shadow-md shadow-black/25 transition hover:-translate-y-0.5 hover:bg-indigo-50"
            >
              <Sparkles size={14} className="text-indigo-600" />启动双模型挖掘
            </button>
            <button
              type="button"
              onClick={() => navigate('factors')}
              className="inline-flex h-9 items-center gap-1.5 rounded-[11px] bg-white/12 px-3.5 text-xs font-medium text-white ring-1 ring-white/25 backdrop-blur transition hover:bg-white/20"
            >
              <Layers size={14} />进入因子库
            </button>
            <button
              type="button"
              onClick={() => navigate('data')}
              className="inline-flex h-9 items-center gap-1.5 rounded-[11px] bg-white/10 px-3.5 text-xs font-medium text-slate-200 ring-1 ring-white/15 transition hover:bg-white/20 hover:text-white"
            >
              <HardDrive size={14} />数据与基本面
            </button>
          </div>
        </div>
      </section>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <StatCard
          label="行情快照"
          value={profile ? profile.tradingDays.length.toLocaleString('zh-CN') : '—'}
          hint={profile?.tradingDays.length ? '截至 ' + profile.tradingDays[profile.tradingDays.length - 1] : '等待加载配置'}
          icon={CalendarDays}
          tone="accent"
        />
        <StatCard
          label="因子库独立因子"
          value={factorSummary ? factorSummary.total : factors.length}
          hint={factorSummary ? `正式 ${factorSummary.formal} · 试点 ${factorSummary.pilot}` : '自动 AST 去重'}
          icon={Layers}
          tone="success"
          hintTone={factorSummary && factorSummary.formal > 0 ? 'success' : undefined}
        />
        <StatCard
          label="历史运行记录"
          value={allRuns.length}
          hint={task ? `当前任务：${display(task.status)}` : `当前区间 ${compatible.length} 条`}
          icon={Activity}
          tone={task?.status === 'running' ? 'info' : 'neutral'}
        />
        <StatCard
          label="强模型"
          value={profile?.supervisor?.ready ? (profile.supervisor.protocol === 'agent' ? 'Antigravity' : profile.supervisor.model || '已就绪') : '未配置'}
          hint={profile?.supervisor?.ready ? (profile.supervisor.protocol === 'agent' ? '本机文件交接就绪' : '独立接口就绪') : '前往「因子挖掘」配置'}
          icon={Cpu}
          tone={profile?.supervisor?.ready ? 'warning' : 'neutral'}
          hintTone={profile?.supervisor?.ready ? 'success' : 'warning'}
        />
        <StatCard
          label="覆盖交易所"
          value={config ? config.exchanges.length : '—'}
          hint={config ? `${dates?.horizon ? `${dates.horizon} 日预测 · ` : ''}${display(config.portfolio.strategy)}` : '—'}
          icon={Database}
          tone="info"
        />
      </div>

      {task && (task.status === 'running' || task.status === 'paused') && (
        <section className={card}>
          <div className="mb-1 flex items-center justify-between">
            <h3 className="text-sm font-semibold">当前活跃任务</h3>
            <button type="button" className="text-xs text-blue-600 hover:underline dark:text-blue-400"
              onClick={() => navigate(task.stage === 'futures_agent' ? 'mining' : (task.stage === 'futures_sync' || task.stage === 'futures_fundamentals' || task.stage === 'futures_akshare_fundamentals') ? 'data' : 'backtest')}>
              进入任务页 →
            </button>
          </div>
          {taskBanner}
        </section>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <section className={card + ' flex flex-col justify-between gap-3'}>
          <div>
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-sm font-semibold">最近运行</h3>
              <button type="button" className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                onClick={() => navigate('runs')}>全部记录 <ArrowRight size={12} /></button>
            </div>
            {allRuns.length ? <div className="space-y-2">
              {allRuns.slice(0, 5).map(item => (
                <button key={item.run_id} type="button"
                  onClick={() => { selectRun(item.run_id); navigate('runs'); }}
                  className="wb-subcard flex w-full items-center justify-between gap-3 py-2.5 text-left hover:bg-accent/60">
                  <span className="flex min-w-0 items-center gap-2 truncate">
                    <span className={'h-1.5 w-1.5 shrink-0 rounded-full ' + (item.status === 'completed' ? 'bg-emerald-500' : item.status === 'paused' ? 'bg-amber-500' : item.status === 'failed' ? 'bg-red-500' : 'bg-blue-500')} />
                    <span className="text-xs font-medium text-foreground">{stageName(item.stage)}</span>
                    <span className="truncate text-[11px] text-muted-foreground">{item.data_version}</span>
                  </span>
                  <span className="shrink-0 font-mono text-[11px] text-muted-foreground">{item.run_id.slice(0, 8)} · {display(item.status)}</span>
                </button>
              ))}
            </div> : <p className="py-4 text-xs text-muted-foreground">暂无运行记录。</p>}
          </div>
        </section>

        <section className={card + ' flex flex-col justify-between gap-4'}>
          <div>
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-sm font-semibold">因子库精选</h3>
              <button type="button" className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                onClick={() => navigate('factors')}>管理因子库 <ArrowRight size={12} /></button>
            </div>
            {activeTopFactors.length ? <div className="space-y-2">
              {activeTopFactors.map(f => (
                <div key={f.canonical_id || f.factor_id} className="wb-subcard py-2.5">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="font-medium text-foreground">{f.name}
                      <span className="ml-1.5 rounded bg-muted px-1.5 py-0.5 text-[10px] font-normal text-muted-foreground">
                        {f.is_formal ? '正式' : '试点'}
                      </span>
                    </span>
                    <span className="tabular-nums text-emerald-600 dark:text-emerald-400">
                      RankIC {f.best?.mean_daily_rank_ic != null ? f.best.mean_daily_rank_ic.toFixed(4) : '—'}
                    </span>
                  </div>
                  <code className="mt-1 block truncate text-[11px] text-muted-foreground">{f.expression}</code>
                </div>
              ))}
            </div> : <p className="py-4 text-xs text-muted-foreground">暂无已入库因子。</p>}
          </div>

          <div className="grid grid-cols-3 gap-2 pt-1">
            <button type="button" onClick={() => navigate('mining')}
              className="flex items-center justify-center gap-1.5 rounded-xl bg-primary px-3 py-2.5 text-xs font-medium text-primary-foreground hover:opacity-90">
              <Sparkles size={13} />因子挖掘
            </button>
            <button type="button" onClick={() => navigate('backtest')}
              className="flex items-center justify-center gap-1.5 rounded-xl bg-background px-3 py-2.5 text-xs font-medium text-foreground hover:bg-accent">
              <FlaskConical size={13} />回测诊断
            </button>
            <button type="button" onClick={() => navigate('data')}
              className="flex items-center justify-center gap-1.5 rounded-xl bg-background px-3 py-2.5 text-xs font-medium text-foreground hover:bg-accent">
              <HardDrive size={13} />数据配置
            </button>
          </div>
        </section>
      </div>
    </>}

    {/* ==================== 2. 因子挖掘 ==================== */}
    {section === 'mining' && <>
      <PageHeader
        title="因子挖掘"
        description="强弱双模型协同挖掘全市场期货因子：强模型负责提出期货经济学假设、中期风控纠偏与终审冻结；快模型（WorkBuddy）负责批量演化量价/持仓/期限结构因子、AST 去重与 Qlib 滚动验证"
        actions={profileChip}
      />

      <section className={card + ' space-y-4'}>
        {sliderBlock(miningProblem, true)}
        {windowMessage && <p role="status" className="text-xs text-amber-600 dark:text-amber-400">{windowMessage}</p>}

        <div className="wb-subcard space-y-3">
          <div className="flex flex-wrap items-end gap-3">
            {config?.agent.provider === 'workbuddy' && (
              <label className="text-xs font-medium text-muted-foreground">研究模式
                <select className={input + ' min-w-[16.5rem] whitespace-nowrap'} value={roles} disabled={Boolean(activeId)}
                  onChange={e => { setAgentMode(e.target.value as 'single' | 'semi_auto'); setResumeFrom(''); setError(''); }}>
                  <option value="semi_auto">双模型协同 · 强模型 + WorkBuddy</option>
                  {!config.formal && <option value="single">WorkBuddy 单模型</option>}
                </select>
              </label>
            )}
            <label className="text-xs font-medium text-muted-foreground">行业品种池
              <select
                className={input + ' min-w-[15rem] whitespace-nowrap'}
                value={sectorScope}
                disabled={Boolean(activeId) || Boolean(supervised && resumeFrom)}
                onChange={e => setSectorScope(e.target.value)}
              >
                <option value="commodity">全商品池（剔除股指/国债 · 推荐）</option>
                <option value="能源化工">能源化工（~25 活跃品种 · 截面宽）</option>
                <option value="农产品">农产品（~19 活跃品种 · 季节性/压榨）</option>
                <option value="有色金属">有色金属（~12 活跃品种）</option>
                <option value="黑色系">黑色系（~10 活跃品种 · 基本面最齐）</option>
                <option value="all">全市场含金融（6 交易所）</option>
              </select>
            </label>
            {supervised && paused.length > 0 && (
              <label className="text-xs font-medium text-muted-foreground">研究进度
                <select className={input} value={resumeFrom} disabled={Boolean(activeId)} onChange={e => setResumeFrom(e.target.value)}>
                  <option value="">新建研究</option>
                  {paused.map(row => <option key={row.run_id} value={row.run_id}>续跑 {row.run_id.slice(0, 8)}</option>)}
                </select>
              </label>
            )}
            {!(supervised && resumeFrom) && (
              <label className="min-w-[14rem] flex-1 text-xs font-medium text-muted-foreground">挖掘方向
                <input className={input} value={direction} placeholder={config?.agent.direction} onChange={e => setDirection(e.target.value)} />
              </label>
            )}
            <button
              type="button"
              className={primaryBtn}
              disabled={locked || !profile || invalidSupervisorSetup || !dates || !!miningProblem || !inCalendar(profile.tradingDays, dates, !!profile.config.formal)}
              onClick={() => dispatch('agent')}
            >
              <Sparkles size={14} />{supervised && resumeFrom ? '续跑挖掘' : '启动挖掘'}
            </button>
          </div>
          {!(supervised && resumeFrom) && (
            <div className="flex flex-wrap items-center gap-1.5 pt-0.5 text-[11px]">
              <span className="font-medium text-muted-foreground">行业快捷立项：</span>
              {([
                ['全商品 · 行业中性基差与去库', 'commodity', '在全商品池中使用 GROUP_ZSCORE / GROUP_DEMEAN 做行业内标准化，挖掘现货基差率、3年库存分位与期限结构的跨板块纯 Alpha'],
                ['黑色系 · 钢厂利润与去库共振', '黑色系', '聚焦黑色系产业链，结合 $chain_margin（钢厂利润）、现货基差率 $spot_basis_rate 与库存分位 $inventory_rank_3y 挖掘供需错配与贴水修复因子'],
                ['能源化工 · 成本传导与期限结构', '能源化工', '聚焦能源化工板块，结合原油/化工加工费传导、$curve_slope、$spot_basis_chg20 与全合约持仓变化挖掘板块内相对强弱因子'],
                ['农产品 · 基差压榨与季节性库存', '农产品', '聚焦农产品板块，结合大豆压榨利润 $chain_margin、库存同比 $inventory_yoy 与期现基差率挖掘季节性去库与基差收敛因子'],
                ['有色金属 · 低库存紧缺与复权动量', '有色金属', '聚焦有色金属板块，结合库存历史分位 $inventory_rank_3y、展期贴水与复权价格 $adj_close 挖掘显性低库存逼仓与动量共振因子'],
              ] as const).map(([label, scope, prompt]) => (
                <button
                  key={label}
                  type="button"
                  disabled={Boolean(activeId)}
                  onClick={() => { setSectorScope(scope); setDirection(prompt); }}
                  className={'rounded-full border px-2.5 py-0.5 font-medium transition-all ' + (
                    sectorScope === scope && direction === prompt
                      ? 'border-primary/50 bg-primary/10 text-primary'
                      : 'border-border/80 bg-background/70 text-muted-foreground hover:border-primary/35 hover:text-foreground'
                  )}
                >
                  {label}
                </button>
              ))}
            </div>
          )}
          {config && config.agent.provider !== 'fixed' && (
            <p className="text-xs text-muted-foreground">
              执行模型：{config.agent.provider} · {config.agent.model}
              {!supervised && ` · 最多 ${config.agent.max_calls} 次模型调用，仅用开发集筛选。`}
              {config.agent.provider === 'workbuddy' && <a className="ml-2 text-blue-600 hover:underline dark:text-blue-400" href="#workbuddy">管理 WorkBuddy</a>}
            </p>
          )}
          {supervised && compatible.some(item => item.stage === 'futures_agent' && item.status === 'paused' && !item.can_resume) && (
            <p className="text-xs text-muted-foreground">部分历史暂停任务与当前代码或配置版本不匹配，仍可在「运行记录」查看。</p>
          )}
        </div>

        {supervised && profile && limits && <ResearchSetup profile={profile} configPath={path} budget={limits} onBudget={setBudget}
          locked={Boolean(activeId) || busy}
          onSave={supervisor => { setProfile({ ...profile, supervisor }); setError(''); }}
          onWorkerSaved={() => { loadAgain(value => value + 1); refresh(value => value + 1); }} />}

        {task && task.stage === 'futures_agent' && taskBanner}
        {task && task.stage === 'futures_agent' && task.status === 'completed' && (
          <div className="flex flex-wrap gap-2">
            <button type="button" className={subtle} onClick={() => { selectRun(task.taskId); navigate('runs'); }}>查看完整挖掘报告</button>
            <button type="button" className={primaryBtn} onClick={() => { setWinner(task.taskId); setBacktestMode('gm'); navigate('backtest'); }}>前往掘金封存回测</button>
          </div>
        )}
      </section>

      <SupervisorTokenPanel
        stats={tokenStats}
        profile={profile}
        onRefresh={() => refresh(v => v + 1)}
        onInspectRun={id => { selectRun(id); navigate('runs'); }}
      />
    </>}

    {/* ==================== 3. 回测诊断 ==================== */}
    {section === 'backtest' && <>
      <PageHeader
        title="回测与诊断"
        description="使用冻结方案执行掘金 MODE_BACKTEST 封存回测，或对当前配置/组合因子执行快速开发集诊断"
        actions={profileChip}
      />

      <section className={card + ' space-y-4'}>
        <div className="flex flex-wrap items-center gap-1 rounded-xl bg-background p-1 w-fit border border-border/70">
          {([
            ['gm', '掘金收益回测'],
            ['research', '因子诊断'],
            ...(!config?.data_version.startsWith('gm-daily-') ? [['simulation', '本地撮合诊断'] as const] : []),
          ] as const).map(([m, label]) => (
            <button key={m} type="button" disabled={locked}
              onClick={() => { setBacktestMode(m); setError(''); }}
              className={'rounded-lg px-3 py-1.5 text-xs font-medium transition ' + (
                backtestMode === m ? 'bg-primary text-primary-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'
              )}>
              {label}
            </button>
          ))}
        </div>

        {sliderBlock(backtestProblem, false)}
        {windowMessage && <p role="status" className="text-xs text-amber-600 dark:text-amber-400">{windowMessage}</p>}

        <div className="wb-subcard flex flex-wrap items-end justify-between gap-3">
          {backtestMode === 'gm' ? (
            <label className="min-w-[16rem] flex-1 text-xs font-medium text-muted-foreground">选择已终审冻结的回测候选
              <select disabled={locked || loadedKey !== key} aria-label="回测因子" className={input} value={winner} onChange={e => setWinner(e.target.value)}>
                <option value="">{config?.formal ? '请选择已通过强模型终审的冻结方案' : '配置文件中的固定因子'}</option>
                {replayable.map(r => <option key={r.run_id} value={r.run_id}>{r.run_id}</option>)}
              </select>
            </label>
          ) : (
            <div className="min-w-0 flex-1 space-y-1">
              <div className="text-xs font-medium text-foreground">
                {backtestMode === 'research' ? '开发集滚动训练与因子诊断（不触碰测试集）' : '本地逐日撮合与结算诊断'}
              </div>
              <p className="text-[11px] text-muted-foreground">
                当前配置：{profileShortName(path)} · 可在「因子库」中勾选多个因子点击「设为组合诊断」快速生成组合配置。
              </p>
            </div>
          )}

          <button
            type="button"
            className={primaryBtn}
            disabled={
              locked || !profile || !dates || !!backtestProblem || !inCalendar(profile.tradingDays, dates, !!profile.config.formal)
              || (backtestMode === 'gm' && !!config?.formal && !winner)
              || (backtestMode === 'gm' && !!winner && !replayable.some(r => r.run_id === winner))
            }
            onClick={() => dispatch(backtestMode)}
          >
            <FlaskConical size={14} />
            {backtestMode === 'gm' ? '启动掘金回测' : backtestMode === 'research' ? '运行因子诊断' : '运行本地撮合'}
          </button>
        </div>

        {backtestMode === 'gm' && compatible.some(item => item.stage === 'futures_agent' && item.status === 'completed' && !item.can_replay) && (
          <p className="text-xs text-muted-foreground">部分历史挖掘任务与当前版本或配置不匹配，无法用于回测，请使用当前代码重新挖掘。</p>
        )}

        {task && ['futures_gm', 'futures_research', 'futures_simulation'].includes(task.stage) && taskBanner}
      </section>
    </>}

    {/* ==================== 4. 运行记录 ==================== */}
    {section === 'runs' && <>
      <PageHeader
        title="运行记录"
        description="按阶段或时间划分检索历史任务，查看完整的挖掘回放、掘金核价审计、权益曲线与数据明细"
        actions={<>
          {profileChip}
          <button type="button" className={subtle} onClick={() => refresh(v => v + 1)}>
            <RefreshCw size={12} />刷新
          </button>
        </>}
      />

      <section className={card + ' space-y-3'}>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="relative min-w-[180px] flex-1">
            <Search size={13} className="pointer-events-none absolute left-2.5 top-2.5 text-muted-foreground" />
            <input
              value={runQuery} onChange={e => setRunQuery(e.target.value)}
              placeholder="搜索运行 ID、阶段或快照版本…"
              className="h-8 w-full rounded-lg border border-border bg-background pl-8 pr-3 text-xs text-foreground placeholder:text-muted-foreground focus:border-foreground/40 focus:outline-none"
            />
          </div>
          <div className="flex gap-0.5 rounded-lg border border-border/70 bg-background p-0.5">
            {([['all', '全部历史'], ['window', '当前区间']] as const).map(([s, label]) => (
              <button key={s} type="button" onClick={() => setRunScope(s)}
                className={'rounded-md px-2.5 py-1 font-medium ' + (runScope === s ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground')}>
                {label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap gap-0.5 rounded-lg border border-border/70 bg-background p-0.5">
            {([
              ['all', '全部阶段'], ['futures_agent', '因子挖掘'], ['futures_gm', '掘金回测'], ['futures_research', '因子诊断'],
            ] as const).map(([st, label]) => (
              <button key={st} type="button" onClick={() => setRunStageFilter(st)}
                className={'rounded-md px-2.5 py-1 font-medium ' + (runStageFilter === st ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground')}>
                {label}
              </button>
            ))}
          </div>
        </div>

        {filteredRuns.length ? <div className="max-h-64 space-y-1.5 overflow-auto pr-1">
          {filteredRuns.map(item => {
            const selected = item.run_id === runId;
            return <button key={item.run_id} type="button"
              className={'flex w-full items-center justify-between gap-3 rounded-[14px] px-3.5 py-2.5 text-left text-sm transition ' + (
                selected ? 'bg-background ring-1 ring-foreground/25 shadow-sm' : 'bg-background/70 hover:bg-background'
              )}
              aria-pressed={selected} onClick={() => selectRun(item.run_id)}>
              <span className="flex min-w-0 items-center gap-2 truncate">
                <span className={'h-1.5 w-1.5 shrink-0 rounded-full ' + (item.status === 'completed' ? 'bg-emerald-500' : item.status === 'paused' ? 'bg-amber-500' : item.status === 'failed' ? 'bg-red-500' : 'bg-blue-500')} />
                <span className="text-xs font-medium text-foreground">{stageName(item.stage)}</span>
                <span className="truncate text-xs text-muted-foreground">{item.data_version}</span>
                {item.formal_review?.status === 'approved' && (
                  <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-medium text-emerald-600 dark:text-emerald-400">已冻结</span>
                )}
              </span>
              <span className="shrink-0 font-mono text-xs text-muted-foreground">{item.run_id.slice(0, 12)} · {display(item.status)}</span>
            </button>;
          })}
        </div> : <p className="py-4 text-xs text-muted-foreground">当前筛选条件下没有运行记录。</p>}
      </section>

      {run && <ResultPanel key={run.manifest.run_id} run={run} profile={path} restore={canRestore ? () => {
        adjust(archiveDates);
        setWinner(''); setResumeFrom('');
        setWindowMessage('已应用历史区间，可以按此区间重新挖掘。');
        navigate('mining');
      } : undefined} />}
    </>}

    {/* ==================== 5. 因子库 ==================== */}
    {section === 'factors' && <>
      <PageHeader
        title="期货因子库"
        description="按 AST 去重合并因子、透出验证指标与掘金实测表现、检查换月风险与相关性，支持一键拼装多因子组合"
        actions={profileChip}
      />
      <FactorLibrary
        configPath={path}
        factors={factors}
        summary={factorSummary}
        busy={busy || task?.status === 'running'}
        onRefresh={() => refresh(v => v + 1)}
        onInspectRun={id => { selectRun(id); navigate('runs'); }}
        onUseCombo={(comboPath, targetMode, count) => {
          loadProfilePath(comboPath);
          setWindowMessage(
            targetMode === 'research'
              ? `已切换至 ${count} 个库内因子的组合配置，可直接运行「因子诊断」。`
              : `已切换至 ${count} 个库内因子的组合基准配置，新一轮挖掘将以它们作为对照基线。`,
          );
          if (targetMode === 'research') {
            setBacktestMode('research');
            navigate('backtest');
          } else {
            navigate('mining');
          }
        }}
        onError={onError}
      />
    </>}

    {/* ==================== 6. 数据与配置 ==================== */}
    {section === 'data' && <>
      <PageHeader
        title="数据与配置"
        description="从本机掘金终端同步最新全市场日线行情、校验合约映射，或切换研究配置文件与快照"
      />

      <div className="space-y-4">
        <section className={card + ' space-y-4'}>
          <div>
            <h3 className="text-sm font-semibold text-foreground">掘金日线同步与合约校验</h3>
            <p className="mt-0.5 text-[11px] text-muted-foreground">
              点击同步时将自动检测并打开本机掘金量化终端（若未开启自动登录，请在弹出窗口中登录，系统会自动等待就绪后继续同步）；正式模式请从预热期 2017-01-01 起同步
            </p>
          </div>

          <div className="wb-subcard flex flex-wrap items-end gap-3">
            <label className="min-w-[10rem] flex-1 text-xs font-medium text-muted-foreground">开始日期
              <input type="date" className={input} value={start} onChange={e => setStart(e.target.value)} />
            </label>
            <label className="min-w-[10rem] flex-1 text-xs font-medium text-muted-foreground">
              结束日期（默认今日 {todayIso()}）
              <input type="date" className={input} value={end} max={todayIso()} onChange={e => setEnd(e.target.value)} />
            </label>
            <div className="flex flex-wrap gap-2">
              <button type="button" className={primaryBtn} disabled={locked || !profile || !start || !end || start >= end}
                onClick={() => {
                  const targetEnd = todayIso();
                  setEnd(targetEnd);
                  dispatch('sync', targetEnd);
                }}>
                同步至今日日线
              </button>
              <button type="button" className={subtle + ' h-9'} disabled={locked || !profile}
                onClick={() => dispatch('fundamentals')}>
                同步掘金仓单
              </button>
              <button type="button" className={subtle + ' h-9 border-emerald-500/40 text-emerald-700 dark:text-emerald-300'} disabled={locked || !profile}
                onClick={() => dispatch('akshare_fundamentals')}>
                同步 AkShare 现货/基差/库存
              </button>
              <button type="button" className={subtle + ' h-9'} disabled={locked || !profile}
                onClick={() => dispatch('prepare')}>
                检查合约映射
              </button>
            </div>
          </div>

          {task && ['futures_sync', 'futures_fundamentals', 'futures_akshare_fundamentals', 'futures_preparation'].includes(task.stage) && taskBanner}
        </section>

        <ExternalFundamentalsCard
          configPath={path}
          revision={revision + reload}
          busy={locked}
          onImported={() => loadAgain(v => v + 1)}
        />

        <section className={card + ' space-y-4'}>
          <div>
            <h3 className="text-sm font-semibold text-foreground">研究配置文件</h3>
            <p className="mt-0.5 text-[11px] text-muted-foreground">支持正式全市场配置、短期试点配置，或因子库导出的组合配置</p>
          </div>

          <div className="flex flex-wrap gap-1.5">
            <button type="button" disabled={locked} onClick={() => loadProfilePath(DEFAULT_PROFILE)}
              className={'rounded-full px-3 py-1 text-xs font-medium transition ' + (path === DEFAULT_PROFILE ? 'bg-primary text-primary-foreground' : 'bg-background text-muted-foreground hover:text-foreground')}>
              正式配置 (futures.formal.yaml)
            </button>
            <button type="button" disabled={locked} onClick={() => loadProfilePath(PILOT_PROFILE)}
              className={'rounded-full px-3 py-1 text-xs font-medium transition ' + (path === PILOT_PROFILE ? 'bg-primary text-primary-foreground' : 'bg-background text-muted-foreground hover:text-foreground')}>
              短期试点 (futures.yaml)
            </button>
          </div>

          <div className="flex items-end gap-2">
            <label className="min-w-0 flex-1 text-xs font-medium text-muted-foreground">配置文件路径
              <input className={input + ' font-mono'} value={draft} onChange={e => setDraft(e.target.value)} />
            </label>
            <button type="button" className={primaryBtn} disabled={locked} onClick={() => loadProfilePath(draft)}>加载配置</button>
          </div>

          {config && <dl className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
            {[
              ['交易所', config.exchanges.join('、')], ['数据版本', config.data_version], ['规则版本', config.rules_version],
              ['组合策略', display(config.portfolio.strategy)], ['默认预测跨度', String(config.label_horizon_days) + ' 交易区间'],
              ['执行时段', display(config.execution_session)],
            ].map(([label, value]) => <div key={label} className="wb-subcard py-2.5">
              <dt className="text-[11px] text-muted-foreground">{label}</dt>
              <dd className="mt-1 break-words text-xs font-medium text-foreground">{value}</dd>
            </div>)}
          </dl>}
        </section>

        <DataInventoryPanel configPath={path} revision={revision + reload} />
      </div>
    </>}
  </div>;
}
