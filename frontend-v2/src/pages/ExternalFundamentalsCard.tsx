import { useEffect, useRef, useState } from 'react';
import { Check, Download, FolderOpen, Plug, Upload } from 'lucide-react';
import {
  fetchFundamentalProviders,
  fetchFundamentalTemplate,
  importExternalFundamentals,
} from '@/services/api';
import type { FundamentalProvidersPayload } from '@/services/api';

type Props = {
  configPath: string;
  revision: number;
  busy?: boolean;
  onImported: () => void;
};

function arrayBufferToBase64(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export function ExternalFundamentalsCard({ configPath, revision, busy, onImported }: Props) {
  const [meta, setMeta] = useState<FundamentalProvidersPayload>();
  const [sourceName, setSourceName] = useState('');
  const [ffillDays, setFfillDays] = useState(10);
  const [minCoverage, setMinCoverage] = useState(20);
  const [working, setWorking] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);

  const loadMeta = () => {
    void fetchFundamentalProviders(configPath)
      .then(res => { if (res.data) setMeta(res.data); })
      .catch(() => undefined);
  };

  useEffect(() => {
    loadMeta();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [configPath, revision]);

  async function handleDownloadTemplate() {
    setError('');
    try {
      const res = await fetchFundamentalTemplate();
      if (!res.data?.csv) return;
      const blob = new Blob(['\ufeff' + res.data.csv], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = res.data.filename || 'external_fundamentals_template.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleFileSelected(file: File | undefined) {
    if (!file) return;
    setWorking(true); setError(''); setStatus('');
    try {
      const buf = await file.arrayBuffer();
      const res = await importExternalFundamentals(configPath, {
        filename: file.name,
        contentBase64: arrayBufferToBase64(buf),
        sourceName: sourceName.trim() || undefined,
        minDateCoverage: minCoverage / 100,
        ffillMaxDays: ffillDays,
      });
      const d = res.data;
      if (d && (d.added_rows || d.rows)) {
        setStatus(
          `导入成功（${file.name}）：清洗合入 ${d.added_rows ?? d.rows} 条（总计 ${d.rows} 条，${d.products ?? 0} 品种，字段 ${(d.fields || []).join(', ')}）`,
        );
        loadMeta();
        onImported();
      } else {
        setError(
          `文件「${file.name}」未产生有效入库记录（可能品种未匹配、覆盖率低于 ${minCoverage}% 或数值缺失）。`
          + (d?.dropped_sparse_fields?.length ? ` 已过滤稀疏字段：${d.dropped_sparse_fields.join(', ')}` : ''),
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setWorking(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  }

  async function handleScanDir() {
    setWorking(true); setError(''); setStatus('');
    try {
      const res = await importExternalFundamentals(configPath, {
        sourceName: sourceName.trim() || undefined,
        minDateCoverage: minCoverage / 100,
        ffillMaxDays: ffillDays,
      });
      const d = res.data;
      if (d && (d.added_rows || d.rows)) {
        setStatus(
          `目录扫描完成（${(d.imported_files || []).join(', ')}）：清洗合入 ${d.added_rows ?? d.rows} 条，总计 ${d.rows} 条`,
        );
        loadMeta();
        onImported();
      } else {
        setError('external_fundamentals 目录下暂无满足覆盖率要求的有效记录。');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setWorking(false);
    }
  }

  return (
    <section className="wb-panel space-y-3.5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
            <Plug size={14} />外部基本面数据接入（预留 Wind / 钢联 / Choice / 自定义表）
          </h3>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            支持导入 <code className="rounded bg-muted px-1">.csv</code> / <code className="rounded bg-muted px-1">.parquet</code> / <code className="rounded bg-muted px-1">.xlsx</code>（兼容长表与宽表），自动完成品种映射、异常值剔除、严格点时对齐（<code className="rounded bg-muted px-1">available_at</code>）并与掘金仓单、AkShare 现货库存无损合并。
          </p>
        </div>
        <button
          type="button"
          onClick={handleDownloadTemplate}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs text-foreground transition hover:bg-muted"
        >
          <Download size={12} />下载标准 CSV 模板
        </button>
      </div>

      <div className="wb-subcard flex flex-wrap items-end gap-3">
        <label className="min-w-[10rem] flex-1 text-xs font-medium text-muted-foreground">
          来源标签（可选）
          <input
            type="text"
            value={sourceName}
            onChange={e => setSourceName(e.target.value)}
            placeholder="例如 external:mysteel 或 external:wind"
            className="mt-1 h-9 w-full rounded-[10px] border border-border/80 bg-background px-3 text-xs text-foreground placeholder:text-muted-foreground focus:border-foreground/40 focus:outline-none"
          />
        </label>
        <label className="w-32 text-xs font-medium text-muted-foreground">
          低频前向对齐（交易日）
          <input
            type="number"
            min={0}
            max={60}
            value={ffillDays}
            onChange={e => setFfillDays(Math.max(0, Math.min(60, Number(e.target.value) || 0)))}
            className="mt-1 h-9 w-full rounded-[10px] border border-border/80 bg-background px-3 text-xs tabular-nums text-foreground focus:border-foreground/40 focus:outline-none"
          />
        </label>
        <label className="w-28 text-xs font-medium text-muted-foreground">
          最低覆盖率 (%)
          <input
            type="number"
            min={0}
            max={100}
            value={minCoverage}
            onChange={e => setMinCoverage(Math.max(0, Math.min(100, Number(e.target.value) || 0)))}
            className="mt-1 h-9 w-full rounded-[10px] border border-border/80 bg-background px-3 text-xs tabular-nums text-foreground focus:border-foreground/40 focus:outline-none"
          />
        </label>
        <div className="flex flex-wrap gap-2">
          <input
            ref={fileRef}
            type="file"
            accept=".csv,.parquet,.xlsx,.xls"
            className="hidden"
            onChange={e => void handleFileSelected(e.target.files?.[0])}
          />
          <button
            type="button"
            disabled={working || busy}
            onClick={() => fileRef.current?.click()}
            className="inline-flex h-9 items-center gap-1.5 rounded-[10px] bg-primary px-3.5 text-xs font-medium text-primary-foreground transition hover:opacity-90 disabled:opacity-45"
          >
            <Upload size={13} />{working ? '清洗导入中…' : '选择文件导入'}
          </button>
          <button
            type="button"
            disabled={working || busy || !(meta?.externalFiles?.length)}
            onClick={() => void handleScanDir()}
            title="扫描当前快照 external_fundamentals/ 目录下的全部文件并合并"
            className="inline-flex h-9 items-center gap-1.5 rounded-[10px] border border-border bg-background px-3 text-xs font-medium text-foreground transition hover:bg-muted disabled:opacity-45"
          >
            <FolderOpen size={13} />扫描目录 ({meta?.externalFiles?.length ?? 0})
          </button>
        </div>
      </div>

      {status && (
        <p role="status" className="flex items-center gap-1.5 rounded-[12px] bg-emerald-500/10 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300">
          <Check size={13} />{status}
        </p>
      )}
      {error && (
        <p role="alert" className="rounded-[12px] bg-red-500/10 px-3 py-2 text-xs text-red-600 dark:text-red-400">
          {error}
        </p>
      )}

      {meta && (
        <div className="grid gap-2 sm:grid-cols-3">
          {meta.providers.map(p => (
            <div key={p.name} className="wb-subcard py-2">
              <div className="text-xs font-semibold text-foreground">{p.label}</div>
              <div className="mt-0.5 text-[11px] text-muted-foreground">{p.description}</div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
