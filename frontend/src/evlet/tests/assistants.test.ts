// Controls MCP & AI, the personal AI assistants page and the consent page, against a stub of their routes.
import { afterEach, describe, expect, it } from 'vitest';
import { mount } from '../dom';
import { Controls, controlsRouter } from '../controls/app';
import { ControlsClient } from '../controls/client';
import { MyAIClient, MyAIPage } from '../settings/ai';
import { ConsentClient, ConsentPage } from '../settings/consent';
import { server, type Sent } from './server';
import { byText, click, lastToast, stopAll, text, until } from './screens-helpers';

const roles = ['admin', 'editor', 'viewer'].map(id => ({ id, kind: 'framework', base: null, realm: 'desk', opens_controls: id === 'admin', description: '', users: 1, app: null, declared: true }));
const state = () => ({
  instance: { name: 'Acme', host: 'erp.acme.com', evlet: '', version: 1 }, me: { id: 1, username: 'owner', role: 'admin' }, apps: [], roles,
  models: [{ name: 'Customer', label: 'Customer', app: 'crm', scopes: [null], fields: [] }, { name: 'Invoice', label: 'Invoice', app: 'billing', scopes: [null], fields: [] }],
  scopes: { '': 'All records' }, settings: {}, controls: { allow_ips: [], require_two_step: false }, attention: [], overrides: 0,
  users: { active: 2, total: 2 }, audit: [], two_step: false, links: false, client: '127.0.0.1',
});
const setting = (key: string, file: unknown) => ({ kind: 'setting', key, file, value: null, changed_by: null, changed_at: null });
const overrides = { version: 1, problems: [], items: [setting('mcp.enabled', true), setting('mcp.allow_writes', false), setting('mcp.rate', 60),
  setting('mcp.disabled_tools', []), setting('mcp.hidden_models', [])] };
const mcp = (clients = [{ id: 7, client_name: 'Claude', username: 'rahul', role: 'editor', created_at: 1790000000, last_used: 1790000600, calls: 57 }]) =>
  ({ address: 'https://erp.acme.com/_/mcp', clients, totals: { reads: 241, writes: 0, denied: 7 } });
const reply = (body: unknown, status = 200) => ({ status, body, etag: null });
const running: Array<() => void> = [];
afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); });

function open(routes: any[] = []) {
  window.history.replaceState(null, '', '/controls/mcp');
  const stub = server([
    ['GET', /\/api\/auth\/session$/, () => reply({ user: { id: 1, username: 'owner', role: 'admin' }, csrf: 'token' })],
    ['GET', /\/api\/_controls\/state$/, () => reply(state())],
    ['GET', /\/api\/_controls\/overrides$/, () => reply(overrides)],
    ['GET', /\/api\/_controls\/mcp$/, () => reply(mcp())],
    ...routes,
  ] as any);
  const router = controlsRouter();
  const stop = router.start();
  const host = document.createElement('div');
  document.body.append(host);
  const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
  running.push(() => { dispose(); stop(); });
  return { host, sent: stub.sent };
}

describe('Controls MCP & AI', () => {
  it('shows totals and clients, confirms before allowing writes, and signs a client out', async () => {
    const { host, sent } = open([['DELETE', /\/api\/_controls\/mcp\/7$/, () => reply(mcp([]))]]);
    await until(() => expect(text(host)).toContain('57 calls'));
    expect(text(host)).toContain('248tool calls');
    expect(text(host)).toContain('Denied by permissions7');
    expect(text(host)).toContain('https://erp.acme.com/_/mcp');
    expect(text(byText(host, 'tr', /create_record/))).toContain('Writes off');
    click(host.querySelector('[aria-label="Allow writes"]'));
    await until(() => expect(text(document.querySelector('.modal'))).toContain('Claude asks the user before each change, but other clients may not.'));
    click(byText(document.body, '.modal button', 'Allow writes'));
    await until(() => expect(text(host)).toContain('1 unsaved change'));
    expect(text(byText(host, 'tr', /create_record/))).not.toContain('Writes off');
    click(host.querySelector('[aria-label="Show Customer"]'));
    await until(() => expect(text(host)).toContain('2 unsaved changes'));
    click(byText(host, '.ctl-row-btn button', 'Sign out'));
    await until(() => expect(text(document.querySelector('.modal'))).toContain("rahul's Claude loses access straight away."));
    click(byText(document.body, '.modal button', 'Sign out'));
    await until(() => expect(text(host)).toContain('No clients connected.'));
    expect(lastToast()).toBe('Client signed out');
    expect(sent.some(item => item.method === 'DELETE' && /mcp\/7$/.test(item.url))).toBe(true);
  });
});

function openAt(path: string, routes: any[]) {
  window.history.replaceState(null, '', path);
  const stub = server([
    ['GET', /\/api\/auth\/session$/, () => reply({ user: { id: 1, username: 'owner', role: 'admin' }, csrf: 'token' })],
    ['GET', /\/api\/_controls\/state$/, () => reply(state())],
    ['GET', /\/api\/_controls\/overrides$/, () => reply({ ...overrides, items: [...overrides.items, setting('eva.enabled', false), setting('eva.model', ''), setting('eva.choose_model', false),
      setting('eva.disabled_tools', []), setting('eva.confirm', { create: 'never', update: 'never', confirm: 'ask', action: 'ask' }),
      setting('eva.instance_limit', { amount: null, unit: 'aed', period: 'month' }), setting('eva.user_limit', { amount: null, unit: 'aed', period: 'week' }),
      setting('eva.task_reserve', 10), setting('eva.max_steps', 12), setting('eva.max_tools', 30), setting('eva.max_seconds', 120), setting('eva.rates', {})] })],
    ...routes,
  ] as any);
  const router = controlsRouter();
  const stop = router.start();
  const host = document.createElement('div');
  document.body.append(host);
  const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
  running.push(() => { dispose(); stop(); });
  return { host, sent: stub.sent };
}

describe('Controls AI', () => {
  it('says when config.py keeps Eva off, and nothing else applies', async () => {
    const { host } = openAt('/controls/eva', [['GET', /\/api\/_controls\/eva$/, () => reply({ configured: false, active_users: 4, allowed_users: 0, jobs: true, settings: {} })]]);
    await until(() => expect(text(host)).toContain("Turned off in the application's configuration."));
    expect(host.querySelector('[aria-label="Eva"]')).toBeNull();
    expect(text(byText(host, '.ctl-rlabel', 'AI & integrations'))).toBe('AI & integrations');
    // Eva, MCP and Usage are tabs of one section.
    expect([...host.querySelectorAll('.ctl-pagetabs button')].map(text)).toEqual(['Eva', 'MCP', 'Usage']);
  });

  it('turns Eva on and asks before confirming documents, as drafts behind the change bar', async () => {
    const { host } = openAt('/controls/eva', [['GET', /\/api\/_controls\/eva$/, () => reply({ configured: true, active_users: 4, allowed_users: 2, jobs: true, settings: {},
      provider: 'OpenAI', models: ['Standard'], connector: { saved: false, status: null }, tools: [{ name: 'list_records', kind: 'read' }, { name: 'delete_record', kind: 'destructive' }] })]]);
    await until(() => expect(text(host)).toContain('Now: 2 of 4 active users.'));
    expect(text(host)).toContain('No key yet');
    click(host.querySelector('[aria-label="Eva"]'));
    await until(() => expect(text(host)).toContain('1 unsaved change'));
    const select = host.querySelector<HTMLSelectElement>('[aria-label="Eva: Change a record"]')!;
    select.value = 'ask';
    select.dispatchEvent(new Event('change'));
    await until(() => expect(text(host)).toContain('2 unsaved changes'));
  });

  it('shows usage by person without conversation titles', async () => {
    const usage = { period: 'month', from: '01-11-2026', to: '30-11-2026', note: 'Costs are estimates from your rates.', limit: { amount: '1500.00', unit: 'aed', period: 'month' },
      totals: { cost: '1128.40', input_tokens: 14900000, cached_tokens: 6200000, output_tokens: 3500000, reasoning_tokens: 0, tokens: 18400000, requests: 2316, runs: 641, tool_calls: 9842, denied: 207 },
      days: [{ day: '01-11-2026', chats: '40.10', tasks: '3.00' }, { day: '02-11-2026', chats: '22.00', tasks: '0.00' }],
      people: [{ user_id: 2, username: 'sara', requests: 914, input_tokens: 6210400, output_tokens: 1402900, cost: '462.15', allowance: { limit: '25.00', unit: 'aed', period: 'week', used: '6.80', exhausted: false } }],
      conversations: [{ id: 1207, task: false, username: 'sara', messages: 58, tokens: 1204600, cost: '71.90' }] };
    const { host } = openAt('/controls/usage', [['GET', /\/api\/_controls\/eva\/usage/, () => reply(usage)]]);
    await until(() => expect(text(host)).toContain('AED 1128.40'));
    expect(text(host)).toContain('75%');
    expect(text(byText(host, 'tr', /sara/))).toContain('462.15');
    expect(text(byText(host, 'tr', /Conversation 1207/))).toContain('71.90');
    expect(host.querySelectorAll('.eva-chart rect.bar').length).toBe(3);
  });

  it('lists tool calls from every origin and opens one for its redacted inputs', async () => {
    const call = { id: 9, at: 1793600000, username: 'sara', origin: 'mcp', client: 'Claude', run_id: null, tool: 'update_record', model: 'customer', record_id: 58,
      kind: 'write', outcome: 'ok', duration_ms: 22, error: null, inputs: { model: 'customer', id: 58, values: ['name'] } };
    const { host, sent } = openAt('/controls/log', [['GET', /\/api\/_controls\/tools/, () => reply({ items: [call], next: null })]]);
    await until(() => expect(text(host)).toContain('MCP · Claude'));
    click(byText(host, 'tr', /update_record/));
    await until(() => expect(text(host)).toContain('{"model":"customer","id":58,"values":["name"]}'));
    const origin = host.querySelector<HTMLSelectElement>('[aria-label="Through"]')!;
    origin.value = 'eva';
    origin.dispatchEvent(new Event('change'));
    await until(() => expect(sent.some(item => /tools\?origin=eva/.test(item.url))).toBe(true));
  });
});

const mine = (writes: boolean, clients = [{ id: 3, client_name: 'Claude', created_at: 1790000000, last_used: null, calls: 0, allow_changes: false, apps: null }]) => ({
  enabled: true, writes, address: 'https://erp.acme.com/_/mcp', clients, apps: ['crm', 'billing'], chosen: null,
  requests: [{ at: 1790000600, client_name: 'Claude', tool: 'list_records', model: 'customer', kind: 'read', outcome: 'denied' }],
});

describe('Personal AI assistants', () => {
  it('shows the connect steps, the writes-off state, my requests, and saves apps and disconnects', async () => {
    const stub = server([
      ['GET', /\/api\/_settings\/me\/ai$/, () => reply(mine(false))],
      ['PATCH', /\/api\/_settings\/me\/ai$/, (request: Sent) => reply({ ...mine(false), chosen: request.body.apps })],
      ['DELETE', /\/api\/_settings\/me\/ai\/3$/, () => reply(mine(false, []))],
    ] as any);
    const host = document.createElement('div');
    document.body.append(host);
    running.push(mount(host, () => MyAIPage({ api: new MyAIClient({ fetch: stub.fetch }) })));
    await until(() => expect(text(host)).toContain('Your admin has turned off changes'));
    expect(text(host)).toContain('Add custom connector');
    expect(text(host)).toContain('https://erp.acme.com/_/mcp');
    expect(host.querySelector<HTMLButtonElement>('[aria-label="Can make changes"]')!.disabled).toBe(true);
    expect(text(byText(host, 'tr', /list_records/))).toContain('Not allowed');
    click(host.querySelector('[aria-label="billing"]'));
    await until(() => expect(stub.sent.find(item => item.method === 'PATCH')?.body).toEqual({ apps: ['crm'] }));
    click(byText(host, 'button', 'Disconnect'));
    await until(() => expect(text(document.querySelector('.modal'))).toContain('It loses access straight away.'));
    click(byText(document.body, '.modal button', 'Disconnect'));
    await until(() => expect(text(host)).toContain('Follow the steps above to connect one.'));
  });

  it('lets a person allow changes when the workspace does', async () => {
    const stub = server([
      ['GET', /\/api\/_settings\/me\/ai$/, () => reply(mine(true))],
      ['PATCH', /\/api\/_settings\/me\/ai\/3$/, (request: Sent) => reply(mine(true, [{ ...mine(true).clients[0], allow_changes: request.body.allow_changes }]))],
    ] as any);
    const host = document.createElement('div');
    document.body.append(host);
    running.push(mount(host, () => MyAIPage({ api: new MyAIClient({ fetch: stub.fetch }) })));
    await until(() => expect(text(host)).toContain('Assistants can make changes if you allow it below.'));
    click(host.querySelector('[aria-label="Can make changes"]'));
    await until(() => expect(lastToast()).toBe('Changes allowed'));
    expect(stub.sent.find(item => item.method === 'PATCH')!.body).toEqual({ allow_changes: true });
  });
});

describe('Consent page', () => {
  const place = (search: string) => {
    const visited: string[] = [];
    return { visited, location: { pathname: '/_/oauth/authorize', search, assign: (url: string) => { visited.push(url); } } };
  };

  it('sends a signed-out person to sign in and back', async () => {
    const stub = server([['GET', /\/api\/auth\/session$/, () => reply({ user: null })]] as any);
    const { visited, location } = place('?client_id=mcp_1&state=x');
    running.push(mount(document.body.appendChild(document.createElement('div')), () => ConsentPage({ api: new ConsentClient({ fetch: stub.fetch }), location })));
    await until(() => expect(visited).toEqual(['/login?next=' + encodeURIComponent('/_/oauth/authorize?client_id=mcp_1&state=x')]));
  });

  it('shows the client, posts the answer with the choice and follows the redirect', async () => {
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => reply({ user: { id: 2, username: 'rahul', role: 'editor' }, csrf: 'token' })],
      ['GET', /\/api\/_oauth\/authorize\?client_id=mcp_1/, () => reply({ client: 'Claude', returns_to: 'claude.ai', user: 'rahul', writes: true })],
      ['POST', /\/api\/_oauth\/authorize$/, () => reply({ redirect: 'https://claude.ai/api/mcp/auth_callback?code=abc&state=x' })],
    ] as any);
    const { visited, location } = place('?client_id=mcp_1&state=x');
    const host = document.body.appendChild(document.createElement('div'));
    running.push(mount(host, () => ConsentPage({ api: new ConsentClient({ fetch: stub.fetch }), location })));
    await until(() => expect(text(host)).toContain('Connect Claude?'));
    expect(text(host)).toContain('claude.ai');
    click(byText(host, '.sw-wrap', 'Let it make changes too'));
    click(byText(host, 'button', 'Allow'));
    await until(() => expect(visited).toEqual(['https://claude.ai/api/mcp/auth_callback?code=abc&state=x']));
    const posted = stub.sent.find(item => item.method === 'POST')!;
    expect(posted.body).toEqual({ query: 'client_id=mcp_1&state=x', approve: true, allow_changes: true });
    expect(posted.headers['x-csrf-token']).toBe('token');
  });

  it('shows a request problem instead of redirecting', async () => {
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => reply({ user: { id: 2, username: 'rahul', role: 'editor' }, csrf: 'token' })],
      ['GET', /\/api\/_oauth\/authorize/, () => reply({ error: "The assistant asked to return to an address it didn't register." }, 400)],
    ] as any);
    const { visited, location } = place('?client_id=mcp_1&redirect_uri=https://evil.test');
    const host = document.body.appendChild(document.createElement('div'));
    running.push(mount(host, () => ConsentPage({ api: new ConsentClient({ fetch: stub.fetch }), location })));
    await until(() => expect(text(host)).toContain("Can't connect"));
    expect(text(host)).toContain("address it didn't register");
    expect(visited).toEqual([]);
  });
});
