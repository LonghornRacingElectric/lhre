// Light or dark. This runs in the head, before the first picture, so that no wrong color flashes. It is a file
// and not a part of the page, because the Content-Security-Policy allows no script inside the page.
// Without a choice the site follows the system. A browser can forbid the storage, and then the choice holds
// for this page only.
{
  const root = document.documentElement, KEY = 'color-scheme';
  const stored = act => { try { return act(localStorage); } catch { return null; } };
  const set = name => { if (name === 'light' || name === 'dark') root.dataset.scheme = name; else delete root.dataset.scheme; };
  const system = matchMedia('(prefers-color-scheme: dark)');
  set(stored(s => s.getItem(KEY)));
  window.theme = {
    isDark: () => root.dataset.scheme ? root.dataset.scheme === 'dark' : system.matches,
    /** Change to the other one. If that is what the system shows, the site follows the system again. */
    change() {
      const dark = !this.isDark();
      set(dark === system.matches ? null : dark ? 'dark' : 'light');
      stored(s => dark === system.matches ? s.removeItem(KEY) : s.setItem(KEY, dark ? 'dark' : 'light'));
    },
    /** `tell` runs when the system changes, or another tab. */
    watch(tell) {
      system.addEventListener('change', tell);
      addEventListener('storage', e => { if (e.key === KEY || e.key === null) { set(e.newValue); tell(); } });
    },
  };
}
