// The app shell: top bar, sidebar and its sections, the Workspace switcher, the phone drawer, the account menu,
// the command palette, recent records, the notification centre, toasts and the install offer.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { InboxButton } from '../app/inbox';
import { Prefs } from '../app/prefs';
import { RecentsButton } from '../app/recents';
import { badgeText, workspaceNav } from '../app/workspaces';
import type { AppContext } from '../app/context';
import type { ScreenModel } from '../app/meta';
import { setRegion } from '../model/format';
import type { AppSchema, WorkspaceSchema } from '../model/schema';
import { Icon } from '../ui/base';
import { closeDialogs, toast } from '../ui/layers';
import { tipText } from '../ui/tooltip';
import { adminRoutes, byText, click, invoice, lastToast, press, recorded, requests, screen, start, stopAll, text, typeInto, until, type Route } from './screens-helpers';
import { copy, id, type Sent } from './server';
import { cleanup, render } from './ui-helpers';
import { emptyList, media, restoreMedia, sharedApp } from './app-helpers';

afterEach(() => { stopAll(); cleanup(); restoreMedia(); });

const firstList: Route = ['GET', /\/api\/customer\?/, screen.customers_page1];

describe('the shell around a list', () => {
  const app = sharedApp(() => [...adminRoutes(), firstList], '/app/customer', host => expect(host.querySelector('.sidebar .nav-item.active')).not.toBeNull());

  it('groups the models in the sidebar, marks the current one and has no New button in the top bar', () => {
    const { host } = app;
    // Models without an app in their resource id form one workspace, with the earlier groups as its sections.
    const groups = [...host.querySelectorAll('.nav-sec')].map(group => [text(group.querySelector('.nav-sec-h .lbl')), [...group.querySelectorAll('.nav-item .lbl')].map(text)]);
    expect(groups).toEqual([['Documents', ['Orders']], ['Records', ['Customers', 'Products', 'Contacts', 'Quotes']]]);
    expect(text(host.querySelector('.nav-item.active'))).toBe('Customers');
    expect(host.querySelector('.nav-item.active')!.getAttribute('aria-current')).toBe('page');
    // The Library is a development link outside the router.
    expect(byText(host, '.side-bottom a', 'Library')!.getAttribute('rel')).toBe('external');
    expect(byText(host, '.topbar button', 'New')).toBeNull();
    expect(host.querySelector('.topbar .btn.primary')).toBeNull();
  });

  it('puts the brand at the left of the top bar and the Workspace switcher at the head of the sidebar', () => {
    const { host } = app;
    const left = host.querySelector<HTMLElement>('.topbar > .top-left')!;
    // Left to right: the menu button (narrow windows), the brand, then the actions.
    expect(left.previousElementSibling!.classList.contains('nav-menu-btn')).toBe(true);
    expect(left.nextElementSibling!.classList.contains('top-actions')).toBe(true);
    expect([...left.children].map(child => child.className)).toEqual(['brand']);
    // The lockup for light and dark themes, and the mark for the collapsed sidebar.
    expect([...left.querySelectorAll<HTMLImageElement>('.brand img')].map(img => [img.className, img.getAttribute('src'), img.alt])).toEqual([
      ['ev-lockup-light', '/assets/evlet-logo-primary.svg', 'Evlet'], ['ev-lockup-dark', '/assets/evlet-logo-white.svg', 'Evlet'], ['ev-logo', '/assets/evlet-icon-blue.svg', 'Evlet']]);
    // The sidebar's head: the same brand (shown only in the drawer), then the switcher; its body starts with the navigation.
    const sidebar = host.querySelector('.sidebar')!, head = sidebar.querySelector('.side-head')!;
    expect(sidebar.firstElementChild).toBe(head);
    expect([...head.children].map(child => child.className)).toEqual(['brand', 'app-switch']);
    expect(head.querySelector('.brand')!.innerHTML).toBe(left.querySelector('.brand')!.innerHTML);
    expect(sidebar.querySelector('.side-body .brand, .side-body img, .side-body .app-switch')).toBeNull();
    expect(sidebar.querySelector('.side-body')!.firstElementChild!.classList.contains('nav')).toBe(true);
    expect(host.querySelectorAll('.app-switch')).toHaveLength(1);
    expect(host.querySelector('.appbar, .side-app, .sidebar .ws')).toBeNull();
  });

  it('names the workspace on the switcher, with the up-down chevrons, and lists it in its menu', () => {
    const { host } = app;
    const appSwitch = host.querySelector<HTMLElement>('.side-head .app-switch')!;
    const name = text(appSwitch.querySelector('.as-text b'));
    expect(name).not.toBe('');
    expect(appSwitch.querySelector('.as-text small')).toBeNull();
    expect(appSwitch.querySelector('.as-chev')!.innerHTML).toBe(host.querySelector('.me-chev')!.innerHTML);
    expect(appSwitch.getAttribute('aria-label')).toBe(`Workspace: ${name}`);
    click(appSwitch);
    const pop = document.querySelector('.pop.ws-pop')!;
    expect(pop.getAttribute('role')).toBe('menu');
    expect(pop.getAttribute('aria-label')).toBe('Workspace');
    expect([...pop.querySelectorAll('.ws-item')].map(text)).toEqual([name]);
    expect(pop.querySelector('.ws-item.on')!.getAttribute('aria-checked')).toBe('true');
  });

  it('collapses and expands from the edge button and with [, keeping the brand mark and the switcher', () => {
    const { host } = app;
    const shell = host.querySelector('.app')!, edge = host.querySelector<HTMLButtonElement>('.side-edge')!;
    const appSwitch = host.querySelector('.side-head .app-switch');
    expect(edge.getAttribute('aria-expanded')).toBe('true');
    click(edge);
    expect(shell.classList.contains('collapsed')).toBe(true);
    expect(edge.getAttribute('aria-label')).toBe('Expand sidebar');
    expect(host.querySelector('.topbar > .top-left .brand .ev-logo')).not.toBeNull();
    expect(host.querySelector('.sidebar > .side-head .app-switch')).toBe(appSwitch);
    click(edge);
    expect(shell.classList.contains('collapsed')).toBe(false);
    press(document.body, '[');
    expect(shell.classList.contains('collapsed')).toBe(true);
    press(document.body, '[');
    expect(shell.classList.contains('collapsed')).toBe(false);
  });

  it('collapses and expands from anywhere on the sidebar\'s border line, which stays out of the keyboard order', () => {
    const { host } = app;
    const shell = host.querySelector('.app')!, line = host.querySelector<HTMLElement>('.side-line')!;
    expect(line.getAttribute('aria-hidden')).toBe('true');
    expect(line.title).toBe('Collapse sidebar');
    click(line);
    expect(shell.classList.contains('collapsed')).toBe(true);
    expect(line.title).toBe('Expand sidebar');
    click(line);
    expect(shell.classList.contains('collapsed')).toBe(false);
  });

  it('without the person\'s settings (an older server) follows the device and shows no theme button or top-bar avatar', () => {
    const { host } = app;
    expect(host.querySelector('.side-foot .theme-btn')).toBeNull();
    expect(host.querySelector('.topbar .avatar')).toBeNull();
  });
});

describe('the shell on narrow windows', () => {
  it('opens the sidebar as a drawer from the menu button and closes it with Esc, the scrim or a page', async () => {
    media(query => query.includes('max-width: 1220px'));
    const { host } = start([...adminRoutes()], '/app/customer', { storage: localStorage });
    await until(() => expect(host.querySelector('.app')).not.toBeNull());
    const shell = host.querySelector('.app')!, button = host.querySelector<HTMLButtonElement>('.topbar > .nav-menu-btn button')!;
    expect(button.getAttribute('aria-label')).toBe('Menu');
    expect(button.getAttribute('aria-controls')).toBe('ev-sidebar');
    expect(button.getAttribute('aria-expanded')).toBe('false');
    // The menu icon (three lines), not the side panel icon of the record's drawer button.
    expect(button.innerHTML).toBe(Icon('menu', { size: 'sm' }).outerHTML);
    click(button);
    expect(shell.classList.contains('mobile-open')).toBe(true);
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect([...host.querySelector('.sidebar .side-head')!.children].map(child => child.className)).toEqual(['brand', 'app-switch']);
    expect(host.querySelector('.sidebar .side-body .nav .nav-item')).not.toBeNull();
    press(document.body, 'Escape');
    expect(shell.classList.contains('mobile-open')).toBe(false);
    click(button);
    click(host.querySelector('.ev-side-scrim'));
    expect(shell.classList.contains('mobile-open')).toBe(false);
    click(button);
    click(byText(host, '.nav-item', 'Docs'));
    await until(() => expect(shell.classList.contains('mobile-open')).toBe(false));
    // [ opens the drawer too; the collapsed rail is for wide windows only.
    press(document.body, '[');
    expect(shell.classList.contains('mobile-open')).toBe(true);
    expect(shell.classList.contains('collapsed')).toBe(false);
  });
});

describe('the account menu and the keyboard sheet', () => {
  it('signs out from the account menu', async () => {
    let signedOut = false;
    const { host, sent } = start([
      ['GET', /\/api\/auth\/session$/, () => signedOut ? recorded.session_anonymous : recorded.session],
      ['GET', /\/api\/schema$/, screen.schema],
      ['POST', /\/api\/auth\/logout$/, () => { signedOut = true; return recorded.logout; }],
    ]);
    await until(() => expect(host.querySelector('.me')).not.toBeNull());
    click(host.querySelector('.me'));
    click(byText(document.body, '.pop [role="menuitem"]', 'Sign out'));
    await until(() => expect(text(host.querySelector('h1'))).toBe('Welcome back'));
    expect(requests(sent, 'POST', /logout$/)).toHaveLength(1);
    expect(location.pathname).toBe('/login');
  });

  it('shows the keyboard shortcuts with ? over a page that is not available', async () => {
    const { host } = start(adminRoutes(), '/app/order_lines');
    await until(() => expect(text(host.querySelector('.empty h3'))).toBe('This page is not available'));
    press(document.body, '?');
    expect(text(document.querySelector('.modal h2'))).toBe('Keyboard shortcuts');
    expect(text(document.querySelector('.ev-keys'))).toContain('Search and commands');
    expect(lastToast()).toBe('');
  });
});

describe('Docs turned off by the instance', () => {
  // A domain instance answers application.docs: null in its session.
  const off = () => { const session = copy(recorded.session); (session.body as any).application.docs = null; return session; };
  const routes = (): Route[] => [['GET', /\/api\/auth\/session$/, off()], ['GET', /\/api\/schema$/, screen.schema], firstList];

  it('offers no Docs link or shortcut, and the Docs address is not available', async () => {
    const { host, router } = start(routes(), '/');
    await until(() => expect(location.pathname).toBe('/app/customer'));
    await until(() => expect(host.querySelector('.sidebar')).not.toBeNull());
    expect(byText(host, '.nav-item', 'Docs')).toBeFalsy();
    press(document.body, 'g');
    press(document.body, 'd');
    expect(location.pathname).toBe('/app/customer');
    press(document.body, '?');
    expect(text(document.querySelector('.ev-keys'))).not.toContain('Go to Docs');
    closeDialogs();
    await router.go('docs', {});
    await until(() => expect(text(host.querySelector('.empty h3'))).toBe('This page is not available'));
    expect(byText(host, '.empty button', 'Open Docs')).toBeFalsy();
    click(byText(host, '.empty button', 'Open Customers'));
    await until(() => expect(location.pathname).toBe('/app/customer'));
  });

  it.each(['/demo/projects', '/login'])('opens the first list from %s', async path => {
    start(routes(), path);
    await until(() => expect(location.pathname).toBe('/app/customer'));
  });

  it('keeps Docs when an older server sends no docs field', async () => {
    const session = copy(recorded.session);
    delete (session.body as any).application.docs;
    const { host } = start([['GET', /\/api\/auth\/session$/, session], ['GET', /\/api\/schema$/, screen.schema], firstList], '/');
    await until(() => expect(byText(host, '.nav-item', 'Docs')).toBeTruthy());
  });
});

describe('the sidebar\'s sections, parents and Home', () => {
  const links = { list: (model: string, query: Record<string, string> = {}) => `/app/${model}${Object.keys(query).length ? `?${new URLSearchParams(query)}` : ''}`, report: (name: string) => `/reports/${name}` };
  const build = { key: 'build', label: 'Build' }, account = { key: 'account', label: 'Account' };
  function schema(): any {
    const value = copy(invoice.schema);
    value.body.workspaces = [
      { key: 'billing', label: 'Billing', icon: 'receipt', app: 'app', source: 'declared', home: { key: 'home', kind: 'home', label: 'Home', icon: null },
        groups: [
          { key: 'invoicing', label: 'Invoicing', icon: 'file-text', color: 'teal', section: build, link: false, items: [
            { key: 'model:invoice', kind: 'model', label: 'Invoices', model: 'invoice', view: 'list', filters: null, icon: 'receipt', badge: false },
            { key: 'model:invoice:issued', kind: 'model', label: 'Issued', model: 'invoice', view: 'list', filters: [['docstate', 'eq', 'issued']], icon: null, badge: true },
            { key: 'model:invoice:board', kind: 'model', label: 'Board', model: 'invoice', view: 'board', filters: null, icon: null, badge: true },
          ] },
          { key: 'model_customer', label: 'Customers', icon: 'users', color: 'amber', section: build, link: true, items: [
            { key: 'model:customer', kind: 'model', label: 'Customers', model: 'customer', view: 'list', filters: null, icon: 'users', badge: false },
          ] },
          { key: 'url_docs', label: 'Docs', icon: 'file-text', color: 'blue', section: account, link: true, items: [
            { key: 'url:docs', kind: 'url', label: 'Docs', url: 'https://docs.example.com', icon: 'file-text', new_tab: true },
          ] },
          { key: 'more', label: 'More', icon: null, color: null, section: account, link: false, items: [
            { key: 'url:reports', kind: 'url', label: 'All reports', url: '/reports', icon: null, new_tab: true },
            { key: 'url:here', kind: 'url', label: 'Same tab', url: '/reports?x=1', icon: null, new_tab: false },
          ] },
        ] },
    ] satisfies WorkspaceSchema[];
    return value;
  }
  const BADGES = { 'model:invoice:issued': { count: 150, more: true, partial: false }, 'model:invoice:board': { count: 7, more: false, partial: true } };
  const routes = (value = schema()): Route[] => [
    ['GET', /\/api\/auth\/session$/, invoice.session], ['GET', /\/api\/schema$/, value],
    ['GET', /\/api\/invoice\?/, invoice.invoices], ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
    ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status], ['GET', /\/api\/invoice\/list_tabs/, invoice.invoice_list_tabs],
    firstList, ['GET', /\/api\/_nav\/badges\?workspace=billing$/, { status: 200, etag: null, body: { badges: BADGES } }],
  ];

  it('maps sections, parent colours and links, item icons, new-tab items and Home', () => {
    const [billing] = workspaceNav(schema().body as AppSchema, links).workspaces;
    expect(billing.home).toMatchObject({ key: 'home', label: 'Home', icon: 'house', href: '/' });
    expect(billing.sections.map(entry => [entry.key, entry.title?.label ?? null, entry.tint, entry.link])).toEqual([
      ['invoicing', 'Build', 'teal', false], ['model_customer', 'Build', 'amber', true], ['url_docs', 'Account', 'blue', true], ['more', 'Account', billing.sections[3].tint, false]]);
    // A parent without a colour takes a stable one from its key.
    expect(billing.sections[3].tint).toMatch(/^(blue|green|amber|rose|violet|teal|slate)$/);
    // An item's own icon replaces its kind's; badges and new tabs come from the schema.
    expect(billing.sections[0].items.map(item => [item.icon, item.badge ?? false])).toEqual([['receipt', false], ['list', true], ['square-kanban', true]]);
    expect(billing.sections[3].items.map(item => item.external)).toEqual([true, false]);
  });

  it.each([[undefined, null], [{ count: 0, more: false, partial: true }, null], [{ count: 7, more: false, partial: true }, '7'],
    [{ count: 99, more: false, partial: false }, '99'], [{ count: 100, more: true, partial: false }, '99+']])('reads the badge %j as %s', (badge, wanted) => {
    expect(badgeText(badge)).toBe(wanted);
  });

  describe('drawn', () => {
    const app = sharedApp(routes, '/app/invoice', host => expect(host.querySelectorAll('.nav-badge')).toHaveLength(2));

    it('puts Home under the switcher, then bold section titles, parent tiles in their colour and parent links', () => {
      const { host } = app;
      const nav = host.querySelector('.sidebar .nav')!, home = nav.firstElementChild as HTMLElement;
      expect(home.matches('a.nav-item.nav-home')).toBe(true);
      expect(text(home)).toBe('Home');
      expect(home.getAttribute('href')).toBe('/');
      expect(home.querySelector('.nav-tile')!.innerHTML).toBe(Icon('house', { size: 'sm' }).outerHTML);
      expect([...nav.querySelectorAll('.nav-title')].map(text)).toEqual(['Build', 'Account']);
      expect(nav.querySelector('.nav-title button')).toBeNull();
      // A parent's tile takes its colour, its children the same tint, and a parent shows no count.
      const invoicing = byText(host, '.nav-sec', /^Invoicing/)!;
      expect(invoicing.querySelector('.nav-sec-h .nav-tile')!.classList.contains('b-teal')).toBe(true);
      expect(invoicing.style.getPropertyValue('--nav-tint')).toBe('var(--t-teal)');
      expect(invoicing.querySelector('.nav-sec-h .count, .nav-sec-h .nav-badge')).toBeNull();
      // A parent link opens its item directly, with no children or chevron.
      const customers = byText(host, '.nav-sec', 'Customers')!;
      expect(customers.querySelector('a.nav-par')!.getAttribute('href')).toBe('/app/customer');
      expect(customers.querySelector('.nav-sec-chev, .nav-sec-items')).toBeNull();
      expect(customers.querySelector('.nav-tile')!.classList.contains('b-amber')).toBe(true);
    });

    it('opens new-tab items in a new tab with the open-externally icon, the others in place', () => {
      const { host } = app;
      const docs = byText(host, 'a.nav-par', 'Docs')!;
      expect(docs.getAttribute('target')).toBe('_blank');
      expect(docs.getAttribute('rel')).toBe('noopener external');
      expect(docs.lastElementChild!.classList.contains('nav-out')).toBe(true);
      const reports = byText(host, 'a.nav-sc', 'All reports')!;
      expect(reports.getAttribute('target')).toBe('_blank');
      expect(reports.querySelector('.nav-out')).not.toBeNull();
      const here = byText(host, 'a.nav-sc', 'Same tab')!;
      expect(here.getAttribute('target')).toBeNull();
      expect(here.querySelector('.nav-out')).toBeNull();
    });

    it('asks for the badges once, caps them at 99+, and asks nothing more on the next page', async () => {
      const { host, sent } = app;
      expect([...host.querySelectorAll('.nav-sc')].map(row => [text(row.querySelector('.lbl')), text(row.querySelector('.nav-badge')) || null])).toEqual([
        ['Invoices', null], ['Issued', '99+'], ['Board', '7'], ['All reports', null], ['Same tab', null]]);
      expect(byText(host, '.nav-sc', /^Board/)!.querySelector('.nav-badge')!.getAttribute('title')).toBe('Among the latest 1,000');
      expect(requests(sent, 'GET', /\/api\/_nav\/badges/)).toHaveLength(1);
      click(byText(host, 'a.nav-sc', /^Issued/));
      await until(() => expect(host.querySelector('.nav-sc.active')).not.toBeNull());
      expect(requests(sent, 'GET', /\/api\/_nav\/badges/)).toHaveLength(1);
    });
  });

  it('asks for no badges when no shortcut declares one, and draws no Home without one', async () => {
    const value = schema(), billing = value.body.workspaces[0];
    billing.home = null;
    for (const group of billing.groups) for (const item of group.items) if ('badge' in item) item.badge = false;
    const { host, sent } = start(routes(value), '/app/invoice');
    await until(() => expect(host.querySelector('.nav-title')).not.toBeNull());
    expect(host.querySelector('.nav-home')).toBeNull();
    expect(requests(sent, 'GET', /\/api\/_nav\/badges/)).toHaveLength(0);
  });
});

describe('the command palette', () => {
  const empty = emptyList(5);
  const search = (sent: Sent) => new URL(sent.url, 'http://x').searchParams.get('q') === 'medical' ? copy(screen.customers_search) : copy(empty);
  const routes = (): Route[] => [...adminRoutes(), ['GET', /\/api\/customer\?/, search], ['GET', /\/api\/(product|order|contact)\?/, empty],
    ['GET', /\/api\/customer\/000000000000s$/, { status: 200, etag: '"c25"', body: { id: id(25), title: 'Zayed Medical Supplies', rate: '34.50', credit_days: 39 } }]];
  const palette = () => document.querySelector<HTMLElement>('.modal.palette');
  const input = () => palette()!.querySelector<HTMLInputElement>('.pal-in input')!;
  const open = async () => {
    const started = start(routes());
    await until(() => expect(started.host.querySelector('.app')).not.toBeNull());
    return started;
  };

  it('opens with Ctrl K on quick access, moves through the grid with the arrows and opens a list', async () => {
    await open();
    press(document.body, 'k', { ctrlKey: true });
    expect(document.activeElement).toBe(input());
    expect([...palette()!.querySelectorAll('.qa-tile')].map(text)).toEqual(['Customers', 'New customer', 'Products', 'New product', 'Orders', 'New order']);
    expect(text(palette()!.querySelector('.qa-tile.on'))).toBe('Customers');
    press(input(), 'ArrowRight');
    press(input(), 'ArrowRight');
    expect(text(palette()!.querySelector('.qa-tile.on'))).toBe('Products');
    press(input(), 'Enter');
    await until(() => expect(location.pathname).toBe('/app/product'));
    expect(palette()).toBeNull();
  });

  it('searches records through each searchable model\'s search route, opens one and remembers the search', async () => {
    const { sent } = await open();
    click(document.querySelector('.top-search .ts-search'));
    typeInto(input(), 'medical');
    await until(() => expect([...palette()!.querySelectorAll('.pal-sec[aria-label="Records"] .pal-it .lbl')].map(text)).toEqual(['Zayed Medical Supplies', 'Bayan Medical']));
    // Only models with search fields are searched, five results each.
    const searched = requests(sent, 'GET', /q=medical/).map(item => new URL(item.url, 'http://x'));
    expect(searched.map(url => url.pathname).sort()).toEqual(['/api/contact/search', '/api/customer/search', '/api/order/search', '/api/product/search', '/api/quote/search']);
    expect(searched.every(url => url.searchParams.get('limit') === '5')).toBe(true);
    press(input(), 'Enter');
    await until(() => expect(location.pathname).toBe('/app/customer/000000000000s'));
    press(document.body, 'k', { metaKey: true });
    expect([...palette()!.querySelectorAll('.pal-sec')][0].querySelector('.pal-sh')!.textContent).toContain('Recent');
    expect(text(palette()!.querySelector('.pal-it .lbl'))).toBe('medical');
    // The same keys close it.
    press(input(), 'k', { metaKey: true });
    expect(palette()).toBeNull();
  });

  it('finds preferences and pages, and says when nothing matches', async () => {
    await open();
    press(document.body, 'k', { ctrlKey: true });
    typeInto(input(), 'sidebar');
    await until(() => expect(text(palette()!.querySelector('.pal-sec[aria-label="Preferences"] .lbl'))).toBe('Toggle sidebar'));
    press(input(), 'Enter');
    expect(document.querySelector('.app')!.classList.contains('collapsed')).toBe(true);
    press(document.body, 'k', { ctrlKey: true });
    typeInto(input(), 'new order');
    await until(() => expect(text(palette()!.querySelector('.pal-sec[aria-label="Pages and actions"] .pal-it'))).toBe('New orderCreate'));
    typeInto(input(), 'zzzz');
    await until(() => expect(text(palette()!.querySelector('.pal-empty'))).toContain('No results for “zzzz”'));
  });

  it('lets each person customize quick access: rows, removing and adding tiles', async () => {
    await open();
    press(document.body, 'k', { ctrlKey: true });
    click(byText(palette()!, '.pal-link', 'Customize'));
    expect(palette()!.querySelectorAll('.qa-tile .qa-rm')).toHaveLength(6);
    click(palette()!.querySelector('[aria-label="Remove Customers"]'));
    expect(palette()!.querySelectorAll('.qa-tile.empty')).toHaveLength(1);
    click(byText(palette()!, '.qa-chip', 'Docs'));
    click(byText(palette()!, '.seg button', '2 rows'));
    expect(palette()!.querySelectorAll('.qa-tile.empty')).toHaveLength(6);
    click(byText(palette()!, 'button', 'Done'));
    expect([...palette()!.querySelectorAll('.qa-tile')].map(text)).toEqual(['New customer', 'Products', 'New product', 'Orders', 'New order', 'Docs']);
  });
});

describe('recent records', () => {
  const NOW = Date.UTC(2026, 10, 4, 10, 0, 0); // 04-11-2026 14:00 GST
  const M = 60_000, D = 24 * 60 * M;
  const models = [{ name: 'order', label: 'Order', plural: 'Orders' }, { name: 'customer', label: 'Customer', plural: 'Customers' }] as unknown as ScreenModel[];
  let prefs: Prefs;
  const mountButton = () => {
    const ctx = { prefs, router: { href: (_: string, params: Record<string, string>) => `/app/${params.model}/${params.id}` } } as unknown as AppContext;
    return render(() => RecentsButton(ctx, models)).querySelector<HTMLButtonElement>('.rec-btn')!;
  };
  const pop = () => document.querySelector<HTMLElement>('.rec-pop');
  const rows = () => [...document.querySelectorAll<HTMLElement>('.rec-item')];
  const microtask = () => new Promise<void>(resolve => queueMicrotask(resolve));
  const outside = () => document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
    vi.setSystemTime(NOW);
    prefs = new Prefs('tester', null);
  });
  afterEach(() => { cleanup(); prefs.dispose(); setRegion({}); });

  it('is a named history button with a menu', () => {
    const button = mountButton();
    expect(button.getAttribute('aria-label')).toBe('Recent records');
    expect(button.getAttribute('aria-haspopup')).toBe('dialog');
    expect(button.getAttribute('aria-expanded')).toBe('false');
    expect(button.querySelector('svg')).not.toBeNull();
  });

  it('lists records newest first with the model and when each was opened, skipping unknown models', async () => {
    prefs.recentRecords.set([{ model: 'order', id: '1', title: 'Big order', at: NOW - 5 * M }, { model: 'customer', id: '2', title: 'Acme', at: NOW - D },
      { model: 'gone', id: '3', title: 'Unknown model' }]);
    const button = mountButton();
    button.click();
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(rows().map(row => [row.querySelector('.rec-title')!.textContent, row.querySelector('.rec-model')!.textContent, row.querySelector('.rec-at')?.textContent]))
      .toEqual([['Big order', 'Order', '5 minutes ago'], ['Acme', 'Customer', 'yesterday']]);
    expect(rows()[0].getAttribute('href')).toBe('/app/order/1');
    expect(rows()[0].querySelector('svg')).not.toBeNull();
    rows()[0].querySelector('time')!.dispatchEvent(new Event('mouseenter'));
    expect(tipText()).toBe('04-11-2026 13:55 GST');
    await microtask();
    expect(document.activeElement).toBe(rows()[0]);
  });

  it('moves with the arrow keys (wrapping) and closes on Escape, back to the button', async () => {
    prefs.recentRecords.set([{ model: 'order', id: '1', title: 'One', at: NOW }, { model: 'order', id: '2', title: 'Two', at: NOW }]);
    const button = mountButton();
    button.click();
    await microtask();
    for (const [key, row] of [['ArrowDown', 1], ['ArrowDown', 0], ['ArrowUp', 1]] as const) {
      press(document.activeElement!, key);
      expect(document.activeElement).toBe(rows()[row]);
    }
    press(document.activeElement!, 'Escape');
    expect(pop()).toBeNull();
    expect(document.activeElement).toBe(button);
    expect(button.getAttribute('aria-expanded')).toBe('false');
  });

  it('closes on a click outside and when a record is chosen', () => {
    prefs.recentRecords.set([{ model: 'order', id: '1', title: 'One', at: NOW }]);
    const button = mountButton();
    button.click();
    outside();
    expect(pop()).toBeNull();
    button.click();
    rows()[0].addEventListener('click', event => event.preventDefault());
    rows()[0].click();
    expect(pop()).toBeNull();
  });

  it('shows one line when empty, and Clear empties the list', () => {
    const button = mountButton();
    button.click();
    expect(pop()!.textContent).toContain('No recent records yet.');
    expect(pop()!.querySelector('.rec-clear')).toBeNull();
    outside();
    prefs.recentRecords.set([{ model: 'order', id: '1', title: 'One', at: NOW }]);
    button.click();
    pop()!.querySelector<HTMLButtonElement>('.rec-clear')!.click();
    expect(prefs.recentRecords.peek()).toEqual([]);
    expect(pop()).toBeNull();
  });

  it('still lists entries from earlier builds that have no time', () => {
    prefs.recentRecords.set([{ model: 'order', id: '9', title: 'Old entry' }]);
    mountButton().click();
    expect(rows()).toHaveLength(1);
    expect(rows()[0].querySelector('.rec-title')!.textContent).toBe('Old entry');
    expect(rows()[0].querySelector('time')).toBeNull();
    expect(rows()[0].getAttribute('aria-label')).toBe('Old entry, Order');
  });
});

describe('the notification centre', () => {
  const now = Math.floor(Date.now() / 1000);
  const mention = { id: 5, kind: 'mention', at: now - 60, read: false, actor: 'Omar', text: 'Omar mentioned you on Project Fit out',
    record: { model: 'project', id: '01abc', label: 'Project', title: 'Fit out' } };
  const hidden = { id: 4, kind: 'mention', at: now - 3 * 86400, read: true, actor: 'Sara', text: "Sara mentioned you on a record you can't open", record: null };
  function inbox(first: any[]) {
    let items = first;
    const read: Array<number[] | 'all'> = [];
    const unread = () => items.filter(item => !item.read).length;
    const api = {
      inboxCount: vi.fn(async () => unread()),
      inbox: vi.fn(async () => ({ items, total: items.length, unread: unread() })),
      inboxRead: vi.fn(async (ids: number[] | 'all') => {
        read.push(ids);
        items = items.map(item => ids === 'all' || ids.includes(item.id) ? { ...item, read: true } : item);
        return unread();
      }),
      request: vi.fn(() => new Promise(() => {})),
      url: (path: string) => path,
    };
    const router = { href: (_: string, params: Record<string, string>) => `/app/${params.model}/${params.id}` };
    const ctx = { api, router } as any;
    const host = render(() => InboxButton(ctx));
    return { ctx, read, host, bell: host.querySelector<HTMLButtonElement>('.inbox-btn')!, add: (item: any) => { items = [item, ...items]; } };
  }
  const panel = () => document.querySelector<HTMLElement>('.ntf-panel');
  const items = () => [...document.querySelectorAll('.ntf-item')];

  it('shows the unread count and opens a panel grouped by day, with Go to only for records the person can open', async () => {
    const { host, bell } = inbox([mention, hidden]);
    await vi.waitFor(() => expect(host.querySelector('.inbox-count')?.textContent).toBe('1'));
    expect(bell.getAttribute('aria-label')).toBe('Notifications, 1 unread');
    bell.click();
    expect(bell.getAttribute('aria-expanded')).toBe('true');
    expect(panel()!.getAttribute('role')).toBe('dialog');
    await vi.waitFor(() => expect(items()).toHaveLength(2));
    expect([...document.querySelectorAll('.ntf-gh')].map(h => h.textContent)).toEqual(['Today', 'Earlier']);
    const [first, second] = items();
    expect(first.classList.contains('unread')).toBe(true);
    expect(first.querySelector('a.ntf-go')!.getAttribute('href')).toBe('/app/project/01abc');
    expect(first.querySelector('a.ntf-go')!.getAttribute('aria-label')).toBe('Go to Fit out');
    expect(second.querySelector('a.ntf-go')).toBeNull();
    expect(second.textContent).toContain("a record you can't open");
  });

  it('marks an item read on a click anywhere on it, once, and keeps the panel open', async () => {
    const { host, bell, read } = inbox([mention, hidden]);
    bell.click();
    await vi.waitFor(() => expect(items()).toHaveLength(2));
    document.querySelector<HTMLButtonElement>('.ntf-item .ntf-main')!.click();
    expect(read).toEqual([[5]]);
    await vi.waitFor(() => expect(host.querySelector('.inbox-count')).toBeNull());
    expect(document.querySelector('.ntf-item.unread')).toBeNull();
    expect(panel()!.classList.contains('on')).toBe(true);
    document.querySelector<HTMLButtonElement>('.ntf-item .ntf-main')!.click();
    expect(read).toEqual([[5]]);
  });

  it('Go to marks the item read and closes the panel', async () => {
    const { bell, read } = inbox([mention]);
    bell.click();
    await vi.waitFor(() => expect(document.querySelector('a.ntf-go')).not.toBeNull());
    const go = document.querySelector<HTMLAnchorElement>('a.ntf-go')!;
    go.addEventListener('click', event => event.preventDefault());
    go.click();
    expect(read).toEqual([[5]]);
    expect(bell.getAttribute('aria-expanded')).toBe('false');
  });

  it('closes on a click outside, on Esc (focus back to the bell) and on the bell, not on a click inside', () => {
    const { bell } = inbox([mention]);
    bell.click();
    expect(document.activeElement).toBe(panel());
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(bell.getAttribute('aria-expanded')).toBe('false');
    bell.click();
    panel()!.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(bell.getAttribute('aria-expanded')).toBe('true');
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(bell.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(bell);
    bell.click();
    bell.click();
    expect(bell.getAttribute('aria-expanded')).toBe('false');
  });

  it('pops up a new item while the panel is closed; a click on it opens the panel', async () => {
    const { ctx, bell, add } = inbox([hidden]);
    await vi.waitFor(() => expect(ctx.api.inboxCount).toHaveBeenCalled());
    add({ ...mention, id: 6, at: Math.floor(Date.now() / 1000), text: 'Sara mentioned you on Project Handover' });
    window.dispatchEvent(new Event('focus'));
    await vi.waitFor(() => expect(document.querySelectorAll('.ntf-pops .ntf-pop')).toHaveLength(1));
    const pop = document.querySelector('.ntf-pops .ntf-pop')!;
    expect(pop.textContent).toContain('Sara mentioned you on Project Handover');
    expect(pop.querySelector('a.ntf-go')!.getAttribute('href')).toBe('/app/project/01abc');
    expect(document.querySelector('.ntf-pops')!.getAttribute('aria-live')).toBe('polite');
    // The old, read item never pops up.
    expect(document.querySelector('.ntf-pops')!.textContent).not.toContain("can't open");
    pop.querySelector<HTMLButtonElement>('.ntf-main')!.click();
    expect(bell.getAttribute('aria-expanded')).toBe('true');
    expect(document.querySelectorAll('.ntf-pops .ntf-pop')).toHaveLength(0);
  });
});

describe('toasts', () => {
  it('pause their timer while hovered or focused and start it again after', () => {
    vi.useFakeTimers();
    toast('Moved to Discovery', { undo: () => undefined });
    const element = document.querySelector<HTMLElement>('.toast')!;
    element.dispatchEvent(new MouseEvent('mouseenter'));
    vi.advanceTimersByTime(20000);
    expect(element.isConnected).toBe(true);
    element.dispatchEvent(new MouseEvent('mouseleave'));
    element.querySelector('button')!.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    vi.advanceTimersByTime(20000);
    expect(element.isConnected).toBe(true);
    element.querySelector('button')!.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
    vi.advanceTimersByTime(5300);
    expect(element.isConnected).toBe(false);
  });

  it('give a hint a neutral info icon, not the green tick', () => {
    vi.useFakeTimers();
    toast('Type an option first', { tone: 'info' });
    const icon = document.querySelector('.toast svg')!;
    expect(icon.classList.contains('note')).toBe(true);
    expect(icon.classList.contains('ok')).toBe(false);
    vi.runAllTimers();
  });
});

describe('the install offer', () => {
  const stops: Array<() => void> = [];
  afterEach(() => { stops.splice(0).forEach(stop => stop()); delete (navigator as any).serviceWorker; document.getElementById('evlet-config')?.remove(); });

  // pwa.ts reads its page config once: each case loads it fresh.
  async function desk(options: { standalone?: boolean; agent?: string; frontend?: string } = {}) {
    vi.resetModules();
    vi.stubGlobal('isSecureContext', true);
    const config = document.createElement('script');
    config.id = 'evlet-config';
    config.type = 'application/json';
    config.textContent = JSON.stringify({ frontend: options.frontend ?? 'evlet.desk', realm: options.frontend ? 'portal' : 'desk', base: '/app', api: '/api' });
    document.body.append(config);
    vi.spyOn(window, 'matchMedia').mockImplementation(query => ({ matches: query === '(display-mode: standalone)' && Boolean(options.standalone),
      media: query, addEventListener: vi.fn(), removeEventListener: vi.fn() }) as any);
    if (options.agent) vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(options.agent);
    Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: { register: vi.fn().mockResolvedValue({}) } });
    const pwa = await import('../app/pwa'), { mount } = await import('../dom');
    pwa.startPwa();
    const host = document.createElement('div');
    document.body.append(host);
    stops.push(mount(host, () => pwa.InstallOffer()));
    const prompt = () => {
      const event = Object.assign(new Event('beforeinstallprompt', { cancelable: true }), { prompt: vi.fn().mockResolvedValue(undefined), userChoice: Promise.resolve({ outcome: 'accepted' }) });
      window.dispatchEvent(event);
      return event;
    };
    return { pwa, host, offer: () => host.querySelector('.inv-banner'), prompt };
  }

  it('decides between the browser prompt, the iOS hint and nothing', async () => {
    const { installOffer, isIos } = await import('../app/pwa');
    const base = { prompt: true, standalone: false, dismissed: false, ios: false };
    expect(installOffer(base)).toBe('install');
    expect(installOffer({ ...base, standalone: true })).toBeNull();
    expect(installOffer({ ...base, dismissed: true })).toBeNull();
    expect(installOffer({ ...base, prompt: false })).toBeNull();
    expect(installOffer({ ...base, prompt: false, ios: true })).toBe('ios');
    expect(installOffer({ ...base, prompt: false, ios: true, standalone: true })).toBeNull();
    expect(isIos('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)', 5)).toBe(true);
    // iPadOS asks for the desktop site.
    expect(isIos('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', 5)).toBe(true);
    expect(isIos('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', 0)).toBe(false);
  });

  it('appears only after the browser offers to install, and prompts once', async () => {
    const made = await desk();
    expect(made.offer()).toBeNull();
    const event = made.prompt();
    expect(event.defaultPrevented).toBe(true);
    expect(made.offer()?.textContent).toContain('Install Evlet');
    made.host.querySelector<HTMLButtonElement>('.btn.primary')!.click();
    await vi.waitFor(() => expect(made.offer()).toBeNull());
    expect(event.prompt).toHaveBeenCalledOnce();
  });

  it('remembers a dismissal on this device', async () => {
    let made = await desk();
    made.prompt();
    made.host.querySelector<HTMLButtonElement>('[aria-label="Dismiss"]')!.click();
    expect(made.offer()).toBeNull();
    expect(localStorage.getItem('evlet.install-offer')).toBe('dismissed');
    stops.splice(0).forEach(stop => stop());
    made = await desk();
    made.prompt();
    expect(made.offer()).toBeNull();
  });

  it('hides while Evlet runs installed, and once it is installed from the browser menu', async () => {
    let made = await desk({ standalone: true });
    made.prompt();
    expect(made.offer()).toBeNull();
    stops.splice(0).forEach(stop => stop());
    made = await desk();
    made.prompt();
    expect(made.offer()).not.toBeNull();
    window.dispatchEvent(new Event('appinstalled'));
    expect(made.offer()).toBeNull();
  });

  it('shows iOS a one-line Add to Home Screen hint without an install button', async () => {
    const made = await desk({ agent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1' });
    expect(made.offer()?.textContent).toContain('Add to Home Screen');
    expect(made.host.querySelector('.btn.primary')).toBeNull();
  });

  it('is not offered outside the bundled desk', async () => {
    const made = await desk({ frontend: 'evlet.settings' });
    expect(made.pwa.InstallOffer()).toBeNull();
  });
});
