import type { ReactNode } from 'react';
import {
  Database, FlaskConical, HardDrive, History, LayoutDashboard,
  Moon, Network, Sparkles, Sun,
} from 'lucide-react';
import { BrandIcon } from './BrandIcon';

export type NavSection = 'overview' | 'mining' | 'backtest' | 'runs' | 'factors' | 'data' | 'workbuddy';

const primaryNav: Array<{ id: NavSection; href: string; label: string; icon: typeof LayoutDashboard }> = [
  { id: 'overview', href: '#overview', label: '总览', icon: LayoutDashboard },
  { id: 'mining', href: '#mining', label: '因子挖掘', icon: Sparkles },
  { id: 'backtest', href: '#backtest', label: '回测诊断', icon: FlaskConical },
  { id: 'runs', href: '#runs', label: '运行记录', icon: History },
  { id: 'factors', href: '#factors', label: '因子库', icon: Database },
];

const systemNav: Array<{ id: NavSection; href: string; label: string; icon: typeof HardDrive }> = [
  { id: 'data', href: '#data', label: '数据配置', icon: HardDrive },
  { id: 'workbuddy', href: '#workbuddy', label: 'WorkBuddy', icon: Network },
];

export function resolveSection(hash: string): NavSection {
  const clean = hash.replace(/^#/, '');
  if (clean === 'research' || clean === 'tokens') return 'mining';
  if (clean === 'overview' || clean === 'mining' || clean === 'backtest' || clean === 'runs'
      || clean === 'factors' || clean === 'data' || clean === 'workbuddy') {
    return clean;
  }
  return 'overview';
}

type Props = {
  section: NavSection;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
  hasRunningTask?: boolean;
  children: ReactNode;
};

export function Layout({ section, theme, onToggleTheme, hasRunningTask, children }: Props) {
  const embedded = section === 'workbuddy';

  const renderItem = ({ id, href, label, icon: Icon }: typeof primaryNav[number]) => {
    const active = section === id;
    return (
      <a
        key={id}
        href={href}
        title={label}
        aria-current={active ? 'page' : undefined}
        className={'relative flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium transition-all duration-200 ' + (
          active
            ? 'bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-sm shadow-indigo-500/30'
            : 'text-muted-foreground hover:bg-background/80 hover:text-foreground'
        )}
      >
        <Icon className={'h-3.5 w-3.5 ' + (active ? 'text-white' : '')} />
        <span className={active ? '' : 'hidden md:inline'}>{label}</span>
        {id === 'mining' && hasRunningTask && (
          <span className={'h-1.5 w-1.5 rounded-full animate-pulse ' + (active ? 'bg-amber-300' : 'bg-emerald-500')} aria-label="运行中" />
        )}
      </a>
    );
  };

  return (
    <div className={embedded
      ? 'flex h-[100dvh] flex-col overflow-hidden bg-background text-foreground'
      : 'fq-canvas min-h-screen text-foreground'}>
      <header className="wb-header sticky top-0 z-40 shrink-0">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-3 px-4 py-2.5 sm:px-6 md:px-8">
          <a href="#overview" aria-label="FuturesQuant 总览" className="group flex shrink-0 items-center gap-2.5">
            <div className="relative">
              <BrandIcon className="h-9 w-9 rounded-[11px] shadow-md shadow-indigo-950/20 ring-1 ring-indigo-500/20 transition-transform duration-200 group-hover:scale-[1.04]" />
              {hasRunningTask && (
                <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full border-2 border-card bg-emerald-500" />
              )}
            </div>
            <div className="hidden lg:block leading-tight">
              <div className="flex items-center gap-1.5">
                <span className="bg-gradient-to-r from-foreground via-indigo-700 to-violet-700 bg-clip-text text-sm font-bold tracking-[-0.02em] text-transparent dark:from-white dark:via-indigo-200 dark:to-violet-300">
                  FuturesQuant
                </span>
                <span className="rounded-full bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-600 ring-1 ring-indigo-500/20 dark:text-indigo-300">
                  PRO
                </span>
              </div>
              <div className="text-[11px] text-muted-foreground">全市场期货多因子研究台</div>
            </div>
          </a>

          <div className="flex min-w-0 items-center gap-2">
            <nav aria-label="主导航" className="flex min-w-0 items-center gap-1 overflow-x-auto whitespace-nowrap rounded-full border border-border/75 bg-secondary/75 p-1 shadow-inner">
              <div className="flex items-center gap-0.5">{primaryNav.map(renderItem)}</div>
              <span className="mx-1 h-4 w-px shrink-0 bg-border" aria-hidden="true" />
              <div className="flex items-center gap-0.5">{systemNav.map(renderItem)}</div>
            </nav>
            {!embedded && (
              <button
                type="button"
                onClick={onToggleTheme}
                title={theme === 'dark' ? '切换浅色外观' : '切换深色外观'}
                aria-label={theme === 'dark' ? '切换浅色外观' : '切换深色外观'}
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-border/75 bg-card text-muted-foreground shadow-sm transition hover:border-indigo-500/40 hover:text-indigo-600 dark:hover:text-indigo-300"
              >
                {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
              </button>
            )}
          </div>
        </div>
      </header>
      <main className={embedded ? 'min-h-0 flex-1' : 'pb-16 pt-6'}>{children}</main>
    </div>
  );
}
