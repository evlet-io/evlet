// Controls: the system pages, models and paging through users and keys.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount } from '../dom';
import { Controls, controlsRouter } from '../controls/app';
import { ControlsClient, type LayoutSection, type ControlsState } from '../controls/client';
import { server, type Sent } from './server';
import { byText, click, lastToast, requests, stopAll, text, typeInto, until } from './screens-helpers';
import { choose, choiceValues } from './ui-helpers';
import { progressText } from '../controls/system';
import { moveField, nudge, slug } from '../controls/models';

// Controls Apps, Routing, Jobs, Overrides and Audit log in jsdom, against a stub of the /api/_controls routes.
describe('system pages', () => {
  const settings = { 'security.password_min': { file: 15, value: 15 }, 'security.session_hours': { file: 12, value: 12 }, 'security.lockout': { file: 5, value: 4 },
    'security.two_step_roles': { file: ['admin'], value: ['admin'] }, 'security.controls_ips': { file: [], value: [] } };
  const notes = { id: 'notes', title: 'Notes', version: '0.1.0', source: 'apps/notes', models: ['NotesItem'], connectors: [], permissions: 2, schedules: ['nightly'],
    frontends: [{ name: 'notes.desk', path: '/notes', host: 'localhost', realm: 'desk' }], update: { from: '0.1.0', to: '0.2.0', error: null }, restart: false };
  const state = () => ({
    instance: { name: 'Acme', host: 'localhost', evlet: '0.1.3', version: 2, slug: 'acme', managed: true, id: '01hc1sd9vc1ye', project: '01hc1rz2k8m4p' },
    me: { id: 1, username: 'owner', role: 'admin' }, apps: [notes], jobs: { failed: 1 },
    roles: [{ id: 'admin', kind: 'framework', base: null, realm: 'desk', opens_controls: true, description: '', users: 1, app: null, declared: true }],
    models: [], scopes: { '': 'All records' }, settings, controls: { allow_ips: [], require_two_step: false },
    attention: [{ tone: 'amber', icon: 'package', page: 'apps', title: 'Notes 0.2.0 is waiting to be migrated', text: 'Stop the server, then run evlet migrate acme on the server. It takes a backup first.' },
      { tone: 'amber', icon: 'globe', page: 'security', title: 'Requests through 127.0.0.1 are not from a trusted proxy', text: 'Add the line below.', line: 'trusted_proxies=("127.0.0.1",)' }],
    overrides: 2, users: { active: 1, total: 1 }, audit: [], two_step: false, links: false, client: '127.0.0.1', remove_fields: null, instance_fields: true,
  });
  const overrides = { version: 2, problems: [], items: [
    { kind: 'setting', key: 'security.lockout', file: 5, value: 4, changed_by: 'owner', changed_at: 1790000000 },
    { kind: 'setting', key: 'schedule.nightly.active', file: true, value: false, changed_by: 'owner', changed_at: 1790000000 },
    { kind: 'setting', key: 'security.password_min', file: 15, value: null, changed_by: null, changed_at: null },
  ] };
  const none = { done: null, total: null, message: null };
  const jobs = (failed = true, rebuild?: { state: string; done: number }) => ({ available: true,
    schedules: [{ name: 'nightly', task: 'cleanup', every: 86400, expression: null, timezone: null, next_run: 1790000000, active: false, paused: true, app: 'notes' },
      { name: 'weekly', task: 'export', every: 604800, expression: null, timezone: null, next_run: 1790000000, active: true, paused: false, app: 'notes' }],
    // With a rebuild, run #9 is that rebuild with its progress instead of send_mail.
    jobs: [rebuild ? { id: 9, task: 'rebuild', actor: 1, model: null, record_id: null, state: rebuild.state, attempts: 1, run_at: 1790000100, error: null,
        done: rebuild.done, total: 100, message: `Up to customer ${rebuild.done}` }
      : { id: 9, task: 'send_mail', actor: 1, model: null, record_id: null, state: 'running', attempts: 1, run_at: 1790000100, error: null, ...none },
      { id: 7, task: 'cleanup', actor: null, model: null, record_id: null, state: failed ? 'failed' : 'queued', attempts: failed ? 3 : 0, run_at: 1790000000, error: failed ? 'NotFoundError' : null, ...none },
      { id: 6, task: 'cleanup', actor: null, model: null, record_id: null, state: 'succeeded', attempts: 1, run_at: 1789990000, error: null, done: 12, total: null, message: '' }] });
  // The rebuild run the Jobs page sees on each read: running at 40, then done at 100.
  const rebuilds: Array<{ state: string; done: number }> = [];
  const audit = (before?: string) => ({ areas: ['Jobs', 'Security'], next: before ? null : 9,
    items: before ? [{ id: 8, at: 1789000000, actor: 'owner', area: 'Security', target: 'security.lockout', detail: 'Changed' }]
      : [{ id: 10, at: 1790000000, actor: 'owner', area: 'Jobs', target: 'nightly', detail: 'Paused' }] });
  const reply = (body: unknown, status = 200) => ({ status, body, etag: null });
  const dataHosts: Array<Record<string, unknown>> = [];
  // Counts and sizes only: the summary never carries what was changed.
  const unsaved = (entries = 3) => ({ entries, bytes: 24 * entries, oldest: 1790000000, limits: { server_days: 30 },
    people: [{ id: 2, username: 'sara', entries: entries - 1, bytes: 24 * (entries - 1), latest: 1790000500 }, { id: 3, username: 'omar', entries: 1, bytes: 24, latest: 1790000100 }] });
  const periods = (date = '2026-03-31') => ({ can_change: true,
    models: [{ name: 'invoice', label: 'Invoice', field: 'posting_date', scope: null }], scopes: [],
    locks: date ? [{ scope: '', label: 'All records', date, changed_by: 'owner', changed_at: 1790000000 }] : [],
    history: [{ id: 3, at: 1790000000, actor: 'owner', target: 'All records', detail: `Locked up to ${date.split('-').reverse().join('-')}`, before: null, after: date }] });

  const running: Array<() => void> = [];
  afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); });

  function open(path: string) {
    window.history.replaceState(null, '', path);
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => reply({ user: { id: 1, username: 'owner', role: 'admin' }, csrf: 'token' })],
      ['GET', /\/api\/_controls\/state$/, () => reply(state())],
      ['GET', /\/api\/_controls\/overrides$/, () => reply(overrides)],
      ['GET', /\/api\/_controls\/overrides\/export/, (sent: Sent) => reply(sent.url.includes('kind=') ? [{ file: 'apps/notes/notes/hooks.py', code: '# nightly is paused\n' }]
        : [{ file: 'instances/acme/config.py', code: 'security = Security(lockout=4)\n' }, { file: 'apps/notes/notes/hooks.py', code: '# nightly is paused\n' }])],
      ['GET', /\/api\/_controls\/routing$/, () => reply({ rows: [{ host: 'localhost', path: '/controls', serves: 'evlet.controls', realm: 'control', source: 'locked', locked: true },
        { host: 'localhost', path: '/notes', serves: 'notes.desk', realm: 'desk', source: 'app notes', locked: false }],
        planned: ['/report', '/print'], hosts: [{ host: 'erp.acme.com', primary: true, sub: false, realm: 'desk' }, { host: 'portal.acme.com', primary: false, sub: true, realm: 'portal' }],
        primary: 'erp.acme.com', proxy: { caddy: 'portal.acme.com {\n\trespond @primary_only 404\n}', nginx: 'server_name erp.acme.com portal.acme.com;' }, proxy_error: null,
        data_hosts: dataHosts })],
      ['POST', /\/api\/_controls\/routing\/hosts$/, (sent: Sent) => {
        const body = sent.body as { host: string; target: string };
        if (body.target !== 'site.www') return reply({ error: 'site.wwx is not a frontend of an installed app', fields: { host: 'site.wwx is not a frontend of an installed app' } }, 422);
        dataHosts.push({ host: body.host, target: body.target, status: 'pending', records: '', checked_at: null, error: null, served: false, problem: null });
        return reply({ items: dataHosts });
      }],
      ['POST', /\/api\/_controls\/routing\/hosts\/[^/]+\/check$/, () => { dataHosts[0] = { ...dataHosts[0], status: 'active', records: '203.0.113.7', checked_at: 1800000000, served: true }; return reply({ items: dataHosts }); }],
      ['DELETE', /\/api\/_controls\/routing\/hosts\/[^/]+$/, () => { dataHosts.splice(0, 1); return reply({ items: dataHosts }); }],
      ['GET', /\/api\/_controls\/jobs$/, () => reply(jobs(true, rebuilds.length > 1 ? rebuilds.shift() : rebuilds[0]))],
      ['POST', /\/api\/_controls\/jobs\/schedules\/nightly$/, () => reply({ ...jobs(), schedules: [{ ...jobs().schedules[0], active: true, paused: false }] })],
      ['POST', /\/api\/_controls\/jobs\/schedules\/nightly\/run$/, () => reply({ ...jobs(), job: 8 })],
      ['POST', /\/api\/_controls\/jobs\/7\/retry$/, () => reply(jobs(false))],
      ['GET', /\/api\/_controls\/unsaved$/, () => reply(unsaved())],
      ['POST', /\/api\/_controls\/unsaved\/clear$/, () => reply({ ...unsaved(2), cleared: 1 })],
      ['GET', /\/api\/_controls\/periods$/, () => reply(periods())],
      ['POST', /\/api\/_controls\/periods$/, (sent: Sent) => reply(periods((sent.body as any).date))],
      ['GET', /\/api\/_controls\/audit/, (sent: Sent) => reply(audit(new URL(sent.url, 'http://x').searchParams.get('before') ?? undefined))],
    ] as any);
    const router = controlsRouter();
    const stop = router.start();
    const host = document.createElement('div');
    document.body.append(host);
    // The server refuses a POST or PATCH that is not JSON (evlet/app.py), so the stub does too.
    const strict = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const type = Object.entries(init.headers ?? {}).find(([key]) => key.toLowerCase() === 'content-type')?.[1];
      if (['POST', 'PATCH'].includes(init.method ?? 'GET') && type !== 'application/json') {
        return new Response(JSON.stringify({ error: 'Send application/json' }), { status: 415, headers: { 'content-type': 'application/json' } });
      }
      return stub.fetch(input, init);
    }) as typeof fetch;
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: strict }) }));
    running.push(() => { dispose(); stop(); });
    return { host, sent: stub.sent };
  }

  it('shows the instance id and project id on the Overview', async () => {
    const { host } = open('/controls');
    await until(() => expect(text(host)).toContain('Instance id'));
    const card = byText(host, '.ctl-card', /Config version/);
    expect(text(card)).toContain('Instance id01hc1sd9vc1ye');
    expect(text(card)).toContain('Project id01hc1rz2k8m4p');
  });

  it('shows the period lock in DD-MM-YYYY and moves it for an admin', async () => {
    const { host, sent } = open('/controls/periods');
    await until(() => expect(text(host)).toContain('31-03-2026'));
    expect(text(host)).toContain('posting_date');
    typeInto(host.querySelector<HTMLInputElement>('#ctl-period-date')!, '2026-04-30');
    click(byText(host, 'button', /^Lock$/));
    await until(() => expect(text(host)).toContain('30-04-2026'));
    expect(requests(sent, 'POST', /_controls\/periods$/).map(item => item.body)).toEqual([{ scope: null, date: '2026-04-30' }]);
  });

  it('shows a waiting migration with the shell command and no browser migrate', async () => {
    const { host } = open('/controls/apps');
    await until(() => expect(byText(host, '.ctl-app', /Notes/)).toBeTruthy());
    expect(text(byText(host, '.ctl-ritem', /^Apps/))).toBe('Apps & models 1');
    expect(text(host.querySelector('.ctl-app'))).toContain('Migration waiting');
    click(byText(host, 'button', 'Install app'));
    await until(() => expect(text(document.querySelector('.modal'))).toContain('evlet install <app> --instance acme --trust'));
    click(byText(document.body, '.modal button', 'Got it'));
    click(host.querySelector('.ctl-app'));
    await until(() => expect(text(document.querySelector('.drawer'))).toContain('Version 0.2.0 is waiting to be migrated'));
    expect(text(document.querySelector('.drawer pre'))).toBe('evlet migrate acme');
    expect(text(document.querySelector('.drawer'))).toContain('Stop the server first');
    expect(byText(document.body, '.drawer button', /migrate/i)).toBeNull();
  });

  it('lists routes read only, the sub-hosts with their sign-in and the proxy config', async () => {
    const { host } = open('/controls/routing');
    await until(() => expect(byText(host, 'tr', /\/notes/)).toBeTruthy());
    expect(text(byText(host, 'tr', /\/controls/))).toContain('Locked');
    expect(text(byText(host, 'tr', /\/notes/))).toContain('App notes');
    expect(text(byText(host, 'tr', /erp\.acme\.com/))).toContain('Primary');
    expect(text(byText(host, 'tr', /portal\.acme\.com/))).toMatch(/Sub-host\s*portal/);
    expect(text(byText(host, 'tr', /Reserved/))).toContain('/report, /print');
    // DNS, certificates and the proxy config are on Proxy & TLS, read only.
    click(byText(host, 'button', 'DNS and certificates'));
    await until(() => expect(text(host.querySelector('h1'))).toBe('Proxy & TLS'));
    await until(() => expect(text(host.querySelector('.ctl-pad pre'))).toContain('respond @primary_only 404'));
    expect(byText<HTMLButtonElement>(host, 'button', 'Check hosts')!.disabled).toBe(false);
    click(byText(host, '.seg button', 'nginx'));
    await until(() => expect(text(host.querySelector('.ctl-pad pre'))).toContain('server_name erp.acme.com'));
  });

  it('adds, checks and removes a host from data without a restart', async () => {
    dataHosts.length = 0;
    const { host, sent } = open('/controls/routing');
    await until(() => expect(text(host)).toContain('No hosts from data'));
    click(byText(host, 'button', 'Add host'));
    await until(() => expect(document.querySelector('#ctl-h-host')).toBeTruthy());
    typeInto(document.querySelector('#ctl-h-host')!, 'www.acme.com');
    typeInto(document.querySelector('#ctl-h-target')!, 'site.wwx');
    click(byText(document, '.modal button', 'Add host'));
    await until(() => expect(text(document.querySelector('.modal'))).toContain('is not a frontend of an installed app'));
    typeInto(document.querySelector('#ctl-h-target')!, 'site.www');
    click(byText(document, '.modal button', 'Add host'));
    await until(() => expect(lastToast()).toBe('www.acme.com added, pending its DNS check'));
    expect(requests(sent, 'POST', /routing\/hosts$/).at(-1)!.body).toEqual({ host: 'www.acme.com', target: 'site.www' });
    await until(() => expect(text(byText(host, 'tr', /site\.www/))).toContain('Pending'));
    click(byText(byText(host, 'tr', /site\.www/)!, 'button', 'Check'));
    await until(() => expect(text(byText(host, 'tr', /site\.www/))).toContain('Points here: 203.0.113.7'));
    expect(text(byText(host, 'tr', /site\.www/))).toContain('Active');
    click(byText(byText(host, 'tr', /site\.www/)!, 'button', 'Remove'));
    click(byText(document, '.modal button', 'Remove'));
    await until(() => expect(text(host)).toContain('No hosts from data'));
  });

  it('shows unsaved changes as counts per person and clears old entries after asking', async () => {
    const { host, sent } = open('/controls/jobs');
    const section = () => host.querySelector('.ctl-unsaved');
    await until(() => expect(text(section()?.querySelector('.ctl-unsaved-total'))).toContain('3 entries, 72 B'));
    expect([...section()!.querySelectorAll('tbody tr')].map(row => text(row.querySelector('td')))).toEqual(['sara', 'omar']);
    expect(section()!.querySelector<HTMLInputElement>('input[aria-label="Kept on the server for"]')).not.toBeNull();
    const days = section()!.querySelector<HTMLInputElement>('input[aria-label="Clear entries older than"]')!;
    days.value = '5';
    days.dispatchEvent(new Event('change'));
    click(byText(section()!, 'button', 'Clear'));
    await until(() => expect(text(document.querySelector('.modal'))).toContain('older than 5 days'));
    click(byText(document, '.modal button', 'Clear'));
    await until(() => expect(lastToast()).toBe('Cleared 1 entry'));
    expect(requests(sent, 'POST', /unsaved\/clear$/)[0].body).toEqual({ days: 5 });
    await until(() => expect(text(section()?.querySelector('.ctl-unsaved-total'))).toContain('2 entries'));
  });

  it('pauses and resumes schedules, runs one now and retries failed jobs only', async () => {
    const { host, sent } = open('/controls/jobs');
    await until(() => expect(host.querySelector('[role="switch"][aria-label="Run nightly"]')).toBeTruthy());
    expect(text(byText(host, 'tr', /nightly/))).toContain('Paused');
    click(host.querySelector('[role="switch"][aria-label="Run nightly"]'));
    await until(() => expect(lastToast()).toBe('nightly resumed'));
    expect(requests(sent, 'POST', /schedules\/nightly$/)[0].body).toEqual({ active: true });
    click(byText(host, 'button', 'Run now'));
    await until(() => expect(lastToast()).toBe('nightly queued'));
    expect(byText(host, 'tr', /#6/)!.querySelector('button')).toBeNull();
    click(byText(byText(host, 'tr', /#7/)!, 'button', 'Retry'));
    await until(() => expect(lastToast()).toBe('Job #7 queued again'));
    expect(requests(sent, 'POST', /jobs\/7\/retry$/)).toHaveLength(1);
    await until(() => expect(byText(host, 'tr', /#7/)!.querySelector('button')).toBeNull());
  });

  describe('Jobs as a list of jobs and their runs', () => {
    const tabs = (host: HTMLElement) => [...host.querySelectorAll<HTMLElement>('.ctl-jlist [role="tab"]')];
    const selectedTab = (host: HTMLElement) => host.querySelector<HTMLElement>('.ctl-jlist [aria-selected="true"]');
    const runIds = (host: HTMLElement) => [...host.querySelectorAll('#ctl-job-runs tr[data-run]')].map(row => row.getAttribute('data-run'));
    const loaded = (host: HTMLElement) => until(() => expect(tabs(host).length).toBe(4));

    it('lists All first, then every job with a count and its latest run, and opens on All', async () => {
      const { host } = open('/controls/jobs');
      await loaded(host);
      expect(tabs(host).map(tab => tab.dataset.job)).toEqual(['all', 'cleanup', 'export', 'send_mail']);
      expect(text(selectedTab(host))).toMatch(/^All 3/);
      expect(host.querySelector('[role="tablist"]')!.getAttribute('aria-orientation')).toBe('vertical');
      expect(tabs(host).map(tab => tab.tabIndex)).toEqual([0, -1, -1, -1]);
      expect(text(tabs(host)[1])).toMatch(/cleanup 2 Failed/);
      expect(tabs(host)[1].querySelector('.ctl-jdot')!.className).toContain('b-rose');
      expect(text(tabs(host)[2])).toContain('No runs yet');
      // All shows every run, newest first, with the job as a column, and every schedule.
      expect(runIds(host)).toEqual(['9', '7', '6']);
      expect(text(byText(host, '#ctl-job-runs th', 'Job'))).toBe('Job');
      expect(text(byText(host, '#ctl-job-runs tr', /#9/))).toContain('send_mail');
      expect(byText(host, 'tr', /weekly/)).toBeTruthy();
      expect(window.location.search).toBe('');
    });

    it('filters the runs and schedules to the selected job and keeps it in the URL', async () => {
      const { host } = open('/controls/jobs');
      await loaded(host);
      click(tabs(host)[1]);
      await until(() => expect(runIds(host)).toEqual(['7', '6']));
      expect(window.location.search).toBe('?job=cleanup');
      expect(byText(host, '#ctl-job-runs th', 'Job')).toBeNull();
      expect(byText(host, 'tr', /weekly/)).toBeNull();
      expect(byText(host, 'tr', /nightly/)).toBeTruthy();
      expect(host.querySelector('#ctl-job-runs')!.getAttribute('aria-labelledby')).toBe('ctl-job-cleanup');
      click(tabs(host)[0]);
      await until(() => expect(runIds(host)).toEqual(['9', '7', '6']));
      expect(window.location.search).toBe('');
    });

    it('opens the job named in the URL, and All for one it does not know', async () => {
      const first = open('/controls/jobs?job=send_mail');
      await loaded(first.host);
      expect(selectedTab(first.host)!.dataset.job).toBe('send_mail');
      expect(runIds(first.host)).toEqual(['9']);
      // A job with no schedule shows no schedule table.
      expect(byText(first.host, 'h2', 'Schedules')).toBeNull();
      running.splice(0).forEach(stop => stop()); stopAll(); document.body.innerHTML = '';
      const second = open('/controls/jobs?job=gone');
      await loaded(second.host);
      expect(selectedTab(second.host)!.dataset.job).toBe('all');
    });

    it('moves through the list with the arrow keys, Home and End', async () => {
      const { host } = open('/controls/jobs');
      await loaded(host);
      const list = host.querySelector('[role="tablist"]')!;
      const key = (name: string) => document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
      tabs(host)[0].focus();
      key('ArrowDown');
      await until(() => expect(selectedTab(host)!.dataset.job).toBe('cleanup'));
      await until(() => expect(document.activeElement).toBe(tabs(host)[1]));
      expect(window.location.search).toBe('?job=cleanup');
      key('End');
      await until(() => expect(document.activeElement).toBe(tabs(host)[3]));
      key('ArrowDown');
      await until(() => expect(selectedTab(host)!.dataset.job).toBe('send_mail'));
      key('ArrowUp');
      await until(() => expect(document.activeElement).toBe(tabs(host)[2]));
      expect(text(host.querySelector('#ctl-job-runs .ctl-empty'))).toBe('No runs yet.');
      key('Home');
      await until(() => expect(selectedTab(host)!.dataset.job).toBe('all'));
      expect(tabs(host).map(tab => tab.tabIndex)).toEqual([0, -1, -1, -1]);
      expect(list.contains(document.activeElement)).toBe(true);
    });

    it('shows each run as a coloured status chip, the error of a failed run and the exact time on hover', async () => {
      const { host } = open('/controls/jobs');
      await loaded(host);
      const row = (id: number) => byText(host, '#ctl-job-runs tr', new RegExp(`#${id}`))!;
      expect(row(9).querySelector('.pill')!.className).toContain('b-blue');
      expect(text(row(9).querySelector('.pill'))).toBe('Running');
      expect(row(7).querySelector('.pill')!.className).toContain('b-rose');
      expect(text(row(7))).toContain('NotFoundError');
      expect(text(row(6).querySelector('.pill'))).toBe('Done');
      expect(row(6).querySelector('.pill')!.className).toContain('b-green');
      const time = row(6).querySelector('time')!;
      expect(time.getAttribute('datetime')).toBe(new Date(1789990000 * 1000).toISOString());
      expect(time.getAttribute('aria-label')).toMatch(/\d{2}-\d{2}-\d{4} \d{2}:\d{2}/);
    });

    it('turns the list into one row of chips above the runs on a phone', async () => {
      const node = (globalThis as any).process;
      const css: string = node.getBuiltinModule('node:fs').readFileSync(`${node.cwd()}/src/evlet/controls/controls.css`, 'utf8');
      const phone = css.slice(css.indexOf('@media (max-width:760px){', css.indexOf('/* Jobs:')));
      expect(phone).toMatch(/\.ctl-jobs\{grid-template-columns:1fr\}/);
      expect(phone).toMatch(/\.ctl-jlist\{[^}]*flex-direction:row;overflow-x:auto/);
      const { host } = open('/controls/jobs');
      await loaded(host);
      // One list serves both layouts, so the keyboard and the URL work the same on a phone.
      expect(host.querySelectorAll('[role="tablist"]')).toHaveLength(1);
      expect(host.querySelector('.ctl-jobs > .ctl-jlist + #ctl-job-runs')).toBeTruthy();
    });
  });

  it('shows the progress runs report and refreshes while one is running', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    try {
      rebuilds.push({ state: 'running', done: 40 }, { state: 'succeeded', done: 100 });
      const { host, sent } = open('/controls/jobs');
      await until(() => expect(byText(host, 'tr', /#9/)).toBeTruthy());
      const row = () => byText(host, 'tr', /#9/)!;
      expect(text(row().querySelector('.ctl-jprogress'))).toBe('40 of 100 (40%) Up to customer 40');
      expect(row().querySelector('[role="progressbar"]')!.getAttribute('aria-valuenow')).toBe('40');
      // A total that is unknown shows the count without a bar; a run that reported nothing shows nothing.
      expect(text(byText(host, 'tr', /#6/)!.querySelector('.ctl-jprogress'))).toBe('12');
      expect(byText(host, 'tr', /#6/)!.querySelector('[role="progressbar"]')).toBeNull();
      expect(byText(host, 'tr', /#7/)!.querySelector('.ctl-jprogress')).toBeNull();
      const reads = () => requests(sent, 'GET', /_controls\/jobs$/).length;
      expect(reads()).toBe(1);
      vi.advanceTimersByTime(3000);
      await until(() => expect(text(row().querySelector('.ctl-jprogress'))).toBe('100 of 100 (100%) Up to customer 100'));
      expect(text(row())).toContain('Done');
      // Nothing is running any more, so the page stops reading.
      vi.advanceTimersByTime(9000);
      expect(reads()).toBe(2);
    } finally {
      rebuilds.splice(0);
      vi.useRealTimers();
    }
  });

  it('words progress like the CLI', () => {
    expect(progressText({ done: null, total: null })).toBe('');
    expect(progressText({ done: 3, total: null })).toBe('3');
    expect(progressText({ done: 1, total: 3 })).toBe('1 of 3 (33%)');
    expect(progressText({ done: 0, total: 0 })).toBe('0 of 0 (100%)');
  });

  it('lists overrides with the file value, resets through the change bar and exports code', async () => {
    const { host, sent } = open('/controls/overrides');
    await until(() => expect(byText(host, 'tr', /Failed sign-ins/)).toBeTruthy());
    expect(host.querySelectorAll('tbody tr')).toHaveLength(2);
    expect(text(byText(host, 'tr', /Failed sign-ins/))).toContain('5 attempts');
    expect(text(byText(host, 'tr', /nightly schedule/))).toMatch(/Running\s*→\s*Paused/);
    click(byText(host, 'tr', /nightly schedule/)!.querySelector('button[aria-label="Show code"]'));
    await until(() => expect(text(document.querySelector('.modal'))).toContain('apps/notes/notes/hooks.py'));
    expect(requests(sent, 'GET', /export\?kind=setting&key=schedule\.nightly\.active$/)).toHaveLength(1);
    click(byText(document.body, '.modal button', 'Done'));
    click(byText(host, 'button', 'Export as code'));
    await until(() => expect(text(document.querySelector('.modal'))).toContain('security = Security(lockout=4)'));
    click(byText(document.body, '.modal button', 'Done'));
    click(byText(byText(host, 'tr', /Failed sign-ins/)!, 'button', 'Reset'));
    await until(() => expect(text(document.querySelector('.ctl-changebar'))).toContain('1 unsaved change'));
    expect(text(byText(host, 'tr', /Failed sign-ins/))).toContain('Reset pending');
  });

  it('searches and filters the audit log and pages to older entries', async () => {
    const { host, sent } = open('/controls/audit');
    await until(() => expect(text(host.querySelector('.ctl-audit'))).toContain('nightly'));
    click(byText(host, 'button', 'Show older'));
    await until(() => expect(host.querySelectorAll('.ctl-audit')).toHaveLength(2));
    expect(requests(sent, 'GET', /audit\?before=9$/)).toHaveLength(1);
    typeInto(host.querySelector<HTMLInputElement>('input[aria-label="Search changes"]')!, 'lockout');
    await until(() => expect(requests(sent, 'GET', /audit\?q=lockout$/)).toHaveLength(1));
    choose(host.querySelector<HTMLElement>('button[aria-label="Area"]')!, 'Security');
    await until(() => expect(requests(sent, 'GET', /audit\?q=lockout&area=Security$/)).toHaveLength(1));
  });

  it('links the overview tiles and attention items to the new pages', async () => {
    const { host } = open('/controls');
    await until(() => expect(text(host)).toContain('Notes 0.2.0 is waiting to be migrated'));
    const proxy = byText(host, '.ctl-att', /trusted proxy/)!;
    expect(text(proxy.querySelector('code'))).toBe('trusted_proxies=("127.0.0.1",)');
    // Each item names and links the section that fixes it.
    expect(text(proxy.querySelector('.where'))).toBe('Sign-in & security');
    expect(proxy.getAttribute('href')).toBe('/controls/security');
    expect(text(byText(host, '.ctl-ritem', /^Jobs/))).toBe('Jobs 1');
    expect(text(byText(host, '.ctl-ritem', /^Overrides/))).toBe('Overrides 2');
    expect(text(byText(host, '.ctl-ritem', /^Needs attention/))).toMatch(/^Needs attention \d+$/);
    click(byText(host, '.ctl-stat', /Overrides/));
    await until(() => expect(text(host.querySelector('h1'))).toBe('Overrides'));
  });
});

// Controls Models and Naming in jsdom: field drafts, the layout helpers, Add field, series checks
// from the server and Set counter, against a stub of the /api/_controls routes.
describe('models', () => {
  const props = (label: string, extra: Record<string, unknown> = {}) =>
    ({ label, help_text: '', placeholder: '', hidden: false, required: false, read_only: false, default: null, options: null, ...extra });
  const info = (name: string, type: string, extra: Record<string, unknown> = {}) =>
    ({ name, type, custom: false, editable: true, stored: true, unique: false, target: null, width: type === 'longtext' ? 12 : 6, ...extra });
  const lead = { name: 'Lead', label: 'Lead', app: 'crm', scopes: [null], table: 'lead', records: 3, naming: null,
    tabs: [['activity', 'Activity'], ['details', 'Details'], ['revisions', 'Revisions'], ['lines', 'Lines'], ['related', 'Related']].map(([name, label]) => ({ name, label })),
    fields: [], fields_detail: [info('title', 'text'), info('source', 'select'), info('value', 'decimal'), info('notes', 'longtext')] };
  const invoice = { name: 'Invoice', label: 'Invoice', app: 'billing', scopes: [null], table: 'invoice', records: 2, naming: { field: 'reference', date_field: null },
    fields: [], fields_detail: [info('reference', 'text', { editable: false, unique: true }), info('total', 'decimal'), info('status', 'select')] };
  const state = () => ({
    instance: { name: 'Acme', host: 'localhost', evlet: '', version: 1 }, me: { id: 1, username: 'owner', role: 'admin' }, apps: [],
    roles: [{ id: 'admin', kind: 'framework', base: null, realm: 'desk', opens_controls: true, description: '', users: 1, app: null, declared: true }],
    models: [lead, invoice], scopes: { '': 'All records' }, settings: {}, controls: { allow_ips: [], require_two_step: false }, attention: [], overrides: 0,
    users: { active: 1, total: 1 }, audit: [], two_step: false, links: false, client: '127.0.0.1', remove_fields: null, instance_fields: true,
  });
  const series = [{ id: 'zero', label: 'Zero-rated', format: 'ZR-{YYYY}-{####}', when: 'total == 0' }, { id: 'default', label: 'Invoices', format: 'INV-{YYYY}-{####}', when: '' }];
  const item = (kind: string, key: string, file: unknown) => ({ kind, key, file, value: null, changed_by: null, changed_at: null });
  const overrides = () => ({ version: 1, problems: [], items: [
    item('field', 'Lead.title', props('Title', { required: true })), item('field', 'Lead.source', props('Source', { options: ['web', 'walk_in'] })),
    item('field', 'Lead.value', props('Value')), item('field', 'Lead.notes', props('Notes')),
    item('layout', 'Lead', [{ title: 'Details', fields: [{ name: 'title', width: 6 }, { name: 'source', width: 6 }, { name: 'value', width: 6 }, { name: 'notes', width: 12 }] }]),
    item('list', 'Lead', { columns: ['title', 'source'], page_size: 50, sort: '-id' }),
    item('field', 'Invoice.reference', props('Reference', { read_only: true })), item('field', 'Invoice.total', props('Total')),
    item('field', 'Invoice.status', props('Status', { options: ['draft', 'sent'] })),
    item('layout', 'Invoice', [{ title: 'Details', fields: [] }]), item('list', 'Invoice', { columns: ['reference'], page_size: 50, sort: '-id' }),
    item('naming', 'Invoice', series),
  ] });
  const counters = [{ prefix: 'INV-2026-', value: 142, last_name: 'INV-2026-0142', how: 'issued', note: null, changed_by: 'fatima', changed_at: 1790000000,
    series: 'default', next: 'INV-2026-0143', issued: 142 }];

  const running: Array<() => void> = [];
  afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); });

  function open(path: string) {
    window.history.replaceState(null, '', path);
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => ({ status: 200, body: { user: { id: 1, username: 'owner', role: 'admin' }, csrf: 'token' }, etag: null })],
      ['GET', /\/api\/_controls\/state$/, () => ({ status: 200, body: state(), etag: null })],
      ['GET', /\/api\/_controls\/overrides$/, () => ({ status: 200, body: overrides(), etag: null })],
      ['POST', /\/api\/_controls\/overrides$/, () => ({ status: 200, body: { version: 2, saved: 1 }, etag: null })],
      ['POST', /\/api\/_controls\/fields\/Lead$/, () => ({ status: 201, body: { name: 'x_lpo_number', backup: '20261102T000000Z.sqlite3', version: 2 }, etag: null })],
      ['GET', /\/api\/_controls\/naming\/Invoice\/counters$/, () => ({ status: 200, body: { field: 'reference', items: counters }, etag: null })],
      ['POST', /\/api\/_controls\/naming\/Invoice\/counters$/, () => ({ status: 200, body: { field: 'reference', items: counters }, etag: null })],
      ['POST', /\/api\/_controls\/naming\/Invoice\/try$/, (sent: Sent) => {
        const draft = sent.body.series as typeof series | undefined;
        const bad = draft?.find(entry => entry.when.includes('totl'));
        return { status: 200, etag: null, body: bad
          ? { checks: draft!.map(entry => entry === bad ? { id: entry.id, when: "totl isn't a field on this model. Did you mean total?" } : { id: entry.id, next: 'P-001' }), match: 'probe_last', label: 'Last', name: 'P-001', error: null }
          : { checks: (draft ?? series).map(entry => ({ id: entry.id, next: `${entry.format.split('{')[0]}2026-0143` })), match: 'default', label: 'Invoices', name: 'INV-2026-0143', error: null } };
      }],
    ] as any);
    const router = controlsRouter();
    const stop = router.start();
    const host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
    running.push(() => { dispose(); stop(); });
    return { host, sent: stub.sent };
  }
  const bar = () => document.querySelector('.ctl-changebar');

  describe('layout helpers', () => {
    const layout = (): LayoutSection[] => [{ title: 'A', fields: [{ name: 'a', width: 6 }, { name: 'b', width: 6 }] }, { title: 'B', fields: [{ name: 'c', width: 12 }] }];
    it('move fields between sections and across section edges', () => {
      expect(moveField(layout(), 'c', 0, 'b')[0].fields.map(item => item.name)).toEqual(['a', 'c', 'b']);
      expect(moveField(layout(), 'a', 1, null)[1].fields.map(item => item.name)).toEqual(['c', 'a']);
      expect(nudge(layout(), 'b', 1).map(section => section.fields.map(item => item.name))).toEqual([['a'], ['b', 'c']]);
      expect(nudge(layout(), 'c', -1).map(section => section.fields.map(item => item.name))).toEqual([['a', 'b', 'c'], []]);
      expect(slug('LPO number')).toBe('lpo_number');
    });
  });

  describe('Models', () => {
    it('turns a field toggle into a field override draft and saves it', async () => {
      const { host, sent } = open('/controls/models?model=Lead');
      await until(() => expect(host.querySelector('[role="switch"][aria-label="Required value"]')).toBeTruthy());
      expect(host.querySelector('[aria-label="Required title"]')).toBeNull();
      click(host.querySelector('[role="switch"][aria-label="Required value"]'));
      await until(() => expect(text(bar())).toContain('1 unsaved change'));
      click(byText(bar()!, 'button', 'Review'));
      await until(() => expect(text(document.querySelector('.modal'))).toContain('Lead.value'));
      expect(text(document.querySelector('.modal .ctl-to'))).toBe('Required');
      click(byText(document.body, '.modal button', 'Save changes'));
      await until(() => expect(bar()).toBeNull());
      expect(sent.filter(entry => entry.method === 'POST')[0].body).toEqual({ changes: [{ kind: 'field', key: 'Lead.value', value: { required: true } }] });
    });

    it('hides an option in the field drawer and keeps one shown', async () => {
      const { host } = open('/controls/models?model=Lead');
      await until(() => expect(byText(host, 'tr', /^source/)).toBeTruthy());
      click(byText(host, 'tr', /^source/));
      await until(() => expect(document.querySelector('.drawer [aria-label="Show walk_in"]')).toBeTruthy());
      click(document.querySelector('.drawer [aria-label="Show walk_in"]'));
      await until(() => expect(text(bar())).toContain('1 unsaved change'));
      click(document.querySelector('.drawer [aria-label="Show web"]'));
      await until(() => expect(lastToast()).toBe('Keep at least one option shown'));
    });

    it('adds an instance field at once', async () => {
      const { host, sent } = open('/controls/models?model=Lead');
      await until(() => expect(byText(host, 'button', 'Add field')).toBeTruthy());
      click(byText(host, 'button', 'Add field'));
      await until(() => expect(document.querySelector('#ctl-nf-label')).toBeTruthy());
      typeInto(document.querySelector<HTMLInputElement>('#ctl-nf-label')!, 'LPO number');
      await until(() => expect(document.querySelector<HTMLInputElement>('#ctl-nf-name')!.value).toBe('lpo_number'));
      click(byText(document.body, '.modal button', 'Add field'));
      await until(() => expect(lastToast()).toBe('x_lpo_number added. Backup 20261102T000000Z.sqlite3 saved first.'));
      expect(sent.find(entry => entry.method === 'POST' && entry.url.endsWith('/fields/Lead'))!.body)
        .toEqual({ name: 'lpo_number', type: 'Text', label: 'LPO number', help_text: '', required: false });
    });

    it('moves a field in the layout editor', async () => {
      const { host, sent } = open('/controls/models?model=Lead&tab=layout');
      await until(() => expect(host.querySelector('.ctl-lf[data-field="value"]')).toBeTruthy());
      click(host.querySelector('.ctl-lf[data-field="value"] [aria-label="Move earlier"]'));
      await until(() => expect(text(bar())).toContain('1 unsaved change'));
      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(bar()).toBeNull());
      const posted = sent.filter(entry => entry.method === 'POST')[0].body.changes[0];
      expect(posted.kind).toBe('layout');
      expect(posted.value[0].fields.map((entry: { name: string }) => entry.name)).toEqual(['title', 'value', 'source', 'notes']);
    });
  });

  describe('list view tabs', () => {
    it('sets the field the list tabs come from and the tab it opens on', async () => {
      const { host, sent } = open('/controls/models?model=Lead&tab=list');
      await until(() => expect(host.querySelector('#ctl-l-tabs')).toBeTruthy());
      expect(text(host.querySelector('#ctl-l-tabs'))).toBe('No tabs');
      expect(host.querySelector('#ctl-l-home')).toBeNull();
      click(host.querySelector('#ctl-l-tabs'));
      // Only Select (State included) and Link fields can be tabs.
      expect([...document.querySelectorAll('[role="option"]')].map(text)).toEqual(['No tabs', 'Source']);
      click(byText(document.body, '[role="option"]', 'Source'));
      await until(() => expect(host.querySelector('#ctl-l-home')).toBeTruthy());
      click(host.querySelector('#ctl-l-home'));
      expect([...document.querySelectorAll('[role="option"]')].map(text)).toEqual(['All', 'web', 'walk_in']);
      click(byText(document.body, '[role="option"]', 'web'));
      await until(() => expect(text(host.querySelector('#ctl-l-home'))).toBe('web'));
      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(bar()).toBeNull());
      const posted = sent.filter(entry => entry.method === 'POST')[0].body.changes[0];
      expect(posted).toEqual({ kind: 'list', key: 'Lead', value: { columns: ['title', 'source'], page_size: 50, sort: '-id', list_tabs: 'source', list_tab: 'web' } });
    });
  });

  describe('collapsible sections in the layout editor', () => {
    it('sets Can collapse and Starts per section, and turning collapse off drops both', async () => {
      const { host, sent } = open('/controls/models?model=Lead&tab=layout');
      await until(() => expect(host.querySelector('.ctl-lsec-fold')).toBeTruthy());
      const starts = () => host.querySelector<HTMLButtonElement>('#ctl-ls-starts-0')!;
      expect(starts().disabled).toBe(true);
      const fold = () => byText(host, '.ctl-lsec-fold [role="switch"]', 'Can collapse');
      click(fold());
      await until(() => expect(starts().disabled).toBe(false));
      click(starts());
      click(byText(document.body, '[role="option"]', 'Closed'));
      await until(() => expect(text(starts())).toBe('Closed'));
      // Turning collapse off drops both options, so it starts open again when turned back on.
      click(fold());
      await until(() => expect(starts().disabled).toBe(true));
      expect(text(starts())).toBe('Open');
      click(fold());
      await until(() => expect(starts().disabled).toBe(false));
      expect(text(starts())).toBe('Open');
      click(starts());
      click(byText(document.body, '[role="option"]', 'Closed when empty'));
      await until(() => expect(text(starts())).toBe('Closed when empty'));
      expect(text(host.querySelector('.ctl-pvsec h3'))).toContain('closed when empty');
      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(bar()).toBeNull());
      const posted = sent.filter(entry => entry.method === 'POST')[0].body.changes[0];
      expect(posted.value[0]).toMatchObject({ title: 'Details', collapsible: true, collapsed: 'empty' });
    });
  });

  describe('order in the layout editor', () => {
    const key = (target: Element, name: string) => target.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
    const grip = (host: Element, selector: string) => host.querySelector<HTMLElement>(`${selector} [data-drag-handle]`)!;

    it('loads a layout saved as a plain list as rows, and saves flow, field and section order as a plain list', async () => {
      const { host, sent } = open('/controls/models?model=Lead&tab=layout');
      await until(() => expect(host.querySelector('.ctl-lsec-fold')).toBeTruthy());
      expect(text(host.querySelector('#ctl-ls-flow-0'))).toBe('Across, then down');
      click(host.querySelector('#ctl-ls-flow-0'));
      click(byText(document.body, '[role="option"]', 'Down each column'));
      await until(() => expect(host.querySelector('.ctl-pvsec .fs-cols')).not.toBeNull());

      // Keyboard: lift notes, move it up past value, drop.
      grip(host, '[data-drag-id="notes"]').focus();
      key(grip(host, '[data-drag-id="notes"]'), ' ');
      key(grip(host, '[data-drag-id="notes"]'), 'ArrowUp');
      key(grip(host, '[data-drag-id="notes"]'), ' ');
      await until(() => expect([...host.querySelectorAll<HTMLElement>('.ctl-lf')].map(item => item.dataset.field)).toEqual(['title', 'source', 'notes', 'value']));
      expect(text(host.querySelector('[data-drag-live="field"]'))).toContain('Notes dropped');

      // A second section, then move it above the first by keyboard.
      click(byText(host, 'button', 'Add section'));
      await until(() => expect(host.querySelectorAll('.ctl-lsec')).toHaveLength(2));
      const second = () => grip(host, '.ctl-lsec[data-drag-id="Section 2"]');
      second().focus();
      key(second(), ' ');
      key(second(), 'ArrowUp');
      key(second(), ' ');
      await until(() => expect([...host.querySelectorAll<HTMLInputElement>('.ctl-lsec-head input')].map(input => input.value)).toEqual(['Section 2', 'Details']));

      // Record pages have no tabs: the parts are listed for the side panel only, with nothing to order.
      expect([...host.querySelectorAll('.ctl-tabrow')].map(text)).toEqual(['Activity', 'Revisions', 'Lines', 'Related']);
      expect(host.querySelector('#ctl-tabs-home')).toBeNull();
      expect(host.querySelector('.ctl-tabrow [data-drag-handle]')).toBeNull();

      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(bar()).toBeNull());
      const posted = sent.filter(entry => entry.method === 'POST')[0].body.changes[0].value;
      expect(Array.isArray(posted)).toBe(true);
      expect(posted.map((section: { title: string }) => section.title)).toEqual(['Section 2', 'Details']);
      expect(posted[1]).toMatchObject({ flow: 'columns', fields: [{ name: 'title', width: 6 }, { name: 'source', width: 6 }, { name: 'notes', width: 12 }, { name: 'value', width: 6 }] });
    });
  });

  describe('the side panel toggles', () => {
    const key = (target: Element, name: string) => target.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
    const grip = (host: Element, selector: string) => host.querySelector<HTMLElement>(`${selector} [data-drag-handle]`)!;
    it('hides a section, a field, a tab and a block in the side panel, keeps the choice when the section is renamed, and saves it', async () => {
      const { host, sent } = open('/controls/models?model=Lead&tab=layout');
      await until(() => expect(host.querySelector('.ctl-lsec-fold')).toBeTruthy());
      const toggle = (label: string) => host.querySelector<HTMLButtonElement>(`button[aria-label="Show ${label} in the side panel"]`)!;
      expect(toggle('section Details').getAttribute('aria-pressed')).toBe('true');
      click(toggle('Value'));
      click(toggle('Activity'));
      click(toggle('Summary strip'));
      await until(() => expect(toggle('Value').getAttribute('aria-pressed')).toBe('false'));
      // Details has no toggle: it shows while anything in it does.
      expect(toggle('Details')).toBeNull();
      click(byText(host, 'button', 'Add section'));
      await until(() => expect(host.querySelectorAll('.ctl-lsec')).toHaveLength(2));
      click(toggle('section Section 2'));
      await until(() => expect(toggle('section Section 2').getAttribute('aria-pressed')).toBe('false'));
      const title = host.querySelectorAll<HTMLInputElement>('.ctl-lsec-head input')[1];
      title.value = 'Internal';
      title.dispatchEvent(new Event('change'));
      await until(() => expect(toggle('section Internal').getAttribute('aria-pressed')).toBe('false'));
      // A section needs a field to save: move notes into it.
      grip(host, '[data-drag-id="notes"]').focus();
      key(grip(host, '[data-drag-id="notes"]'), ' ');
      key(grip(host, '[data-drag-id="notes"]'), 'ArrowDown');
      key(grip(host, '[data-drag-id="notes"]'), ' ');
      await until(() => expect(host.querySelectorAll('.ctl-lsec')[1].querySelector('[data-field="notes"]')).not.toBeNull());
      click(byText(bar()!, 'button', 'Review'));
      await until(() => expect(text(document.querySelector('.modal'))).toContain('Hidden panel blocks: summary'));
      for (const part of ['Hidden panel fields: value', 'Hidden panel tabs: activity', 'Hidden panel sections: Internal'])
        expect(text(document.querySelector('.modal'))).toContain(part);
      click(byText(document.body, '.modal button', 'Cancel'));
      click(byText(bar()!, 'button', 'Save changes'));
      await until(() => expect(bar()).toBeNull());
      const posted = sent.filter(entry => entry.method === 'POST')[0].body.changes[0].value;
      expect(posted.panel).toEqual({ fields: ['value'], tabs: ['activity'], blocks: ['summary'], sections: ['Internal'] });
    });
  });

  describe('Naming', () => {
    it('shows series from the server, the condition error and the next names', async () => {
      const { host } = open('/controls/naming');
      await until(() => expect(text(host.querySelector('.ctl-ser.hit'))).toContain('Matches the test record'));
      expect(text(host.querySelector('.ctl-tryres'))).toContain('INV-2026-0143 by Invoices');
      click(byText(host, '.ctl-ser', /Zero-rated/)!.querySelector('button:last-child'));
      await until(() => expect(document.querySelector<HTMLTextAreaElement>('#ctl-s-when')).toBeTruthy());
      typeInto(document.querySelector<HTMLTextAreaElement>('#ctl-s-when')!, 'totl == 0');
      await until(() => expect(text(document.querySelector('.drawer'))).toContain("totl isn't a field on this model. Did you mean total?"));
      expect(byText<HTMLButtonElement>(document.body, '.drawer button', 'Apply')!.disabled).toBe(true);
    });

    it('refuses a counter below the last issued name and saves one with a reason', async () => {
      const { host, sent } = open('/controls/naming');
      await until(() => expect(byText(host, 'button', 'Set counter')).toBeTruthy());
      click(byText(host, 'button', 'Set counter'));
      await until(() => expect(document.querySelector('#ctl-c-value')).toBeTruthy());
      typeInto(document.querySelector<HTMLInputElement>('#ctl-c-value')!, '100');
      await until(() => expect(text(document.querySelector('.modal'))).toContain('Lower than INV-2026-0142, which already exists.'));
      typeInto(document.querySelector<HTMLInputElement>('#ctl-c-value')!, '500');
      typeInto(document.querySelector<HTMLInputElement>('#ctl-c-note')!, 'Continues from the old system');
      click(byText(document.body, '.modal button', 'Set counter'));
      await until(() => expect(lastToast()).toBe('Counter set. Next name is INV-2026-0501'));
      expect(sent.find(entry => entry.method === 'POST' && entry.url.endsWith('/counters'))!.body)
        .toEqual({ prefix: 'INV-2026-', value: 500, note: 'Continues from the old system' });
    });
  });
});

describe('paging', () => {
  const reply = (body: unknown, status = 200) => ({ status, body, etag: null });
  const running: Array<() => void> = [];
  afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); });

  function open(page: 'users' | 'keys', delaySearch = false) {
    const people = Array.from({ length: 151 }, (_, id) => ({ id: id + 1, username: `person${String(id).padStart(3, '0')}`,
      role: id % 2 ? 'editor' : 'viewer', active: id !== 149, sessions: 0, keys: 0 }));
    let keys = Array.from({ length: 205 }, (_, at) => ({ id: 205 - at, user_id: 1, username: 'person000', role: 'viewer',
      name: `Credential ${String(205 - at).padStart(3, '0')}`, prefix: `evk_${String(205 - at).padStart(8, '0')}`,
      scope: { access: 'read', models: null }, created_at: 1, last_used: null }));
    let finishOld: (() => void) | undefined;
    const state: ControlsState = { instance: { name: 'Acme', host: 'localhost', evlet: '', version: 1, slug: null, managed: false },
      me: { id: 1000, username: 'owner', role: 'admin' }, apps: [], jobs: { failed: 0 },
      roles: ['admin', 'editor', 'viewer'].map(id => ({ id, kind: 'framework', base: null, realm: 'desk', opens_controls: id === 'admin', users: 0, description: '', app: null, declared: false })),
      models: [], scopes: {}, settings: { 'security.two_step_roles': { file: [], value: [] }, 'security.password_min': { file: 15, value: 15 } },
      controls: { allow_ips: [], require_two_step: false }, attention: [], overrides: 0, users: { active: 150, total: 151 },
      audit: [], two_step: false, client: '127.0.0.1', remove_fields: null, instance_fields: true };
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => reply({ user: state.me, csrf: 'token' })],
      ['GET', /\/api\/_controls\/state$/, () => reply(state)],
      ['GET', /\/api\/_controls\/overrides$/, () => reply({ version: 1, problems: [], items: [] })],
      ['GET', /\/api\/_controls\/users(?:\?|$)/, (sent: Sent) => {
        const params = new URL(sent.url, 'http://localhost').searchParams, q = params.get('q') ?? '', role = params.get('role');
        const offset = Number(params.get('offset') ?? 0), limit = 100;
        const matching = people.filter(user => user.username.includes(q) && (!role || user.role === role));
        const active = matching.filter(user => user.active).length;
        const rows = matching.filter(user => !params.has('active') || user.active === (params.get('active') === 'true'));
        const response = reply({ items: rows.slice(offset, offset + limit), total: rows.length, offset, limit,
          counts: { all: matching.length, active, inactive: matching.length - active } });
        if (delaySearch && q === 'person1') return new Promise(resolve => { finishOld = () => resolve(response); });
        return response;
      }],
      ['PATCH', /\/api\/_controls\/users\/\d+$/, (sent: Sent) => {
        Object.assign(people.find(user => user.id === Number(sent.url.split('/').pop()))!, sent.body);
        return reply(null, 204);
      }],
      ['GET', /\/api\/_controls\/keys(?:\?|$)/, (sent: Sent) => {
        const params = new URL(sent.url, 'http://localhost').searchParams, q = params.get('q') ?? '', before = Number(params.get('before') ?? Infinity);
        const matching = keys.filter(key => key.name.includes(q) && (!params.get('user') || key.username === params.get('user')));
        const rows = matching.filter(key => key.id < before), items = rows.slice(0, 100);
        return reply({ items, total: matching.length, next_before: rows.length > 100 ? items.at(-1)!.id : null });
      }],
      ['DELETE', /\/api\/_controls\/keys\/\d+$/, (sent: Sent) => {
        keys = keys.filter(key => key.id !== Number(sent.url.split('/').pop())); return reply({ items: keys.slice(0, 100) });
      }],
      ['POST', /\/api\/_controls\/keys$/, (sent: Sent) => reply({ key: { id: 206, username: sent.body.user }, token: 'evk_once_only' }, 201)],
    ]);
    window.history.replaceState(null, '', '/controls/' + page);
    const router = controlsRouter(), stop = router.start(), host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
    running.push(() => { dispose(); stop(); });
    return { host, sent: stub.sent, people, finishOld: () => finishOld?.() };
  }

  it('pages users, searches beyond the first hundred, edits a late account and ignores stale search results', async () => {
    const { host, sent, finishOld } = open('users', true);
    await until(() => expect(host.querySelectorAll('tbody tr')).toHaveLength(100));
    click(byText(host, 'button', 'Next users'));
    await until(() => expect(byText(host, 'tr', /person150/)).toBeTruthy());
    expect(host.querySelectorAll('tbody tr')).toHaveLength(51);
    const input = host.querySelector<HTMLInputElement>('[aria-label="Search users"]')!;
    typeInto(input, 'person1');
    await until(() => expect(sent.some(request => new URL(request.url, 'http://localhost').searchParams.get('q') === 'person1')).toBe(true));
    typeInto(input, 'person150');
    await until(() => expect(text(host.querySelector('.ctl-tfoot'))).toContain('1–1 of 1'));
    finishOld();
    await Promise.resolve();
    expect(host.querySelectorAll('tbody tr')).toHaveLength(1);
    click(byText(host, 'tr', /person150/));
    await until(() => expect(document.querySelector('#ctl-u-role')).toBeTruthy());
    choose(document.querySelector<HTMLElement>('#ctl-u-role')!, 'editor');
    click(byText(document.body, '.drawer button', 'Save user'));
    await until(() => expect(sent.some(request => request.method === 'PATCH' && request.url.endsWith('/users/151') && request.body.role === 'editor')).toBe(true));
    await until(() => expect(text(byText(host, 'tr', /person150/))).toContain('editor'));
    typeInto(input, 'person14');
    await until(() => expect(text(host.querySelector('.ctl-tfoot'))).toContain('1–10 of 10'));
    click(byText(host, '[role="tab"]', /^Inactive/));
    await until(() => expect(host.querySelectorAll('tbody tr')).toHaveLength(1));
    expect(text(host.querySelector('tbody'))).toContain('person149');
  });

  it('pages all keys in both directions and searches and revokes the oldest', async () => {
    const { host, sent } = open('keys');
    await until(() => expect(host.querySelectorAll('tbody tr')).toHaveLength(100));
    click(byText(host, 'button', 'Older keys'));
    await until(() => expect(byText(host, 'tr', /Credential 006/)).toBeTruthy());
    click(byText(host, 'button', 'Older keys'));
    await until(() => expect(byText(host, 'tr', /Credential 001/)).toBeTruthy());
    expect(host.querySelectorAll('tbody tr')).toHaveLength(5);
    click(byText(host, 'button', 'Newer keys'));
    await until(() => expect(byText(host, 'tr', /Credential 105/)).toBeTruthy());
    click(byText(host, 'button', 'Newer keys'));
    await until(() => expect(byText(host, 'tr', /Credential 205/)).toBeTruthy());
    typeInto(host.querySelector<HTMLInputElement>('[aria-label="Search API keys"]')!, 'Credential 001');
    await until(() => expect(text(host.querySelector('.ctl-tfoot'))).toContain('1 of 1 keys'));
    click(byText(byText(host, 'tr', /Credential 001/)!, 'button', 'Revoke'));
    await until(() => expect(document.querySelector('.modal')).toBeTruthy());
    click(byText(document.body, '.modal button', 'Revoke key'));
    await until(() => expect(text(host.querySelector('.ctl-tfoot'))).toContain('0 of 0 keys'));
    expect(sent.some(request => request.method === 'DELETE' && request.url.endsWith('/keys/1'))).toBe(true);
  });

  it('searches and pages key owners without loading all users into the picker', async () => {
    const { host, sent } = open('keys');
    await until(() => expect(byText(host, 'button', 'Create key')).toBeTruthy());
    click(byText(host, 'button', 'Create key'));
    const owner = () => document.querySelector<HTMLElement>('#ctl-k-user')!;
    await until(() => expect(choiceValues(owner())).toHaveLength(100));
    click(byText(document.body, '.modal button', 'Next users'));
    await until(() => expect(choiceValues(owner())).toContain('person150'));
    expect(choiceValues(owner())).toHaveLength(50);
    typeInto(document.querySelector<HTMLInputElement>('#ctl-k-user-search')!, 'person150');
    await until(() => expect(choiceValues(owner())).toEqual(['person150']));
    typeInto(document.querySelector<HTMLInputElement>('#ctl-k-name')!, 'Last account key');
    click(byText(document.body, '.modal button', 'Create key'));
    await until(() => expect(sent.some(request => request.method === 'POST' && request.url.endsWith('/keys') && request.body.user === 'person150')).toBe(true));
    await until(() => expect(text(document.querySelector('.modal'))).toContain('evk_once_only'));
  });
});
