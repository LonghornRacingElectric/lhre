'use client';

import { useEffect, useState } from 'react';
import { applyTheme, nextTheme, readTheme, saveTheme, THEME_KEY, type Theme } from '@/lib/theme';

const LABEL: Record<Theme, string> = { auto: 'Auto', light: 'Light', dark: 'Dark' };

const Icon = ({ theme }: { theme: Theme }) => (
  <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {theme === 'light' && <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" /></>}
    {theme === 'dark' && <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />}
    {theme === 'auto' && <><rect x="2" y="4" width="20" height="13" rx="2" /><path d="M8 21h8M12 17v4" /></>}
  </svg>
);

/** The site's light/dark switch, for the navbar. It cycles Auto (follow the OS), Light and Dark. */
export default function ThemeToggle({ className = '' }: { className?: string }) {
  const [theme, setTheme] = useState<Theme>('auto');

  useEffect(() => {
    setTheme(readTheme());
    // Follow the OS while the choice is Auto, and follow a change made in another tab.
    const mq = matchMedia('(prefers-color-scheme: dark)');
    const onOs = () => { if (readTheme() === 'auto') applyTheme('auto'); };
    const onStorage = (e: StorageEvent) => { if (e.key === THEME_KEY) { const t = readTheme(); setTheme(t); applyTheme(t); } };
    mq.addEventListener('change', onOs);
    window.addEventListener('storage', onStorage);
    return () => { mq.removeEventListener('change', onOs); window.removeEventListener('storage', onStorage); };
  }, []);

  const cycle = () => {
    const next = nextTheme(theme);
    setTheme(next);
    saveTheme(next);
    applyTheme(next);
  };

  return (
    <button
      type="button"
      onClick={cycle}
      aria-label={`Theme: ${LABEL[theme]}. Switch to ${LABEL[nextTheme(theme)]}`}
      title={`Theme: ${LABEL[theme]} (click for ${LABEL[nextTheme(theme)]})`}
      className={`inline-flex items-center gap-1.5 rounded-full border border-white/15 px-2.5 py-0.5 text-xs text-gray-300 transition-colors hover:border-white/30 hover:bg-white/10 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#d97757] ${className}`}
    >
      <Icon theme={theme} />
      <span className="hidden lg:inline">{LABEL[theme]}</span>
    </button>
  );
}
