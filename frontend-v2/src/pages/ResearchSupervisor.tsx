import { useEffect, useRef, useState } from 'react';
import { Check, CheckCircle2, ChevronDown, RefreshCw, Search, SlidersHorizontal, Star, Zap } from 'lucide-react';
import { fetchWorkerModels, saveSupervisor, saveSupervisorAgentModel, saveWorkerModel } from '@/services/api';
import type {
  AgentBudget,
  FuturesProfile,
  ResearchState,
  SupervisorSettings,
  WorkerModelsPayload,
} from '@/services/api';

const input = 'mt-1 block h-9 w-full min-w-0 rounded-lg border border-border bg-background px-3 text-sm text-foreground focus:border-foreground/40 focus:outline-none focus:ring-2 focus:ring-ring/30';
const muted = 'text-xs text-muted-foreground';
const actions: Record<string, string> = {
  CONTINUE: '继续', REDIRECT: '调整方向', ACCEPT: '批准', STOP: '叫停', REJECT: '未通过',
};

export function budgetOf(agent: FuturesProfile['config']['agent']): AgentBudget {
  const { max_calls, worker_max_tokens, supervisor_max_calls, supervisor_max_tokens } = agent;
  return { max_calls, worker_max_tokens, supervisor_max_calls, supervisor_max_tokens };
}

const ANTIGRAVITY_MODEL_PRESETS = [
  'Gemini Neon High',
  'Gemini Carbon Medium',
  'Gemini Helium Medium',
  'Gemini Hydrogen Medium',
  'Orchestrator (Gemini Neon High)',
  'Claude Opus 5.5',
  'Claude Sonnet 5.5',
];

function EndpointForm({ saved, onSave }: { saved?: SupervisorSettings; onSave: (value: SupervisorSettings) => void }) {
  const isAgent = saved?.protocol === 'agent';
  const [editing, setEditing] = useState(!saved?.ready && !saved?.environment);
  const [editingAgentModel, setEditingAgentModel] = useState(false);
  const [agentDraft, setAgentDraft] = useState(saved?.model || '');
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [updated, setUpdated] = useState(false);

  useEffect(() => {
    setAgentDraft(saved?.model || '');
  }, [saved?.model]);

  async function submitAgentModel(nextModel: string) {
    const clean = nextModel.trim();
    if (!clean) return;
    setPending(true); setError(''); setUpdated(false);
    try {
      const result = await saveSupervisorAgentModel(clean);
      if (result.data) {
        onSave(result.data);
        setEditingAgentModel(false);
        setUpdated(true);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '更新强模型标注失败');
    } finally {
      setPending(false);
    }
  }

  return <div className="space-y-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-2 min-w-0">
        <span className="font-medium text-foreground">强模型</span>
        {saved?.ready ? <>
          <span className="inline-flex items-center gap-1 rounded-md bg-indigo-500/10 px-2 py-0.5 font-mono text-xs font-semibold text-indigo-700 dark:text-indigo-300">
            <CheckCircle2 size={12} />{saved.model || 'Antigravity'}
          </span>
          <span className="rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
            {isAgent ? 'Antigravity 本机交接' : (saved.environment ? '环境变量' : '独立接口')}
          </span>
        </> : <span className="text-amber-700 dark:text-amber-300">{saved?.message || '等待本机配置'}</span>}
      </div>
      {saved?.ready && isAgent && <button type="button" className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
        onClick={() => { setEditingAgentModel(!editingAgentModel); setUpdated(false); setError(''); }}>
        <SlidersHorizontal size={13} />{editingAgentModel ? '收起' : '标注当前模型'}</button>}
      {saved?.ready && !saved.environment && <button type="button" className="inline-flex items-center gap-1 text-primary"
        onClick={() => { setEditing(!editing); setUpdated(false); }}>
        <SlidersHorizontal size={14} />{editing ? '取消修改' : '更换模型'}</button>}
    </div>
    {saved?.ready && <p className={muted + ' break-all'}>{isAgent
      ? `当前强模型：${saved.model || 'Antigravity'}（由 Antigravity 对话模型菜单实际执行，文件交接至 data/agent_inbox）`
      : `${saved.baseUrl} · ${saved.protocol === 'responses' ? 'Responses' : 'Chat Completions'}`}</p>}
    {editingAgentModel && isAgent && (
      <div className="space-y-2 rounded-xl border border-border/75 bg-muted/35 p-3">
        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <span className="text-muted-foreground">快捷标注：</span>
          {ANTIGRAVITY_MODEL_PRESETS.map(preset => (
            <button
              key={preset}
              type="button"
              disabled={pending}
              onClick={() => { setAgentDraft(preset); void submitAgentModel(preset); }}
              className={'rounded-full border px-2.5 py-0.5 font-medium transition-all ' + (
                saved?.model === preset
                  ? 'border-indigo-500/50 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300'
                  : 'border-border/80 bg-background text-muted-foreground hover:border-indigo-400/50 hover:text-foreground'
              )}
            >
              {preset}
            </button>
          ))}
        </div>
        <form className="flex flex-wrap items-center gap-2" onSubmit={e => { e.preventDefault(); void submitAgentModel(agentDraft); }}>
          <input
            className="h-8 min-w-[14rem] flex-1 rounded-lg border border-border bg-background px-2.5 text-xs text-foreground focus:border-foreground/40 focus:outline-none"
            value={agentDraft}
            onChange={e => setAgentDraft(e.target.value)}
            placeholder="输入你在 Antigravity 菜单选中的模型名"
          />
          <button type="submit" disabled={pending || !agentDraft.trim()} className="fq-btn-primary h-8 rounded-lg px-3 text-xs font-medium disabled:opacity-45">
            {pending ? '保存中…' : '更新显示并写入日志'}
          </button>
        </form>
        <p className="text-[11px] text-muted-foreground">用于同步研究台展示与挖掘运行日志记录；实际推理模型由你在 Antigravity 底部菜单选中的模型决定。</p>
        {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
      </div>
    )}
    {updated && <p role="status" className="text-xs font-medium text-emerald-600 dark:text-emerald-400">
      {isAgent ? `已更新强模型标注为 ${saved?.model}，后续挖掘日志将同步记录。` : '设置已保存，尚未向强模型发起请求。'}
    </p>}
    {editing && !saved?.environment && <form className="space-y-3" autoComplete="off" onSubmit={async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const fields = new FormData(form);
      setPending(true); setError('');
      try {
        const result = await saveSupervisor(String(fields.get('base')), String(fields.get('model')),
          String(fields.get('key')), String(fields.get('protocol')));
        if (result.data) { onSave(result.data); setEditing(false); setUpdated(true); }
      } catch (err) {
        setError(err instanceof Error ? err.message : '保存失败');
      } finally {
        const key = form.elements.namedItem('key') as HTMLInputElement;
        if (key) key.value = '';
        setPending(false);
      }
    }}>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-[1.4fr_1fr_1fr_1.2fr]">
        <label>接口基础地址<input className={input} type="url" name="base" required autoComplete="off"
          defaultValue={saved?.baseUrl} placeholder="https://example.com/v1" /></label>
        <label>接口协议<select className={input} name="protocol" defaultValue={saved?.protocol || 'chat'}>
          <option value="chat">Chat Completions</option><option value="responses">Responses</option>
        </select></label>
        <label>强模型名称<input className={input} name="model" required defaultValue={saved?.model} placeholder="服务商提供的模型 ID" /></label>
        <label>独立 API 密钥<input name="key" className={input} type="password" required={!saved?.ready} autoComplete="new-password"
          placeholder={saved?.ready ? '相同地址可留空沿用' : '仅保存在本机'} /></label>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <button className="fq-btn-primary rounded-lg px-3.5 py-2 text-xs font-medium disabled:opacity-50" type="submit" disabled={pending}>
          {pending ? '保存中…' : '保存强模型'}</button>
        <span className={muted}>密钥保存至 Windows 凭据管理器。更换地址时需重新填写。</span>
      </div>
      {error && <p role="alert" className="text-destructive">{error}</p>}
    </form>}
  </div>;
}

const FAVORITE_MODELS_KEY = 'fq-worker-favorite-models';

function readFavoriteModels(): string[] {
  try {
    const raw = localStorage.getItem(FAVORITE_MODELS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string' && x.trim().length > 0) : [];
  } catch {
    return [];
  }
}

function WorkerModelForm({
  configPath,
  currentModel,
  onSaved,
}: {
  configPath: string;
  currentModel: string;
  onSaved: () => void;
}) {
  const [info, setInfo] = useState<WorkerModelsPayload>();
  const [selected, setSelected] = useState(currentModel);
  const [favorites, setFavorites] = useState<string[]>(() => readFavoriteModels());
  const [menuOpen, setMenuOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [syncProxy, setSyncProxy] = useState(true);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const onOutside = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuOpen(false);
    };
    document.addEventListener('mousedown', onOutside);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onOutside);
      document.removeEventListener('keydown', onKey);
    };
  }, [menuOpen]);

  const updateFavorites = (updater: (prev: string[]) => string[]) => {
    setFavorites(prev => {
      const next = updater(prev);
      try {
        localStorage.setItem(FAVORITE_MODELS_KEY, JSON.stringify(next));
      } catch {
        // Ignore storage quota errors
      }
      return next;
    });
  };

  const toggleFavorite = (modelId: string) => {
    const id = modelId.trim();
    if (!id) return;
    updateFavorites(prev => (prev.includes(id) ? prev.filter(x => x !== id) : [id, ...prev]));
  };

  const loadModels = () => {
    setLoading(true);
    setError('');
    void fetchWorkerModels(configPath)
      .then(res => {
        if (res.data) {
          setInfo(res.data);
          setSelected(prev => prev || res.data!.currentModel || currentModel);
        }
      })
      .catch(err => setError(err instanceof Error ? err.message : '加载 WorkBuddy 模型列表失败'))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    setSelected(currentModel);
    loadModels();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [configPath, currentModel]);

  const models = info?.models || [];
  const favoriteSet = new Set(favorites);
  const allOptions = selected && !models.some(m => m.id === selected)
    ? [{ id: selected, raw_id: selected, name: selected, credits: '' }, ...models]
    : models;
  const query = search.trim().toLowerCase();
  const visibleOptions = query
    ? allOptions.filter(m =>
        m.id.toLowerCase().includes(query)
        || m.name.toLowerCase().includes(query)
        || (m.credits || '').toLowerCase().includes(query))
    : allOptions;
  const selectedMeta = allOptions.find(m => m.id === selected);
  const isSelectedFavorite = Boolean(selected && favoriteSet.has(selected));
  const proxyKey = info?.proxyKey;
  const activeModel = info?.currentModel || currentModel;
  const proxyAllowed = proxyKey?.allowed_models || [];
  const dirty = selected !== activeModel || (syncProxy && proxyKey?.connected && (!proxyAllowed.length || !proxyAllowed.includes(selected)));

  async function handleApply() {
    if (!selected.trim()) return;
    setSaving(true);
    setError('');
    setNotice('');
    try {
      const res = await saveWorkerModel(configPath, selected.trim(), syncProxy);
      const d = res.data;
      if (d) {
        setInfo(prev => prev ? {
          ...prev,
          currentModel: d.model,
          proxyKey: d.proxyKey,
          inSync: d.proxySynced || (d.proxyKey.connected && (!d.proxyKey.allowed_models.length || d.proxyKey.allowed_models.includes(d.model))),
        } : prev);
        if (d.proxySynced) {
          setNotice(`已将弱模型切换为 ${d.model}，并同步更新 WorkBuddy 反代密钥「${d.proxyKey.key_name || d.proxyKey.key_prefix}」允许模型`);
        } else if (d.proxyWarning) {
          setNotice(`配置已切换为 ${d.model}（反代未同步：${d.proxyWarning}）`);
        } else {
          setNotice(`配置已切换为 ${d.model}`);
        }
        onSaved();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存弱模型失败');
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-2.5 border-t border-border/70 pt-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
            <Zap size={14} className="text-sky-500" />弱模型（WorkBuddy）
          </span>
          <span className="rounded-md bg-sky-500/10 px-2 py-0.5 font-mono text-xs font-medium text-sky-700 dark:text-sky-300">
            {activeModel || '未设置'}
          </span>
          {proxyKey?.connected ? (
            <span className={'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ' + (
              info?.inSync
                ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                : 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
            )}>
              <CheckCircle2 size={12} />
              {info?.inSync
                ? `反代已同步 · ${proxyKey.key_name || proxyKey.key_prefix}`
                : `反代密钥「${proxyKey.key_name || proxyKey.key_prefix}」待同步`}
            </span>
          ) : (
            <span className="text-[11px] text-muted-foreground">
              {proxyKey?.reason || '等待连接 WorkBuddy 反代'}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={loadModels}
          disabled={loading}
          className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground disabled:opacity-50"
        >
          <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />刷新反代模型（{models.length}）
        </button>
      </div>

      <div className="flex flex-wrap items-end gap-2.5">
        <div ref={menuRef} className="relative min-w-[16rem] flex-1">
          <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
            <span>选择 WorkBuddy 执行模型</span>
            <span className="text-[11px] font-normal text-muted-foreground/80">左键选择 · 右键收藏 / 取消收藏</span>
          </div>
          <button
            type="button"
            onClick={() => setMenuOpen(open => !open)}
            onContextMenu={e => {
              e.preventDefault();
              if (selected) toggleFavorite(selected);
            }}
            aria-expanded={menuOpen}
            aria-haspopup="listbox"
            className={
              'mt-1 flex h-9 w-full min-w-0 items-center justify-between gap-2 rounded-lg border px-3 text-left text-sm transition-all focus:outline-none focus:ring-2 focus:ring-ring/30 '
              + (isSelectedFavorite
                ? 'border-amber-400/70 bg-gradient-to-r from-amber-400/[0.13] via-amber-300/[0.06] to-background text-foreground shadow-[0_0_0_1px_rgba(251,191,36,0.18)] dark:border-amber-400/50 dark:from-amber-400/[0.16] dark:via-amber-500/[0.05] dark:to-background'
                : 'border-border bg-background text-foreground hover:border-foreground/35')
            }
          >
            <span className="flex min-w-0 items-center gap-2 truncate">
              {isSelectedFavorite && (
                <Star size={13} className="shrink-0 fill-amber-400 text-amber-500 drop-shadow-[0_0_4px_rgba(251,191,36,0.55)]" />
              )}
              <span className={'truncate font-medium ' + (isSelectedFavorite ? 'text-amber-900 dark:text-amber-200' : 'text-foreground')}>
                {selectedMeta ? selectedMeta.name : (selected || '请选择模型')}
              </span>
              {selectedMeta?.credits && (
                <span className={'shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] font-medium ' + (
                  isSelectedFavorite
                    ? 'bg-amber-400/20 text-amber-800 dark:text-amber-300'
                    : 'bg-muted text-muted-foreground'
                )}>
                  {selectedMeta.credits}
                </span>
              )}
              {selected && (
                <span className="truncate font-mono text-xs text-muted-foreground">· {selected}</span>
              )}
            </span>
            <ChevronDown size={14} className={'shrink-0 text-muted-foreground transition-transform duration-150 ' + (menuOpen ? 'rotate-180' : '')} />
          </button>

          {menuOpen && (
            <div
              role="listbox"
              aria-label="WorkBuddy 执行模型列表"
              className="absolute left-0 right-0 z-50 mt-1.5 overflow-hidden rounded-xl border border-border/90 bg-popover/95 shadow-2xl shadow-slate-950/15 backdrop-blur-xl dark:shadow-black/60"
            >
              <div className="flex items-center gap-2 border-b border-border/70 bg-muted/35 px-2.5 py-2">
                <Search size={13} className="shrink-0 text-muted-foreground" />
                <input
                  type="text"
                  value={search}
                  onChange={e => setSearch(e.target.value)}
                  placeholder="搜索模型名称、ID 或倍率…"
                  autoFocus
                  className="w-full bg-transparent text-xs text-foreground placeholder:text-muted-foreground focus:outline-none"
                />
                <span className="shrink-0 text-[10px] text-muted-foreground/80">右键收藏</span>
              </div>
              <div className="max-h-72 space-y-0.5 overflow-y-auto p-1.5">
                {visibleOptions.length === 0 ? (
                  <div className="px-3 py-4 text-center text-xs text-muted-foreground">未找到匹配的模型</div>
                ) : (
                  visibleOptions.map(m => {
                    const isFav = favoriteSet.has(m.id);
                    const isSel = selected === m.id;
                    return (
                      <div
                        key={m.id}
                        role="option"
                        aria-selected={isSel}
                        onClick={() => {
                          setSelected(m.id);
                          setNotice('');
                          setMenuOpen(false);
                        }}
                        onContextMenu={e => {
                          e.preventDefault();
                          toggleFavorite(m.id);
                        }}
                        className={
                          'group flex cursor-pointer select-none items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-xs transition-all '
                          + (isFav
                            ? 'border-l-[3px] border-l-amber-400 bg-gradient-to-r from-amber-400/[0.17] via-amber-300/[0.08] to-transparent ring-1 ring-inset ring-amber-400/30 hover:from-amber-400/[0.24] hover:via-amber-300/[0.12] dark:from-amber-400/[0.20] dark:via-amber-500/[0.08] dark:ring-amber-400/35'
                            : isSel
                              ? 'bg-primary/10 text-foreground ring-1 ring-inset ring-primary/25'
                              : 'text-foreground/90 hover:bg-accent/70')
                        }
                      >
                        <div className="flex min-w-0 items-center gap-2">
                          {isFav && (
                            <Star size={12} className="shrink-0 fill-amber-400 text-amber-500 drop-shadow-[0_0_4px_rgba(251,191,36,0.6)]" />
                          )}
                          <span className={'truncate ' + (
                            isFav
                              ? 'font-semibold text-amber-900 dark:text-amber-200'
                              : isSel
                                ? 'font-semibold text-primary'
                                : 'font-medium text-foreground'
                          )}>
                            {m.name}
                          </span>
                          {m.credits && (
                            <span className={'shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] font-medium ' + (
                              isFav
                                ? 'bg-amber-400/20 text-amber-800 dark:text-amber-300'
                                : 'bg-muted/90 text-muted-foreground'
                            )}>
                              {m.credits}
                            </span>
                          )}
                          <span className={'truncate font-mono text-[11px] ' + (
                            isFav ? 'text-amber-800/75 dark:text-amber-300/75' : 'text-muted-foreground'
                          )}>
                            {m.id}
                          </span>
                        </div>
                        <div className="flex shrink-0 items-center gap-1.5">
                          {isSel && <Check size={13} className="text-primary" />}
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          )}
        </div>

        <label className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-lg border border-border/80 bg-background px-2.5 text-xs text-foreground">
          <input
            type="checkbox"
            checked={syncProxy}
            onChange={e => setSyncProxy(e.target.checked)}
            className="h-3.5 w-3.5 rounded accent-indigo-600"
          />
          同步至反代白名单
        </label>

        <button
          type="button"
          onClick={handleApply}
          disabled={saving || !selected.trim() || (!dirty && !!info?.inSync)}
          className="fq-btn-primary rounded-lg px-3.5 text-xs font-medium disabled:opacity-45"
        >
          {saving ? '同步中…' : (syncProxy ? '应用并同步反代' : '仅更新配置')}
        </button>
      </div>

      {proxyKey?.connected && (
        <p className={muted}>
          反代绑定密钥：<span className="font-medium text-foreground">{proxyKey.key_name || '未命名'}</span>
          <code className="mx-1 rounded bg-muted px-1 py-0.5 text-[11px]">{proxyKey.key_prefix}…</code>
          当前反代允许模型：<code className="rounded bg-muted px-1 py-0.5 text-[11px]">{proxyAllowed.length ? proxyAllowed.join(', ') : '不限（全部模型）'}</code>
        </p>
      )}
      {notice && <p role="status" className="text-xs font-medium text-emerald-600 dark:text-emerald-400">{notice}</p>}
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
    </div>
  );
}

type SetupProps = {
  profile: FuturesProfile; configPath: string; budget: AgentBudget; onBudget: (budget: AgentBudget) => void;
  onSave: (value: SupervisorSettings) => void; onWorkerSaved: () => void; locked: boolean;
};

export function ResearchSetup({ profile, configPath, budget, onBudget, onSave, onWorkerSaved, locked }: SetupProps) {
  const agent = profile.config.agent;
  const limits: [keyof AgentBudget, string][] = [
    ['supervisor_max_calls', '强模型调用次数'], ['supervisor_max_tokens', '强模型 Token'],
    ['max_calls', '执行模型调用次数'], ['worker_max_tokens', '执行模型 Token'],
  ];
  return <fieldset disabled={locked} className="wb-subcard mt-3 min-w-0 space-y-4 p-4 text-sm">
    <EndpointForm saved={profile.supervisor} onSave={onSave} />
    {agent.provider === 'workbuddy' && (
      <WorkerModelForm configPath={configPath} currentModel={agent.model || ''} onSaved={onWorkerSaved} />
    )}
    <div className="grid gap-3 border-t border-border/70 pt-3.5 md:grid-cols-3">
      <div className="rounded-[12px] border border-indigo-500/20 bg-indigo-500/[0.04] p-3">
        <div className="flex items-center gap-2">
          <span className="inline-flex h-5 items-center rounded-md bg-indigo-500/15 px-1.5 font-mono text-[10px] font-bold text-indigo-700 dark:text-indigo-300">01</span>
          <b className="text-xs font-semibold text-foreground">强模型立项</b>
        </div>
        <p className={muted + ' mt-1.5 leading-relaxed'}>提出商品期货经济学假设、对照基线与证伪门槛</p>
      </div>
      <div className="rounded-[12px] border border-sky-500/20 bg-sky-500/[0.04] p-3">
        <div className="flex items-center gap-2">
          <span className="inline-flex h-5 items-center rounded-md bg-sky-500/15 px-1.5 font-mono text-[10px] font-bold text-sky-700 dark:text-sky-300">02</span>
          <b className="text-xs font-semibold text-foreground">快模型演化（WorkBuddy）</b>
        </div>
        <p className={muted + ' mt-1.5 leading-relaxed'}>批量生成表达式并做 AST 去重与 Qlib 滚动验证（共 {agent.rounds} 轮，第 {agent.review_after_round} 轮后强模型中期纠偏）</p>
      </div>
      <div className="rounded-[12px] border border-emerald-500/20 bg-emerald-500/[0.04] p-3">
        <div className="flex items-center gap-2">
          <span className="inline-flex h-5 items-center rounded-md bg-emerald-500/15 px-1.5 font-mono text-[10px] font-bold text-emerald-700 dark:text-emerald-300">03</span>
          <b className="text-xs font-semibold text-foreground">强模型终审冻结</b>
        </div>
        <p className={muted + ' mt-1.5 leading-relaxed'}>{profile.config.formal ? '综合验证集 RankIC、配对增量与分板块稳健性决定是否冻结，至少 ' : '综合开发验证表现终审，至少 '}{agent.min_validation_days} 个有效验证日</p>
      </div>
    </div>
    <details>
      <summary className="cursor-pointer text-primary">
        本次预算 · 强模型 {budget.supervisor_max_calls} 次 / {budget.supervisor_max_tokens.toLocaleString()} Token
        · WorkBuddy {budget.max_calls} 次 / {budget.worker_max_tokens.toLocaleString()} Token</summary>
      <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {limits.map(([key, label]) => <label key={key}>{label}
          <input className={input} type="number" min="1" step="1" value={budget[key] || ''}
            onChange={event => onBudget({ ...budget, [key]: Number(event.target.value) })} />
        </label>)}
      </div>
      <p className={muted + ' mt-2'}>续跑累计已用额度。缺少服务商用量时按预留量估算，预算不足会暂停。</p>
    </details>
    <p className={muted}>{profile.supervisor?.protocol === 'agent'
      ? '启动后研究方向、研报节选和开发集摘要会写入本机收件箱，由 Antigravity 审阅；WorkBuddy 执行任务可能计费。'
      : '启动后会向强模型发送研究方向、研报节选和开发集摘要，向 WorkBuddy 发送执行任务。两方均可能计费。'}</p>
  </fieldset>;
}

export function ResearchReview({ state }: { state: ResearchState }) {
  const format = (value: number | null) => value == null ? '—' : value.toFixed(4);
  return <div className="wb-subcard mt-3 min-w-0 space-y-3 p-4 text-sm">
    <div className="flex flex-wrap justify-between gap-2">
      <h4 className="text-sm font-semibold text-foreground">双模型协同研究记录</h4>
      <span className={muted}>已验证 {state.evaluated ?? 0} / {state.candidates ?? 0} 个候选 · 复用 {state.reused} 次响应</span>
    </div>
    <div className="grid gap-2.5 md:grid-cols-2">
      {(['supervisor', 'worker'] as const).map(role => {
        const used = state.usage[role];
        return <div key={role} className="rounded-[12px] bg-muted/70 p-3">
          <p className="break-all text-xs font-medium text-foreground">{role === 'supervisor' ? '强模型 · ' + state.model : 'WorkBuddy · ' + state.worker}</p>
          <p className={muted + ' mt-0.5 tabular-nums'}>{used.calls} / {used.max_calls} 次 · {used.tokens} / {used.max_tokens} Token
            {used.estimated > 0 && '（含估算）'}</p>
        </div>;
      })}
    </div>
    {state.decisions.map(item => <div key={item.step} className="space-y-1 break-words border-l-2 border-primary/50 pl-3">
      <div className="font-medium">{item.step}　{item.action && actions[item.action]} {item.candidate}</div>
      <p>{item.hypothesis || item.reason}</p>
      {item.mechanism && <p className={muted}>机制　{item.mechanism}</p>}
      {item.control && <p className={muted}>对照　{item.control}</p>}
      {item.falsifier && <p className={muted}>证伪　{item.falsifier}</p>}
      {item.tasks?.map((task, index) => <p className={muted} key={index}>任务 {index + 1}　{task}</p>)}
      {item.focus && <p className={muted}>后续检验　{item.focus}</p>}
    </div>)}
    {state.baseline_warning && <p>{state.baseline_warning}</p>}
    {!!state.shortlist?.length && <div className="overflow-x-auto">
      <table className="w-full whitespace-nowrap text-left text-xs">
        <thead><tr>{['候选', '有效天数', state.metric === 'mean_instrument_ic' ? '品种 IC' : '日均 RankIC', '较基准差值', '与基准相关性'].map(h =>
          <th className="p-2" key={h}>{h}</th>)}</tr></thead>
        <tbody>{state.shortlist.map(t => <tr className="border-t border-border" key={t.candidate}>
          <td className="p-2">{t.candidate} {state.accepted === t.candidate ? '已批准' : !t.eligible ? '天数不足' : ''}</td>
          <td className="p-2">{t.days}{t.short_sample ? '（短样本）' : ''}</td>
          <td className="p-2">{format(t.quality)}</td><td className="p-2">{format(t.paired_ic_delta)}</td>
          <td className="p-2">{format(t.baseline_score_corr)}</td></tr>)}</tbody>
      </table>
    </div>}
  </div>;
}
