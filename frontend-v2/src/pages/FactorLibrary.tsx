import { useMemo, useState } from 'react';
import {
  AlertTriangle, Archive, ArchiveRestore, Check, ChevronDown, ChevronLeft, ChevronRight,
  Copy, FlaskConical, Layers, RefreshCw, Search, ShieldCheck, Sparkles, Trash2,
} from 'lucide-react';
import { createFactorCombo, deleteFuturesFactor, syncFactorGmValidation, updateFactorStatus } from '@/services/api';
import type { FactorLibrarySummary, FuturesFactor } from '@/services/api';

type Props = {
  configPath: string;
  factors: FuturesFactor[];
  summary?: FactorLibrarySummary;
  busy?: boolean;
  onRefresh: () => void;
  onInspectRun: (runId: string) => void;
  onUseCombo: (comboConfigPath: string, targetMode: 'research' | 'agent', factorCount: number) => void;
  onError: (err: unknown) => void;
};

type ScopeFilter = 'active' | 'formal' | 'pilot' | 'gm' | 'archived' | 'all';
type SortKey = 'rank_ic' | 'delta' | 'days' | 'latest';

const stageMeta: Record<string, { label: string; cls: string }> = {
  gm_verified: { label: '掘金核价通过', cls: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400' },
  gm_tested: { label: '掘金已回测', cls: 'bg-teal-500/10 text-teal-600 dark:text-teal-400' },
  formal_frozen: { label: '正式冻结', cls: 'bg-blue-500/10 text-blue-600 dark:text-blue-400' },
  formal_candidate: { label: '正式验证', cls: 'bg-violet-500/10 text-violet-600 dark:text-violet-400' },
  pilot: { label: '试点', cls: 'bg-muted text-muted-foreground' },
  archived: { label: '已归档', cls: 'bg-muted text-muted-foreground' },
};

const rollMeta: Record<string, { label: string; cls: string }> = {
  low: { label: '换月低风险', cls: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400' },
  medium: { label: '换月中风险', cls: 'bg-amber-500/10 text-amber-600 dark:text-amber-400' },
  high: { label: '换月跳变风险', cls: 'bg-red-500/10 text-red-600 dark:text-red-400' },
};

const fmt = (v: number | null | undefined, digits = 4) => v == null ? '—' : v.toFixed(digits);
const fmtSigned = (v: number | null | undefined, digits = 4) =>
  v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(digits);
const fmtPct = (v: number | null | undefined) =>
  v == null ? '—' : (v > 0 ? '+' : '') + (v * 100).toFixed(2) + '%';

const PAGE_SIZE = 10;

function buildPageNumbers(current: number, total: number): (number | 'ellipsis')[] {
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
  const pages: (number | 'ellipsis')[] = [1];
  if (current > 3) pages.push('ellipsis');
  const start = Math.max(2, current - 1);
  const end = Math.min(total - 1, current + 1);
  for (let p = start; p <= end; p++) pages.push(p);
  if (current < total - 2) pages.push('ellipsis');
  pages.push(total);
  return pages;
}

export function FactorLibrary({
  configPath, factors, summary, busy, onRefresh, onInspectRun, onUseCombo, onError,
}: Props) {
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState<ScopeFilter>('active');
  const [category, setCategory] = useState('all');
  const [sortBy, setSortBy] = useState<SortKey>('rank_ic');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string[]>([]);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [working, setWorking] = useState(false);
  const [syncingId, setSyncingId] = useState('');
  const [copiedYaml, setCopiedYaml] = useState('');
  const [statusMessage, setStatusMessage] = useState('');

  const allCategories = useMemo(() => {
    const set = new Set<string>();
    for (const f of factors) (f.categories || []).forEach(c => set.add(c));
    return Array.from(set);
  }, [factors]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = factors.filter(f => {
      const archived = f.status === 'archived';
      if (scope === 'active' && archived) return false;
      if (scope === 'archived' && !archived) return false;
      if (scope === 'formal' && (archived || !f.is_formal)) return false;
      if (scope === 'pilot' && (archived || f.is_formal)) return false;
      if (scope === 'gm' && (archived || !(f.gm_runs && f.gm_runs.length))) return false;
      if (category !== 'all' && !(f.categories || []).includes(category)) return false;
      if (!q) return true;
      return f.name.toLowerCase().includes(q)
        || f.expression.toLowerCase().includes(q)
        || (f.aliases || []).some(a => a.toLowerCase().includes(q))
        || (f.categories || []).some(c => c.toLowerCase().includes(q))
        || (f.records || []).some(r => r.run_id.toLowerCase().includes(q));
    });
    const num = (v: number | null | undefined) => v == null ? -999 : v;
    return list.slice().sort((a, b) => {
      const ba = a.best, bb = b.best;
      if (sortBy === 'delta') return num(bb?.paired_ic_delta) - num(ba?.paired_ic_delta);
      if (sortBy === 'days') return (bb?.rank_ic_days ?? -1) - (ba?.rank_ic_days ?? -1);
      if (sortBy === 'latest') return (bb?.finished_at || '').localeCompare(ba?.finished_at || '');
      return num(bb?.mean_daily_rank_ic) - num(ba?.mean_daily_rank_ic);
    });
  }, [factors, query, scope, category, sortBy]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const startIdx = (currentPage - 1) * PAGE_SIZE;
  const pagedFactors = useMemo(
    () => filtered.slice(startIdx, startIdx + PAGE_SIZE),
    [filtered, startIdx],
  );
  const pageNumbers = useMemo(
    () => buildPageNumbers(currentPage, totalPages),
    [currentPage, totalPages],
  );

  const byId = useMemo(() => new Map(factors.map(f => [f.canonical_id || f.factor_id, f])), [factors]);
  const validSelected = selected.filter(id => byId.has(id));

  const selectedRedundancy = useMemo(() => {
    const picked = new Set(validSelected);
    const pairs: string[] = [];
    const seen = new Set<string>();
    for (const id of validSelected) {
      const f = byId.get(id);
      for (const c of f?.correlations || []) {
        if (!picked.has(c.canonical_id) || c.abs_corr < 0.7) continue;
        const pairKey = [id, c.canonical_id].sort().join('|');
        if (!seen.has(pairKey)) {
          seen.add(pairKey);
          pairs.push(`${f?.name} ↔ ${c.name} (${c.corr.toFixed(2)})`);
        }
      }
    }
    return pairs;
  }, [validSelected, byId]);

  const toggleSelect = (id: string) =>
    setSelected(cur => cur.includes(id) ? cur.filter(x => x !== id) : [...cur, id]);

  async function handleArchive(factor: FuturesFactor) {
    const cid = factor.canonical_id || factor.factor_id;
    const next = factor.status === 'archived' ? 'active' : 'archived';
    setWorking(true); setStatusMessage('');
    try {
      await updateFactorStatus(configPath, cid, next);
      setStatusMessage(next === 'archived' ? `已归档 ${factor.name}` : `已恢复 ${factor.name}`);
      onRefresh();
    } catch (err) {
      onError(err);
    } finally {
      setWorking(false);
    }
  }

  async function handleDelete(factor: FuturesFactor) {
    const cid = factor.canonical_id || factor.factor_id;
    if (!window.confirm(`确定永久删除因子「${factor.name}」及其所有合并的评估记录吗？`)) return;
    setWorking(true); setStatusMessage('');
    try {
      await deleteFuturesFactor(configPath, cid);
      setSelected(cur => cur.filter(x => x !== cid));
      setStatusMessage(`已删除 ${factor.name}`);
      onRefresh();
    } catch (err) {
      onError(err);
    } finally {
      setWorking(false);
    }
  }

  async function handleSyncGmValidation(factor: FuturesFactor) {
    const cid = factor.canonical_id || factor.factor_id;
    const runId = factor.best?.run_id || factor.records?.[0]?.run_id;
    if (!runId) return;
    setSyncingId(cid); setStatusMessage('');
    try {
      const res = await syncFactorGmValidation(configPath, {
        runId,
        candidate: factor.best?.candidate || undefined,
        factorName: factor.name,
        expression: factor.expression,
      });
      const r = res.data;
      setStatusMessage(
        `已同步因子「${factor.name}」验证期完整回测至掘金「${r?.strategy_name || '因子挖掘回测'}」（区间 ${r?.start || '—'} ~ ${r?.end || '—'}，净收益 ${fmtPct(r?.pnl_ratio)}，夏普 ${fmt(r?.sharpe_ratio, 2)}）`,
      );
      onRefresh();
    } catch (err) {
      onError(err);
    } finally {
      setSyncingId('');
    }
  }

  async function handleCopyYaml() {
    if (!validSelected.length) return;
    setWorking(true); setStatusMessage('');
    try {
      const res = await createFactorCombo(configPath, validSelected, 'export');
      const snippet = res.data?.yamlSnippet || '';
      setCopiedYaml(snippet);
      if (snippet && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(snippet).catch(() => undefined);
      }
      setStatusMessage(`已生成 ${validSelected.length} 个因子的 YAML 片段并尝试复制到剪贴板。`);
    } catch (err) {
      onError(err);
    } finally {
      setWorking(false);
    }
  }

  async function handleCombo(targetMode: 'research' | 'agent') {
    if (!validSelected.length) return;
    setWorking(true); setStatusMessage('');
    try {
      const res = await createFactorCombo(configPath, validSelected, targetMode === 'research' ? 'diag' : 'base');
      if (res.data) {
        onUseCombo(res.data.configPath, targetMode, res.data.factorCount);
        setStatusMessage(
          targetMode === 'research'
            ? `已载入 ${res.data.factorCount} 个因子的组合配置，可直接运行研究诊断。`
            : `已将 ${res.data.factorCount} 个因子设为新一轮挖掘的基准对照池。`,
        );
      }
    } catch (err) {
      onError(err);
    } finally {
      setWorking(false);
    }
  }

  const scopes: [ScopeFilter, string][] = [
    ['active', '活跃'], ['formal', '正式'], ['pilot', '试点'], ['gm', '掘金已测'], ['archived', '已归档'], ['all', '全部'],
  ];

  return <section id="factors" className="wb-panel scroll-mt-20">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Layers size={15} />期货因子库
        </h3>
        <p className="mt-0.5 text-[11px] text-muted-foreground">
          自动按 AST 标准化表达式合并重复项，展示开发集验证指标、换月风险、库内相关性及关联的掘金封存回测。
        </p>
      </div>
      {summary && <div className="flex flex-wrap gap-1.5 text-[11px]">
        <span className="rounded-full bg-background px-2.5 py-1 text-foreground">独立因子 <b>{summary.total}</b></span>
        {summary.merged_duplicates > 0 && <span className="rounded-full bg-background px-2.5 py-1 text-muted-foreground">已合并重复 {summary.merged_duplicates}</span>}
        <span className="rounded-full bg-background px-2.5 py-1 text-blue-600 dark:text-blue-400">正式 {summary.formal}</span>
        <span className="rounded-full bg-background px-2.5 py-1 text-muted-foreground">试点 {summary.pilot}</span>
        {!!summary.gm_tested && <span className="rounded-full bg-background px-2.5 py-1 text-emerald-600 dark:text-emerald-400">掘金封存已测 {summary.gm_tested}</span>}
        {!!summary.gm_val_synced && <span className="rounded-full bg-background px-2.5 py-1 text-sky-600 dark:text-sky-400">掘金验证已同步 {summary.gm_val_synced}</span>}
        {summary.high_roll_risk > 0 && <span className="rounded-full bg-background px-2.5 py-1 text-red-600 dark:text-red-400">换月高风险 {summary.high_roll_risk}</span>}
        {summary.redundant > 0 && <span className="rounded-full bg-background px-2.5 py-1 text-amber-600 dark:text-amber-400">高相关 {summary.redundant}</span>}
      </div>}
    </div>

    <div className="mt-4 flex flex-wrap items-center gap-2 text-xs">
      <div className="relative min-w-[200px] flex-1">
        <Search size={13} className="pointer-events-none absolute left-2.5 top-2.5 text-muted-foreground" />
        <input
          value={query} onChange={e => { setQuery(e.target.value); setPage(1); }}
          placeholder="搜索因子名、表达式、类别或运行 ID…"
          className="h-8 w-full rounded-lg border border-border bg-background pl-8 pr-3 text-xs text-foreground placeholder:text-muted-foreground focus:border-foreground/40 focus:outline-none focus:ring-2 focus:ring-ring/30"
        />
      </div>
      <div className="flex flex-wrap gap-0.5 rounded-lg border border-border/80 bg-muted/60 p-0.5">
        {scopes.map(([k, label]) => <button key={k} type="button" onClick={() => { setScope(k); setPage(1); }}
          className={'rounded-md px-2.5 py-1 font-medium transition-all ' + (scope === k
            ? 'bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-sm'
            : 'text-foreground/75 hover:bg-background/80 hover:text-foreground')}>
          {label}
        </button>)}
      </div>
      <select value={category} onChange={e => { setCategory(e.target.value); setPage(1); }}
        className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs text-foreground">
        <option value="all">全部逻辑维度</option>
        {allCategories.map(c => <option key={c} value={c}>{c}</option>)}
      </select>
      <select value={sortBy} onChange={e => { setSortBy(e.target.value as SortKey); setPage(1); }}
        className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs text-foreground">
        <option value="rank_ic">按 RankIC 排序</option>
        <option value="delta">按较基准增量排序</option>
        <option value="days">按有效验证天数排序</option>
        <option value="latest">按最新验证时间排序</option>
      </select>
    </div>

    {validSelected.length > 0 && <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/30 bg-primary/5 px-3 py-2 text-xs">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-primary">已勾选 {validSelected.length} 个因子</span>
          <button type="button" className="text-muted-foreground hover:underline" onClick={() => setSelected([])}>清空</button>
        </div>
        {selectedRedundancy.length > 0 && <p className="flex items-center gap-1 text-amber-700 dark:text-amber-300">
          <AlertTriangle size={12} />所选因子存在高相关性（|ρ| ≥ 0.7）：{selectedRedundancy.join('；')}
        </p>}
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={working || busy} onClick={handleCopyYaml}
          className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2.5 py-1.5 font-medium hover:bg-muted disabled:opacity-50">
          <Copy size={12} />复制 YAML
        </button>
        <button type="button" disabled={working || busy} onClick={() => handleCombo('research')}
          className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2.5 py-1.5 font-medium text-foreground hover:bg-accent disabled:opacity-50">
          <FlaskConical size={12} />设为组合诊断
        </button>
        <button type="button" disabled={working || busy} onClick={() => handleCombo('agent')}
          className="inline-flex items-center gap-1 rounded-md bg-primary px-2.5 py-1.5 font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50">
          <Sparkles size={12} />设为新挖掘基准
        </button>
      </div>
    </div>}

    {statusMessage && <p role="status" className="mt-2 flex items-center gap-1 text-xs text-primary">
      <Check size={13} />{statusMessage}
    </p>}

    {copiedYaml && <div className="mt-2 rounded-lg border border-border bg-muted/40 p-2.5 text-xs">
      <div className="mb-1 flex items-center justify-between text-muted-foreground">
        <span>导出的 YAML 因子配置片段</span>
        <button type="button" className="hover:underline" onClick={() => setCopiedYaml('')}>收起</button>
      </div>
      <pre className="overflow-x-auto whitespace-pre-wrap font-mono text-[11px]">{copiedYaml}</pre>
    </div>}

    <div className="mt-4 space-y-2.5">
      {!filtered.length && <p className="py-4 text-sm text-muted-foreground">
        {factors.length ? '当前筛选条件下没有匹配的期货因子。' : '暂无已归档的期货因子。'}
      </p>}
      {pagedFactors.map(factor => {
        const cid = factor.canonical_id || factor.factor_id;
        const isChecked = validSelected.includes(cid);
        const isOpen = !!expanded[cid];
        const stage = stageMeta[factor.stage || 'pilot'] || stageMeta.pilot;
        const roll = factor.roll_risk ? rollMeta[factor.roll_risk.level] : undefined;
        const best = factor.best;
        const topGm = factor.gm_runs?.[0];
        const topGmVal = factor.gm_validation_runs?.[0];
        const isSyncing = syncingId === cid;
        const accentBorder = factor.status === 'archived'
          ? 'border-l-slate-300 dark:border-l-slate-700'
          : topGm?.execution_verified
            ? 'border-l-emerald-500'
            : topGmVal
              ? ((topGmVal.pnl_ratio ?? 0) >= 0 ? 'border-l-emerald-500' : 'border-l-sky-500')
              : factor.formal_approved
                ? 'border-l-indigo-500'
                : 'border-l-slate-400/70';

        return <div key={cid} className={'rounded-[15px] border border-border/75 border-l-[3.5px] p-3.5 text-sm transition-all duration-200 ' + accentBorder + ' ' + (factor.status === 'archived' ? 'bg-card/55 opacity-65' : isChecked ? 'bg-card ring-1 ring-indigo-500/40 shadow-md shadow-indigo-500/10' : 'bg-card/95 shadow-sm hover:-translate-y-[1px] hover:border-indigo-500/35 hover:shadow-md')}>
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="flex min-w-0 flex-1 items-start gap-2.5">
              <input type="checkbox" checked={isChecked} onChange={() => toggleSelect(cid)}
                aria-label={`选择因子 ${factor.name}`} className="mt-1 h-4 w-4 rounded border-border" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-semibold">{factor.name}</span>
                  <span className={'rounded px-1.5 py-0.5 text-[11px] font-medium ' + stage.cls}>{stage.label}</span>
                  {(factor.categories || []).map(cat => (
                    <span key={cat} className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">{cat}</span>
                  ))}
                  {roll && <span title={factor.roll_risk?.reason} className={'rounded px-1.5 py-0.5 text-[11px] ' + roll.cls}>
                    {roll.label}
                  </span>}
                  {factor.redundant && factor.most_correlated_with && <span
                    title={`与库内因子 ${factor.most_correlated_with} 的截面秩相关系数为 ${fmt(factor.max_corr, 3)}`}
                    className="inline-flex items-center gap-0.5 rounded bg-amber-500/15 px-1.5 py-0.5 text-[11px] text-amber-800 dark:text-amber-300">
                    <AlertTriangle size={11} />与 {factor.most_correlated_with} 相关 {fmt(factor.max_corr, 2)}
                  </span>}
                  {!!factor.duplicate_count && <span className="text-[11px] text-muted-foreground">
                    (已合并 {factor.duplicate_count + 1} 份相同表达式)
                  </span>}
                </div>
                <code className="mt-1 block break-all rounded bg-muted/60 px-2 py-1 text-xs text-foreground/90">
                  {factor.expression}
                </code>
                <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground tabular-nums">
                  <span>开发 RankIC <b className="text-foreground">{fmt(best?.mean_daily_rank_ic)}</b></span>
                  <span>ICIR <b className="text-foreground">{fmt(best?.daily_rank_icir, 3)}</b></span>
                  {best?.paired_ic_delta != null && (
                    <span>较基准增量 <b className={best.paired_ic_delta >= 0 ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400'}>{fmtSigned(best.paired_ic_delta)}</b></span>
                  )}
                  {(best?.first_half_ic != null || best?.second_half_ic != null) && (
                    <span>前后半段 <b className="text-foreground">{fmt(best?.first_half_ic, 3)} / {fmt(best?.second_half_ic, 3)}</b></span>
                  )}
                  <span>有效日 <b className="text-foreground">{best?.rank_ic_days ?? '—'}</b>{best?.short_sample ? '（短样本）' : ''}</span>
                  {factor.max_corr != null && factor.most_correlated_with && (
                    <span>库内最高相关 <b className="text-foreground">{fmt(factor.max_corr, 2)}</b> ({factor.most_correlated_with})</span>
                  )}
                  <span>评估 {factor.evaluations} 次</span>
                </div>
                {topGm && <div className="mt-1.5 inline-flex flex-wrap items-center gap-2 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-1 text-xs text-emerald-800 dark:text-emerald-200">
                  <ShieldCheck size={13} />
                  <span>封存掘金回测净收益 <b>{fmtPct(topGm.net_return)}</b></span>
                  <span>{topGm.execution_verified ? '核价通过' : '待核对'}</span>
                  <button type="button" className="underline" onClick={() => onInspectRun(topGm.run_id)}>
                    查看掘金记录
                  </button>
                </div>}
                {topGmVal && <div className={'mt-1.5 inline-flex flex-wrap items-center gap-2 rounded-lg border px-2.5 py-1 text-xs tabular-nums ' + ((topGmVal.pnl_ratio ?? 0) >= 0 ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-800 dark:text-emerald-200' : 'border-sky-500/30 bg-sky-500/10 text-sky-800 dark:text-sky-200')}>
                  <ShieldCheck size={13} />
                  <span className="font-medium">掘金验证回测（{topGmVal.strategy_name || '因子挖掘回测'}）</span>
                  <span>净收益 <b className={(topGmVal.pnl_ratio ?? 0) >= 0 ? 'text-emerald-600 dark:text-emerald-300' : 'text-rose-600 dark:text-rose-300'}>{fmtPct(topGmVal.pnl_ratio)}</b></span>
                  {topGmVal.pnl_ratio_annual != null && <span>年化 <b>{fmtPct(topGmVal.pnl_ratio_annual)}</b></span>}
                  {topGmVal.sharpe_ratio != null && <span>夏普 <b>{fmt(topGmVal.sharpe_ratio, 2)}</b></span>}
                  {topGmVal.max_drawdown != null && <span>回撤 <b>{fmtPct(-Math.abs(topGmVal.max_drawdown))}</b></span>}
                  {topGmVal.rebalance_every != null && <span className="rounded bg-background/70 px-1.5 py-0.5 text-[11px]">每 {topGmVal.rebalance_every} 日调仓</span>}
                  {topGmVal.fill_count != null && <span>{topGmVal.fill_count} 笔成交</span>}
                  {topGmVal.start && topGmVal.end && <span className="opacity-75">{topGmVal.start} ~ {topGmVal.end}</span>}
                </div>}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1 text-xs">
              {best?.run_id && <button type="button" disabled={working || busy || !!syncingId}
                onClick={() => handleSyncGmValidation(factor)}
                title="将该因子的验证期完整回测同步到掘金量化「因子挖掘回测」策略下"
                className="inline-flex items-center gap-1 rounded-md border border-sky-500/40 bg-sky-500/5 px-2 py-1 font-medium text-sky-700 hover:bg-sky-500/15 disabled:opacity-50 dark:text-sky-300">
                <RefreshCw size={12} className={isSyncing ? 'animate-spin' : ''} />
                {isSyncing ? '同步中…' : topGmVal ? '重同步掘金' : '同步掘金回测'}
              </button>}
              <button type="button" onClick={() => setExpanded(e => ({ ...e, [cid]: !isOpen }))}
                className="inline-flex items-center gap-0.5 rounded-md border border-border px-2 py-1 text-muted-foreground hover:bg-muted hover:text-foreground">
                {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}详情
              </button>
              <button type="button" disabled={working} onClick={() => handleArchive(factor)}
                title={factor.status === 'archived' ? '恢复到活跃库' : '归档此因子'}
                className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50">
                {factor.status === 'archived' ? <ArchiveRestore size={13} /> : <Archive size={13} />}
              </button>
              <button type="button" disabled={working} onClick={() => handleDelete(factor)}
                title="永久删除此因子"
                className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-muted-foreground hover:border-rose-400 hover:text-rose-600 disabled:opacity-50">
                <Trash2 size={13} />
              </button>
            </div>
          </div>

          {isOpen && <div className="mt-3 space-y-2.5 border-t border-border pt-3 text-xs">
            {factor.roll_risk && <p className="text-muted-foreground">
              <b>换月体检：</b>{factor.roll_risk.reason}
            </p>}
            {!!factor.correlations?.length && <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-medium text-muted-foreground">库内相关性（秩相关）：</span>
              {factor.correlations.map(c => (
                <span key={c.canonical_id} className={'rounded px-1.5 py-0.5 tabular-nums ' + (c.abs_corr >= 0.7 ? 'bg-amber-500/15 text-amber-800 dark:text-amber-300' : 'bg-muted text-muted-foreground')}>
                  {c.name}: {fmtSigned(c.corr, 3)}
                </span>
              ))}
            </div>}
            {!!factor.records?.length && <div className="overflow-x-auto">
              <table className="w-full whitespace-nowrap text-left text-xs">
                <thead>
                  <tr className="text-muted-foreground">
                    <th className="p-1.5">运行记录</th>
                    <th className="p-1.5">类型</th>
                    <th className="p-1.5">快照 / 验证截止</th>
                    <th className="p-1.5">RankIC</th>
                    <th className="p-1.5">ICIR</th>
                    <th className="p-1.5">较基准增量</th>
                    <th className="p-1.5">有效日</th>
                  </tr>
                </thead>
                <tbody>
                  {factor.records.map(r => (
                    <tr key={r.run_id} className="border-t border-border/60 tabular-nums">
                      <td className="p-1.5">
                        <button type="button" className="text-primary hover:underline" onClick={() => onInspectRun(r.run_id)}>
                          {r.run_id}
                        </button>
                      </td>
                      <td className="p-1.5">{r.formal_approved ? '正式冻结' : r.is_formal ? '正式' : '试点'}</td>
                      <td className="p-1.5 text-muted-foreground">{r.data_version || '—'} · {r.validation_end || '—'}</td>
                      <td className="p-1.5">{fmt(r.mean_daily_rank_ic)}</td>
                      <td className="p-1.5">{fmt(r.daily_rank_icir, 3)}</td>
                      <td className="p-1.5">{fmtSigned(r.paired_ic_delta)}</td>
                      <td className="p-1.5">{r.rank_ic_days ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>}
          </div>}
        </div>;
      })}
    </div>

    {filtered.length > 0 && (
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-border/70 pt-3 text-xs">
        <span className="text-muted-foreground tabular-nums">
          显示第 <b className="text-foreground">{startIdx + 1}</b>–<b className="text-foreground">{Math.min(startIdx + PAGE_SIZE, filtered.length)}</b> 个，共 <b className="text-foreground">{filtered.length}</b> 个因子（每页 {PAGE_SIZE} 个）
        </span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={currentPage <= 1}
            onClick={() => setPage(Math.max(1, currentPage - 1))}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-border/80 bg-background px-2.5 font-medium text-foreground transition hover:bg-accent disabled:pointer-events-none disabled:opacity-40"
          >
            <ChevronLeft size={12} />上一页
          </button>
          {pageNumbers.map((item, idx) =>
            item === 'ellipsis' ? (
              <span key={'el-' + idx} className="px-1.5 text-muted-foreground">…</span>
            ) : (
              <button
                key={item}
                type="button"
                onClick={() => setPage(item)}
                aria-current={item === currentPage ? 'page' : undefined}
                className={
                  'inline-flex h-7 min-w-[1.75rem] items-center justify-center rounded-md px-2 font-medium tabular-nums transition-all '
                  + (item === currentPage
                    ? 'bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-sm'
                    : 'border border-border/70 bg-background text-foreground/80 hover:bg-accent hover:text-foreground')
                }
              >
                {item}
              </button>
            ),
          )}
          <button
            type="button"
            disabled={currentPage >= totalPages}
            onClick={() => setPage(Math.min(totalPages, currentPage + 1))}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-border/80 bg-background px-2.5 font-medium text-foreground transition hover:bg-accent disabled:pointer-events-none disabled:opacity-40"
          >
            下一页<ChevronRight size={12} />
          </button>
        </div>
      </div>
    )}
  </section>;
}
