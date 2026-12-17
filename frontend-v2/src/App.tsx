import { useEffect, useState } from 'react';
import { Layout, resolveSection } from '@/components/layout/Layout';
import { FuturesPage } from '@/pages/FuturesPage';
import { WorkBuddyPage } from '@/pages/WorkBuddyPage';

export function App() {
  const [hash, setHash] = useState(window.location.hash || '#overview');
  const [theme, setTheme] = useState<'light' | 'dark'>(() =>
    localStorage.getItem('fq-theme-mode') === 'dark' ? 'dark' : 'light',
  );
  const [hasRunningTask, setHasRunningTask] = useState(false);

  const section = resolveSection(hash);
  const manager = section === 'workbuddy';

  useEffect(() => {
    const sync = () => setHash(window.location.hash || '#overview');
    window.addEventListener('hashchange', sync);
    return () => window.removeEventListener('hashchange', sync);
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    root.classList.remove('fq-theme');
    root.classList.toggle('dark', !manager && theme === 'dark');
  }, [manager, theme]);

  useEffect(() => {
    if (!manager) window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
  }, [section, manager]);

  const toggleTheme = () => {
    setTheme(prev => {
      const next = prev === 'dark' ? 'light' : 'dark';
      localStorage.setItem('fq-theme-mode', next);
      return next;
    });
  };

  // Keep both FuturesPage and WorkBuddyPage mounted so state and sessions survive tab switches.
  return <Layout section={section} theme={theme} onToggleTheme={toggleTheme} hasRunningTask={hasRunningTask}>
    <div hidden={manager}>
      <FuturesPage section={manager ? 'overview' : section} onRunningChange={setHasRunningTask} />
    </div>
    <div hidden={!manager} className="h-full">
      <WorkBuddyPage active={manager} />
    </div>
  </Layout>;
}
