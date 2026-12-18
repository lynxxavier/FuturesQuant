import { useEffect, useState } from 'react';
import {
  CheckCircle2, ChevronLeft, ChevronRight, Copy, Database, FileSpreadsheet,
  Layers, RefreshCw, Search, SlidersHorizontal, Table2, XCircle,
} from 'lucide-react';
import { fetchDataInventory, fetchDataPreview } from '@/services/api';
import type { DataInventory, DataTablePreview } from '@/services/api';

type Props = {
  configPath: string;
  revision: number;
};

type SubTab = 'tables' | 'coverage' | 'fields' | 'config';

function fmtBytes(bytes: number) {
  if (!bytes) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function fmtNum(n: number | null | undefined) {
  return n == null ? '—' : n.toLocaleString('zh-CN');
}

export function DataInventoryPanel({ configPath, revision }: Props) {
  const [inventory, setInventory] = useState<DataInventory>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [tab, setTab] = useState<SubTab>('tables');
  const [selectedTable, setSelectedTable] = useState('bars');
  const [searchDraft, setSearchDraft] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [preview, setPreview] = useState<DataTablePreview>();
  const [previewLoading, setPreviewLoading] = useState(false);
  const [copiedField, setCopiedField] = useState('');
  const limit = 25;

  const loadInventory = () => {
    setLoading(true);
    setError('');
    void fetchDataInventory(configPath)
      .then(res => {
        if (res.data) {
          setInventory(res.data);
          const firstAvail = res.data.tables.find(t => t.exists)?.key;
          if (firstAvail && !res.data.tables.some(t => t.key === selectedTable && t.exists)) {
            setSelectedTable(firstAvail);
          }
        }
      })
      .catch(err => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    setOffset(0);
    setSearchDraft('');
    setSearchQuery('');
    loadInventory();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [configPath, revision]);

  useEffect(() => {
    if (tab !== 'tables' || !inventory) return;
    const meta = inventory.tables.find(t => t.key === selectedTable);
    if (!meta?.exists) {
      setPreview(undefined);
      return;
    }
    let live = true;
    setPreviewLoading(true);
    void fetchDataPreview(configPath, selectedTable, { limit, offset, search: searchQuery })
      .then(res => { if (live) setPreview(res.data); })
      .catch(() => { if (live) setPreview(undefined); })
      .finally(() => { if (live) setPreviewLoading(false); });
    return () => { live = false; };
  }, [configPath, inventory, selectedTable, offset, searchQuery, tab]);

  const snap = inventory?.snapshot;
  const activeTableMeta = inventory?.tables.find(t => t.key === selectedTable);
  const totalFields = inventory?.field_groups.reduce((acc, g) => acc + g.items.filter(i => i.available).length, 0) ?? 0;

  return (
    <section className="wb-panel space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-foreground">当前快照数据内容</h3>
          <p className="mt-0.5 break-all font-mono text-[11px] text-muted-foreground">
            {inventory?.snapshot_dir || '正在读取快照目录…'}
          </p>
        </div>
        <button
          type="button"
          onClick={loadInventory}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-2.5 py-1 text-xs text-muted-foreground transition hover:text-foreground disabled:opacity-40"
        >
          <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />刷新数据清单
        </button>
      </div>

      {error && (
        <div role="alert" className="rounded-[14px] bg-red-500/10 px-3 py-2 text-xs text-red-600 dark:text-red-400">
          {error}
        </div>
      )}

      {/* Top 4 KPI summary tiles */}
      {inventory && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="wb-subcard fq-stat-card relative overflow-hidden py-3">
            <div className="pointer-events-none absolute inset-x-0 top-0 h-[2.5px] bg-gradient-to-r from-indigo-500/90 to-violet-500/40" />
            <div className="text-[11px] font-medium text-muted-foreground">行情时间跨度</div>
            <div className="mt-1.5 text-sm font-bold tabular-nums text-foreground">
              {snap?.first && snap?.last ? `${snap.first} ~ ${snap.last}` : '—'}
            </div>
            <div className="mt-0.5 text-[11px] text-muted-foreground tabular-nums">
              {snap?.trading_days ? `${fmtNum(snap.trading_days)} 个交易日` : '—'}
            </div>
          </div>

          <div className="wb-subcard fq-stat-card relative overflow-hidden py-3">
            <div className="pointer-events-none absolute inset-x-0 top-0 h-[2.5px] bg-gradient-to-r from-sky-500/90 to-cyan-500/40" />
            <div className="text-[11px] font-medium text-muted-foreground">覆盖品种 / 合约</div>
            <div className="mt-1.5 text-base font-bold tabular-nums text-foreground">
              {fmtNum(snap?.products)} 品种 · {fmtNum(snap?.contracts)} 合约
            </div>
            <div className="mt-0.5 text-[11px] text-muted-foreground">
              {inventory.exchanges.length} 家交易所 · {inventory.sectors.length} 大板块
            </div>
          </div>

          <div className="wb-subcard fq-stat-card relative overflow-hidden py-3">
            <div className="pointer-events-none absolute inset-x-0 top-0 h-[2.5px] bg-gradient-to-r from-emerald-500/90 to-teal-500/40" />
            <div className="text-[11px] font-medium text-muted-foreground">有效日线数据量</div>
            <div className="mt-1.5 text-base font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
              {fmtNum(snap?.daily_bars ?? inventory.tables.find(t => t.key === 'bars')?.rows)}
            </div>
            <div className="mt-0.5 text-[11px] text-muted-foreground tabular-nums">
              异常 OHLC 剔除 {fmtNum(snap?.excluded_ohlc ?? 0)} 条
            </div>
          </div>

          <div className="wb-subcard fq-stat-card relative overflow-hidden py-3">
            <div className="pointer-events-none absolute inset-x-0 top-0 h-[2.5px] bg-gradient-to-r from-violet-500/90 to-fuchsia-500/40" />
            <div className="text-[11px] font-medium text-muted-foreground">快照体积 / 可用字段</div>
            <div className="mt-1.5 text-base font-bold tabular-nums text-foreground">
              {fmtBytes(inventory.total_size_bytes)} · {totalFields} 字段
            </div>
            <div className={'mt-0.5 text-[11px] font-medium ' + (inventory.fundamentals_ready ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400')}>
              {inventory.fundamentals_ready ? '仓单 / 现货基差 / 基本面已就绪' : '基本面待同步（含复权价/曲线/利润）'}
            </div>
          </div>
        </div>
      )}

      {/* Sub-view tabs */}
      {inventory && (
        <div className="flex w-fit flex-wrap gap-1 rounded-xl border border-border/80 bg-muted/45 p-1 backdrop-blur-sm">
          {([
            ['tables', '数据表与明细预览', Table2],
            ['coverage', '交易所与板块品种', Database],
            ['fields', '可用因子字段清单', Layers],
            ['config', '生效规则与基准参数', SlidersHorizontal],
          ] as const).map(([key, label, Icon]) => (
            <button
              key={key}
              type="button"
              onClick={() => setTab(key)}
              className={'inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all ' + (
                tab === key
                  ? 'bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-sm shadow-indigo-500/20'
                  : 'text-muted-foreground hover:bg-background/70 hover:text-foreground'
              )}
            >
              <Icon size={13} />{label}
            </button>
          ))}
        </div>
      )}

      {/* Tab 1: Tables inventory + interactive row preview */}
      {inventory && tab === 'tables' && (
        <div className="space-y-3">
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
            {inventory.tables.map(t => {
              const active = selectedTable === t.key;
              return (
                <button
                  key={t.key}
                  type="button"
                  disabled={!t.exists}
                  onClick={() => { setSelectedTable(t.key); setOffset(0); }}
                  className={'wb-subcard py-2.5 text-left transition-all ' + (
                    active
                      ? 'border-primary/45 bg-primary/[0.05] ring-2 ring-primary/35 shadow-sm'
                      : t.exists
                        ? 'hover:border-primary/25 hover:bg-accent/55'
                        : 'opacity-55 cursor-not-allowed'
                  )}
                >
                  <div className="flex items-center justify-between gap-1.5 text-xs font-medium">
                    <span className="inline-flex min-w-0 items-center gap-1.5 truncate text-foreground">
                      {t.exists
                        ? <CheckCircle2 size={13} className="shrink-0 text-emerald-500" />
                        : <XCircle size={13} className="shrink-0 text-amber-500" />}
                      <span className="truncate">{t.label}</span>
                    </span>
                  </div>
                  <div className="mt-1.5 flex items-center justify-between text-[11px] text-muted-foreground tabular-nums">
                    <span>{t.exists ? `${fmtNum(t.rows)} 行 · ${t.columns.length} 列` : '未生成'}</span>
                    <span>{t.exists ? fmtBytes(t.size_bytes) : '—'}</span>
                  </div>
                </button>
              );
            })}
          </div>

          {activeTableMeta?.exists && (
            <div className="wb-subcard space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <FileSpreadsheet size={14} className="text-foreground" />
                  <span className="font-semibold text-foreground">{activeTableMeta.label}</span>
                  <span className="text-muted-foreground tabular-nums">
                    共 {fmtNum(preview?.filtered_rows ?? activeTableMeta.rows)} 行
                    {searchQuery && preview && preview.filtered_rows !== preview.total_rows ? `（筛选自 ${fmtNum(preview.total_rows)} 行）` : ''}
                  </span>
                </div>
                <form
                  className="flex items-center gap-1.5"
                  onSubmit={e => { e.preventDefault(); setOffset(0); setSearchQuery(searchDraft.trim()); }}
                >
                  <div className="relative">
                    <Search size={12} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
                    <input
                      value={searchDraft}
                      onChange={e => setSearchDraft(e.target.value)}
                      placeholder="筛选品种/合约/日期…"
                      className="h-7 w-44 rounded-lg border border-border bg-background pl-7 pr-2 text-xs text-foreground placeholder:text-muted-foreground focus:border-foreground/40 focus:outline-none"
                    />
                  </div>
                  <button type="submit" className="h-7 rounded-lg bg-primary px-2.5 text-xs font-medium text-primary-foreground hover:opacity-90">
                    筛选
                  </button>
                  {searchQuery && (
                    <button
                      type="button"
                      onClick={() => { setSearchDraft(''); setSearchQuery(''); setOffset(0); }}
                      className="h-7 rounded-lg border border-border bg-background px-2 text-xs text-muted-foreground hover:text-foreground"
                    >
                      重置
                    </button>
                  )}
                </form>
              </div>

              {/* Schema tags */}
              <div className="flex flex-wrap gap-1 text-[10px]">
                {activeTableMeta.columns.map(col => (
                  <span key={col.name} className="rounded bg-muted px-1.5 py-0.5 font-mono text-muted-foreground" title={col.type}>
                    {col.name}
                  </span>
                ))}
              </div>

              {/* Data rows table */}
              {previewLoading ? (
                <p className="py-6 text-center text-xs text-muted-foreground">正在加载样本数据…</p>
              ) : preview && preview.rows.length > 0 ? (
                <>
                  <div className="max-h-80 overflow-auto rounded-lg border border-border/70">
                    <table className="w-full text-left text-xs">
                      <thead className="sticky top-0 border-b bg-muted/90 backdrop-blur-xs">
                        <tr>
                          {preview.columns.map(col => (
                            <th key={col} className="whitespace-nowrap px-2.5 py-1.5 font-mono text-[11px] font-medium text-muted-foreground">
                              {col}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {preview.rows.map((row, idx) => (
                          <tr key={idx} className="border-b border-border/50 last:border-0 tabular-nums hover:bg-muted/40">
                            {preview.columns.map(col => {
                              const val = row[col];
                              const text = val == null ? '—'
                                : typeof val === 'number'
                                  ? (Number.isInteger(val) ? val.toLocaleString('zh-CN') : val.toLocaleString('zh-CN', { maximumFractionDigits: 4 }))
                                  : String(val);
                              return (
                                <td key={col} className="max-w-[16rem] truncate whitespace-nowrap px-2.5 py-1.5 text-[11px] text-foreground/90" title={text}>
                                  {text}
                                </td>
                              );
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="flex items-center justify-between text-xs text-muted-foreground tabular-nums">
                    <span>
                      显示第 {fmtNum(offset + 1)} – {fmtNum(Math.min(offset + preview.rows.length, preview.filtered_rows))} 行
                    </span>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={offset === 0}
                        onClick={() => setOffset(Math.max(0, offset - limit))}
                        className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2 py-1 text-xs hover:bg-accent disabled:opacity-40"
                      >
                        <ChevronLeft size={12} />上一页
                      </button>
                      <button
                        type="button"
                        disabled={offset + limit >= preview.filtered_rows}
                        onClick={() => setOffset(offset + limit)}
                        className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2 py-1 text-xs hover:bg-accent disabled:opacity-40"
                      >
                        下一页<ChevronRight size={12} />
                      </button>
                    </div>
                  </div>
                </>
              ) : (
                <p className="py-6 text-center text-xs text-muted-foreground">没有匹配的数据行。</p>
              )}
            </div>
          )}
        </div>
      )}

      {/* Tab 2: Exchanges & Sectors product coverage */}
      {inventory && tab === 'coverage' && (
        <div className="grid gap-3 lg:grid-cols-2">
          <div className="wb-subcard space-y-2.5">
            <div className="text-xs font-semibold text-foreground">按交易所分布（{inventory.exchanges.length} 家）</div>
            <div className="space-y-2">
              {inventory.exchanges.map(ex => (
                <div key={ex.exchange} className="rounded-[12px] bg-muted/60 p-2.5 text-xs">
                  <div className="flex items-center justify-between font-medium">
                    <span className="font-mono text-foreground">{ex.exchange}</span>
                    <span className="text-[11px] text-muted-foreground tabular-nums">
                      {ex.products} 品种 · {fmtNum(ex.contracts)} 合约
                    </span>
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {ex.product_list.map(p => (
                      <span key={p} className="rounded bg-background px-1.5 py-0.5 font-mono text-[10px] text-foreground/85">
                        {p}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="wb-subcard space-y-2.5">
            <div className="text-xs font-semibold text-foreground">按行业板块分布（{inventory.sectors.length} 类）</div>
            <div className="space-y-2">
              {inventory.sectors.map(sec => (
                <div key={sec.sector} className="rounded-[12px] bg-muted/60 p-2.5 text-xs">
                  <div className="flex items-center justify-between font-medium">
                    <span className="text-foreground">{sec.sector}</span>
                    <span className="text-[11px] text-muted-foreground tabular-nums">
                      {sec.products} 品种 · {fmtNum(sec.contracts)} 合约
                    </span>
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {sec.product_list.map(p => (
                      <span key={p} className="rounded bg-background px-1.5 py-0.5 font-mono text-[10px] text-foreground/85">
                        {p}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Tab 3: Available factor fields */}
      {inventory && tab === 'fields' && (
        <div className="space-y-3">
          {inventory.field_groups.map(group => (
            <div key={group.key} className="wb-subcard space-y-2">
              <div className="flex items-center justify-between text-xs">
                <span className="font-semibold text-foreground">{group.label}</span>
                <span className="text-[11px] text-muted-foreground tabular-nums">
                  {group.items.filter(i => i.available).length} / {group.items.length} 可用
                </span>
              </div>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {group.items.map(item => (
                  <div
                    key={item.name}
                    className={'flex items-start justify-between gap-2 rounded-[11px] border px-2.5 py-2 text-xs transition-colors ' + (
                      item.available
                        ? 'border-border/70 bg-background/70 hover:border-primary/35 hover:bg-primary/[0.03]'
                        : 'border-dashed border-border/80 bg-muted/30 opacity-70'
                    )}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className={'h-1.5 w-1.5 shrink-0 rounded-full ' + (item.available ? 'bg-emerald-500' : 'bg-amber-400')} />
                        <code className="font-mono font-semibold text-foreground">{item.name}</code>
                        {!item.available && (
                          <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-700 dark:text-amber-300">待同步</span>
                        )}
                        {item.rows ? (
                          <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700 dark:text-emerald-400 tabular-nums">{fmtNum(item.rows)} 行</span>
                        ) : null}
                      </div>
                      <p className="mt-1 text-[11px] text-muted-foreground">{item.description || item.unit}</p>
                    </div>
                    {item.available && (
                      <button
                        type="button"
                        title="复制字段名"
                        onClick={() => {
                          void navigator.clipboard?.writeText(item.name);
                          setCopiedField(item.name);
                          window.setTimeout(() => setCopiedField(''), 1200);
                        }}
                        className="shrink-0 rounded p-1 text-muted-foreground hover:bg-background hover:text-foreground"
                      >
                        {copiedField === item.name ? <CheckCircle2 size={12} className="text-emerald-500" /> : <Copy size={12} />}
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Tab 4: Active config rules & baseline expressions */}
      {inventory && tab === 'config' && (
        <div className="space-y-3">
          <dl className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
            {[
              ['研究模式', inventory.config_details.formal ? '正式研究' : '短期试点'],
              ['预热起点', inventory.config_details.warmup_start || '—'],
              ['训练区间', `${inventory.config_details.start_date || '—'} ~ ${inventory.config_details.train_end || '—'}`],
              ['验证截止', inventory.config_details.validation_end || '—'],
              ['测试截止', inventory.config_details.test_end || '—'],
              ['决策时点', inventory.config_details.decision_time],
              ['默认预测跨度', `${inventory.config_details.label_horizon_days} 日`],
              ['波动率标准化标签', inventory.config_details.label_vol_standardized ? '已启用' : '未启用'],
              ['训练模型 / 滚动块', `${inventory.config_details.training_model} / ${inventory.config_details.validation_block_days} 日`],
              ['杠杆 / 保证金上限', `${inventory.config_details.max_gross_leverage}x / ${(inventory.config_details.max_margin_fraction * 100).toFixed(0)}%`],
              ['手续费 / 滑点率', `${(inventory.config_details.commission_ratio * 10000).toFixed(1)} / ${(inventory.config_details.slippage_ratio * 10000).toFixed(1)} bps`],
              ['换月提前 / 持仓比', `${inventory.config_details.roll_before_days} 日 / ${inventory.config_details.roll_oi_ratio}x`],
            ].map(([label, val]) => (
              <div key={label} className="wb-subcard py-2">
                <dt className="text-[11px] text-muted-foreground">{label}</dt>
                <dd className="mt-1 text-xs font-medium tabular-nums text-foreground">{val}</dd>
              </div>
            ))}
          </dl>

          <div className="wb-subcard space-y-2">
            <div className="text-xs font-semibold text-foreground">
              当前基准因子表达式（{Object.keys(inventory.config_details.baseline_expressions).length} 个）
            </div>
            <div className="space-y-1.5">
              {Object.entries(inventory.config_details.baseline_expressions).map(([name, expr]) => (
                <div key={name} className="flex flex-wrap items-center gap-2 rounded-lg bg-muted/60 px-2.5 py-1.5 text-xs">
                  <span className="font-mono font-medium text-foreground">{name}</span>
                  <code className="break-all font-mono text-[11px] text-muted-foreground">{expr}</code>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
