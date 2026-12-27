// Where to go after a provider sign-in, kept in this tab. A navigation hint only, never a credential.
const KEY = 'evlet.oidc-next';
const MAX_AGE = 5 * 60 * 1000;
// First segments the framework owns (evlet/routing.py, RESERVED): not pages an app mounts.
const RESERVED = new Set(['controls', 'settings', 'api', 'app', 'assets', 'files', 'reports', 'login', 'logout', 'auth', 'setup',
  'health', 'ws', 'form', 'kb', 'docs', 'report', 'dashboard', 'search', 'print']);

/** Controls, the AI consent page or a page an app mounts (Frontend(path=...)), on this origin. Null for anything else. */
export function safeSignInNext(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > 2048 || /[\u0000-\u0020\u007f\\]/.test(value)) return null;
  const mounted = /^\/([a-z0-9][a-z0-9_-]*)(?:\/[A-Za-z0-9_-]+)*\/?(?:\?[^#]*)?$/.exec(value);
  if (mounted && !RESERVED.has(mounted[1])) return value;
  return /^\/controls(\/[a-z]+)?$/.test(value) || /^\/_\/oauth\/authorize\?[^#]*$/.test(value) ? value : null;
}
export function rememberOidcNext(value: unknown) {
  try {
    sessionStorage.removeItem(KEY);
    const next = safeSignInNext(value);
    if (next) sessionStorage.setItem(KEY, JSON.stringify({ next, at: Date.now() }));
  } catch { /* Storage disabled: sign-in still works and lands at the normal start page. */ }
}
export function takeOidcNext(): string | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    sessionStorage.removeItem(KEY);
    if (!raw || raw.length > 2300) return null;
    const value = JSON.parse(raw), age = Date.now() - value.at;
    return typeof value.at === 'number' && age >= 0 && age <= MAX_AGE ? safeSignInNext(value.next) : null;
  } catch { return null; }
}
