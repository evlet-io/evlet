// Signing in and out, and where the app opens: the login screen, first-run setup, the first password and two-step set-up,
// company (OIDC) sign-in and its return address, the cold load, the start page and the addresses the server serves.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createClient } from '../api';
import { rememberOidcNext, safeSignInNext, takeOidcNext } from '../app/signin-return';
import { adminRoutes, byText, click, recorded, requests, screen, start, stopAll, text, typeInto, until, type Route } from './screens-helpers';
import { copy, server } from './server';
import { deferred, memoryStorage, mountApp, type Mounted } from './app-helpers';
import oidc from './oidc-fixture.json';

const mounted: Mounted[] = [];
afterEach(() => { stopAll(); mounted.splice(0).forEach(app => app.stop()); });

const submit = (host: HTMLElement) => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
const reply = (body: unknown, status = 200) => ({ status, body, etag: null });
const anonymous = (extra: Record<string, unknown> = {}) => reply({ ...(recorded.session_anonymous.body as object), ...extra });
const firstList: Route = ['GET', /\/api\/customer\?/, screen.customers_page1];
const noDocs = () => { const session = copy(recorded.session); (session.body as any).application.docs = null; return session; };
const noModels = () => { const value = copy(screen.schema); (value.body as any).models = []; return value; };

describe('the login screen', () => {
  it('says why a sign-in failed, then signs in, lands on the first list and keeps Docs one click away', async () => {
    let signedIn = false;
    const { host, sent } = start([
      ['GET', /\/api\/auth\/session$/, () => signedIn ? recorded.session : recorded.session_anonymous],
      ['POST', /\/api\/auth\/login$/, sent => sent.body.password === 'right password' ? (signedIn = true, recorded.login) : recorded.login_failed],
      ['GET', /\/api\/schema$/, screen.schema], firstList,
    ], '/');
    await until(() => expect(host.querySelector('h1')?.textContent).toBe('Welcome back'));
    expect(host.querySelector('#ev-password')!.getAttribute('autocomplete')).toBe('current-password');
    typeInto(host.querySelector<HTMLInputElement>('#ev-username')!, 'admin');
    typeInto(host.querySelector<HTMLInputElement>('#ev-password')!, 'wrong');
    submit(host);
    await until(() => expect(text(host.querySelector('[role="alert"]'))).toBe('Invalid username or password'));
    typeInto(host.querySelector<HTMLInputElement>('#ev-password')!, 'right password');
    submit(host);
    // Docs are on in development, yet sign-in lands on the first list.
    await until(() => expect(location.pathname).toBe('/app/customer'));
    await until(() => expect(text(host.querySelector('.nav-item.active'))).toBe('Customers'));
    const login = requests(sent, 'POST', /\/api\/auth\/login$/).pop()!;
    expect(login.body).toEqual({ username: 'admin', password: 'right password' });
    expect(login.headers['x-evlet-request']).toBe('1');
    click(byText(host, '.nav-item', 'Docs'));
    await until(() => expect(text(host.querySelector('.ph h1'))).toBe('Build with Evlet'));
    expect(location.pathname).toBe('/docs');
    expect(text(host.querySelector('.nav-item.active'))).toBe('Docs');
  });

  it('starts with the administrator username config.py names, focuses the password and offers no shortcut', async () => {
    const { host, sent } = start([
      ['GET', /\/api\/auth\/session$/, () => anonymous({ sign_in: { username: 'admin' } })],
      ['POST', /\/api\/auth\/login$/, recorded.login], ['GET', /\/api\/schema$/, screen.schema], firstList,
    ], '/login');
    await until(() => expect(host.querySelector<HTMLInputElement>('#ev-username')?.value).toBe('admin'));
    expect(host.querySelector('#ev-password')!.hasAttribute('autofocus')).toBe(true);
    expect(byText(host, 'button', /administrator/i)).toBeFalsy();
    typeInto(host.querySelector<HTMLInputElement>('#ev-password')!, 'a long enough password');
    submit(host);
    await until(() => expect(location.pathname).toBe('/app/customer'));
    expect(requests(sent, 'POST', /\/api\/auth\/login$/)[0].body).toEqual({ username: 'admin', password: 'a long enough password' });
  });

  it.each([['/login?user=sara', 'sara'], ['/login', '']])('fills the username from ?user= (%s)', async (path, wanted) => {
    const { host } = start([['GET', /\/api\/auth\/session$/, recorded.session_anonymous]], path);
    await until(() => expect(host.querySelector('#ev-username')).toBeTruthy());
    expect(host.querySelector<HTMLInputElement>('#ev-username')!.value).toBe(wanted);
  });
});

describe('first-run setup', () => {
  it('creates the administrator, then signs in with it', async () => {
    let ready = false;
    const { host, sent } = start([
      ['GET', /\/api\/auth\/session$/, () => ready ? recorded.session : screen.session_setup],
      ['POST', /\/api\/auth\/setup$/, () => { ready = true; return screen.setup; }],
      ['POST', /\/api\/auth\/login$/, recorded.login], ['GET', /\/api\/schema$/, screen.schema], firstList,
    ], '/login');
    await until(() => expect(text(host.querySelector('h1'))).toBe('Set up Evlet'));
    expect(text(host.querySelector('.ev-login-card > p'))).toBe('Create the first administrator account.');
    const password = host.querySelector<HTMLInputElement>('#ev-password')!;
    expect(password.getAttribute('minlength')).toBe('15');
    expect(password.getAttribute('autocomplete')).toBe('new-password');
    typeInto(host.querySelector<HTMLInputElement>('#ev-username')!, 'owner');
    typeInto(password, 'a sufficiently long password');
    submit(host);
    await until(() => expect(location.pathname).toBe('/app/customer'));
    expect(sent.filter(item => item.method === 'POST').map(item => new URL(item.url, 'http://x').pathname)).toEqual(['/api/auth/setup', '/api/auth/login']);
    expect(requests(sent, 'POST', /setup$/)[0].body).toEqual({ username: 'owner', password: 'a sufficiently long password' });
  });

  it('asks for the minimum length config.py sets', async () => {
    const { host } = start([['GET', /\/api\/auth\/session$/, () => anonymous({ setup: true, password_min: 1 })]], '/login');
    await until(() => expect(host.querySelector('#ev-password')).toBeTruthy());
    expect(host.querySelector('#ev-password')!.getAttribute('minlength')).toBe('1');
    expect(text(host.querySelector('#ev-password-hint'))).toBe('Any password will do.');
  });
});

describe('the first password of the built-in Administrator', () => {
  const administrator = { id: 1, username: 'admin', role: 'admin' };

  it('checks length and repeat, sets the password, then two-step sign-in, then opens the app', async () => {
    let state: 'link' | 'ticket' | 'in' = 'link';
    const { host, sent } = start([
      ['GET', /\/api\/auth\/session$/, () => state === 'in' ? recorded.session
        : reply({ user: administrator, csrf: 'token', password_needed: true, password_min: 15, application: { name: 'Acme' } })],
      ['POST', /\/api\/auth\/password$/, () => { state = 'ticket'; return reply({ two_step: 'setup', ticket: 'tkt', secret: 'JBSWY3DPEHPK3PXP', uri: 'otpauth://totp/x' }); }],
      ['POST', /\/api\/auth\/login$/, () => { state = 'in'; return reply({ user: administrator, csrf: 'fresh', backup_codes: ['aaaa-bbbb'] }); }],
      ['GET', /\/api\/schema$/, screen.schema], firstList,
    ], '/');
    await until(() => expect(text(host.querySelector('h1'))).toBe('Set your password'));
    expect(text(host.querySelector('.ev-login-card > p'))).toBe('You are signed in as admin. Choose a password to use from now on.');
    expect(text(host.querySelector('#ev-new-password-hint'))).toBe('Use at least 15 characters.');
    typeInto(host.querySelector<HTMLInputElement>('#ev-new-password')!, 'short');
    submit(host);
    await until(() => expect(text(host.querySelector('[role="alert"]'))).toBe('Use at least 15 characters.'));
    typeInto(host.querySelector<HTMLInputElement>('#ev-new-password')!, 'a long enough password');
    typeInto(host.querySelector<HTMLInputElement>('#ev-again-password')!, 'a different password!');
    submit(host);
    await until(() => expect(text(host.querySelector('[role="alert"]'))).toBe("The two passwords don't match."));
    typeInto(host.querySelector<HTMLInputElement>('#ev-again-password')!, 'a long enough password');
    submit(host);
    // Admins need two-step sign-in: the set-up follows straight away.
    await until(() => expect(text(host.querySelector('h1'))).toBe('Set up two-step sign-in'));
    expect(requests(sent, 'POST', /\/api\/auth\/password$/)[0].body).toEqual({ password: 'a long enough password' });
    typeInto(host.querySelector<HTMLInputElement>('#tfa-code')!, '123456');
    submit(host);
    await until(() => expect(location.pathname).toBe('/app/customer'));
    expect(requests(sent, 'POST', /\/api\/auth\/login$/)[0].body).toEqual({ ticket: 'tkt', code: '123456' });
  });

  it('opens the app at once when two-step sign-in is not required', async () => {
    let saved = false;
    const { host } = start([
      ['GET', /\/api\/auth\/session$/, () => saved ? recorded.session : reply({ user: administrator, csrf: 'token', password_needed: true, password_min: 1 })],
      ['POST', /\/api\/auth\/password$/, () => { saved = true; return reply({ password: true }); }],
      ['GET', /\/api\/schema$/, screen.schema], firstList,
    ], '/');
    await until(() => expect(text(host.querySelector('h1'))).toBe('Set your password'));
    expect(text(host.querySelector('#ev-new-password-hint'))).toBe('Any password will do.');
    typeInto(host.querySelector<HTMLInputElement>('#ev-new-password')!, '1');
    typeInto(host.querySelector<HTMLInputElement>('#ev-again-password')!, '1');
    submit(host);
    await until(() => expect(location.pathname).toBe('/app/customer'));
  });
});

// Recorded from a real SQLite instance and a loopback identity provider (oidc-fixture.json).
describe('company sign-in', () => {
  const oidcSession = () => reply(copy(oidc.session));
  const finished = reply(oidc.finish);
  const routes = (extra: Route[] = []): Route[] => [...extra, ['GET', /\/api\/auth\/session$/, oidcSession()], ['GET', /\/api\/schema$/, screen.schema], firstList];

  it('offers a full-navigation provider link beside the local login only when configured', async () => {
    const { host, sent } = start(routes(), '/login');
    await until(() => expect(byText(host, 'a', 'Company sign-in')).not.toBeNull());
    const link = byText<HTMLAnchorElement>(host, 'a', 'Company sign-in')!;
    expect(link.getAttribute('href')).toBe('/_/oidc/start');
    expect(link.rel).toBe('external');
    expect(host.querySelector('#ev-username')).not.toBeNull();
    expect(host.querySelector('#ev-password')).not.toBeNull();
    expect(requests(sent, 'POST', /oidc/)).toHaveLength(0);
    stopAll();
    const plain = start([['GET', /\/api\/auth\/session$/, recorded.session_anonymous]], '/login');
    await until(() => expect(plain.host.querySelector('#ev-username')).not.toBeNull());
    expect(byText(plain.host, 'a', 'Company sign-in')).toBeNull();
  });

  it('never offers a provider start outside the same-origin start route', async () => {
    const value = oidcSession();
    (value.body as any).oidc.start = 'https://untrusted.test/start';
    const { host } = start([['GET', /\/api\/auth\/session$/, value]], '/login');
    await until(() => expect(host.querySelector('#ev-password')).not.toBeNull());
    expect(byText(host, 'a', 'Company sign-in')).toBeNull();
  });

  it('removes the return marker before any request and finishes on /login', async () => {
    const { host, api, sent } = start(routes([['POST', /\/_\/oidc\/finish$/, finished]]), '/login?oidc=finish&user=sara');
    expect(new URLSearchParams(location.search).has('oidc')).toBe(false);
    expect(new URLSearchParams(location.search).get('user')).toBe('sara');
    await until(() => expect(host.querySelector('.app')).not.toBeNull());
    const [finish] = requests(sent, 'POST', /oidc\/finish$/);
    expect(finish.body).toEqual({});
    expect(finish.headers['content-type']).toBe('application/json');
    expect(finish.headers['x-evlet-request']).toBe('1');
    expect(api.csrf).toBe(oidc.finish.csrf);
    expect(requests(sent, 'POST', /api\/auth\/login$/)).toHaveLength(0);
    expect(location.pathname).toBe('/app/customer');
  });

  it('leaves an oidc query field on another route alone and finishes nothing there', async () => {
    const { host, sent } = start(routes(), '/company-access?oidc=finish');
    await until(() => expect(host.querySelector('#ev-password')).not.toBeNull());
    expect(location.search).toBe('?oidc=finish');
    expect(requests(sent, 'POST', /oidc\/finish$/)).toHaveLength(0);
  });

  it('sends a provider two-step challenge through the second-step form', async () => {
    const { host, sent } = start(routes([['POST', /\/_\/oidc\/finish$/, reply(oidc.challenge)], ['POST', /\/api\/auth\/login$/, recorded.login]]), '/login?oidc=finish');
    await until(() => expect(text(host.querySelector('h1'))).toBe('Set up two-step sign-in'));
    typeInto(host.querySelector<HTMLInputElement>('#tfa-code')!, '123456');
    submit(host);
    await until(() => expect(host.querySelector('.app')).not.toBeNull());
    expect(requests(sent, 'POST', /auth\/login$/)[0].body).toEqual({ ticket: oidc.challenge.ticket, code: '123456' });
    expect(location.search).not.toContain('ticket');
  });

  it.each([
    ['a provider error', '/login?oidc=error', [] as Route[], 0],
    ['an expired finish cookie', '/login?oidc=finish', [['POST', /\/_\/oidc\/finish$/, reply({ error: 'Sign in again' }, 401)]] as Route[], 1],
  ])('shows %s generically, ends no other session, and Check connection never finishes again', async (_, path, extra, finishes) => {
    const ended = vi.fn();
    window.addEventListener('evlet-session-ended', ended);
    try {
      const { host, sent } = start(routes(extra), path);
      await until(() => expect(text(host.querySelector('[role="alert"]'))).toContain('Company sign-in did not finish'));
      expect(location.search).toBe('');
      expect(host.querySelector('#ev-password')).not.toBeNull();
      expect(ended).not.toHaveBeenCalled();
      click(byText(host, 'button', 'Check connection'));
      await until(() => expect(requests(sent, 'GET', /auth\/session$/)).toHaveLength(2));
      expect(requests(sent, 'POST', /oidc\/finish$/)).toHaveLength(finishes);
    } finally { window.removeEventListener('evlet-session-ended', ended); }
  });

  it('finishes with same-origin credentials, outside a custom API prefix', async () => {
    const stub = server([['POST', /^\/_\/oidc\/finish$/, finished]]), fetch = vi.fn(stub.fetch);
    const api = createClient({ fetch, api: '/custom-api' });
    await api.finishOidc();
    expect(fetch.mock.calls[0][0]).toBe('/_/oidc/finish');
    expect(fetch.mock.calls[0][1]).toMatchObject({ credentials: 'same-origin', body: '{}' });
    expect(api.csrf).toBe(oidc.finish.csrf);
  });

  it('keeps the checked Controls destination through the provider and two-step round trip', async () => {
    const { host } = start(routes(), '/login?next=%2Fcontrols%2Fusers');
    await until(() => expect(byText(host, 'a', 'Company sign-in')).not.toBeNull());
    const link = byText(host, 'a', 'Company sign-in')!;
    link.addEventListener('click', event => event.preventDefault());
    click(link);
    const saved = sessionStorage.getItem('evlet.oidc-next');
    expect(saved).toContain('/controls/users');
    stopAll();
    sessionStorage.setItem('evlet.oidc-next', saved!);
    const returned = start(routes([['POST', /\/_\/oidc\/finish$/, reply(oidc.challenge)]]), '/login?oidc=finish');
    expect(new URLSearchParams(location.search).get('next')).toBe('/controls/users');
    expect(sessionStorage.getItem('evlet.oidc-next')).toBeNull();
    await until(() => expect(text(returned.host.querySelector('h1'))).toBe('Set up two-step sign-in'));
    expect(new URLSearchParams(location.search).get('next')).toBe('/controls/users');
  });

  it('returns to a page an app mounts', () => {
    for (const value of ['/quotes', '/quotes/', '/crm/customer/01hc1sd9vc1ye?tab=lines']) expect(safeSignInNext(value)).toBe(value);
  });

  it('takes each return hint once and refuses external, stale and oversized ones', () => {
    const consent = '/_/oauth/authorize?client_id=desktop&state=example';
    rememberOidcNext(consent);
    expect(takeOidcNext()).toBe(consent);
    expect(takeOidcNext()).toBeNull();
    for (const value of ['//foreign.test', 'https://foreign.test', '/controls/../other', '/controls\\foreign', '/_/oauth/authorize?' + 'x'.repeat(2048),
      '/quotes/../api', '/quotes//foreign.test', '/api/quote', '/logout', '/quotes#x', '/_/mcp', '/Quotes']) {
      expect(safeSignInNext(value)).toBeNull();
      rememberOidcNext(value);
      expect(takeOidcNext()).toBeNull();
    }
    for (const at of [Date.now() - 300001, Date.now() + 10000]) {
      sessionStorage.setItem('evlet.oidc-next', JSON.stringify({ next: '/controls', at }));
      expect(takeOidcNext()).toBeNull();
      expect(sessionStorage.getItem('evlet.oidc-next')).toBeNull();
    }
  });
});

describe('the cold load', () => {
  it('after a signed-in visit draws the shell outline and asks for the schema alongside the session', async () => {
    const storage = memoryStorage({ 'evlet.signed-in': '1' });
    const held = deferred<void>();
    const app = mountApp([['GET', /\/api\/auth\/session$/, async () => { await held.promise; return copy(recorded.session); }],
      ['GET', /\/api\/schema$/, screen.schema], firstList], '/', { storage });
    mounted.push(app);
    expect(app.host.querySelector('[data-boot="shell"]')).not.toBeNull();
    await until(() => expect(app.sent.some(item => item.url.endsWith('/api/schema'))).toBe(true));
    held.resolve();
    await until(() => expect(location.pathname).toBe('/app/customer'));
    expect(app.sent.filter(item => item.url.endsWith('/api/schema'))).toHaveLength(1);
    expect(storage.getItem('evlet.signed-in')).toBe('1');
  });

  it('without the hint shows the splash and asks only for the session', async () => {
    const app = mountApp([['GET', /\/api\/auth\/session$/, recorded.session_anonymous]], '/login', { dev: false });
    mounted.push(app);
    expect(app.host.querySelector('.ev-connecting:not(.ev-boot)')).not.toBeNull();
    await until(() => expect(app.host.querySelector('#ev-password')).not.toBeNull());
    expect(app.sent.map(item => new URL(item.url, 'http://x').pathname)).toEqual(['/api/auth/session']);
  });

  it('drops the hint once the server says nobody is signed in', async () => {
    const storage = memoryStorage({ 'evlet.signed-in': '1' });
    const signIn = reply({ error: 'Sign in' }, 401);
    const app = mountApp([['GET', /\/api\/auth\/session$/, reply({ user: null, csrf: 'token' })],
      ['GET', /\/api\/schema$/, signIn], ['GET', /\/api\/_settings\/me$/, signIn]], '/login', { storage, dev: false });
    mounted.push(app);
    await until(() => expect(app.host.querySelector('#ev-password')).not.toBeNull());
    expect(storage.getItem('evlet.signed-in')).toBeNull();
  });
});

describe('where the app opens', () => {
  const me = (page: string) => { const value = copy(screen.settings_me); (value.body as any).prefs.start = page; return value; };

  it.each(['/demo/projects', '/', '/app'])('opens the first list at %s, the root or an address no route matches', async path => {
    start([...adminRoutes(), firstList], path);
    await until(() => expect(location.pathname).toBe('/app/customer'));
  });

  it('opens a record from the older /app/model/id/view link', async () => {
    const { host } = start([...adminRoutes(), ['GET', /\/api\/contact\/0000000000001$/, screen.contact_detail],
      ['GET', /\/api\/contact\/0000000000001\/attachments$/, screen.attachments_empty]], '/app/contact/0000000000001/view');
    await until(() => expect([...host.querySelectorAll('.ev-cmp-card .ff')].map(item => item.getAttribute('data-field'))).toEqual(['email', 'phone', 'notes']));
    expect(location.pathname).toBe('/app/contact/0000000000001/view');
  });

  it('says a report the role cannot run is not available and offers the first list instead of Docs', async () => {
    const { host } = start([...adminRoutes(), firstList], '/reports/sales');
    await until(() => expect(text(host.querySelector('.page .empty h3'))).toBe('This page is not available'));
    expect(byText(host, '.page button', 'Open Docs')).toBeFalsy();
    click(byText(host, '.page button', 'Open Customers'));
    await until(() => expect(location.pathname).toBe('/app/customer'));
  });

  it.each([['/', 'order', '/app/order'], ['/login', 'docs', '/docs'], ['/', 'ledger', '/app/customer']])(
    'from %s opens the start page saved in Settings (%s), unless the role cannot open it', async (path, page, wanted) => {
      start([...adminRoutes(), ['GET', /\/api\/(customer|order)\?/, screen.customers_page1], ['GET', /\/api\/_settings\/me$/, me(page)]], path);
      await until(() => expect(location.pathname).toBe(wanted));
    });

  it('opens Docs only when the app has no list yet', async () => {
    const { host } = start([['GET', /\/api\/auth\/session$/, recorded.session], ['GET', /\/api\/schema$/, noModels()]], '/');
    await until(() => expect(location.pathname).toBe('/docs'));
    await until(() => expect(text(host.querySelector('.ph h1'))).toBe('Build with Evlet'));
  });

  it('says there is nothing to open when there is no list and Docs are off', async () => {
    const { host } = start([['GET', /\/api\/auth\/session$/, noDocs()], ['GET', /\/api\/schema$/, noModels()]], '/');
    await until(() => expect(text(host.querySelector('.empty h3'))).toBe('Nothing to open yet'));
    expect(location.pathname).toBe('/');
  });
});

describe('signing out', () => {
  const signOut = (host: HTMLElement) => {
    click(host.querySelector('.me'));
    click(byText(document.body, '.pop [role="menuitem"]', 'Sign out'));
  };

  it('keeps the person signed in when the server does not confirm, and signs out on retry', async () => {
    let fail = true;
    const { host, sent } = start([...adminRoutes(),
      ['POST', /\/api\/auth\/logout$/, () => fail ? reply({ error: 'Internal server error' }, 500) : recorded.logout]]);
    await until(() => expect(host.querySelector('.me')).not.toBeNull());
    signOut(host);
    await until(() => expect(text(document.querySelector('.modal h2'))).toBe('You are still signed in'));
    expect(text(document.querySelector('.modal'))).toContain('Internal server error');
    expect(host.querySelector('.ev-login')).toBeNull();
    expect(host.querySelector('.app')).not.toBeNull();
    fail = false;
    click(byText(document.body, '.modal button', 'Try again'));
    await until(() => expect(host.querySelector('.ev-login')).not.toBeNull());
    expect(requests(sent, 'POST', /logout$/)).toHaveLength(2);
  });

  it('treats a session the server already ended as signed out', async () => {
    const { host } = start([...adminRoutes(), ['POST', /\/api\/auth\/logout$/, recorded.unauthenticated]]);
    await until(() => expect(host.querySelector('.me')).not.toBeNull());
    signOut(host);
    await until(() => expect(host.querySelector('.ev-login')).not.toBeNull());
  });

  it('keeps recent records and searches in memory only, drops them on sign-out and keeps the theme', async () => {
    // Left by an earlier build that stored titles and searches.
    localStorage.setItem('evlet.admin.recents', JSON.stringify([{ model: 'order', id: 9, title: 'Old secret' }]));
    localStorage.setItem('evlet.admin.recentQ', JSON.stringify(['old search']));
    const { host } = start([...adminRoutes(),
      ['GET', /\/api\/order\/0000000000001$/, recorded.detail], ['GET', /\/api\/order\/0000000000001\/lines\/lines\?/, recorded.lines_page],
      ['GET', /\/api\/customer\/0000000000001$/, { ...recorded.customer, status: 200 }], ['GET', /\/api\/product\/0000000000001$/, { ...recorded.product, status: 200 }],
      ['POST', /\/api\/auth\/logout$/, recorded.logout]], '/app/order/0000000000001', { storage: localStorage });
    await until(() => expect(text(host.querySelector('.doc-head h1'))).toContain('Big order'));
    click(host.querySelector('.rec-btn'));
    await until(() => expect(text(document.querySelector('.rec-pop'))).toContain('Big order'));
    expect(text(document.querySelector('.rec-pop'))).not.toContain('Old secret');
    click(host.querySelector('.rec-btn'));
    document.documentElement.dataset.theme = 'dark';
    const stored = () => Object.fromEntries(Array.from({ length: localStorage.length }, (_, index) => localStorage.key(index)!).map(key => [key, localStorage.getItem(key)]));
    expect(JSON.stringify(stored())).not.toContain('Big order');
    expect(Object.keys(stored())).not.toContain('evlet.admin.recents');
    expect(Object.keys(stored())).not.toContain('evlet.admin.recentQ');
    signOut(host);
    await until(() => expect(host.querySelector('.ev-login')).not.toBeNull());
    // The sign-in screen keeps this device's theme; the theme holds no record data.
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(JSON.stringify(stored())).not.toContain('Big order');
  });
});
