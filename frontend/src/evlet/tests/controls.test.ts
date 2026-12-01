// Controls: the console, its back link to the app, drafts during a save, print designs, setting rows and Users.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount } from '../dom';
import { Controls, controlsRouter } from '../controls/app';
import { ControlsClient, type OverrideItem, type PermValue } from '../controls/client';
import { normalize, toggleOp } from '../controls/access';
import { ipAllowed, Drafts, describe as describeChange } from '../controls/drafts';
import { server, type Sent, copy } from './server';
import { byText, click, stopAll, text, until, lastToast, adminRoutes, press, screen, start, typeInto, type Route } from './screens-helpers';
import { choiceValues, choose } from './ui-helpers';
import { backToApp, rememberAppPage } from '../app/last-page';
import { overrideText } from '../controls/system';
import { cell } from '../reactive';
import { SettingRow } from '../ui/settings-helpers';

// Controls in jsdom: the change bar flow (draft, Review, Discard, Save, per-item errors) and the
// instant saves of instance data, against a stub of the /api/_controls routes.
describe('controls', () => {
  const all: PermValue = { ops: ['read', 'create', 'update', 'delete'], read: null, write: null, scope: null };
  const roles = [
    { id: 'admin', kind: 'framework', base: null, realm: 'desk', opens_controls: true, description: 'Full access to every app. Opens Controls.', users: 1, app: null, declared: true },
    { id: 'editor', kind: 'framework', base: null, realm: 'desk', opens_controls: false, description: 'Reads and changes records.', users: 2, app: null, declared: true },
    { id: 'viewer', kind: 'framework', base: null, realm: 'desk', opens_controls: false, description: 'Reads records only.', users: 0, app: null, declared: true },
    { id: 'portal', kind: 'framework', base: null, realm: 'portal', opens_controls: false, description: 'Signs in on portal hosts. Sees only what an app grants.', users: 0, app: null, declared: true },
  ];
  let me = { id: 1, username: 'owner', role: 'admin' };
  const state = () => ({
    instance: { name: 'Acme', host: 'localhost', evlet: '0.1.3', version: 1 },
    me: { ...me },
    apps: [], roles,
    models: [{ name: 'Customer', label: 'Customer', app: null, scopes: [null, 'owner'],
      fields: [{ name: 'name', label: 'Name', read_only: false }, { name: 'email', label: 'Email', read_only: false }, { name: 'owner', label: 'Owner', read_only: false }] }],
    scopes: { '': 'All records', owner: 'Records they own' },
    settings: { 'security.password_min': { file: 15, value: 15 }, 'security.session_hours': { file: 12, value: 12 }, 'security.lockout': { file: 5, value: 5 },
      'security.two_step_roles': { file: ['admin'], value: ['admin'] }, 'security.controls_ips': { file: [], value: [] } },
    controls: { allow_ips: [], require_two_step: false }, attention: [], overrides: 0, users: { active: 3, total: 3 }, audit: [], two_step: false, client: '127.0.0.1',
  });
  const item = (kind: 'perm' | 'setting', key: string, file: unknown, value: unknown = null): OverrideItem =>
    ({ kind, key, file, value, changed_by: value === null ? null : 'owner', changed_at: value === null ? null : 1790000000, source: 'framework' });
  const overrides = (saved: Record<string, unknown> = {}) => ({ version: 1, problems: [], items: [
    ...['admin', 'editor'].map(role => item('perm', `${role}|Customer`, all, saved[`${role}|Customer`] ?? null)),
    item('perm', 'viewer|Customer', { ...all, ops: ['read'] }, saved['viewer|Customer'] ?? null),
    item('setting', 'security.password_min', 15), item('setting', 'security.session_hours', 12, saved['security.session_hours'] ?? null),
    item('setting', 'security.lockout', 5), item('setting', 'security.two_step_roles', ['admin']), item('setting', 'security.controls_ips', []),
  ] });

  function open(path: string, save: (sent: Sent) => { status: number; body: any }) {
    window.history.replaceState(null, '', path);
    let saved: Record<string, unknown> = {};
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => ({ status: 200, body: { user: { id: 1, username: 'owner', role: 'admin' }, csrf: 'token' }, etag: null })],
      ['GET', /\/api\/_controls\/state$/, () => ({ status: 200, body: state(), etag: null })],
      ['GET', /\/api\/_controls\/overrides$/, () => ({ status: 200, body: overrides(saved), etag: null })],
      ['GET', /\/api\/_controls\/users/, () => ({ status: 200, etag: null, body: { offset: 0, limit: 100, total: 2, items: [
        { id: 1, username: 'owner', role: 'admin', active: true, sessions: 1 }, { id: 2, username: 'rahul', role: 'editor', active: true, sessions: 1, keys: 2 }] } })],
      ['PATCH', /\/api\/_controls\/users\/\d+$/, () => ({ status: 204, body: null, etag: null })],
      ['POST', /\/api\/_settings\/me\/two-step\/verify$/, (sent: Sent) => sent.body.code === '123456'
        ? { status: 200, body: { verified: 1, until: 601 }, etag: null }
        : { status: 422, body: { error: 'Validation failed', fields: { code: 'Enter a current code from your app, or a backup code.' } }, etag: null }],
      ['POST', /\/api\/_controls\/roles$/, () => ({ status: 201, body: { items: [] }, etag: null })],
      ['POST', /\/api\/_controls\/overrides$/, (sent: Sent) => {
        const reply = save(sent);
        if (reply.status === 200) for (const change of sent.body.changes) saved = { ...saved, [change.key]: change.value };
        return { ...reply, etag: null };
      }],
    ] as any);
    const router = controlsRouter();
    const stop = router.start();
    const host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
    running.push(() => { dispose(); stop(); });
    return { host, sent: stub.sent, router };
  }
  const running: Array<() => void> = [];
  afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); });

  const bar = () => document.querySelector('.ctl-changebar');
  const checkbox = (host: Element, label: string) => host.querySelector<HTMLButtonElement>(`[role="checkbox"][aria-label="${label}"]`)!;

  describe('permission rules', () => {
    it('keep write behind read and clear fields and rows without access', () => {
      expect(toggleOp(all, all, 'read')).toEqual({ ops: [], read: null, write: null, scope: null });
      expect(toggleOp({ ops: [], read: null, write: null, scope: null }, all, 'update')).toEqual({ ops: ['read', 'update'], read: null, write: null, scope: null });
      expect(normalize({ ops: ['read', 'revise'], read: ['name'], write: ['name'], scope: 'owner' }, all)).toEqual({ ops: ['read'], read: ['name'], write: null, scope: 'owner' });
      expect(normalize({ ops: ['read'], read: null, write: null, scope: null }, { ...all, scope: 'owner' }).scope).toBe('owner');
      // Unpost and repost grants are kept; repost needs update, like the server says.
      expect(normalize({ ops: ['read', 'update', 'unpost', 'repost'], read: null, write: null, scope: null }, all).ops).toEqual(['read', 'update', 'unpost', 'repost']);
      expect(normalize({ ops: ['read', 'unpost', 'repost'], read: null, write: null, scope: null }, all).ops).toEqual(['read', 'unpost']);
    });
  });

  describe('Controls change bar', () => {
    it('collects drafts, reviews and discards them, then saves them in one request', async () => {
      const { host, sent } = open('/controls/permissions?role=editor', () => ({ status: 200, body: { version: 2, saved: 1 } }));
      await until(() => expect(checkbox(host, 'Create Customer')).toBeTruthy());
      expect(checkbox(host, 'Create Customer').getAttribute('aria-checked')).toBe('true');
      expect(bar()).toBeNull();

      click(checkbox(host, 'Create Customer'));
      await until(() => expect(text(bar())).toContain('1 unsaved change'));
      expect(text(host.querySelector('.ctl-tag.dirty'))).toBe('Unsaved');
      // The cell that changed is marked, and the role tab shows it has unsaved changes.
      expect(checkbox(host, 'Create Customer').closest('td')!.classList.contains('dirty')).toBe(true);
      expect(byText(host, '.ctl-roletabs button', /^editor/)!.querySelector('.ctl-dot.warn')).toBeTruthy();
      click(byText(bar()!, 'button', 'Review'));
      await until(() => expect(text(document.querySelector('.modal'))).toContain('editor · Customer'));
      expect(text(document.querySelector('.modal .ctl-from'))).toBe('Read, Create, Update, Delete · all records (file)');
      expect(text(document.querySelector('.modal .ctl-to'))).toBe('Read, Update, Delete · all records');
      click(byText(document.body, '.modal button', 'Discard all'));
      await until(() => expect(bar()).toBeNull());
      expect(checkbox(host, 'Create Customer').getAttribute('aria-checked')).toBe('true');

      click(checkbox(host, 'Read Customer'));
      await until(() => expect(checkbox(host, 'Update Customer').getAttribute('aria-checked')).toBe('false'));
      click(checkbox(host, 'Read Customer'));
      await until(() => expect(text(bar())).toContain('1 unsaved change'));
      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(bar()).toBeNull());
      const posted = sent.filter(item => item.method === 'POST');
      expect(posted).toHaveLength(1);
      expect(posted[0].headers['x-csrf-token']).toBe('token');
      expect(posted[0].body).toEqual({ changes: [{ kind: 'perm', key: 'editor|Customer', value: { ops: ['read'], read: null, write: null, scope: null } }] });
      expect(lastToast()).toBe('1 change saved');
      await until(() => expect(text(host.querySelector('.ctl-ovrow'))).toContain('Override'));
    });

    it('keeps every draft and shows the server message per item when a save is refused', async () => {
      const { host, sent } = open('/controls/security', () => ({ status: 422,
        body: { error: 'Validation failed', fields: { 'changes.0': 'Session length can only go down, from 12 hours to 1.' } } }));
      await until(() => expect(host.querySelector('button[aria-label="Session length"]')).toBeTruthy());
      const select = host.querySelector<HTMLElement>('button[aria-label="Session length"]')!;
      expect(choiceValues(select)).toEqual(['1', '4', '8', '12']);
      choose(select, '4');
      await until(() => expect(text(bar())).toContain('1 unsaved change'));
      expect(text(host.querySelector('.ctl-setrow'))).not.toContain('Changed');
      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(text(document.querySelector('.modal'))).toContain('Session length can only go down, from 12 hours to 1.'));
      expect(text(bar())).toContain('1 unsaved change');
      expect(sent.filter(item => item.method === 'POST')[0].body.changes).toEqual([{ kind: 'setting', key: 'security.session_hours', value: 4 }]);
      expect(byText(host, '.ctl-setrow', /^Session length Changed/)).toBeTruthy();
    });

    it('shows 404 for people without access as a page that is not available', async () => {
      window.history.replaceState(null, '', '/controls');
      const stub = server([
        ['GET', /\/api\/auth\/session$/, () => ({ status: 200, body: { user: { id: 2, username: 'rahul', role: 'editor' }, csrf: 't' }, etag: null })],
      ] as any);
      const router = controlsRouter();
      const stop = router.start();
      const host = document.createElement('div');
      document.body.append(host);
      const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
      running.push(() => { dispose(); stop(); });
      await until(() => expect(text(host)).toContain('This page is not available'));
    });
  });

  describe('Controls safety', () => {
    afterEach(() => { me = { id: 1, username: 'owner', role: 'admin' }; });

    it('checks addresses against allowed networks', () => {
      expect(ipAllowed('10.2.3.4', [])).toBe(true);
      expect(ipAllowed('10.2.3.4', ['10.0.0.0/8'])).toBe(true);
      expect(ipAllowed('127.0.0.1', ['10.0.0.0/8', '192.168.1.5/32'])).toBe(false);
      expect(ipAllowed('2001:db8::1', ['2001:db8::/32'])).toBe(true);
      expect(ipAllowed('2001:db9::1', ['2001:db8::/32'])).toBe(false);
      expect(ipAllowed('', ['10.0.0.0/8'])).toBe(false);
    });

    it('asks before saving allowed networks that leave out your own address', async () => {
      const { host, sent } = open('/controls/security', () => ({ status: 200, body: { version: 2, saved: 1 } }));
      await until(() => expect(host.querySelector('textarea[aria-label="Allowed networks"]')).toBeTruthy());
      const area = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="Allowed networks"]')!;
      area.value = '10.0.0.0/8';
      area.dispatchEvent(new Event('change', { bubbles: true }));
      await until(() => expect(text(bar())).toContain('1 unsaved change'));
      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(text(document.querySelector('.modal'))).toContain('Your address, 127.0.0.1, is not in the allowed networks.'));
      expect(sent.filter(item => item.method === 'POST')).toHaveLength(0);
      click(byText(document.body, '.modal button', 'Save anyway'));
      await until(() => expect(sent.filter(item => item.method === 'POST')).toHaveLength(1));
    });

    it('shows admin accounts and role controls read only to roles that are not admin', async () => {
      me = { id: 3, username: 'ops', role: 'ops' };
      const { host } = open('/controls/roles', () => ({ status: 200, body: {} }));
      await until(() => expect(host.querySelector('[role="switch"][aria-label="Opens Controls for editor"]')).toBeTruthy());
      expect(host.querySelector<HTMLButtonElement>('[role="switch"][aria-label="Opens Controls for editor"]')!.disabled).toBe(true);
      expect(byText(host, 'button', 'New role')).toBeNull();
      click(byText(host, '.ctl-ritem', /^Users/));
      await until(() => expect(byText(host, 'tr', /owner/)).toBeTruthy());
      click(byText(host, 'tr', /owner/));
      await until(() => expect(text(document.querySelector('.drawer'))).toContain('Only an admin can change an admin account.'));
      expect(document.querySelector<HTMLButtonElement>('.drawer .in-select')!.disabled).toBe(true);
    });
    it('asks for a two-step code when a change needs one, then sends the change again', async () => {
      let asked = 0;
      const verify = { status: 403, body: { error: 'VERIFY_TWO_STEP: Enter a code from your authenticator app to make this change.' } };
      const { host, sent } = open('/controls/permissions?role=editor', () => asked++ ? { status: 200, body: { version: 2, saved: 1 } } : verify);
      await until(() => expect(checkbox(host, 'Create Customer')).toBeTruthy());
      click(checkbox(host, 'Create Customer'));
      await until(() => expect(text(bar())).toContain('1 unsaved change'));
      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(text(document.querySelector('.modal h2'))).toBe('Enter your two-step code'));
      const input = document.querySelector<HTMLInputElement>('#ctl-verify-code')!;
      input.value = '000000';
      input.dispatchEvent(new Event('input'));
      click(byText(document.body, '.modal button', 'Confirm'));
      await until(() => expect(text(document.querySelector('.modal .ctl-err'))).toBe('Enter a current code from your app, or a backup code.'));
      input.value = '123456';
      input.dispatchEvent(new Event('input'));
      click(byText(document.body, '.modal button', 'Confirm'));
      await until(() => expect(bar()).toBeNull());
      expect(document.querySelector('.modal')).toBeNull();
      const posts = sent.filter(item => item.method === 'POST').map(item => item.url.replace(/^.*\/api/, '/api'));
      expect(posts).toEqual(['/api/_controls/overrides', '/api/_settings/me/two-step/verify', '/api/_settings/me/two-step/verify', '/api/_controls/overrides']);
      expect(lastToast()).toBe('1 change saved');
    });

    it('keeps the change when the code dialog is cancelled', async () => {
      const { host, sent } = open('/controls/permissions?role=editor', () => ({ status: 403, body: { error: 'VERIFY_TWO_STEP: Enter a code from your authenticator app to make this change.' } }));
      await until(() => expect(checkbox(host, 'Create Customer')).toBeTruthy());
      click(checkbox(host, 'Create Customer'));
      await until(() => expect(text(bar())).toContain('1 unsaved change'));
      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(document.querySelector('#ctl-verify-code')).toBeTruthy());
      click(byText(document.body, '.modal button', 'Cancel'));
      await until(() => expect(lastToast()).toBe('The change was not made. It needs a code from your authenticator app.'));
      expect(document.querySelector('.modal')).toBeNull();
      expect(text(bar())).toContain('1 unsaved change');
      expect(sent.filter(item => item.url.endsWith('/verify'))).toHaveLength(0);
    });

    it('signs a user out everywhere and revokes their API keys only when ticked', async () => {
      const { host, sent } = open('/controls/users', () => ({ status: 200, body: {} }));
      await until(() => expect(byText(host, 'tr', /rahul/)).toBeTruthy());
      click(byText(host, 'tr', /rahul/));
      await until(() => expect(byText(document.body, '.drawer button', 'Sign out everywhere')).toBeTruthy());
      click(byText(document.body, '.drawer button', 'Sign out everywhere'));
      await until(() => expect(text(document.querySelector('.modal h2'))).toBe('Sign rahul out everywhere?'));
      const box = byText(document.body, '.modal [role="checkbox"]', 'Also revoke API keys (2 active)')!;
      expect(box.getAttribute('aria-checked')).toBe('false');
      click(byText(document.body, '.modal button', 'Sign out everywhere'));
      await until(() => expect(sent.filter(item => item.method === 'PATCH')).toHaveLength(1));
      expect(sent.find(item => item.method === 'PATCH')!.body).toEqual({ sessions: 'end', revoke_keys: false });
      click(byText(document.body, '.drawer button', 'Sign out everywhere'));
      click(byText(document.body, '.modal [role="checkbox"]', 'Also revoke API keys (2 active)')!);
      click(byText(document.body, '.modal button', 'Sign out everywhere'));
      await until(() => expect(sent.filter(item => item.method === 'PATCH')).toHaveLength(2));
      expect(sent.filter(item => item.method === 'PATCH')[1].body).toEqual({ sessions: 'end', revoke_keys: true });
    });

    it('turns Customize workspaces on for a desk role', async () => {
      const { host, sent } = open('/controls/roles', () => ({ status: 200, body: {} }));
      const toggle = (role: string) => host.querySelector<HTMLButtonElement>(`[role="switch"][aria-label="Customize workspaces for ${role}"]`);
      const tab = (role: string) => click(byText(host, '.ctl-roletabs button', new RegExp(`^${role}`))!);
      await until(() => expect(toggle('editor')).toBeTruthy());
      tab('admin');
      await until(() => expect(toggle('admin')!.disabled).toBe(true));
      tab('portal');
      await until(() => expect(toggle('portal')!.disabled).toBe(true));
      tab('editor');
      await until(() => expect(toggle('editor')).toBeTruthy());
      click(toggle('editor')!);
      await until(() => expect(sent.find(item => item.method === 'PATCH')).toBeTruthy());
      const change = sent.find(item => item.method === 'PATCH')!;
      expect(change.url).toContain('/api/_controls/roles/editor');
      expect(change.body).toEqual({ customize_workspaces: true });
    });

    it('creates a portal role that starts from portal and never opens Controls', async () => {
      const { host, sent } = open('/controls/roles?role=portal', () => ({ status: 200, body: {} }));
      await until(() => expect(host.querySelector('[role="switch"][aria-label="Opens Controls for portal"]')).toBeTruthy());
      expect(host.querySelector<HTMLButtonElement>('[role="switch"][aria-label="Opens Controls for portal"]')!.disabled).toBe(true);
      click(byText(host, 'button', 'New role'));
      await until(() => expect(document.querySelector('#ctl-r-realm')).toBeTruthy());
      choose(document.querySelector<HTMLElement>('#ctl-r-realm')!, 'portal');
      await until(() => expect(document.querySelector<HTMLButtonElement>('#ctl-r-base')!.disabled).toBe(true));
      const id = document.querySelector<HTMLInputElement>('#ctl-r-id')!;
      id.value = 'partner';
      id.dispatchEvent(new Event('input'));
      click(byText(document, 'button', 'Create role'));
      await until(() => expect(sent.some(item => item.method === 'POST' && item.url.endsWith('/api/_controls/roles'))).toBe(true));
      expect(sent.find(item => item.url.endsWith('/api/_controls/roles'))!.body).toEqual({ id: 'partner', base: 'portal', realm: 'portal', description: '' });
    });
  });

  // The section rail keeps the signed-in person at its foot; only the list of sections scrolls. jsdom has no layout,
  // so the markup and the CSS source are checked.
  describe('Controls rail', () => {
    const node = (globalThis as any).process;
    const css = node.getBuiltinModule('node:fs').readFileSync(`${node.cwd()}/src/evlet/controls/shell.css`, 'utf8')
      .replace(/\/\*[\s\S]*?\*\//g, '') as string;
    const rule = (selector: string) => [...css.matchAll(/([^{}@]+)\{([^{}]*)\}/g)]
      .filter(m => m[1].split(',').map(s => s.trim()).includes(selector)).map(m => m[2]).join(';');

    it('searches, filters and pages users on the server', async () => {
      const { host, sent } = open('/controls/users', () => ({ status: 200, body: {} }));
      await until(() => expect(host.querySelector('input[aria-label="Search users"]')).toBeTruthy());
      const input = host.querySelector<HTMLInputElement>('input[aria-label="Search users"]')!;
      input.value = 'RA'; input.dispatchEvent(new Event('input'));
      await until(() => expect(sent.some(item => item.method === 'GET' && item.url.includes('/api/_controls/users') && item.url.includes('q=RA'))).toBe(true));
      click(byText(host, '.tabs button', /^Inactive/));
      await until(() => expect(sent.some(item => item.url.includes('/api/_controls/users') && item.url.includes('active=false') && item.url.includes('q=RA'))).toBe(true));
    });

    it('groups the sections, marks the current one and scrolls only the list', async () => {
      const { host } = open('/controls/users', () => ({ status: 200, body: {} }));
      await until(() => expect(host.querySelector('.ctl-rail .ctl-ritem')).toBeTruthy());
      const rail = host.querySelector('.ctl-rail')!;
      expect([...rail.children].map(child => child.tagName === 'NAV' ? 'nav' : child.className)).toEqual(['nav', 'ctl-rail-foot']);
      expect([...rail.querySelectorAll('.ctl-rlabel')].map(text)).toEqual(['People & access', 'Configuration', 'Infrastructure', 'AI & integrations', 'Audit & logs', 'System']);
      expect(text(rail.querySelector('.ctl-ritem.on'))).toMatch(/^Users/);
      expect(rail.querySelector('.ctl-ritem.on')!.getAttribute('aria-current')).toBe('page');
      // One avatar at the foot, with the person's initials, and the name beside it.
      const foot = rail.querySelector('.ctl-rail-foot')!;
      expect(foot.querySelectorAll('.avatar')).toHaveLength(1);
      expect(text(foot.querySelector('.avatar'))).toBe('O');
      expect(text(foot.querySelector('b'))).toBe('owner');

      expect(rule('.ctl-rail')).toMatch(/min-height:0/);
      expect(rule('.ctl-rail nav')).toMatch(/flex:1/);
      expect(rule('.ctl-rail nav')).toMatch(/overflow-y:auto/);
      // The foot's text rules reach its own name and role only, never the avatar.
      expect(css).not.toMatch(/\.ctl-rail-foot span\{/);
      expect(css).toMatch(/\.ctl-rail-foot\{padding-bottom:max\(10px,env\(safe-area-inset-bottom/);
    });
  });
});

// Getting between Controls and the app: Back to app in the Controls sidebar head goes to the last
// app page this browser remembers for the person, or the start page; the app's palette offers
// Go to Controls only to people allowed to open Controls.
describe('back to the app', () => {
  const running: Array<() => void> = [];
  afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); localStorage.clear(); vi.restoreAllMocks(); });

  const state = (apps: unknown[] = []) => ({
    instance: { name: 'Acme', host: 'localhost', evlet: '0.3.0', version: 1, slug: null, managed: false },
    me: { id: 1, username: 'owner', role: 'admin' }, apps, jobs: { failed: 0 }, models: [], roles: [], scopes: {}, settings: {},
    controls: { allow_ips: [], require_two_step: false }, attention: [], overrides: 0, users: { active: 1, total: 1 }, audit: [],
    two_step: false, client: '127.0.0.1', remove_fields: null, instance_fields: true,
  });

  function openControls(apps: unknown[] = []) {
    window.history.replaceState(null, '', '/controls/users');
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => ({ status: 200, body: { user: { id: 1, username: 'owner', role: 'admin' }, csrf: 'token' }, etag: null })],
      ['GET', /\/api\/_controls\/state$/, () => ({ status: 200, body: state(apps), etag: null })],
      ['GET', /\/api\/_controls\/overrides$/, () => ({ status: 200, body: { version: 1, problems: [], items: [] }, etag: null })],
      ['GET', /\/api\/_controls\/users/, () => ({ status: 200, etag: null, body: { offset: 0, limit: 100, total: 0, items: [] } })],
    ] as any);
    const router = controlsRouter();
    const stop = router.start();
    const host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
    running.push(() => { dispose(); stop(); host.remove(); });
    return { host, router };
  }
  const backLink = (host: Element) => host.querySelector<HTMLAnchorElement>('.ctl-strip > a.ctl-back');

  describe('the remembered app page', () => {
    it('keeps the last app path per person and falls back to the start page', () => {
      expect(backToApp('owner')).toEqual({ href: '/', app: null });
      rememberAppPage('owner', '/app/customer?q=acme', 'People');
      expect(backToApp('owner')).toEqual({ href: '/app/customer?q=acme', app: 'People' });
      expect(backToApp('rahul').href).toBe('/');
      // Only paths on this origin, outside Controls and the API, are kept.
      for (const path of ['//evil.example/app', '/\\evil.example', 'https://evil.example/', '/controls/users', '/api/customer', '/_/oauth/authorize'])
        rememberAppPage('owner', path, 'People');
      expect(backToApp('owner').href).toBe('/app/customer?q=acme');
      localStorage.setItem('evlet.last_app.owner', JSON.stringify({ path: '//evil.example', app: 'X' }));
      expect(backToApp('owner').href).toBe('/');
      localStorage.setItem('evlet.last_app.owner', 'not json');
      expect(backToApp('owner')).toEqual({ href: '/', app: null });
    });

    it('is written by the app shell as pages change', async () => {
      const { host, router } = start([...adminRoutes(), ['GET', /\/api\/customer\?/, { status: 200, etag: null, body: { items: [], total: 0, limit: 50, offset: 0 } }]] as Route[], '/docs');
      await until(() => expect(host.querySelector('.app')).not.toBeNull());
      const user = Object.keys(localStorage).find(key => key.startsWith('evlet.last_app.'))!.slice('evlet.last_app.'.length);
      expect(backToApp(user).href).toBe('/docs');
      await router.go('list', { model: 'customer' });
      await until(() => expect(backToApp(user).href).toBe('/app/customer'));
      expect(backToApp(user).app).toBeTruthy();
    });
  });

  describe('Back to app in Controls', () => {
    it('ends the system strip and goes to the start page when no app page is known', async () => {
      const { host } = openControls();
      await until(() => expect(backLink(host)).not.toBeNull());
      const link = backLink(host)!;
      expect(link.getAttribute('href')).toBe('/');
      expect(text(link)).toBe('Back to app');
      expect(link.querySelector('svg, .icon, [data-icon]')).not.toBeNull();
      // Last in the strip, the way out; at phone width only its arrow shows, so it keeps a title.
      expect(link.parentElement!.lastElementChild).toBe(link);
      expect(link.title).toBe('Back to app');
    });

    it('goes to the last app page and names the app', async () => {
      rememberAppPage('owner', '/app/customer/12?tab=files', 'People');
      const { host } = openControls();
      await until(() => expect(backLink(host)).not.toBeNull());
      expect(backLink(host)!.getAttribute('href')).toBe('/app/customer/12?tab=files');
      expect(text(backLink(host))).toBe('Back to People');
    });

    it('names the installed app when the browser remembers nothing', async () => {
      const { host } = openControls([{ id: 'people', title: 'People', version: '1', source: '', models: [], connectors: [], permissions: 0, schedules: [],
        frontends: [{ name: 'evlet.desk', path: '/app', host: '', realm: 'desk' }], update: null, restart: false }]);
      await until(() => expect(backLink(host)).not.toBeNull());
      expect(text(backLink(host))).toBe('Back to People');
    });

    it('is a real link: the Controls router leaves plain and modified clicks to the browser', async () => {
      const { host, router } = openControls();
      await until(() => expect(backLink(host)).not.toBeNull());
      const link = backLink(host)!;
      expect(link.rel).toContain('external');
      for (const init of [{}, { metaKey: true }, { ctrlKey: true }]) {
        const click = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ...init });
        link.dispatchEvent(click);
        // Not prevented, so the browser follows the href: in place for a plain click, a new tab otherwise.
        expect(click.defaultPrevented).toBe(false);
        expect(router.route.peek()?.name).toBe('users');
      }
      // A page the app remembers after Controls opened is picked up on hover or focus.
      rememberAppPage('owner', '/reports', 'People');
      link.dispatchEvent(new Event('focus'));
      expect(link.getAttribute('href')).toBe('/reports');
    });
  });

  describe('Go to Controls in the palette', () => {
    const me = (controls: boolean) => { const value = copy(screen.settings_me); value.body.controls = controls; return value; };
    const routes = (controls: boolean): Route[] => [...adminRoutes(), ['GET', /\/api\/_settings\/me$/, me(controls)],
      ['GET', /\/api\/(customer|product|order|contact)\?/, { status: 200, etag: null, body: { items: [], total: 0, limit: 5, offset: 0 } }]];
    const palette = () => document.querySelector<HTMLElement>('.modal.palette');
    const pages = () => [...palette()!.querySelectorAll('.pal-sec[aria-label="Pages and actions"] .pal-it .lbl')].map(text);

    it('shows to people allowed to open Controls and opens it in a new tab', async () => {
      const opened = vi.spyOn(window, 'open').mockReturnValue(null);
      const { host } = start(routes(true), '/docs');
      await until(() => expect(host.querySelector('.me .n')?.textContent).toBeTruthy());
      press(document.body, 'k', { ctrlKey: true });
      typeInto(palette()!.querySelector<HTMLInputElement>('.pal-in input')!, 'controls');
      await until(() => expect(pages()).toContain('Go to Controls'));
      press(palette()!.querySelector<HTMLInputElement>('.pal-in input')!, 'Enter');
      expect(opened).toHaveBeenCalledWith('/controls', '_blank', 'noopener');
    });

    it('is absent for people who cannot open Controls', async () => {
      const { host } = start(routes(false), '/docs');
      await until(() => expect(host.querySelector('.me .n')?.textContent).toBeTruthy());
      press(document.body, 'k', { ctrlKey: true });
      typeInto(palette()!.querySelector<HTMLInputElement>('.pal-in input')!, 'controls');
      await until(() => expect(palette()!.querySelector('.pal-list')!.textContent).toBeTruthy());
      expect(pages()).not.toContain('Go to Controls');
    });
  });
});

describe('drafts during a save', () => {
  const item = (key: string, value: unknown = null): OverrideItem =>
    ({ kind: 'setting', key, file: 12, value, changed_by: null, changed_at: null });
  const first = 'setting:security.session_hours', second = 'setting:security.lockout';
  const deferred = <T>() => {
    let resolve!: (value: T) => void, reject!: (reason: unknown) => void;
    const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
    return { promise, resolve, reject };
  };
  function pendingSave() {
    const sent: unknown[] = [], write = deferred<unknown>(), refresh = deferred<any>();
    const api = { saveOverrides: (changes: unknown) => { sent.push(changes); return write.promise; }, overrides: () => refresh.promise };
    const drafts = new Drafts(api as unknown as ControlsClient);
    drafts.load([item('security.session_hours'), item('security.lockout')], 1);
    drafts.set(first, 8);
    const saved = drafts.save();
    return { drafts, saved, write, refresh, sent, api };
  }

  describe('Controls drafts during a save', () => {
    it('keeps later edits to the same and another item, then saves them', async () => {
      const { drafts, saved, write, refresh, sent, api } = pendingSave();
      drafts.set(first, 4);
      drafts.set(second, 5);
      write.resolve({ version: 2 });
      refresh.resolve({ items: [item('security.session_hours', 8), item('security.lockout')], version: 2 });
      expect(await saved).toBe(true);
      expect(sent).toEqual([[{ kind: 'setting', key: 'security.session_hours', value: 8 }]]);
      expect(drafts.value(first)).toBe(4);
      expect(drafts.value(second)).toBe(5);
      expect(drafts.changes.peek()).toHaveLength(2);
      // A new successful response acknowledges precisely the remaining edits.
      api.saveOverrides = async (changes: unknown) => { sent.push(changes); return { version: 3 }; };
      api.overrides = async () => ({ items: [item('security.session_hours', 4), item('security.lockout', 5)], version: 3 });
      expect(await drafts.save()).toBe(true);
      expect(drafts.changes.peek()).toHaveLength(0);
    });

    it('keeps an edit back to the old saved value across config refreshes and rejects stale responses', async () => {
      const { drafts, saved, write, refresh } = pendingSave();
      drafts.set(first, 12);
      drafts.load([item('security.session_hours'), item('security.lockout')], 1);
      expect(drafts.dirty(first)).toBe(true);
      write.resolve({ version: 2 });
      refresh.resolve({ items: [item('security.session_hours', 8), item('security.lockout')], version: 2 });
      await saved;
      drafts.load([item('security.session_hours'), item('security.lockout')], 1);
      expect(drafts.value(first)).toBe(12);
      expect(drafts.dirty(first)).toBe(true);
      expect(drafts.item(first)?.value).toBe(8);
    });

    it('keeps local edits when the write succeeds but its refresh fails', async () => {
      const { drafts, saved, write, refresh } = pendingSave();
      drafts.set(first, 4);
      write.resolve({ version: 2 });
      refresh.reject(new Error('Offline'));
      await expect(saved).rejects.toThrow('Offline');
      expect(drafts.value(first)).toBe(4);
      expect(drafts.dirty(first)).toBe(true);
      expect(drafts.saving.peek()).toBe(false);
    });
  });

  describe('layout change summaries', () => {
    it('describes legacy sections and every hidden side-panel item in review and saved overrides', () => {
      const sections = [{ title: 'Details', fields: [{ name: 'notes', width: 12 as const }] }];
      const layout: OverrideItem = { kind: 'layout', key: 'Customer', file: sections,
        value: { sections, panel: { fields: ['notes'], sections: ['Private'], tabs: ['activity'], blocks: ['summary'] } },
        changed_by: 'admin', changed_at: 1 };
      const review = describeChange({ id: 'layout:Customer', item: layout, from: null, to: layout.value }, {});
      expect(review.from).toBe('Details (1) (file)');
      for (const part of ['fields: notes', 'sections: Private', 'tabs: activity', 'blocks: summary']) expect(review.to).toContain(part);
      expect(overrideText(layout, {}).value).toBe(review.to);
      expect(overrideText({ ...layout, file: null }, {}).file).toBe('No longer defined in the app');
    });
  });
});

// Controls Print designs in jsdom: app designs are read only and copy into a stored design; blocks are added,
// moved and switched to HTML; the watermark size goes to the server preview; Save sends the definition.
describe('print designs', () => {
  const state = () => ({
    instance: { name: 'Acme', host: 'localhost', evlet: '', version: 1 }, me: { id: 1, username: 'owner', role: 'admin' }, apps: [],
    roles: [{ id: 'admin', kind: 'framework', base: null, realm: 'desk', opens_controls: true, description: '', users: 1, app: null, declared: true }],
    models: [], scopes: { '': 'All records' }, settings: {}, controls: { allow_ips: [], require_two_step: false }, attention: [], overrides: 0,
    users: { active: 1, total: 1 }, audit: [], two_step: false, links: false, client: '127.0.0.1', remove_fields: null, instance_fields: true,
  });
  const definition = () => ({
    title: 'Invoice', default: true, model: 'invoice',
    page: { size: 'A4', orientation: 'portrait', margins: ['30mm', '14mm', '20mm', '14mm'], first_margin_top: null, font_size: '9pt', currency: null, date_format: '%d-%m-%Y' },
    header: [{ type: 'text', text: 'Acme · {{ doc.name }}', weight: 'bold' }], header_first: null,
    main: [{ type: 'heading', text: 'Invoice' }, { type: 'fields', names: [['number', 'Invoice no.'], ['customer', null]], columns: 2 }],
    footer: [{ type: 'pagenumber', format: 'Page {page} of {pages}', align: 'right' }],
    footnote: { place: 'last_page', height: null, blocks: [{ type: 'text', text: 'Received by' }] },
    watermark: { text: 'DRAFT', size: 55, opacity: 0.1, rotate: -30, show_if: "doc.status == 'draft'" },
  });
  const listing = () => ({
    available: true, blocks: ['heading', 'text', 'fields', 'table', 'totals', 'image', 'spacer', 'pagebreak', 'pagenumber'],
    designs: [{ name: 'InvoicePrint', source: 'app', definition: definition(), changed_by: null, changed_at: null }],
    models: [{ name: 'invoice', label: 'Invoice', attachments: false, tables: [], fields: [{ name: 'number', label: 'Number', kind: 'text' }, { name: 'customer', label: 'Customer', kind: 'link' }] }],
    reports: [],
  });

  const running: Array<() => void> = [];
  afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); });

  function open() {
    window.history.replaceState(null, '', '/controls/prints');
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => ({ status: 200, body: { user: { id: 1, username: 'owner', role: 'admin' }, csrf: 'token' }, etag: null })],
      ['GET', /\/api\/_controls\/state$/, () => ({ status: 200, body: state(), etag: null })],
      ['GET', /\/api\/_controls\/overrides$/, () => ({ status: 200, body: { version: 1, problems: [], items: [] }, etag: null })],
      ['GET', /\/api\/_controls\/prints$/, () => ({ status: 200, body: listing(), etag: null })],
      ['GET', /\/api\/invoice\?/, () => ({ status: 200, body: { items: [{ id: '0000000000007' }], total: 1, limit: 1, offset: 0 }, etag: null })],
      ['POST', /\/api\/_controls\/prints\/preview$/, () => ({ status: 200, body: { url: '/api/_controls/prints/preview/abcdefghijklmnopqrstuvwx.pdf', size: 9000 }, etag: null })],
      ['PUT', /\/api\/_controls\/prints\/InvoicePrintCopy$/, (sent: Sent) => ({ status: 200, body: { name: 'InvoicePrintCopy', source: 'stored', definition: sent.body.definition }, etag: null })],
    ] as any);
    const router = controlsRouter();
    const stop = router.start();
    const host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
    running.push(() => { dispose(); stop(); });
    return { host, sent: stub.sent };
  }
  const posted = (sent: Sent[], pattern: RegExp) => sent.filter(item => item.method !== 'GET' && pattern.test(item.url));

  it('previews the app design read only, copies it, edits blocks and the watermark, and saves', { timeout: 20000 }, async () => {
    const { host, sent } = open();
    await until(() => expect(host.querySelector('.ev-pd-editor')).not.toBeNull());
    expect(text(host.querySelector('.ev-pd-list'))).toContain('InvoicePrint');
    // The app's design: read only, previewed against the first record.
    await until(() => expect(host.querySelector('.ev-pd-frame')?.getAttribute('src')).toBe('/api/_controls/prints/preview/abcdefghijklmnopqrstuvwx.pdf'));
    expect(posted(sent, /preview$/)[0].body).toMatchObject({ record: '0000000000007', definition: { model: 'invoice' } });
    expect((host.querySelector('#pd-title') as HTMLInputElement).disabled).toBe(true);
    expect(byText(host, '.ev-pd-editor button', 'Save')).toBeNull();
    click(byText(host, '.ev-pd-editor button', 'Copy'));
    await until(() => expect((host.querySelector('#pd-name') as HTMLInputElement)?.value).toBe('InvoicePrintCopy'));
    expect((host.querySelector('#pd-title') as HTMLInputElement).value).toBe('Invoice (copy)');
    // Main region: select the heading, switch it to HTML.
    const items = () => [...host.querySelectorAll('.ev-pd-items li')];
    expect(items().map(item => text(item.querySelector('b')))).toEqual(['Heading', 'Fields']);
    click(items()[0].querySelector('button.grow'));
    const html = host.querySelector<HTMLInputElement>('.ev-pd-props .ev-pd-switch input')!;
    html.checked = true;
    html.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => expect(host.querySelector<HTMLTextAreaElement>('#pd-html')?.value).toBe('<p>Invoice</p>'));
    // Move the fields above the heading.
    click(items()[1].querySelector('button[aria-label="Move up"]'));
    await until(() => expect(items().map(item => text(item.querySelector('b')))).toEqual(['Fields', 'Heading']));
    // Watermark: a bigger size reaches the next preview.
    click(byText(host, '.ev-pd-regions button', 'Watermark'));
    await until(() => expect(host.querySelector('#pd-wm-size')).not.toBeNull());
    const size = host.querySelector<HTMLInputElement>('#pd-wm-size')!;
    size.value = '90';
    size.dispatchEvent(new Event('input', { bubbles: true }));
    await until(() => expect(posted(sent, /preview$/).at(-1)!.body.definition.watermark.size).toBe(90));
    click(byText(host, '.ev-pd-editor button', 'Save'));
    await until(() => expect(posted(sent, /InvoicePrintCopy$/)).toHaveLength(1));
    const saved = posted(sent, /InvoicePrintCopy$/)[0].body.definition;
    expect(saved).toMatchObject({ title: 'Invoice (copy)', default: false, watermark: { size: 90 } });
    expect(saved.main.map((block: any) => block.type)).toEqual(['fields', 'heading']);
    expect(saved.main[1].html).toBe('<p>Invoice</p>');
    await until(() => expect(lastToast()).toBe('Invoice (copy) saved'));
  });
});

describe('setting rows', () => {
  const extra: Array<() => void> = [];
  afterEach(() => extra.splice(0).forEach(stop => stop()));

  it('marks a changed draft with a reset button and shows its error', () => {
    const errors = cell(new Map([['setting:x', 'Too large']]));
    let reset = '';
    const drafts = { overridden: (id: string) => id === 'setting:x', reset: (id: string) => { reset = id; }, errors };
    const host = document.createElement('div');
    extra.push(mount(host, () => SettingRow({ drafts, id: 'setting:x', title: 'Limit', text: 'How many', control: 'ctl' })));
    expect(host.querySelector('.ctl-setrow .ctl-tag')?.textContent).toBe('Changed');
    expect(text(host.querySelector('.ctl-err'))).toBe('Too large');
    (host.querySelector('.ctl-setrow strong button') as HTMLButtonElement).click();
    expect(reset).toBe('setting:x');
    const plain = document.createElement('div');
    extra.push(mount(plain, () => SettingRow({ title: 'Mailbox', control: 'x' })));
    expect(plain.querySelector('.ctl-tag, .ctl-err, p')).toBeNull();
  });
});

describe('users and security', () => {
  const running: Array<() => void> = [];
  afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); });

  const reply = (body: unknown, status = 200) => ({ status, body, etag: null });

  const roles = [
    { id: 'admin', kind: 'framework', base: null, realm: 'desk', opens_controls: true, description: 'Full access to every app. Opens Controls.', users: 2, app: null, declared: true },
    { id: 'editor', kind: 'framework', base: null, realm: 'desk', opens_controls: false, description: 'Reads and changes records.', users: 1, app: null, declared: true },
  ];
  const state = {
    instance: { name: 'Acme', host: 'localhost', evlet: '0.4.2', version: 1 }, me: { id: 2, username: 'owner', role: 'admin' }, apps: [], roles, models: [], scopes: { '': 'All records' },
    settings: { 'security.password_min': { file: 15, value: 4 }, 'security.session_hours': { file: 12, value: 12 }, 'security.lockout': { file: 5, value: 5 },
      'security.two_step': { file: false, value: false }, 'security.two_step_roles': { file: [], value: [] }, 'security.controls_ips': { file: [], value: [] } },
    controls: { allow_ips: [], require_two_step: false }, admin_rules: { password_min: 15, two_step: true, sign_in: false },
    attention: [], overrides: 0, users: { active: 3, total: 3 }, audit: [], two_step: true, client: '127.0.0.1',
  };

  function open(path: string) {
    window.history.replaceState(null, '', path);
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => reply({ user: state.me, csrf: 'token' })],
      ['GET', /\/api\/_controls\/state$/, () => reply(state)],
      ['GET', /\/api\/_controls\/overrides$/, () => reply({ version: 1, problems: [], items: [] })],
      ['GET', /\/api\/_controls\/users/, () => reply({ offset: 0, limit: 100, total: 3, items: [
        { id: 1, username: 'admin', role: 'admin', active: true, sessions: 0, builtin: true, password_set: false },
        { id: 2, username: 'owner', role: 'admin', active: true, sessions: 1, builtin: false, password_set: true },
        { id: 3, username: 'rahul', role: 'editor', active: true, sessions: 1, builtin: false, password_set: true }] })],
      ['PATCH', /\/api\/_controls\/users\/\d+$/, () => reply(null, 204)],
    ] as any);
    const router = controlsRouter();
    const stop = router.start();
    const host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
    running.push(() => { dispose(); stop(); host.remove(); });
    return { host, sent: stub.sent };
  }

  it('marks the Administrator as built in and locks its role and status', async () => {
    const { host } = open('/controls/users');
    await until(() => expect(byText(host, 'tr', /Built in/)).toBeTruthy());
    expect(text(byText(host, 'tr', /Built in/)!.querySelector('.ctl-user'))).toContain('Built in');
    expect(text(byText(host, 'tr', /rahul/)!.querySelector('.ctl-user'))).not.toContain('Built in');
    // Admins need two-step sign-in from config.py; the editor does not.
    expect(text(byText(host, 'tr', /Built in/))).toContain('Off · required');
    expect(text(byText(host, 'tr', /rahul/))).not.toContain('required');
    click(byText(host, 'tr', /Built in/)!);
    await until(() => expect(document.querySelector('.drawer')).toBeTruthy());
    const drawer = document.querySelector('.drawer')!;
    expect(text(drawer)).toContain("The System Administrator is built in. Its username, name and role never change, and it can't be deactivated. It has no password yet.");
    expect(drawer.querySelector<HTMLButtonElement>('#ctl-u-role')!.disabled).toBe(true);
    expect(drawer.querySelector<HTMLButtonElement>('[role="switch"]')!.disabled).toBe(true);
    // Its password follows the admin rule from config.py, not the 4 characters Controls set for everyone else.
    expect(drawer.querySelector('#ctl-u-pass')!.getAttribute('placeholder')).toBe('At least 15 characters');
  });

  it('keeps every control for other people', async () => {
    const { host } = open('/controls/users');
    await until(() => expect(byText(host, 'tr', /rahul/)).toBeTruthy());
    click(byText(host, 'tr', /rahul/)!);
    await until(() => expect(document.querySelector('.drawer')).toBeTruthy());
    const drawer = document.querySelector('.drawer')!;
    expect(text(drawer)).not.toContain('built in');
    expect(drawer.querySelector<HTMLButtonElement>('#ctl-u-role')!.disabled).toBe(false);
    expect(drawer.querySelector('#ctl-u-pass')!.getAttribute('placeholder')).toBe('At least 4 characters');
  });

  it('shows the admin rules from config.py on Security and lets Controls lower the minimum for everyone else', async () => {
    const { host } = open('/controls/security');
    await until(() => expect(host.querySelector('.ctl-admin-rules')).toBeTruthy());
    expect(text(host.querySelector('.ctl-admin-rules'))).toContain('Admins need at least 15 characters.');
    expect(text(host.querySelector('.ctl-admin-rules'))).toContain('Required');
    const input = host.querySelector<HTMLInputElement>('input[aria-label="Minimum password length"]')!;
    expect(input.getAttribute('min')).toBe('1');
    expect(host.querySelector('[role="switch"][aria-label="Two-step sign-in for everyone"]')).toBeTruthy();
    expect(byText(host, '.ctl-chip', /admin/)!.hasAttribute('disabled')).toBe(true);
  });

  it('requires two-step for roles that open Controls, and only an admin can switch that off', async () => {
    const ops = { id: 'ops', kind: 'custom', base: 'editor', realm: 'desk', opens_controls: true, description: '', users: 1, app: null, declared: false } as unknown as (typeof roles)[number];
    state.roles = [...roles, ops];
    state.settings = { ...state.settings, 'security.controls_two_step': { file: true, value: true } } as typeof state.settings;
    try {
      const { host } = open('/controls/security');
      await until(() => expect(host.querySelector('[aria-label="Two-step sign-in for roles that open Controls"]')).toBeTruthy());
      const toggle = host.querySelector<HTMLButtonElement>('[aria-label="Two-step sign-in for roles that open Controls"]')!;
      expect(toggle.getAttribute('aria-checked')).toBe('true');
      expect(toggle.disabled).toBe(false);
      // The ops chip is on and locked, the editor chip is free.
      expect(byText(host, '.ctl-chip', /ops/)!.getAttribute('aria-pressed')).toBe('true');
      expect(byText(host, '.ctl-chip', /ops/)!.hasAttribute('disabled')).toBe(true);
      expect(byText(host, '.ctl-chip', /editor/)!.hasAttribute('disabled')).toBe(false);
      state.me = { ...state.me, role: 'ops' };
      const other = open('/controls/security').host;
      await until(() => expect(other.querySelector('[aria-label="Two-step sign-in for roles that open Controls"]')).toBeTruthy());
      expect(other.querySelector<HTMLButtonElement>('[aria-label="Two-step sign-in for roles that open Controls"]')!.disabled).toBe(true);
      expect(text(other)).toContain('Only an admin can change this.');
    } finally {
      state.roles = roles;
      state.me = { ...state.me, role: 'admin' };
    }
  });
});
