// The Controls shell in jsdom: the system strip, the section rail, the jump list, the Controls theme class,
// the permissions matrix (keyboard, dirty cells, Ctrl+S) and the new Settings, Sites, System, Backups and
// Needs attention pages, against a stub of the /api/_controls and /api/_sites routes.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount } from '../dom';
import { Controls, controlsRouter, navItem, NAV, ROUTES } from '../controls/app';
import { ControlsClient, type OverrideItem, type PermValue } from '../controls/client';
import { server, type Sent } from './server';
import { byText, click, lastToast, press, requests, stopAll, text, typeInto, until } from './screens-helpers';

const all: PermValue = { ops: ['read', 'create', 'update', 'delete', 'print', 'void'], read: null, write: null, scope: null };
const roles = [
  { id: 'admin', kind: 'framework', base: null, realm: 'desk', opens_controls: true, manage_sites: true, description: 'Everything.', users: 1, app: null, declared: true },
  { id: 'editor', kind: 'framework', base: null, realm: 'desk', opens_controls: false, description: 'Reads and changes records.', users: 2, app: null, declared: true },
];
const state = (extra: Record<string, unknown> = {}) => ({
  instance: { name: 'Acme Trading', host: 'erp.acme.example', evlet: '0.4.23', version: 47, slug: 'acme', managed: true, id: '01nm847abs99c', project: '01nm7qk3c2x8p', mode: 'production' },
  me: { id: 1, username: 'mariam', role: 'admin' }, apps: [], roles, jobs: { failed: 0 },
  models: [{ name: 'invoice', label: 'Invoice', app: 'sales', scopes: [null], fields: [{ name: 'total', label: 'Total', read_only: false }] },
    { name: 'customer', label: 'Customer', app: 'sales', scopes: [null], fields: [{ name: 'name', label: 'Name', read_only: false }] }],
  scopes: { '': 'All records' },
  settings: { 'security.password_min': { file: 15, value: 15 }, 'security.two_step_roles': { file: [], value: [] }, 'security.lockout': { file: 5, value: 4 } },
  controls: { allow_ips: [], require_two_step: false }, overrides: 1, users: { active: 7, total: 9 }, audit: [], two_step: true, client: '10.0.4.21',
  attention: [{ tone: 'amber', icon: 'globe', page: 'routing', title: '1 host waiting for DNS', text: 'Point the name at this server, then Check DNS.', line: 'shop.acme.example' },
    { tone: 'red', icon: 'link', page: 'email', title: 'Mail relay isn\'t connected', text: 'The last test failed.' }],
  ...extra,
});
const item = (kind: 'perm' | 'setting', key: string, file: unknown, value: unknown = null, source: 'app' | 'framework' = 'app'): OverrideItem =>
  ({ kind, key, file, value, changed_by: value === null ? null : 'mariam', changed_at: value === null ? null : 1790000000, source });
const overrides = () => ({ version: 1, problems: [], items: [
  ...['admin', 'editor'].flatMap(role => ['invoice', 'customer'].map(model => item('perm', `${role}|${model}`, model === 'invoice' ? all : { ...all, ops: ['read', 'create', 'update', 'delete'] }))),
  item('setting', 'security.lockout', 5, 4, 'framework'), item('setting', 'security.password_min', 15, null, 'framework'),
] });
const releases = [
  { release: '20261128T091500Z', files: 142, bytes: 4100000, published_at: 1795000000, published_by: 'mariam', note: 'Winter offers', current: true },
  { release: '20261120T071233Z', files: 139, bytes: 4000000, published_at: 1794000000, published_by: 'jonas', note: 'Fix contact form', current: false },
];
const system = { python: '3.12.7', evlet: '0.4.23', started: 1795000000, mode: 'production', instance: 'acme',
  migrations: [{ name: '0021_sites', summary: 'Sites.', applied_at: 1794000000, evlet_version: '0.4.20' }, { name: '0022_manage_sites', summary: 'Manage sites.', applied_at: null, evlet_version: null }],
  backups: [{ name: '20261129T023000000000Z.sqlite3', at: 1795100000, bytes: 84200000, archive: 'sites', restore: 'evlet restore instances/acme/data/backups/20261129T023000000000Z.sqlite3 --instance acme' }],
  commands: { backup: 'evlet backup --instance acme', migrate: 'evlet migrate acme --plan --trust', ids: 'evlet ids check acme', restore: 'evlet restore <backup> --instance acme' } };

type Reply = (sent: Sent) => { status: number; body: any };
const running: Array<() => void> = [];
afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); document.documentElement.removeAttribute('data-theme'); });

function open(path: string, routes: Array<[string, RegExp, Reply]> = [], extra: Record<string, unknown> = {}) {
  window.history.replaceState(null, '', path);
  const reply = (status: number, body: any) => ({ status, body, etag: null });
  const stub = server([
    ...routes.map(([method, pattern, answer]) => [method, pattern, (sent: Sent) => ({ ...answer(sent), etag: null })]),
    ['GET', /\/api\/auth\/session$/, () => reply(200, { user: { id: 1, username: 'mariam', role: 'admin' }, csrf: 'token' })],
    ['GET', /\/api\/_controls\/state$/, () => reply(200, state(extra))],
    ['GET', /\/api\/_controls\/overrides$/, () => reply(200, overrides())],
    ['POST', /\/api\/_controls\/overrides$/, () => reply(200, { version: 2, saved: 1 })],
    ['GET', /\/api\/_controls\/system$/, () => reply(200, system)],
    ['GET', /\/api\/_controls\/users/, () => reply(200, { offset: 0, limit: 100, total: 0, items: [] })],
    ['PATCH', /\/api\/_settings\/me\/prefs$/, () => reply(200, {})],
  ] as any);
  const router = controlsRouter();
  const stop = router.start();
  const host = document.createElement('div');
  document.body.append(host);
  const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
  running.push(() => { dispose(); stop(); host.remove(); });
  return { host, sent: stub.sent, router };
}
const strip = (host: Element) => host.querySelector('.ctl-strip')!;
const bar = () => document.querySelector('.ctl-changebar');
const checkbox = (host: Element, label: string) => host.querySelector<HTMLButtonElement>(`[role="checkbox"][aria-label="${label}"]`)!;

describe('the Controls shell', () => {
  it('puts the Controls theme on the page while it is shown', async () => {
    const { host } = open('/controls');
    await until(() => expect(host.querySelector('.ctl-shell')).toBeTruthy());
    expect(document.documentElement.classList.contains('ev-controls')).toBe(true);
    running.splice(0).forEach(stop => stop());
    expect(document.documentElement.classList.contains('ev-controls')).toBe(false);
  });

  it('names the instance, its mode, ids and version in the system strip, with copy buttons', async () => {
    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    const { host } = open('/controls');
    await until(() => expect(strip(host)).toBeTruthy());
    expect(text(strip(host).querySelector('.ctl-inst b'))).toBe('Acme Trading');
    expect(text(strip(host).querySelector('.ctl-inst span'))).toBe('erp.acme.example');
    expect(text(strip(host).querySelector('.ctl-mode'))).toBe('Production');
    expect(strip(host).querySelector('.ctl-mode')!.classList.contains('prod')).toBe(true);
    expect([...strip(host).querySelectorAll('.ctl-idchip')].map(text)).toEqual(['instance01nm847abs99c', 'project01nm7qk3c2x8p']);
    expect(text(strip(host).querySelector('.ctl-ver'))).toBe('v0.4.23 · cfg 47');
    click(strip(host).querySelector('button[aria-label="Copy the instance id"]'));
    await until(() => expect(writeText).toHaveBeenCalledWith('01nm847abs99c'));
    // Needs attention: the count, and a link to the page.
    const health = strip(host).querySelector<HTMLAnchorElement>('.ctl-health')!;
    expect(text(health)).toBe('Needs attention 2');
    expect(health.getAttribute('href')).toBe('/controls/attention');
  });

  it('shows Development for a project in development, and no badge outside a project', async () => {
    const first = open('/controls', [], { instance: { ...state().instance, mode: 'development' } });
    await until(() => expect(text(first.host.querySelector('.ctl-mode'))).toBe('Development'));
    running.splice(0).forEach(stop => stop());
    const second = open('/controls', [], { instance: { ...state().instance, mode: null, id: null, project: null } });
    await until(() => expect(strip(second.host)).toBeTruthy());
    expect(second.host.querySelector('.ctl-mode')).toBeNull();
    expect(second.host.querySelector('.ctl-idchip')).toBeNull();
  });

  it('groups the rail, counts what needs attention and marks the section of a tab', async () => {
    const { host, router } = open('/controls/naming');
    await until(() => expect(host.querySelector('.ctl-ritem.on')).toBeTruthy());
    expect(text(host.querySelector('.ctl-ritem.on'))).toBe('Apps & models');
    expect([...host.querySelectorAll('.ctl-pagetabs button')].map(text)).toEqual(['Apps', 'Models', 'Naming', 'Periods', 'Print designs', 'Currencies']);
    expect(host.querySelector('.ctl-pagetabs button.on')!.getAttribute('aria-selected')).toBe('true');
    expect(text(host.querySelector('.ctl-kicker'))).toBe('Configuration/Apps & models');
    // Attention items count on the section that fixes them.
    expect(text(byText(host, '.ctl-ritem', /^Hosts/))).toBe('Hosts & routing 1');
    expect(text(byText(host, '.ctl-ritem', /^Connectors/))).toBe('Connectors & email 1');
    expect(text(byText(host, '.ctl-ritem', /^Needs attention/))).toBe('Needs attention 2');
    click(byText(host, '.ctl-pagetabs button', 'Periods'));
    await until(() => expect(router.route.peek()?.name).toBe('periods'));
    // Every route belongs to one rail item.
    expect(navItem('mcp').label).toBe('AI & MCP');
    expect(navItem('permissions').id).toBe('roles');
    expect(NAV.map(([group]) => group)).toEqual(['', 'People & access', 'Configuration', 'Infrastructure', 'AI & integrations', 'Audit & logs', 'System']);
  });

  it('opens the rail as a menu at phone width and closes it on a section', async () => {
    const { host } = open('/controls');
    await until(() => expect(host.querySelector('.ctl-menu')).toBeTruthy());
    const menu = host.querySelector<HTMLButtonElement>('.ctl-menu')!;
    expect(menu.getAttribute('aria-expanded')).toBe('false');
    click(menu);
    await until(() => expect(host.querySelector('.ctl-shell')!.classList.contains('nav-open')).toBe(true));
    expect(menu.getAttribute('aria-expanded')).toBe('true');
    click(byText(host, '.ctl-ritem', /^Users/));
    await until(() => expect(host.querySelector('.ctl-shell')!.classList.contains('nav-open')).toBe(false));
  });

  it('jumps to a section with Ctrl K, filtered as you type, and closes with Escape', async () => {
    const { host, router } = open('/controls');
    await until(() => expect(strip(host)).toBeTruthy());
    press(document, 'k', { ctrlKey: true });
    await until(() => expect(document.querySelector('.modal.palette')).toBeTruthy());
    const input = document.querySelector<HTMLInputElement>('.modal.palette .pal-in input')!;
    typeInto(input, 'back');
    await until(() => expect([...document.querySelectorAll('.pal-it .lbl')].map(text)).toEqual(['Backups']));
    press(input, 'Enter');
    await until(() => expect(router.route.peek()?.name).toBe('backups'));
    expect(document.querySelector('.modal.palette')).toBeNull();
    click(strip(host).querySelector('.ctl-kbtn'));
    await until(() => expect(document.querySelector('.modal.palette')).toBeTruthy());
    press(document.querySelector('.modal.palette')!, 'Escape');
    await until(() => expect(document.querySelector('.modal.palette')).toBeNull());
  });

  it('switches the theme from the strip and saves it as the person\'s preference', async () => {
    const { host, sent } = open('/controls');
    await until(() => expect(strip(host)).toBeTruthy());
    click(strip(host).querySelector('button[aria-label="Switch to dark theme"]'));
    await until(() => expect(document.documentElement.dataset.theme).toBe('dark'));
    await until(() => expect(requests(sent, 'PATCH', /me\/prefs$/).map(item => item.body)).toEqual([{ theme: 'dark' }]));
    expect(strip(host).querySelector('button[aria-label="Switch to light theme"]')).toBeTruthy();
  });

  it('lists what needs attention, each linking to the section that fixes it', async () => {
    const { host } = open('/controls/attention');
    await until(() => expect(host.querySelectorAll('.ctl-att')).toHaveLength(2));
    const first = host.querySelector('.ctl-att')!;
    expect(text(first.querySelector('code'))).toBe('shop.acme.example');
    expect(text(first.querySelector('.where'))).toBe('Hosts & routing');
    expect(first.getAttribute('href')).toBe('/controls/routing');
    expect(host.querySelectorAll('.ctl-att')[1].getAttribute('href')).toBe('/controls/email');
  });
});

describe('Controls addresses', () => {
  it('match the pages the server serves (PAGES in evlet/controls.py), so a reload never gets a 404', () => {
    const node = (globalThis as any).process;
    const python = node.getBuiltinModule('node:fs').readFileSync(`${node.cwd()}/../evlet/controls.py`, 'utf8') as string;
    const pages = [.../PAGES = \(([^)]*)\)/.exec(python)![1].matchAll(/'([a-z]+)'/g)].map(match => match[1]);
    expect(Object.keys(ROUTES).sort()).toEqual(pages.sort());
  });
});

describe('Roles & permissions', () => {
  it('opens the old Permissions address on the same role', async () => {
    const { host, router } = open('/controls/permissions?role=editor');
    await until(() => expect(router.route.peek()?.name).toBe('roles'));
    expect(router.route.peek()?.query.role).toBe('editor');
    await until(() => expect(text(host.querySelector('.ctl-roletabs button.on'))).toMatch(/^editor/));
  });

  it('moves between the matrix boxes with the arrow keys', async () => {
    const { host } = open('/controls/roles?role=editor');
    await until(() => expect(checkbox(host, 'Read invoice')).toBeTruthy());
    checkbox(host, 'Read invoice').focus();
    press(checkbox(host, 'Read invoice'), 'ArrowRight');
    expect(document.activeElement).toBe(checkbox(host, 'Create invoice'));
    press(document.activeElement!, 'ArrowDown');
    expect(document.activeElement).toBe(checkbox(host, 'Create customer'));
    press(document.activeElement!, 'ArrowUp');
    press(document.activeElement!, 'ArrowLeft');
    expect(document.activeElement).toBe(checkbox(host, 'Read invoice'));
    // A box the app files do not allow is skipped, not a dead end.
    checkbox(host, 'Create invoice').disabled = true;
    press(checkbox(host, 'Read invoice'), 'ArrowRight');
    expect(document.activeElement).toBe(checkbox(host, 'Update invoice'));
  });

  it('turns a model\'s actions on and off together, and has none where the app files allow none', async () => {
    const { host } = open('/controls/roles?role=editor');
    await until(() => expect(checkbox(host, 'Actions on invoice')).toBeTruthy());
    expect(text(byText(host, 'tr', /^invoice/)!.querySelector('.acts'))).toBe('print · void');
    expect(checkbox(host, 'Actions on customer').disabled).toBe(true);
    expect(checkbox(host, 'Actions on invoice').getAttribute('aria-checked')).toBe('true');
    click(checkbox(host, 'Actions on invoice'));
    await until(() => expect(checkbox(host, 'Actions on invoice').getAttribute('aria-checked')).toBe('false'));
    expect(checkbox(host, 'Actions on invoice').closest('td')!.classList.contains('dirty')).toBe(true);
    expect(text(byText(host, 'tr', /^invoice/)!.querySelector('.ctl-tag.dirty'))).toBe('Unsaved');
    expect(text(bar())).toContain('1 unsaved change');
  });

  it('saves the change bar with Ctrl S and shows the change as a diff in Review', async () => {
    const { host, sent } = open('/controls/roles?role=editor');
    await until(() => expect(checkbox(host, 'Delete customer')).toBeTruthy());
    click(checkbox(host, 'Delete customer'));
    await until(() => expect(bar()).toBeTruthy());
    click(byText(bar()!, 'button', 'Review'));
    await until(() => expect(document.querySelector('.modal .ctl-diff del')).toBeTruthy());
    expect(text(document.querySelector('.modal .ctl-diff ins'))).toBe('Read, Create, Update · all records');
    press(document.querySelector('.modal')!, 'Escape');
    await until(() => expect(document.querySelector('.modal')).toBeNull());
    press(document, 's', { ctrlKey: true });
    await until(() => expect(requests(sent, 'POST', /_controls\/overrides$/)).toHaveLength(1));
    expect(requests(sent, 'POST', /_controls\/overrides$/)[0].body.changes[0].key).toBe('editor|customer');
    await until(() => expect(bar()).toBeNull());
  });
});

describe('Settings', () => {
  it('lists every setting with the file value and the one in use, and resets through the change bar', async () => {
    const { host } = open('/controls/settings');
    await until(() => expect(byText(host, '.ctl-set', /Failed sign-ins/)).toBeTruthy());
    const row = byText(host, '.ctl-set', /Failed sign-ins/)!;
    expect(text(row.querySelector('code'))).toBe('security.lockout');
    expect(text(row.querySelector('.ctl-diff del'))).toBe('5 attempts');
    expect(text(row.querySelector('.ctl-diff ins'))).toBe('4 attempts');
    expect(text(row.querySelector('.ctl-tag'))).toBe('Override');
    expect(row.querySelector('a.ctl-link')!.getAttribute('href')).toBe('/controls/security');
    click(row.querySelector('button[aria-label="Reset to the file value"]'));
    await until(() => expect(text(bar())).toContain('1 unsaved change'));
    expect(text(byText(host, '.ctl-set', /Failed sign-ins/)!.querySelector('.ctl-tag'))).toBe('Draft');
  });
});

describe('Sites', () => {
  const sites = [{ name: 'www', routing: 'pages', connect: [], api: [], current_release: '20261128T091500Z', hosts: ['www.acme.example'], served_on: ['www.acme.example'],
    releases: 2, problem: null, created_at: 1, created_by: 'mariam', changed_at: 2 }];
  const routes: Array<[string, RegExp, Reply]> = [
    ['GET', /\/api\/_sites$/, () => ({ status: 200, body: { items: sites } })],
    ['GET', /\/api\/_sites\/www\/releases$/, () => ({ status: 200, body: { items: releases } })],
    ['POST', /\/api\/_sites\/www\/publish$/, () => ({ status: 200, body: { ...releases[0], release: '20261130T100000Z' } })],
    ['POST', /\/api\/_sites\/www\/rollback$/, () => ({ status: 200, body: releases[1] })],
  ];

  it('lists sites and releases, and publishes the draft with a note after asking', async () => {
    const { host, sent } = open('/controls/sites', routes);
    await until(() => expect(byText(host, 'tr', /Winter offers/)).toBeTruthy());
    expect(text(byText(host, 'tr', /Winter offers/))).toContain('current');
    expect(text(host.querySelector('.ctl-site'))).toContain('www.acme.example');
    click(byText(host, 'button', 'Publish draft'));
    await until(() => expect(text(document.querySelector('.modal h2'))).toBe('Publish www?'));
    expect(requests(sent, 'POST', /publish$/)).toHaveLength(0);
    typeInto(document.querySelector<HTMLInputElement>('#ctl-site-note')!, 'Spring');
    click(byText(document.body, '.modal button', 'Publish'));
    await until(() => expect(requests(sent, 'POST', /publish$/).map(item => item.body)).toEqual([{ note: 'Spring' }]));
    await until(() => expect(lastToast()).toBe('www: published 20261130T100000Z'));
  });

  it('rolls back to an earlier release after asking, and Escape cancels', async () => {
    const { host, sent } = open('/controls/sites', routes);
    await until(() => expect(byText(host, 'tr', /Fix contact form/)).toBeTruthy());
    expect(byText(byText(host, 'tr', /Winter offers/)!, 'button', 'Roll back')).toBeNull();
    click(byText(byText(host, 'tr', /Fix contact form/)!, 'button', 'Roll back'));
    await until(() => expect(text(document.querySelector('.modal'))).toContain('20261120T071233Z'));
    press(document.querySelector('.modal')!, 'Escape');
    await until(() => expect(document.querySelector('.modal')).toBeNull());
    click(byText(byText(host, 'tr', /Fix contact form/)!, 'button', 'Roll back'));
    await until(() => expect(document.querySelector('.modal')).toBeTruthy());
    click(byText(document.body, '.modal button', 'Roll back'));
    await until(() => expect(requests(sent, 'POST', /rollback$/).map(item => item.body)).toEqual([{ release: '20261120T071233Z' }]));
  });

  it('says what is missing when the role does not manage sites', async () => {
    const { host } = open('/controls/sites', [['GET', /\/api\/_sites$/, () => ({ status: 403, body: { error: 'Managing sites needs an admin, or a role with "Manage sites" on (Controls, Roles).' } })]]);
    await until(() => expect(text(host)).toContain('Managing sites needs the Manage sites flag'));
    expect(byText(host, 'button', 'Publish draft')).toBeNull();
  });
});

describe('System and Backups', () => {
  it('shows the runtime, the waiting framework steps with the shell command, and the backups', async () => {
    const { host, sent } = open('/controls/system');
    await until(() => expect(byText(host, 'tr', /0022_manage_sites/)).toBeTruthy());
    expect(text(byText(host, 'tr', /0022_manage_sites/))).toContain('Waiting');
    expect(text(byText(host, 'tr', /0021_sites/))).toContain('Applied');
    expect(text(host)).toContain('1 step waiting');
    expect([...host.querySelectorAll('pre code')].map(text)).toContain('evlet migrate acme --plan --trust');
    expect(text(byText(host, 'tr', /20261129T023000000000Z/))).toContain('84.2 MB');
    // Read only: nothing on the page changes the instance.
    expect(byText(host, 'button', /Create backup|Run migrations|Restore$/)).toBeNull();
    expect(sent.filter(item => item.method !== 'GET')).toEqual([]);
  });

  it('copies the restore command of a backup instead of restoring from the browser', async () => {
    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    const { host, sent } = open('/controls/backups');
    await until(() => expect(byText(host, 'tr', /20261129T023000000000Z/)).toBeTruthy());
    expect(text(byText(host, 'tr', /20261129T023000000000Z/))).toContain('Sites');
    click(byText(byText(host, 'tr', /20261129T023000000000Z/)!, 'button', 'Restore command'));
    await until(() => expect(writeText).toHaveBeenCalledWith(system.backups[0].restore));
    expect(sent.filter(item => item.method !== 'GET')).toEqual([]);
  });
});
