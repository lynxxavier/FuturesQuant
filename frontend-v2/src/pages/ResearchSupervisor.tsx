import { useState } from 'react';
import { CheckCircle2, SlidersHorizontal } from 'lucide-react';
import { saveSupervisor } from '@/services/api';
import type { AgentBudget, FuturesProfile, ResearchState, SupervisorSettings } from '@/services/api';

const input = 'mt-1 block h-9 w-full min-w-0 rounded-lg border border-border bg-background px-3 text-sm text-foreground focus:border-foreground/40 focus:outline-none focus:ring-2 focus:ring-ring/30';
const muted = 'text-xs text-muted-foreground';
const actions: Record<string, string> = {
  CONTINUE: '继续', REDIRECT: '调整方向', ACCEPT: '批准', STOP: '叫停', REJECT: '未通过',
};

export function budgetOf(agent: FuturesProfile['config']['agent']): AgentBudget {
  const { max_calls, worker_max_tokens, supervisor_max_calls, supervisor_max_tokens } = agent;
  return { max_calls, worker_max_tokens, supervisor_max_calls, supervisor_max_tokens };
}

function EndpointForm({ saved, onSave }: { saved?: SupervisorSettings; onSave: (value: SupervisorSettings) => void }) {
  const [editing, setEditing] = useState(!saved?.ready && !saved?.environment);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [updated, setUpdated] = useState(false);
  return <div className="space-y-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="min-w-0">
        <span className="mr-3 font-medium">强模型</span>
        {saved?.ready ? <span className="inline-flex items-center gap-1 break-all text-primary">
          <CheckCircle2 size={14} />{saved.model} · {saved.environment ? '环境变量' : '已配置'}</span>
          : <span className="text-amber-700 dark:text-amber-300">{saved?.message || '等待本机配置'}</span>}
      </div>
      {saved?.ready && !saved.environment && <button type="button" className="inline-flex items-center gap-1 text-primary"
        onClick={() => { setEditing(!editing); setUpdated(false); }}>
        <SlidersHorizontal size={14} />{editing ? '取消修改' : '更换模型'}</button>}
    </div>
    {saved?.ready && <p className={muted + ' break-all'}>{saved.protocol === 'agent'
      ? '本机 Antigravity Agent · 文件交接（data/agent_inbox），任务会等待其回复'
      : `${saved.baseUrl} · ${saved.protocol === 'responses' ? 'Responses' : 'Chat Completions'}`}</p>}
    {updated && <p role="status" className={muted}>设置已保存，尚未向强模型发起请求。</p>}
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

type SetupProps = {
  profile: FuturesProfile; budget: AgentBudget; onBudget: (budget: AgentBudget) => void;
  onSave: (value: SupervisorSettings) => void; locked: boolean;
};

export function ResearchSetup({ profile, budget, onBudget, onSave, locked }: SetupProps) {
  const agent = profile.config.agent;
  const limits: [keyof AgentBudget, string][] = [
    ['supervisor_max_calls', '强模型调用次数'], ['supervisor_max_tokens', '强模型 Token'],
    ['max_calls', '执行模型调用次数'], ['worker_max_tokens', '执行模型 Token'],
  ];
  return <fieldset disabled={locked} className="wb-subcard mt-3 min-w-0 space-y-4 p-4 text-sm">
    <EndpointForm saved={profile.supervisor} onSave={onSave} />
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
