// Light, dark or the device's setting. "system" leaves data-theme off, so styles.css follows the device.
// The server writes data-theme on the first paint; applyTheme keeps it in step and sets the evlet_theme
// cookie (only light, dark or system) so the sign-in page opens in the same theme.

import { cell, type Cell } from '../reactive';

export type Theme = 'system' | 'light' | 'dark';
export type Scheme = 'light' | 'dark';

export const THEMES: readonly Theme[] = ['light', 'dark', 'system'];
export const THEME_COOKIE = 'evlet_theme';
const QUERY = '(prefers-color-scheme: dark)';
// The browser bar colour of each theme (the sidebar ground).
const BAR: Record<Scheme, string> = { light: '#f4f5f8', dark: '#14171c' };

export const isTheme = (value: unknown): value is Theme => THEMES.includes(value as Theme);

function media(): MediaQueryList | null {
  try { return typeof window === 'undefined' ? null : window.matchMedia?.(QUERY) ?? null; } catch { return null; }
}

let system: Cell<Scheme> | null = null;

/** The device's scheme, updated live when the operating system setting changes. */
export function systemScheme(): Cell<Scheme> {
  if (system) return system;
  const query = media();
  const value = cell<Scheme>(query?.matches ? 'dark' : 'light', { name: 'theme.system' });
  const changed = (event: { matches: boolean }) => value.set(event.matches ? 'dark' : 'light');
  // Older Safari has only addListener.
  if (query?.addEventListener) query.addEventListener('change', changed); else query?.addListener?.(changed);
  return system = value;
}

/** The scheme a theme shows now: an explicit choice, or the device's for "system". */
export const resolveTheme = (theme: Theme, device: Scheme = systemScheme().get()): Scheme => theme === 'system' ? device : theme;

/** The theme this page was served with: the data-theme the server wrote, else "system". */
export function currentTheme(root: HTMLElement = document.documentElement): Theme {
  const value = root.dataset.theme;
  return value === 'light' || value === 'dark' ? value : 'system';
}

/** Show a theme on the page. An explicit choice wins over the device in both directions. */
export function applyTheme(theme: Theme, root: HTMLElement = document.documentElement) {
  if (!isTheme(theme)) theme = 'system';
  if (theme === 'system') delete root.dataset.theme; else root.dataset.theme = theme;
  const doc = root.ownerDocument;
  for (const meta of Array.from(doc.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]'))) {
    const scheme = theme === 'system' ? ((meta.getAttribute('media') ?? '').includes('dark') ? 'dark' : 'light') : theme;
    meta.content = BAR[scheme];
  }
  try {
    const secure = doc.location?.protocol === 'https:' ? '; secure' : '';
    doc.cookie = `${THEME_COOKIE}=${theme}; path=/; max-age=31536000; samesite=lax${secure}`;
  } catch { /* cookies blocked */ }
}
