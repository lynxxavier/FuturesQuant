import { useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, PointerEvent } from 'react';
import { CalendarRange, RotateCcw } from 'lucide-react';
import type { FuturesProfile, ResearchWindow } from '@/services/api';

const fields = ['start_date', 'train_end', 'validation_end', 'test_end'] as const;
const stamp = (d: string) => Date.parse(d + 'T00:00:00Z');
const shift = (d: string, n: number) => new Date(stamp(d) + n * 86400000).toISOString().slice(0, 10);
function plannedDays(profile: FuturesProfile) {
  const cfg = profile.config;
  const first = cfg.formal?.warmup_start || cfg.start_date!;
  const last = [cfg.test_end!, profile.tradingDays[profile.tradingDays.length - 1] || ''].sort()[1];
  // Use calendar boundaries even for holidays and unobserved months.
  return Array.from({ length: Math.round((stamp(last) - stamp(first)) / 86400000) + 1 }, (_, i) => shift(first, i));
}

const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));

export function windowKey(w?: ResearchWindow | null) {
  if (w?.horizon) return [...fields.map(k => w[k]), w.horizon].join(',');
  return w ? fields.map(k => w[k]).join(',') : '';
}

export function inCalendar(days: string[], w?: Partial<ResearchWindow> | null, formal = false): w is ResearchWindow {
  if (!w || w.review_end) return false;
  if (formal || w.horizon !== undefined) {
    const bounds = fields.map(k => w[k] || '');
    const horizonOk = w.horizon === undefined || [1, 5, 10, 20].includes(w.horizon);
    return horizonOk && bounds.every((v, i) =>
      /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(stamp(v)) && shift(v, 0) === v &&
      (!i || (i === 1 ? v >= bounds[i - 1] : v > bounds[i - 1])));
  }
  const [a, b, c, d] = fields.map(k => days.indexOf(w[k] ?? ''));
  return a >= 0 && a <= b && b < c && c < d;
}

// Cuts are edges of trading-day cells. The right edge is inclusive in the API.
function dates(days: string[], cuts: number[]): ResearchWindow {
  return {
    start_date: days[cuts[0]], train_end: days[cuts[1] - 1],
    validation_end: days[cuts[2] - 1], test_end: days[cuts[3] - 1],
  };
}

function preset(days: string[], left: number, right: number, train: number) {
  const size = right - left;
  const a = clamp(Math.floor(size * train / 100), 1, size - 2);
  const b = clamp(Math.floor(size * (100 + train) / 200), a + 1, size - 1);
  return dates(days, [left, left + a, left + b, right]);
}

export function initialWindow(profile: FuturesProfile, saved = false) {
  const days = profile.tradingDays;
  const isFormal = Boolean(profile.config.formal);
  if (!isFormal && days.length < 3) return undefined;
  if (saved) {
    try {
      const w = JSON.parse(localStorage.getItem('fq-window-v2-' + profile.configSha256) || 'null');
      if (inCalendar(days, w, isFormal) && (isFormal || w.horizon === undefined)) {
        if (!isFormal || (plannedDays(profile).includes(w.start_date)
          && (!profile.config.start_date || w.start_date >= profile.config.start_date)
          && plannedDays(profile).includes(w.test_end))) return w;
      }
    } catch { /* Ignore unavailable storage and malformed settings. */ }
  }
  const { formal, start_date, train_end, validation_end, test_end } = profile.config;
  if (formal && start_date && train_end && validation_end && test_end)
    return { start_date, train_end, validation_end, test_end };
  if (train_end && validation_end && test_end) {
    const cuts = [0, ...[train_end, validation_end, test_end].map(day => {
      const next = days.findIndex(d => d > day);
      return next < 0 ? days.length : next;
    })];
    if (cuts.every((v, i) => !i || cuts[i - 1] < v)) return dates(days, cuts);
  }
  return preset(days, 0, days.length, 60);
}

export function windowProblem(profile: FuturesProfile, w: ResearchWindow, supervised: boolean, mode: string) {
  const days = profile.tradingDays;
  const isFormal = Boolean(profile.config.formal);
  if (!inCalendar(days, w, isFormal)) return '日期不在当前快照中，请恢复默认划分。';
  if (profile.config.formal) {
    const warmup = profile.config.formal.warmup_start;
    if (!days.length) return '请同步覆盖所选预热期和研究期的快照。';
    const hold = w.horizon ?? profile.config.label_horizon_days;
    const n = (from: string, to: string) => days.filter(day => day > from && day <= to).length;
    const minimum = profile.config.agent.min_validation_days + hold + 1;
    const covered = (date: string) => days[days.length - 1] >= shift(date, -7) && stamp(date) <= Date.now() + 8 * 3600000;
    if (days[0] > shift(warmup, 15) || !n(shift(warmup, -1), shift(w.start_date, -1)))
      return '预热期缺少行情，请同步或调整日期。';
    if (n(shift(w.start_date, -1), w.train_end) <= hold) return '训练区间不足以形成收益标签。';
    if (!covered(w.validation_end) || n(w.train_end, w.validation_end) < minimum)
      return '验证集需要覆盖至少 ' + minimum + ' 个交易日，含入场与持有期。';
    if (mode === 'gm' && (!covered(w.test_end) || n(w.validation_end, w.test_end) < 2))
      return '测试期尚未完整覆盖。到期并同步行情后，才能对通过终审的冻结方案执行掘金回测。';
    return '';
  }
  const count = days.indexOf(w.validation_end) - days.indexOf(w.train_end);
  const hold = profile.config.label_horizon_days;
  const minimum = (supervised ? profile.config.agent.min_validation_days : 1) + hold + 1;
  if (mode === 'agent' && count < minimum)
    return (supervised ? '双模型协同挖掘' : '挖掘') + '至少需要 ' + minimum + ' 个验证交易日（含入场和持有期），请扩大验证集。';
  if (mode === 'agent' && days.indexOf(w.train_end) - days.indexOf(w.start_date) + 1 <= hold)
    return '训练区间过短，请预留足够的交易日以形成收益标签。';
  if (mode === 'gm' && days.indexOf(w.test_end) - days.indexOf(w.validation_end) < 2)
    return '掘金回测至少需要两个测试交易日，请扩大测试集。';
  return '';
}

type Props = {
  profile: FuturesProfile; value: ResearchWindow; disabled: boolean; problem: string;
  mining: boolean; onChange: (value: ResearchWindow) => void;
};

export function WindowSlider({ profile, value, disabled, problem, mining, onChange }: Props) {
  const formal = !!profile.config.formal;
  const days = useMemo(() => formal ? plannedDays(profile) : profile.tradingDays, [profile, formal]);
  const total = days.length;
  const keys = fields;
  const labels = ['训练开始', '训练截止', '验证截止', '测试截止'];
  const names = ['训练集', '验证集', formal ? '独立测试集' : '测试集'];
  const inks = ['#2563eb', '#10b981', '#7c3aed'];
  const right = (i: number) => Number(i > 0);
  const cuts = keys.map((key, i) => days.indexOf(value[key]!) + right(i));
  const size = cuts[cuts.length - 1] - cuts[0];
  const actual = profile.tradingDays;
  const last = actual[actual.length - 1];
  const missing = formal && (!last || value.test_end > last);
  const lockedEnd = formal ? Math.max(0, days.indexOf(profile.config.start_date!)) : 0;
  const hasWarmup = cuts[0] > 0;
  const warmupStart = days[0];
  const warmupEnd = hasWarmup ? days[cuts[0] - 1] : '';
  const warmupCount = !hasWarmup ? 0
    : formal ? actual.filter(d => d >= warmupStart && d <= warmupEnd).length : cuts[0];
  const count = (i: number) => formal ? actual.filter(d => d >= days[cuts[i]] && d <= days[cuts[i+1] - 1]).length : cuts[i+1] - cuts[i];
  const [active, setActive] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  const drag = useRef<{ id: number; index: number; offset: number } | null>(null);
  const min = (i: number) => i ? cuts[i - 1] + 1 : lockedEnd;
  const max = (i: number) => i === keys.length - 1 ? total : cuts[i + 1] - 1;
  const at = (i: number, edge: number) => days[edge - right(i)];
  const percent = (n: number) => (100 * n / total) + '%';

  function change(next: ResearchWindow) {
    setNotice('');
    if (!disabled && windowKey(next) !== windowKey(value)) onChange(next);
  }
  function move(i: number, edge: number) {
    const next = cuts.slice();
    next[i] = clamp(Math.round(edge), min(i), max(i));
    change({ ...value, ...dates(days, next) });
  }
  function location(event: PointerEvent<HTMLDivElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    return total * (event.clientX - box.left) / box.width;
  }
  function down(event: PointerEvent<HTMLDivElement>) {
    if (disabled || event.button !== 0 || !event.isPrimary || drag.current) return;
    const box = event.currentTarget;
    const point = location(event);
    const thumb = (event.target as HTMLElement).closest<HTMLElement>('[data-edge]');
    if (formal && !thumb && lockedEnd > 0 && point < lockedEnd) {
      setNotice('预热期仅用于指标计算，不可选入训练集。');
      return;
    }
    const index = thumb ? Number(thumb.dataset.edge) : cuts.reduce(
      (best, cut, i) => Math.abs(point - cut) < Math.abs(point - cuts[best]) ? i : best, 0);
    box.setPointerCapture(event.pointerId);
    drag.current = { id: event.pointerId, index, offset: thumb ? cuts[index] - point : 0 };
    box.querySelector<HTMLElement>('[data-edge="' + index + '"]')?.focus({ preventScroll: true });
    setActive(index);
    if (!thumb) move(index, point);
  }
  function key(event: KeyboardEvent, i: number) {
    const delta: Record<string, number> = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1,
      PageDown: -10, PageUp: 10, Home: -total, End: total };
    if (!(event.key in delta)) return;
    event.preventDefault();
    move(i, cuts[i] + delta[event.key]);
  }
  function edit(i: number, field: HTMLInputElement) {
    const day = field.value;
    const pos = days.indexOf(day);
    const edge = pos + right(i);
    if (pos === -1 || edge < min(i) || edge > max(i)) {
      setNotice(pos === -1 ? '日期不在快照交易日中，已保留原值。'
        : formal && i === 0 && edge < lockedEnd ? '预热期仅用于指标计算，训练开始日不能早于 ' + profile.config.start_date + '。'
        : '日期不能跨过相邻分界，已保留原值。');
      field.value = value[keys[i]]!;
    } else move(i, edge);
  }

  return <fieldset disabled={disabled} aria-label="研究时间划分"
    className="wb-subcard mt-2 w-full min-w-0 px-3.5 py-4 text-sm sm:px-5">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <CalendarRange className="h-4 w-4 text-foreground" />
        <h3 className="text-sm font-semibold text-foreground">{formal ? '正式研究划分' : '研究时间划分'}</h3>
        <span className="rounded-full bg-muted px-2.5 py-0.5 text-[11px] tabular-nums text-muted-foreground">{formal ? '行情截至 ' + (last || '待同步') + ' · ' + actual.length + ' 个交易日' : '已选 ' + size + ' / ' + total + ' 个交易日'}</span>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        {formal && <div className="flex items-center gap-1 rounded-lg bg-muted p-0.5"><span className="px-2 text-[11px] text-muted-foreground">预测跨度</span>
          {[1, 5, 10, 20].map(n => {
            const selected = value.horizon === n;
            return <button key={n} type="button" aria-pressed={selected}
              title={selected ? '再次点击取消指定跨度' : `可选：指定 ${n} 日预测跨度`}
              className={'rounded-md px-2.5 py-1 font-medium transition ' + (selected ? 'bg-primary text-primary-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground')}
              onClick={() => {
                const next = { ...value };
                if (selected) delete next.horizon;
                else next.horizon = n;
                change(next);
              }}>{n} 日</button>;
          })}
        </div>}
        {!formal && [60, 70].map(ratio => <button key={ratio} type="button" title="按当前起止日期重新分配"
          className="rounded-md border border-border bg-background px-2 py-1 font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
          onClick={() => change(preset(days, cuts[0], cuts[3], ratio))}>
          {ratio === 60 ? '60 / 20 / 20' : '70 / 15 / 15'}</button>)}
        <button type="button" className="inline-flex items-center gap-1 py-1 text-muted-foreground hover:text-foreground hover:underline"
          onClick={() => change(initialWindow(profile)!)}><RotateCcw size={13} />{formal ? '恢复正式划分' : '恢复默认'}</button>
      </div>
    </div>
    <div className={'mt-3 grid gap-2 sm:gap-3 ' + (hasWarmup ? 'grid-cols-2 sm:grid-cols-4' : 'grid-cols-3')}>
      {hasWarmup && <div className="min-w-0 rounded-[14px] border border-dashed border-border bg-secondary/50 px-3 py-2.5">
        <div className="flex flex-wrap items-center justify-between gap-1 text-xs font-medium text-muted-foreground">
          <span className="inline-flex items-center gap-1 whitespace-nowrap sm:gap-1.5">
            <i className="h-2 w-2 rounded-full bg-slate-400" />预热期
            {formal && <span className="rounded-full bg-card px-1.5 py-0.5 text-[10px] font-normal text-muted-foreground ring-1 ring-border/70">不可选</span>}
          </span>
          <span className="font-semibold tabular-nums text-foreground">{warmupCount} 日</span>
        </div>
        <div className="mt-1 flex flex-wrap gap-x-1 text-[11px] tabular-nums text-muted-foreground">
          <span>{warmupStart}</span><span className="hidden sm:inline">至</span><span>{warmupEnd}</span>
        </div>
        {formal && <div className="mt-1 text-[11px] text-muted-foreground">仅算指标 · 不进训练</div>}
      </div>}
      {names.map((name, i) => {
        const bgTint = [
          'border-t-blue-500 bg-blue-500/[0.04] dark:bg-blue-500/[0.08]',
          'border-t-emerald-500 bg-emerald-500/[0.04] dark:bg-emerald-500/[0.08]',
          'border-t-violet-500 bg-violet-500/[0.04] dark:bg-violet-500/[0.08]',
        ][i];
        return <div key={name} className={'min-w-0 rounded-[14px] border border-border/70 border-t-2 px-3 py-2.5 ' + bgTint}>
          <div className="flex flex-wrap items-center justify-between gap-1 text-xs font-semibold" style={{color: inks[i]}}>
            <span className="inline-flex items-center gap-1 whitespace-nowrap sm:gap-1.5"><i className="h-2 w-2 rounded-full bg-current" />{name}</span>
            <span className="tabular-nums">{formal && i === 2 && missing && '已有 '}{count(i)} 日</span>
          </div>
          <div className="mt-1 flex flex-wrap gap-x-1 text-[11px] tabular-nums text-foreground/80">
            <span>{days[cuts[i]]}</span><span className="hidden sm:inline">至</span><span>{days[cuts[i + 1] - 1]}</span>
          </div>
          {formal && <div className="mt-1 text-[11px] text-muted-foreground">{['初始模型训练', '滚动验证与因子筛选',
            missing ? '封存待补齐' : '冻结后独立回测'][i]}</div>}
        </div>;
      })}
    </div>
    <div className="mx-3 mt-3 select-none">
      {hasWarmup && <div className="relative mb-0.5 h-4 text-[11px] text-muted-foreground">
        <div className={'pointer-events-none absolute inset-y-0 left-0 flex items-center gap-1 whitespace-nowrap transition-opacity ' + (active === 0 ? 'opacity-0' : 'opacity-100')}>
          <span className="inline-block h-2 w-2 rounded-sm border border-zinc-400"
            style={{background: 'repeating-linear-gradient(-45deg,#d4d4d8 0px 2px,#a1a1aa 2px 4px)'}} />
          <span>预热期{formal ? '（不可选）' : ''}</span>
        </div>
      </div>}
      <div className={'relative flex h-11 touch-none items-center ' + (disabled ? 'cursor-default' : 'cursor-pointer')}
        onPointerDown={down}
        onPointerMove={e => { const d = drag.current; if (d?.id === e.pointerId) move(d.index, location(e) + d.offset); }}
        onLostPointerCapture={() => { drag.current = null; setActive(null); }}>
        <div className="relative h-3 w-full overflow-hidden rounded-full bg-muted">
          {hasWarmup && <div className="absolute inset-y-0 left-0 border-r border-zinc-400/70"
            title={'预热期' + (formal ? '（不可选）' : '') + ' ' + warmupStart + ' 至 ' + warmupEnd}
            style={{
              width: percent(cuts[0]),
              background: 'repeating-linear-gradient(-45deg,#d4d4d8 0px 4px,#a1a1aa 4px 7px)',
            }} />}
          {formal && lockedEnd > 0 && cuts[0] > lockedEnd && <div className="pointer-events-none absolute inset-y-0 w-px bg-zinc-500/70"
            style={{ left: percent(lockedEnd) }} />}
          {inks.map((color, i) => {
            const grads = [
              'linear-gradient(90deg,#2563eb,#3b82f6)',
              'linear-gradient(90deg,#059669,#10b981)',
              'linear-gradient(90deg,#7c3aed,#6366f1)',
            ];
            return <div key={color} className="absolute inset-y-0"
              style={{background: grads[i], left: percent(cuts[i]), width: percent(cuts[i + 1] - cuts[i])}} />;
          })}
          {missing && <div className="absolute inset-y-0 right-0" style={{
            left: percent(Math.max(0, days.indexOf(last) + 1)),
            background: 'repeating-linear-gradient(120deg,#ffffffe6 0px 4px,#ffffff50 4px 7px)' }} />}
        </div>
        {labels.map((label, i) => <button type="button" role="slider" data-edge={i} key={label}
          aria-label={label} aria-valuemin={min(i)} aria-valuemax={max(i)} aria-valuenow={cuts[i]}
          aria-valuetext={value[keys[i]]!} title={label + ' ' + value[keys[i]]!}
          onKeyDown={e => key(e, i)}
          className="absolute flex h-10 w-7 -translate-x-1/2 cursor-ew-resize touch-none items-center justify-center rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default"
          style={{left: percent(cuts[i]), zIndex: active === i ? 3 : 1}}>
          <span className="flex h-6 w-4 items-center justify-center rounded-md border-2 bg-background shadow-sm"
            style={{borderColor: inks[Math.max(0, i - 1)]}}>
            <span className="h-2.5 w-0.5 bg-muted-foreground/50" />
          </span>
          {active === i && <span className="pointer-events-none absolute -top-7 whitespace-nowrap rounded-md bg-foreground px-2 py-1 text-xs text-background shadow-sm"
            style={{left: cuts[i] < total * .25 ? 10 : -55,
              ...(cuts[i] > total * .75 ? {right: 8, left: 'auto'} : {})}}>{label} {value[keys[i]]!}</span>}
        </button>)}
      </div>
      <div className="flex justify-between text-[11px] tabular-nums text-muted-foreground">
        <span>{days[0]}</span><span>{formal ? '按日历拖动 · 按交易日取样' : '按交易日拖动'}</span><span>{days[total - 1]}</span>
      </div>
    </div>
    <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4 sm:gap-3">
      {keys.map((field, i) => <label key={field} className="min-w-0 text-[11px] font-medium text-muted-foreground">
        {labels[i]}日
        <input type="date" key={value[field]} defaultValue={value[field]} min={at(i, min(i))} max={at(i, max(i))}
          className="mt-1 block h-9 w-full min-w-0 rounded-lg border border-border bg-background px-2 text-xs tabular-nums text-foreground transition focus:border-foreground/40 focus:outline-none focus:ring-2 focus:ring-ring/30 sm:px-3"
          onBlur={e => edit(i, e.currentTarget)}
          onChange={e => { if (e.currentTarget.validity.valid && e.target.value.length === 10) edit(i, e.currentTarget); }}
          onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur(); }} />
      </label>)}
    </div>
    <p className="mt-3 text-xs leading-5 text-muted-foreground">
      {formal ? <>左侧斜纹区为预热期（{warmupStart} 至 {warmupEnd}），仅用于指标预热，不可选入训练。每 {profile.config.training.validation_block_days} 个交易日扩展训练一次，挖掘和诊断只到验证集截止日。
        {missing && '右侧斜纹区尚无行情，测试截止日按计划保留。'}</> : <>{mining ? '挖掘仅使用训练和验证数据，测试集留给回测。' : '模型按验证期表现选优，测试期使用冻结模型。'}
      {cuts[0] > 0 && ' 前 ' + cuts[0] + ' 个交易日仅作指标预热。'}</>} 本浏览器记住选择，原配置文件保持不变。
    </p>
    {formal && profile.pilotRanges?.some(([a,b]) => a <= value.test_end && b > value.validation_end) &&
      <p className="mt-1 text-xs text-amber-600 dark:text-amber-400">测试集与既往试点有重叠，请调整日期以保留独立测试。</p>}
    {(problem || notice) && <p role="alert" className="mt-1 text-xs text-amber-600 dark:text-amber-400">{problem || notice}</p>}
  </fieldset>;
}
