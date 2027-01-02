/* theme.js: light or dark. The build puts it into the head of each page, before the styles, so that no wrong colour
   flashes. Without a choice the site follows the system. A browser can forbid the storage, and then the choice
   holds for this page only. */
{
  const root = document.documentElement, KEY = 'color-scheme', system = matchMedia('(prefers-color-scheme: dark)'), tell = [];
  const stored = act => { try { return act(localStorage); } catch { return null; } };
  let choice = null;
  const use = name => {
    choice = name === 'light' || name === 'dark' ? name : null;
    root.dataset.scheme = choice ?? (system.matches ? 'dark' : 'light');
    tell.forEach(f => f());
  };
  use(stored(s => s.getItem(KEY)));
  system.addEventListener('change', () => use(choice));
  addEventListener('storage', e => { if (e.key === KEY || e.key === null) use(e.newValue); }); // another tab
  window.theme = {
    isDark: () => root.dataset.scheme === 'dark',
    /* To the other one. If that is what the system shows, the site follows the system again. */
    change() {
      const next = theme.isDark() ? 'light' : 'dark', same = (next === 'dark') === system.matches;
      stored(s => same ? s.removeItem(KEY) : s.setItem(KEY, next));
      use(same ? null : next);
    },
    watch: f => tell.push(f),
  };
}
