/* One light/dark setting for the whole site, set from the navbar (components/ThemeToggle.tsx).
   The choice is `auto` (follow the OS), `light` or `dark`. The page carries the result on <html> as
   data-theme="light" or "dark", so every stylesheet reads a single attribute and never the OS directly. */

export type Theme = "auto" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

export const THEME_KEY = "lhr-theme";
/** Dispatched on window after the theme changes, so canvases that cache their colours can repaint. */
export const THEME_EVENT = "lhr-theme-change";

const ORDER: Theme[] = ["auto", "light", "dark"];
export const nextTheme = (t: Theme): Theme => ORDER[(ORDER.indexOf(t) + 1) % ORDER.length];

export const resolveTheme = (t: Theme, osDark: boolean): ResolvedTheme => (t === "auto" ? (osDark ? "dark" : "light") : t);

const isTheme = (v: unknown): v is Theme => v === "auto" || v === "light" || v === "dark";

/**
 * The saved choice. Before this setting, LAPDOG kept its own under `driveday:theme` (a JSON string) and Trackside Live
 * kept `motec-theme` ("light" or "dark"), so a choice made there still counts until the navbar saves one.
 */
export function readTheme(storage: Pick<Storage, "getItem"> = localStorage): Theme {
  try {
    const own = storage.getItem(THEME_KEY);
    if (isTheme(own)) return own;
    const lapdog = JSON.parse(storage.getItem("driveday:theme") ?? "null");
    if (isTheme(lapdog)) return lapdog;
    const trackside = storage.getItem("motec-theme");
    if (trackside === "light" || trackside === "dark") return trackside;
  } catch { /* storage blocked: follow the OS */ }
  return "auto";
}

export function saveTheme(t: Theme, storage: Pick<Storage, "setItem"> = localStorage) {
  try { storage.setItem(THEME_KEY, t); } catch { /* the choice still applies until the page closes */ }
}

/** Put the result on <html>, and tell the page. `themePref` keeps the choice, for the toggle's label. */
export function applyTheme(t: Theme, osDark = matchMedia("(prefers-color-scheme: dark)").matches): ResolvedTheme {
  const resolved = resolveTheme(t, osDark);
  const root = document.documentElement;
  root.dataset.theme = resolved;
  root.dataset.themePref = t;
  window.dispatchEvent(new CustomEvent(THEME_EVENT, { detail: { theme: t, resolved } }));
  return resolved;
}

/**
 * Runs in <head> before the page paints, so a saved choice never flashes the other theme. It repeats readTheme and
 * resolveTheme in plain JavaScript, because nothing from this module is loaded yet.
 */
export const THEME_INIT_SCRIPT = `(function(){try{var s=localStorage,t=s.getItem("${THEME_KEY}");if(t!=="auto"&&t!=="light"&&t!=="dark"){try{t=JSON.parse(s.getItem("driveday:theme")||"null")}catch(e){t=null}if(t!=="auto"&&t!=="light"&&t!=="dark"){t=s.getItem("motec-theme");if(t!=="light"&&t!=="dark")t="auto"}}var d=t==="dark"||(t==="auto"&&matchMedia("(prefers-color-scheme: dark)").matches);var r=document.documentElement;r.dataset.theme=d?"dark":"light";r.dataset.themePref=t}catch(e){}})();`;
