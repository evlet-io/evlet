// Light, dark and system themes: applying one, following the device live, and the choice saved as a Settings
// preference from the sidebar, the account menu, the command palette and Settings.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { applyTheme, currentTheme, resolveTheme } from '../ui/theme';
import { readConfig } from '../app/config';
import { adminRoutes, byText, click, requests, screen, start, stopAll, text, typeInto, until, type Route } from './screens-helpers';
import { copy } from './server';
import { restoreMedia } from './app-helpers';

afterEach(() => {
  stopAll();
  restoreMedia();
  document.head.querySelectorAll('meta[name="theme-color"]').forEach(meta => meta.remove());
  document.cookie = 'evlet_theme=; max-age=0; path=/';
});

/** A device whose colour scheme the test can change. */
function device(dark: boolean) {
  const listeners = new Set<(event: { matches: boolean }) => void>();
  const query = { matches: dark, media: '(prefers-color-scheme: dark)', addEventListener: (_: string, listener: any) => listeners.add(listener), removeEventListener: vi.fn() };
  window.matchMedia = vi.fn(() => query) as any;
  return { set(next: boolean) { query.matches = next; listeners.forEach(listener => listener({ matches: next })); } };
}

describe('applying a theme', () => {
  it('sets data-theme for a choice, leaves it off for system, and keeps the bar colour and cookie in step', () => {
    document.head.insertAdjacentHTML('beforeend', '<meta name="theme-color" media="(prefers-color-scheme: light)" content="#f4f5f8"><meta name="theme-color" media="(prefers-color-scheme: dark)" content="#14171c">');
    const bars = () => [...document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')].map(meta => meta.content);
    applyTheme('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(currentTheme()).toBe('dark');
    expect(bars()).toEqual(['#14171c', '#14171c']);
    expect(document.cookie).toContain('evlet_theme=dark');
    applyTheme('light');
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(bars()).toEqual(['#f4f5f8', '#f4f5f8']);
    applyTheme('system');
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(currentTheme()).toBe('system');
    expect(bars()).toEqual(['#f4f5f8', '#14171c']);
    expect(document.cookie).toContain('evlet_theme=system');
    // Anything else counts as system.
    applyTheme('sepia' as any);
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });

  it.each([['light', 'dark', 'light'], ['dark', 'light', 'dark'], ['system', 'dark', 'dark'], ['system', 'light', 'light']] as const)(
    'resolves %s on a %s device to %s', (theme, scheme, wanted) => expect(resolveTheme(theme, scheme)).toBe(wanted));

  it('reads the theme the server painted the page in from the config block', () => {
    const page = document.implementation.createHTMLDocument();
    page.head.innerHTML = '<script id="evlet-config" type="application/json">{"theme":"dark"}</script>';
    expect(readConfig(page).theme).toBe('dark');
    page.head.innerHTML = '<script id="evlet-config" type="application/json">{"theme":"neon"}</script>';
    expect(readConfig(page).theme).toBe('system');
    expect(readConfig(document.implementation.createHTMLDocument()).theme).toBe('system');
  });
});

const withTheme = (theme: string) => { const value = copy(screen.settings_me); (value.body as any).prefs.theme = theme; return value; };
const routes = (theme: string, extra: Route[] = []): Route[] => [...extra, ...adminRoutes(), ['GET', /\/api\/_settings\/me$/, withTheme(theme)],
  ['PATCH', /\/api\/_settings\/me\/prefs$/, screen.settings_prefs]];
const themeBodies = (sent: any[]) => requests(sent, 'PATCH', /\/me\/prefs$/).map(item => item.body).filter(body => 'theme' in body);
const themeButton = (host: Element) => host.querySelector<HTMLButtonElement>('.side-foot .theme-btn');

describe('choosing a theme', () => {
  it('opens in the saved theme and switches from the sidebar and the account menu', async () => {
    const { host, sent } = start(routes('dark'), '/docs');
    await until(() => expect(themeButton(host)).not.toBeNull());
    expect(document.documentElement.dataset.theme).toBe('dark');
    const button = themeButton(host)!;
    expect(button.getAttribute('aria-label')).toBe('Switch to light theme');
    click(button);
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(button.getAttribute('aria-label')).toBe('Switch to dark theme');
    await until(() => expect(themeBodies(sent)).toEqual([{ theme: 'light' }]));
    click(host.querySelector('.me'));
    click(byText(document.body, '.pop [role="menuitem"]', 'Dark theme'));
    expect(document.documentElement.dataset.theme).toBe('dark');
    await until(() => expect(themeBodies(sent)).toEqual([{ theme: 'light' }, { theme: 'dark' }]));
  });

  it('puts the earlier theme back when the server refuses the change', async () => {
    const refused = { status: 422, etag: null, body: { error: 'Choose one of the options.', fields: { theme: 'Choose one of the options.' } } };
    const { host } = start(routes('light', [['PATCH', /\/api\/_settings\/me\/prefs$/, refused]]), '/docs');
    await until(() => expect(themeButton(host)).not.toBeNull());
    click(themeButton(host));
    expect(document.documentElement.dataset.theme).toBe('dark');
    await until(() => expect(document.documentElement.dataset.theme).toBe('light'));
  });

  it('offers Light, Match my device and Dark in Settings, with their pictures, and saves the choice', async () => {
    const { host, sent } = start(routes('light'), '/settings/appearance');
    await until(() => expect(byText(host, '.set-choice', /^Dark/)).not.toBeNull());
    const choices = host.querySelector('.set-choices')!.querySelectorAll<HTMLButtonElement>('.set-choice');
    expect([...choices].map(choice => text(choice.querySelector('strong')))).toEqual(['Light', 'Match my device', 'Dark']);
    expect([...choices].some(choice => choice.disabled)).toBe(false);
    expect([...choices].map(choice => choice.querySelector('.set-thumb')?.className)).toEqual(['set-thumb light', 'set-thumb system', 'set-thumb dark']);
    // Match my device shows half of each.
    expect([...choices[1].querySelectorAll('.set-thumb.system > .set-thumb')].map(item => item.className)).toEqual(['set-thumb light', 'set-thumb dark']);
    click(choices[2]);
    await until(() => expect(document.documentElement.dataset.theme).toBe('dark'));
    expect(choices[2].getAttribute('aria-pressed')).toBe('true');
    click(choices[1]);
    await until(() => expect(document.documentElement.dataset.theme).toBeUndefined());
    expect(themeBodies(sent)).toEqual([{ theme: 'dark' }, { theme: 'system' }]);
  });

  it('switches from the command palette', async () => {
    const { host, sent } = start(routes('light'), '/docs');
    await until(() => expect(themeButton(host)).not.toBeNull());
    click(host.querySelector('.top-search .ts-search'));
    typeInto(document.querySelector<HTMLInputElement>('.modal input')!, 'dark theme');
    await until(() => expect(byText(document.body, '.modal [role="option"], .modal button', /Switch to dark theme/)).not.toBeNull());
    click(byText(document.body, '.modal [role="option"], .modal button', /Switch to dark theme/));
    expect(document.documentElement.dataset.theme).toBe('dark');
    await until(() => expect(themeBodies(sent)).toEqual([{ theme: 'dark' }]));
  });
});

describe('following the device', () => {
  // theme.ts reads the device setting once per page, so these load the modules fresh over a device the test controls.
  it('updates the system scheme live', async () => {
    vi.resetModules();
    const os = device(false);
    const { systemScheme } = await import('../ui/theme');
    const scheme = systemScheme();
    expect(scheme.get()).toBe('light');
    os.set(true);
    expect(scheme.get()).toBe('dark');
    os.set(false);
    expect(scheme.get()).toBe('light');
  });

  it('on system, the sidebar button offers the other side of what the device shows', async () => {
    vi.resetModules();
    const os = device(false);
    const fresh = await import('./screens-helpers');
    try {
      const { host, sent } = fresh.start(routes('system'), '/docs');
      await until(() => expect(themeButton(host)).not.toBeNull());
      expect(document.documentElement.dataset.theme).toBeUndefined();
      const button = themeButton(host)!;
      os.set(true);
      expect(button.getAttribute('aria-label')).toBe('Switch to light theme');
      os.set(false);
      expect(button.getAttribute('aria-label')).toBe('Switch to dark theme');
      click(button);
      expect(document.documentElement.dataset.theme).toBe('dark');
      await until(() => expect(themeBodies(sent)).toEqual([{ theme: 'dark' }]));
    } finally { fresh.stopAll(); }
  });
});
