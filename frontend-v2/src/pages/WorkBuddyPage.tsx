import { useEffect, useState } from 'react';
import { ExternalLink, Maximize2, Minimize2, RefreshCw, Unplug } from 'lucide-react';

const MANAGER = 'http://127.0.0.1:7864';
const DASHBOARD = MANAGER + '/dashboard';
const LOCAL_APP = 'http://127.0.0.1:3000';
const local = window.location.origin === LOCAL_APP;
const action = 'inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-primary';

const states = {
  checking: ['正在连接', 'bg-slate-400'],
  online: ['代理在线', 'bg-emerald-500'],
  upstreamDown: ['上游未连接', 'bg-amber-500'],
  offline: ['管理服务未连接', 'bg-red-500'],
  external: ['需从本机访问', 'bg-amber-500'],
};

export function WorkBuddyPage({ active }: { active: boolean }) {
  const [status, setStatus] = useState<keyof typeof states>(local ? 'checking' : 'external');
  const [revision, setRevision] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const [label, dot] = states[status];

  // Only the public readiness bits cross origins. Login and management stay in the frame.
  useEffect(() => {
    if (!active || !local) return;
    let disposed = false;
    let timer: number | undefined;
    let request: AbortController | undefined;
    async function check() {
      if (document.hidden || disposed) return;
      const controller = new AbortController();
      request = controller;
      const timeout = window.setTimeout(() => controller.abort(), 7000);
      try {
        const response = await fetch(MANAGER + '/healthz', {
          cache: 'no-store', credentials: 'omit', redirect: 'error', signal: controller.signal,
        });
        const info = response.ok ? await response.json() : null;
        if (info?.service !== 'workbuddy-manager' || typeof info.upstream_ok !== 'boolean') {
          throw new Error('Unexpected WorkBuddy health response');
        }
        if (!disposed) setStatus(info.upstream_ok ? 'online' : 'upstreamDown');
      } catch {
        if (!disposed) setStatus('offline');
      } finally {
        window.clearTimeout(timeout);
        request = undefined;
        if (!disposed) timer = window.setTimeout(check, 30000);
      }
    }
    function resume() {
      window.clearTimeout(timer);
      if (!request) void check();
    }
    void check();
    document.addEventListener('visibilitychange', resume);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      request?.abort();
      document.removeEventListener('visibilitychange', resume);
    };
  }, [active, revision]);

  function reload() {
    setStatus('checking');
    setRevision(value => value + 1);
  }

  const connected = status === 'online' || status === 'upstreamDown';
  return (
    <section aria-label="WorkBuddy 管理台" className={(expanded ? 'fixed inset-0 z-50' : 'h-full') + ' flex min-h-0 flex-col bg-background'}>
      <div className="flex min-h-12 shrink-0 items-center justify-between gap-2 border-b border-border px-2 sm:px-5">
        <div className="flex items-center gap-3">
          <h2 className="hidden text-sm font-semibold sm:block">WorkBuddy Manager</h2>
          <span role="status" className="inline-flex items-center gap-2 whitespace-nowrap text-xs text-muted-foreground">
            <span className={'h-2 w-2 rounded-full ' + dot} />{label}
          </span>
        </div>
        <div className="flex items-center gap-1">
          {local && <button type="button" className={action} onClick={reload} title="重新加载管理首页" aria-label="重新加载管理首页">
            <RefreshCw className={'h-4 w-4 ' + (status === 'checking' ? 'animate-spin' : '')} />
            <span className="hidden sm:inline">刷新</span>
          </button>}
          <a className={action} href={DASHBOARD} target="_blank" rel="noopener noreferrer" title="在新窗口打开 WorkBuddy">
            <ExternalLink className="h-4 w-4" />独立打开
          </a>
          <button type="button" className={action} aria-pressed={expanded} onClick={() => setExpanded(value => !value)}
            aria-label={expanded ? '退出全屏' : '全屏管理'} title={expanded ? '退出全屏' : '全屏管理'}>
            {expanded ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
            <span className="hidden sm:inline">{expanded ? '退出全屏' : '全屏'}</span>
          </button>
        </div>
      </div>
      {connected && (
        <iframe title="WorkBuddy Manager" className="min-h-0 w-full flex-1 border-0"
          src={DASHBOARD} allow="clipboard-write" referrerPolicy="no-referrer"
          sandbox="allow-same-origin allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals" />
      )}
      {status === 'checking' && <div className="grid flex-1 place-items-center text-sm text-muted-foreground">正在连接本机 WorkBuddy…</div>}
      {(status === 'offline' || status === 'external') && (
        <div className="grid flex-1 place-items-center px-6">
          <div className="max-w-md space-y-4 text-center">
            <Unplug className="mx-auto h-8 w-8 text-muted-foreground" />
            <h3 className="text-lg font-semibold">{local ? '暂时无法连接 WorkBuddy' : '请使用本机研究台'}</h3>
            <p className="text-sm leading-6 text-muted-foreground">{local
              ? '请确认 WorkBuddy Manager 正在本机 7864 端口运行，且已启用 FuturesQuant 嵌入。服务恢复后会自动重连。'
              : '管理页只允许本机 FuturesQuant 嵌入。请在运行 WorkBuddy 的电脑上打开研究台。'}</p>
            {local ? <button type="button" onClick={reload} className="rounded-lg bg-primary px-4 py-2 text-sm text-primary-foreground">重新连接</button>
              : <a className="inline-block text-sm text-primary hover:underline" href={LOCAL_APP + '/#workbuddy'}>打开本机研究台</a>}
          </div>
        </div>
      )}
    </section>
  );
}
