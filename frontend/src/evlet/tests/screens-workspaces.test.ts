// Workspaces: the generated and declared workspaces, the switcher, Home pages and the workspace editor.
import { afterEach, describe, expect, it } from 'vitest';
import { byText, click, press, recorded, screen, start, stopAll, text, typeInto, until, type Route, invoice, requests } from './screens-helpers';
import { copy, type Recorded, type Sent } from './server';
import { activeShortcut, workspaceNav, listQuery } from '../app/workspaces';
import { type AppSchema, type WorkspaceSchema } from '../model/schema';
import { type ScreenModel } from '../app/meta';
import { EXPLORER_ICONS, KIND_ICONS, SHELL_ICONS, kindOf, type ShortcutKind } from '../app/nav-icons';
import { ICONS } from '../ui/icon-data';
import { Icon } from '../ui/base';
import { editable, isDeclared, keyOf, overrideOf, problemsAt, type ListingItem } from '../app/workspace-editor';
import { flush } from './app-helpers';

describe('generated workspaces', () => {
  afterEach(stopAll);

  // The recorded schema, with each model given to an installed app through its resource id, and reports. Without
  // `workspaces`, as an older server sends it, so the sidebar builds the fallback.
  function appsSchema() {
    const schema = copy(screen.schema);
    delete schema.body.workspaces;
    const apps: Record<string, string> = { customer: 'sales.Customer', order: 'sales.Order', quote: 'sales.Quote', product: 'stock.Product', contact: 'crm.Contact' };
    for (const model of schema.body.models) if (apps[model.name]) model.resource = apps[model.name];
    schema.body.models.find((model: any) => model.name === 'product').description = 'Things we sell, with their stock.';
    const reports = copy(screen.report_schema).body.reports;
    schema.body.reports = [...reports, { ...reports[0], name: 'StockLevels', label: 'Stock levels', model: 'product', group: '', description: 'Units on hand by warehouse.' }];
    return schema;
  }
  const routes = (schema = appsSchema()): Route[] => [
    ['GET', /\/api\/auth\/session$/, recorded.session],
    ['GET', /\/api\/schema$/, schema],
    ['GET', /\/api\/(customer|product|contact|order|quote)\?/, screen.customers_page1],
  ];
  function memory() {
    const storage = new Map<string, string>();
    return { storage, store: { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => void storage.set(key, value),
      removeItem: (key: string) => void storage.delete(key) } as unknown as Storage };
  }
  const sections = (host: HTMLElement) => [...host.querySelectorAll('.nav-sec')].map(group => [text(group.querySelector('.nav-sec-h .lbl')), [...group.querySelectorAll('.nav-sc .lbl')].map(text)]);

  describe('workspaceNav without declared workspaces', () => {
    it('makes one workspace per app, with Documents, Records and Reports sections, and finds the active shortcut', () => {
      const nav = workspaceNav(appsSchema().body, { list: model => `/app/${model}`, report: name => `/reports/${name}` }, 'Evlet');
      expect(nav.workspaces.map(workspace => [workspace.key, workspace.label, workspace.sections.map(section => [section.label, section.items.map(item => item.href)])])).toEqual([
        ['sales', 'Sales', [['Documents', ['/app/order']], ['Records', ['/app/customer', '/app/quote']], ['Reports', ['/reports/CustomerRates', '/reports/RatesByTerms']]]],
        ['stock', 'Stock', [['Records', ['/app/product']], ['Reports', ['/reports/StockLevels']]]],
        ['crm', 'Crm', [['Records', ['/app/contact']]]],
      ]);
      // Child tables are never shortcuts; a record page marks none.
      expect(JSON.stringify(nav)).not.toContain('order_lines');
      expect(activeShortcut(nav, '/app/product')?.item.label).toBe('Products');
      expect(activeShortcut(nav, '/app/product/0000000000001?tab=main')).toBeNull();
      expect(activeShortcut(nav, '/reports/StockLevels')?.workspace.key).toBe('stock');
      expect(activeShortcut(nav, '/docs')).toBeNull();
      // An installed app's report name carries its app, whatever its model.
      const schema = appsSchema().body;
      schema.reports.push({ ...schema.reports[0], name: 'stock.Valuation', label: 'Valuation', model: 'customer' });
      expect(workspaceNav(schema, { list: model => `/app/${model}`, report: name => `/reports/${name}` }).workspaces[1].sections[1].items.map(item => item.label)).toEqual(['Stock levels', 'Valuation']);
    });
  });

  describe('the Workspace switcher', () => {
    it('opens a card below the sidebar\'s switcher, moves between tiles with the arrow keys, closes on Esc and opens a workspace', async () => {
      const { host } = start(routes(), '/app/customer');
      await until(() => expect(host.querySelector('.app-switch .as-text b')).not.toBeNull());
      const button = host.querySelector<HTMLElement>('.app-switch')!;
      // At the top of the sidebar, above Home and the sections; the top bar keeps only the brand.
      expect(button.parentElement!.matches('.sidebar > .side-head')).toBe(true);
      expect(host.querySelector('.topbar .app-switch')).toBeNull();
      expect(text(button.querySelector('.as-text b'))).toBe('Sales');
      // The workspace's icon, on a tile in its colour, comes before its name: the same icon its menu row shows.
      const tile = button.querySelector<HTMLElement>(':scope > .as-tile')!;
      expect(button.firstElementChild).toBe(tile);
      expect(tile.className).toMatch(/^as-tile b-[a-z]+$/);
      expect(tile.getAttribute('aria-hidden')).toBe('true');
      const tileIcon = tile.querySelector('svg')!.innerHTML;
      expect(button.getAttribute('aria-label')).toBe('Workspace: Sales');
      expect(button.getAttribute('aria-haspopup')).toBe('menu');
      button.getBoundingClientRect = () => ({ left: 120, right: 220, top: 12, bottom: 40, width: 100, height: 28, x: 120, y: 12, toJSON: () => ({}) });
      click(button);
      const card = document.querySelector<HTMLElement>('.pop.ws-pop')!;
      // Below the button, its left edge level with the button's.
      expect(card.classList.contains('pop-side')).toBe(false);
      expect([card.style.left, card.style.top]).toEqual(['120px', '46px']);
      expect(button.getAttribute('aria-expanded')).toBe('true');
      // A vertical menu: one row per workspace, with its icon and name, the current one checked.
      expect(card.getAttribute('role')).toBe('menu');
      expect(card.getAttribute('aria-label')).toBe('Workspace');
      const rows = [...card.querySelectorAll<HTMLButtonElement>('.ws-item')];
      expect(rows.map(text)).toEqual(['Sales', 'Stock', 'Crm']);
      expect(rows[0].querySelector('svg')!.innerHTML).toBe(tileIcon);
      expect(rows.map(row => row.getAttribute('role'))).toEqual(['menuitemradio', 'menuitemradio', 'menuitemradio']);
      expect(rows.map(row => row.getAttribute('aria-checked'))).toEqual(['true', 'false', 'false']);
      expect(rows.every(row => row.querySelector('svg.i'))).toBe(true);
      expect(rows[0].querySelector('.ws-check')).not.toBeNull();
      expect(rows[1].querySelector('.ws-check')).toBeNull();
      expect(card.querySelector('.ws-tile, .ws-row')).toBeNull();
      await until(() => expect(document.activeElement).toBe(rows[0]));
      press(rows[0], 'ArrowDown');
      expect(document.activeElement).toBe(rows[1]);
      press(rows[1], 'End');
      expect(document.activeElement).toBe(rows[2]);
      press(rows[2], 'ArrowDown');
      expect(document.activeElement).toBe(rows[0]);
      press(rows[0], 'ArrowUp');
      expect(document.activeElement).toBe(rows[2]);
      press(rows[2], 'Home');
      expect(document.activeElement).toBe(rows[0]);
      press(rows[0], 'ArrowRight');
      expect(document.activeElement).toBe(rows[0]);
      press(document.activeElement!, 'Escape');
      expect(document.querySelector('.ws-pop')).toBeNull();
      expect(document.activeElement).toBe(button);
      expect(button.getAttribute('aria-expanded')).toBe('false');

      click(button);
      click(byText(document.body, '.ws-item', 'Stock'));
      await until(() => expect(location.pathname).toBe('/app/product'));
      expect(text(button.querySelector('.as-text b'))).toBe('Stock');
      expect(sections(host)).toEqual([['Records', ['Products']], ['Reports', ['Stock levels']]]);
    });

    it('keeps the card on screen when the button is near the right edge, as on a narrow window', async () => {
      const { host } = start(routes(), '/app/customer');
      await until(() => expect(host.querySelector('.app-switch .as-text b')).not.toBeNull());
      const button = host.querySelector<HTMLElement>('.app-switch')!;
      const card = () => document.querySelector<HTMLElement>('.pop.ws-pop')!;
      button.getBoundingClientRect = () => ({ left: window.innerWidth - 40, right: window.innerWidth - 4, top: 12, bottom: 40, width: 36, height: 28, x: window.innerWidth - 40, y: 12, toJSON: () => ({}) });
      click(button);
      expect(card().classList.contains('pop-side')).toBe(false);
      expect(card().style.top).toBe('46px');
      expect(parseFloat(card().style.left)).toBeLessThanOrEqual(window.innerWidth - 12 - card().offsetWidth);
      // A second click on the button closes it, as before.
      click(button);
      expect(document.querySelector('.ws-pop')).toBeNull();
      expect(button.getAttribute('aria-expanded')).toBe('false');
    });
  });

  describe('the workspace sidebar', () => {
    it('shows the sections of the current workspace and highlights the open shortcut', async () => {
      const { host } = start(routes(), '/app/quote');
      await until(() => expect(host.querySelector('.nav-sc.active')).not.toBeNull());
      expect(sections(host)).toEqual([['Documents', ['Orders']], ['Records', ['Customers', 'Quotes']], ['Reports', ['Customer rates', 'Rates by terms']]]);
      const active = host.querySelector('.nav-sc.active')!;
      expect(text(active)).toBe('Quotes');
      expect(active.getAttribute('aria-current')).toBe('page');
      expect(host.querySelectorAll('.sidebar [aria-current="page"]').length).toBe(1);
      // Every shortcut starts with its kind's icon in place of a dot, in the open sidebar and the collapsed one.
      expect(active.querySelector('.nav-dot')).toBeNull();
      expect(active.querySelector('svg.nav-ic')).not.toBeNull();
      expect(active.getAttribute('data-kind')).toBe('list');
      // Opening a shortcut of another workspace shows that workspace.
      click(host.querySelector('a[href="/reports/CustomerRates"]'));
      await until(() => expect(location.pathname).toBe('/reports/CustomerRates'));
      expect(text(host.querySelector('.nav-sc.active'))).toBe('Customer rates');
    });

    it('marks the section that holds the open shortcut, closed or open and in the collapsed sidebar', async () => {
      const { host } = start(routes(), '/app/quote');
      await until(() => expect(host.querySelector('.nav-sc.active')).not.toBeNull());
      const marked = () => [...host.querySelectorAll('.nav-sec.on')].map(group => text(group.querySelector('.nav-sec-h .lbl')));
      expect(marked()).toEqual(['Records']);
      // Parents show no count of their own.
      expect(host.querySelector('.nav-sec-h .count')).toBeNull();
      // Closing the section keeps its mark, so the person still sees where they are.
      const records = byText(host, '.nav-sec', /^Records/)!;
      click(records.querySelector('.nav-sec-h'));
      expect(records.classList.contains('open')).toBe(false);
      expect(marked()).toEqual(['Records']);
      // The collapsed sidebar keeps the mark and the active shortcut.
      click(host.querySelector('.side-edge'));
      await until(() => expect(host.querySelector('.app.collapsed')).not.toBeNull());
      expect(marked()).toEqual(['Records']);
      expect(text(host.querySelector('.nav-sc.active'))).toBe('Quotes');
      // Another page moves the mark to its section.
      click(host.querySelector('a[href="/app/order"]'));
      await until(() => expect(marked()).toEqual(['Documents']));
    });

    it('collapses a section and remembers it for the person', async () => {
      const { storage, store } = memory();
      const first = start(routes(), '/app/customer', { storage: store });
      await until(() => expect(first.host.querySelector('.nav-sec')).not.toBeNull());
      const records = byText(first.host, '.nav-sec', /^Records/)!;
      const head = records.querySelector<HTMLButtonElement>('.nav-sec-h')!;
      expect(records.classList.contains('open')).toBe(true);
      expect(head.getAttribute('aria-expanded')).toBe('true');
      expect(head.getAttribute('aria-controls')).toBe(records.querySelector('.nav-sec-items')!.id);
      click(head);
      expect(records.classList.contains('open')).toBe(false);
      expect(head.getAttribute('aria-expanded')).toBe('false');
      await until(() => expect(JSON.parse(storage.get('evlet.admin.nav.closed') ?? '{}')).toEqual({ 'sales.records': true }));
      stopAll();

      const again = start(routes(), '/app/customer', { storage: store });
      await until(() => expect(again.host.querySelector('.nav-sec')).not.toBeNull());
      expect(byText(again.host, '.nav-sec', /^Records/)!.classList.contains('open')).toBe(false);
      expect(byText(again.host, '.nav-sec', /^Documents/)!.classList.contains('open')).toBe(true);
      click(byText(again.host, '.nav-sec', /^Records/)!.querySelector('.nav-sec-h'));
      await until(() => expect(JSON.parse(storage.get('evlet.admin.nav.closed')!)).toEqual({}));
    });

    it('works with blocked storage', async () => {
      const blocked = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); }, removeItem: () => { throw new Error('blocked'); } } as unknown as Storage;
      const { host } = start(routes(), '/app/customer', { storage: blocked });
      await until(() => expect(host.querySelector('.nav-sec')).not.toBeNull());
      click(byText(host, '.nav-sec', /^Records/)!.querySelector('.nav-sec-h'));
      expect(byText(host, '.nav-sec', /^Records/)!.classList.contains('open')).toBe(false);
    });
  });

  describe('the Explorer', () => {
    it('opens from the button in the search palette and lists every report with search and an app filter', async () => {
      const { host } = start(routes(), '/app/customer');
      await until(() => expect(host.querySelector('.top-search')).not.toBeNull());
      // Neither the sidebar nor the top bar has an Explorer button.
      expect(byText(host, '.sidebar .nav-item', 'Explorer')).toBeNull();
      expect(host.querySelector('.topbar .ts-explorer, .topbar [aria-label="Explorer"]')).toBeNull();
      click(host.querySelector('.top-search .ts-search'));
      await until(() => expect(document.querySelector('.palette .pal-ex')).not.toBeNull());
      // Off a Mac the footer names Ctrl+K, as the search button does.
      expect(text(document.querySelector('.palette .pal-foot'))).toContain('Ctrl+K Toggle');
      expect(text(document.querySelector('.palette .pal-foot'))).not.toContain('⌘');
      click(document.querySelector('.palette .pal-ex'));
      await until(() => expect(text(host.querySelector('.ev-explorer .ph h1'))).toBe('Explorer'));
      expect(location.search).toBe('?explorer=reports');
      // Clicking it closed the palette.
      expect(document.querySelector('.palette')).toBeNull();
      // Nothing in the sidebar is marked on the Explorer.
      expect(host.querySelectorAll('.sidebar .nav-item.active').length).toBe(0);
      const cards = () => [...host.querySelectorAll<HTMLAnchorElement>('.ex-card')].map(card => [text(card.querySelector('b')), text(card.querySelector('.ex-app')), card.getAttribute('href')]);
      expect(cards()).toEqual([['Customer rates', 'Sales', '/reports/CustomerRates'], ['Rates by terms', 'Sales', '/reports/RatesByTerms'], ['Stock levels', 'Stock', '/reports/StockLevels']]);
      expect(text(byText(host, '.ex-card', /^Stock levels/)!.querySelector('.ex-desc'))).toBe('Units on hand by warehouse.');
      // Search matches the name, the description and the app.
      const search = host.querySelector<HTMLInputElement>('.ev-explorer input[type="search"]')!;
      typeInto(search, 'terms');
      expect(host.querySelector('.ev-explorer input[type="search"]')).toBe(search);
      expect(cards().map(card => card[0])).toEqual(['Rates by terms']);
      typeInto(search, 'warehouse');
      expect(cards().map(card => card[0])).toEqual(['Stock levels']);
      typeInto(search, 'sales');
      expect(cards().map(card => card[0])).toEqual(['Customer rates', 'Rates by terms']);
      typeInto(search, 'nothing like this');
      expect(text(host.querySelector('.ev-explorer .empty, .ev-explorer [class*="empty"]'))).toContain('Nothing matches');
      typeInto(search, '');
      const filter = host.querySelector<HTMLSelectElement>('.ex-app-filter')!;
      expect([...filter.options].map(option => option.textContent)).toEqual(['All apps', 'Sales', 'Stock', 'Crm']);
      filter.value = 'stock';
      filter.dispatchEvent(new Event('change', { bubbles: true }));
      expect(cards().map(card => card[0])).toEqual(['Stock levels']);
      click(byText(host, '.ex-card', /^Stock levels/));
      await until(() => expect(location.pathname).toBe('/reports/StockLevels'));
    });

    it('lists the models the person can read, without child tables, and has an honest Dashboards view', async () => {
      const { host } = start(routes(), '/?explorer=data');
      await until(() => expect(host.querySelector('.ex-card')).not.toBeNull());
      const cards = () => [...host.querySelectorAll<HTMLAnchorElement>('.ex-card')].map(card => [text(card.querySelector('b')), text(card.querySelector('.ex-app')), card.getAttribute('href')]);
      expect(cards()).toEqual([['Customers', 'Sales', '/app/customer'], ['Products', 'Stock', '/app/product'], ['Orders', 'Sales', '/app/order'],
        ['Contacts', 'Crm', '/app/contact'], ['Quotes', 'Sales', '/app/quote']]);
      // Child tables (order lines and their parts) are left out.
      expect(host.querySelector('.ex-card[href*="order_lines"]')).toBeNull();
      // No count without the person's counts setting: the Explorer asks for none.
      expect(host.querySelector('.ex-card .count')).toBeNull();
      typeInto(host.querySelector<HTMLInputElement>('.ev-explorer input[type="search"]')!, 'stock');
      expect(cards().map(card => card[0])).toEqual(['Products']);
      expect(text(host.querySelector('.ex-card .ex-desc'))).toBe('Things we sell, with their stock.');

      click(byText(host, '.ev-explorer .seg button', 'Dashboards'));
      await until(() => expect(location.search).toBe('?explorer=dashboards'));
      expect(text(host.querySelector('.ev-explorer'))).toContain('No dashboards yet');
      expect(host.querySelector('.ex-card')).toBeNull();
      // The view is in the address, so Back returns to Data.
      window.history.back();
      await until(() => expect(location.search).toBe('?explorer=data'));
      await until(() => expect(host.querySelector('.ex-card')).not.toBeNull());
      expect(byText(host, '.ev-explorer .seg button', 'Data')!.getAttribute('aria-checked')).toBe('true');
    });

    const openPalette = async () => {
      press(document.body, 'k', { ctrlKey: true });
      await until(() => expect(document.querySelector('.palette input')).not.toBeNull());
      return document.querySelector<HTMLInputElement>('.palette input')!;
    };

    it('is listed in the search palette, with each of its views', async () => {
      const { host } = start(routes(), '/app/customer');
      await until(() => expect(host.querySelector('.sidebar')).not.toBeNull());
      typeInto(await openPalette(), 'explorer');
      const pages = () => [...document.querySelectorAll('.pal-sec[aria-label="Pages and actions"] .pal-it .lbl')].map(text);
      // No ledger report here, so no Ledger reports view.
      await until(() => expect(pages()).toEqual(['Explorer', 'Explorer: Reports', 'Explorer: Data', 'Explorer: Dashboards']));
      click(byText(document.body, '.pal-it', /^Explorer: Data/));
      await until(() => expect(location.search).toBe('?explorer=data'));
      await until(() => expect(host.querySelector('.ex-card')).not.toBeNull());
    });

    it('opens from the palette with what was typed in its search box', async () => {
      const { host } = start(routes(), '/app/customer');
      await until(() => expect(host.querySelector('.sidebar')).not.toBeNull());
      typeInto(await openPalette(), 'stock');
      const explorerRows = () => [...document.querySelectorAll('.pal-sec[aria-label="Explorer"] .pal-it .lbl')].map(text);
      await until(() => expect(explorerRows()).toEqual(['Search all reports for “stock”', 'Search all data for “stock”']));
      click(byText(document.body, '.pal-it', /^Search all reports/));
      await until(() => expect(location.search).toBe('?explorer=reports&q=stock'));
      await until(() => expect(host.querySelector<HTMLInputElement>('.ev-explorer input[type="search"]')?.value).toBe('stock'));
      expect([...host.querySelectorAll('.ex-card b')].map(text)).toEqual(['Stock levels']);
      // From the Explorer itself, the next search fills the same box.
      typeInto(await openPalette(), 'quote');
      await until(() => expect(byText(document.body, '.pal-it', /^Search all data/)).not.toBeNull());
      click(byText(document.body, '.pal-it', /^Search all data/));
      await until(() => expect(location.search).toBe('?explorer=data&q=quote'));
      await until(() => expect([...host.querySelectorAll('.ex-card b')].map(text)).toEqual(['Quotes']));
      expect(host.querySelector<HTMLInputElement>('.ev-explorer input[type="search"]')!.value).toBe('quote');
    });

    it('keeps the last view for the palette\'s Explorer button, carries what was typed, and opens with G then E', async () => {
      const { host } = start(routes(), '/?explorer=data');
      await until(() => expect(host.querySelector('.ex-card')).not.toBeNull());
      click(host.querySelector('a[href="/app/quote"]'));
      await until(() => expect(location.pathname).toBe('/app/quote'));
      const explorerButton = async () => {
        click(host.querySelector('.top-search .ts-search'));
        await until(() => expect(document.querySelector('.palette .pal-ex')).not.toBeNull());
        return document.querySelector<HTMLButtonElement>('.palette .pal-ex')!;
      };
      click(await explorerButton());
      await until(() => expect(location.search).toBe('?explorer=data'));
      // With text in the field, the Explorer opens on its last view with its search filled.
      click(host.querySelector('a[href="/app/quote"]'));
      await until(() => expect(location.pathname).toBe('/app/quote'));
      const button = await explorerButton();
      typeInto(document.querySelector<HTMLInputElement>('.palette .pal-in input')!, 'quote');
      click(button);
      await until(() => expect(location.search).toBe('?explorer=data&q=quote'));
      expect(host.querySelector<HTMLInputElement>('.ev-explorer input[type="search"]')!.value).toBe('quote');
      typeInto(host.querySelector<HTMLInputElement>('.ev-explorer input[type="search"]')!, '');
      click(byText(host, '.ev-explorer .seg button', 'Dashboards'));
      await until(() => expect(location.search).toBe('?explorer=dashboards'));
      click(host.querySelector('a[href="/app/quote"]'));
      await until(() => expect(location.pathname).toBe('/app/quote'));
      press(document.body, 'g');
      press(document.body, 'e');
      await until(() => expect(location.search).toBe('?explorer=dashboards'));
    });
  });
});

// Declared workspaces (docs/ui.md, Workspaces): the sidebar maps /api/schema's `workspaces` to its sections and
// shortcuts, with board views and filters in the list address, endpoint prompts opened over the page, custom workspaces
// from the site's overrides, and the active shortcut chosen by the address. Also the Explorer's Ledger reports,
// the navigation icons (app/nav-icons.ts) and the top bar: history beside the bell, the breadcrumb above the page title, search and the Explorer in one box.
describe('declared workspaces', () => {
  afterEach(stopAll);
  const node = (globalThis as any).process;

  const links = { list: (model: string, query: Record<string, string> = {}) => `/app/${model}${Object.keys(query).length ? `?${new URLSearchParams(query)}` : ''}`, report: (name: string) => `/reports/${name}` };

  // The recorded invoice schema (a State with list tabs and a board, a Boolean-free model) with two declared
  // workspaces and a custom one, as /api/schema sends them.
  function declared(): any {
    const schema = copy(invoice.schema);
    const reports = copy(screen.report_schema).body.reports;
    schema.body.reports = [...reports, { ...reports[0], name: 'Balances', label: 'Balances', model: null, source_kind: 'ledger', group: '' }];
    const customer = schema.body.models.find((model: any) => model.name === 'customer');
    customer.fields.push({ name: 'vip', type: 'boolean', label: 'VIP', required: false, read_only: false, hidden: false, operators: ['eq', 'isnull'] });
    schema.body.workspaces = [
      { key: 'billing', label: 'Billing', icon: 'receipt', app: 'app', source: 'declared', groups: [
        { key: 'invoices', label: 'Invoices', icon: 'file-text', items: [
          { key: 'model:invoice', kind: 'model', label: 'Invoices', model: 'invoice', view: 'list', filters: null },
          { key: 'model:invoice:board', kind: 'model', label: 'Board', model: 'invoice', view: 'board', filters: null },
          { key: 'model:invoice:issued', kind: 'model', label: 'Issued', model: 'invoice', view: 'list', filters: [['docstate', 'eq', 'issued']] },
        ] },
        { key: 'people', label: 'Customers', icon: null, items: [
          { key: 'model:customer', kind: 'model', label: 'Customers', model: 'customer', view: 'list', filters: null },
          { key: 'model:customer:vip', kind: 'model', label: 'VIP customers', model: 'customer', view: 'list', filters: [['vip', 'eq', true]] },
          { key: 'api:app.quick_customer', kind: 'api', label: 'Quick customer', api: 'app.quick_customer' },
        ] },
      ] },
      { key: 'reports', label: 'Reports', icon: 'chart-column', app: 'app', source: 'declared', groups: [
        { key: 'reports', label: 'Reports', icon: null, items: [
          { key: 'report:CustomerRates', kind: 'report', label: 'Customer rates', report: 'CustomerRates' },
          { key: 'url:docs', kind: 'url', label: 'Docs', url: '/docs' },
          { key: 'url:help', kind: 'url', label: 'Help', url: 'https://example.com/help' },
        ] },
      ] },
      { key: 'desk', label: 'My desk', icon: null, app: null, source: 'custom', groups: [
        { key: 'shortcuts', label: 'Shortcuts', icon: null, items: [{ key: 'model:customer', kind: 'model', label: 'Customers', model: 'customer', view: 'list', filters: null }] },
      ] },
    ] satisfies WorkspaceSchema[];
    return schema;
  }
  /** GET /api/_controls/workspaces for someone the routes answer. */
  const listing: Recorded = { status: 200, etag: null, body: { items: [], problems: [] } };
  const routes = (schema = declared()): Route[] => [
    ['GET', /\/api\/auth\/session$/, invoice.session],
    ['GET', /\/api\/schema$/, schema],
    ['GET', /\/api\/invoice\?/, invoice.invoices],
    ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
    ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
    ['GET', /\/api\/invoice\/list_tabs/, invoice.invoice_list_tabs],
    ['GET', /\/api\/customer\?/, screen.customers_page1],
  ];

  describe('workspaceNav from declared workspaces', () => {
    it('maps groups and items to sections and shortcuts, with views, filters, endpoints and addresses', () => {
      const nav = workspaceNav(declared().body as AppSchema, links);
      expect(nav.workspaces.map(workspace => [workspace.key, workspace.label, workspace.icon, workspace.source])).toEqual([
        ['billing', 'Billing', 'receipt', 'declared'], ['reports', 'Reports', 'chart-column', 'declared'], ['desk', 'My desk', 'layers', 'custom']]);
      const [billing, reports] = nav.workspaces;
      expect(billing.sections.map(section => [section.key, section.label, section.icon])).toEqual([['invoices', 'Invoices', 'file-text'], ['people', 'Customers', 'layers']]);
      expect(billing.sections[0].items.map(item => [item.key, item.href, item.model ?? null])).toEqual([
        ['model:invoice', '/app/invoice', 'invoice'],
        ['model:invoice:board', '/app/invoice?view=board', null],
        // An equality on the list tabs field opens that tab.
        ['model:invoice:issued', '/app/invoice?tab=issued', null],
      ]);
      // A Boolean equality goes in ?f= as the filter rows write it back; an endpoint shortcut has no address.
      expect(billing.sections[1].items.map(item => [item.label, item.href, item.api ?? null])).toEqual([
        ['Customers', '/app/customer', null], ['VIP customers', `/app/customer?${new URLSearchParams({ f: '[["vip","yes",null]]' })}`, null], ['Quick customer', '', 'app.quick_customer']]);
      expect(reports.sections[0].items.map(item => [item.href, Boolean(item.external)])).toEqual([['/reports/CustomerRates', false], ['/docs', false], ['https://example.com/help', true]]);
    });

    it('keeps Select equalities and other conditions in the list form', () => {
      const model = { name: 'x', fields: [{ name: 'kind', type: 'select', label: 'Kind' }, { name: 'n', type: 'integer', label: 'N' }] } as unknown as ScreenModel;
      expect(listQuery(model, 'list', [['kind', 'eq', 'a'], ['n', 'gte', 3], { child: 'lines', match: 'any', where: [['qty', 'gt', 1]] }])).toEqual({
        f: JSON.stringify([['kind', 'in', ['a']], ['n', 'gte', 3], { child: 'lines', match: 'any', where: [['qty', 'gt', 1]] }]) });
      expect(listQuery(model, 'board', null)).toEqual({ view: 'board' });
    });

    it('matches only the shortcut whose view, tab and filters are exactly the address\'s', () => {
      const nav = workspaceNav(declared().body as AppSchema, links);
      const label = (path: string) => activeShortcut(nav, path)?.item.label ?? null;
      expect(label('/app/invoice')).toBe('Invoices');
      // Search, sort and page don't count; the order of the parts doesn't either.
      expect(label('/app/invoice?sort=-number&view=board&q=a&page=2')).toBe('Board');
      expect(label('/app/invoice?q=a&tab=issued')).toBe('Issued');
      // A record open in the side panel marks none, a new one too.
      expect(label('/app/invoice?tab=issued&open=000000000001a')).toBeNull();
      expect(label('/app/invoice?open=new')).toBeNull();
      // A tab or filter no shortcut names marks none, not the plain list.
      expect(label('/app/invoice?tab=paid')).toBeNull();
      expect(label('/app/invoice?tab=issued&view=board')).toBeNull();
      expect(label(`/app/customer?f=${encodeURIComponent('[["vip", "yes", null]]')}`)).toBe('VIP customers');
      expect(label(`/app/customer?f=${encodeURIComponent('[["vip","no",null]]')}`)).toBeNull();
      // A record, a new record and a record's view mark none.
      expect(label('/app/invoice/000000000001a?rtab=details')).toBeNull();
      expect(label('/app/invoice/new')).toBeNull();
      expect(label('/app/invoice/000000000001a/view')).toBeNull();
      expect(label('/docs')).toBe('Docs');
      expect(label('/settings')).toBeNull();
    });

    it('opens a plain shortcut on All when the list has a default tab, and never marks a shortcut for that default', () => {
      const schema = declared().body;
      schema.models.find((model: any) => model.name === 'invoice').list_tabs.default = 'issued';
      const nav = workspaceNav(schema as AppSchema, links);
      // A shortcut opens exactly what it names: the plain list and the board say All, the tab shortcut its tab.
      expect(nav.workspaces[0].sections[0].items.map(item => [item.label, item.href, item.model ?? null])).toEqual([
        ['Invoices', '/app/invoice?tab=all', 'invoice'], ['Board', '/app/invoice?view=board&tab=all', null], ['Issued', '/app/invoice?tab=issued', null]]);
      const label = (path: string) => activeShortcut(nav, path)?.item.label ?? null;
      expect(label('/app/invoice?tab=all')).toBe('Invoices');
      expect(label('/app/invoice?tab=issued')).toBe('Issued');
      // Reached without ?tab= (search, a link), the list opens on its default tab and no shortcut is marked.
      expect(label('/app/invoice')).toBeNull();
      // Nor does a record.
      expect(label('/app/invoice/000000000001a')).toBeNull();
      // The fallback's shortcuts say All too.
      delete schema.workspaces;
      expect(workspaceNav(schema as AppSchema, links).workspaces.flatMap(workspace => workspace.sections.flatMap(section => section.items))
        .find(item => item.model === 'invoice')?.href).toBe('/app/invoice?tab=all');
    });

    it('keeps the fallback only for a server without workspaces', () => {
      const schema = declared().body;
      schema.workspaces = [];
      expect(workspaceNav(schema, links).workspaces).toEqual([]);
      delete schema.workspaces;
      expect(workspaceNav(schema, links).workspaces.length).toBeGreaterThan(0);
    });
  });

  describe('the sidebar with declared workspaces', () => {
    it('shows the groups, highlights the shortcut the address picks out, and lists custom workspaces in the switcher', async () => {
      const { host } = start(routes(), '/app/invoice?tab=issued');
      await until(() => expect(host.querySelector('.nav-sc.active')).not.toBeNull());
      const sections = [...host.querySelectorAll('.nav-sec')].map(group => [text(group.querySelector('.nav-sec-h .lbl')), [...group.querySelectorAll('.nav-sc .lbl')].map(text)]);
      expect(sections).toEqual([['Invoices', ['Invoices', 'Board', 'Issued']], ['Customers', ['Customers', 'VIP customers', 'Quick customer']]]);
      expect(text(host.querySelector('.nav-sc.active .lbl'))).toBe('Issued');
      expect(host.querySelectorAll('.sidebar [aria-current="page"]').length).toBe(1);
      click(byText(host, '.nav-sc', 'Board'));
      await until(() => expect(location.search).toBe('?view=board'));
      await until(() => expect(text(host.querySelector('.nav-sc.active .lbl'))).toBe('Board'));
      // The endpoint shortcut is a button.
      expect(byText(host, '.nav-sc', 'Quick customer')!.tagName).toBe('BUTTON');

      click(host.querySelector('.app-switch'));
      const tiles = [...document.querySelectorAll<HTMLButtonElement>('.ws-pop .ws-item')];
      expect(tiles.map(text)).toEqual(['Billing', 'Reports', 'My desk']);
      // Without the Customize workspaces access (the route answers 404) there is no Customize button.
      await until(() => expect(document.querySelector('.ws-pop .ws-edit')).toBeNull());
      click(tiles[2]);
      await until(() => expect(location.pathname).toBe('/app/customer'));
      expect(text(host.querySelector('.app-switch .as-text b'))).toBe('My desk');
    });

    it('marks only the clicked shortcut on a list with a default tab, and none when the list is reached without a tab', async () => {
      const schema = declared();
      schema.body.models.find((model: any) => model.name === 'invoice').list_tabs.default = 'issued';
      const { host } = start(routes(schema), '/app/invoice');
      const tabOf = () => text(host.querySelector('.ev-list [role="tab"][aria-selected="true"]'));
      const marked = () => [...host.querySelectorAll('.sidebar [aria-current="page"]')].map(item => text(item.querySelector('.lbl')));
      // Reached without ?tab=: the default tab, and nothing marked, its section included.
      await until(() => expect(tabOf()).toMatch(/^Issued/));
      expect(location.search).toBe('');
      expect(marked()).toEqual([]);
      expect(host.querySelector('.nav-sec.on')).toBeNull();
      // The plain shortcut opens All, and only it is marked.
      click(byText(host, '.nav-sc', 'Invoices'));
      await until(() => expect(tabOf()).toMatch(/^All invoices/));
      expect(location.search).toBe('?tab=all');
      await until(() => expect(marked()).toEqual(['Invoices']));
      // The tab shortcut opens its tab, the default one, and keeps it in the address, so only it is marked.
      click(byText(host, '.nav-sc', 'Issued'));
      await until(() => expect(tabOf()).toMatch(/^Issued/));
      expect(location.search).toBe('?tab=issued');
      await until(() => expect(marked()).toEqual(['Issued']));
      // Choosing another tab in the list leaves the shortcut behind.
      click(byText(host, '.ev-list [role="tab"]', /^All invoices/));
      await until(() => expect(marked()).toEqual(['Invoices']));
      click(byText(host, '.ev-list [role="tab"]', /^Issued/));
      await until(() => expect(location.search).toBe(''));
      expect(marked()).toEqual([]);
    });

    it('keeps the workspace when a page of another one opens, and the breadcrumb\'s workspace crumb switches to it', async () => {
      const { host, router } = start(routes(), '/app/customer');
      const workspace = () => text(host.querySelector('.app-switch .as-text b'));
      const marked = () => [...host.querySelectorAll('.sidebar [aria-current="page"]')].map(item => text(item.querySelector('.lbl')));
      // A fresh tab opens on the page's first declared workspace.
      await until(() => expect(workspace()).toBe('Billing'));
      click(host.querySelector('.app-switch'));
      click([...document.querySelectorAll<HTMLButtonElement>('.ws-pop .ws-tile, .ws-item')].find(item => text(item) === 'My desk')!);
      await until(() => expect(workspace()).toBe('My desk'));
      await until(() => expect(marked()).toEqual(['Customers']));
      // Invoices belong to Billing only: the sidebar stays on My desk with nothing marked.
      void router.navigate('/app/invoice');
      await until(() => expect(text(host.querySelector('.crumbs .cur'))).toBe('Invoices'));
      expect(workspace()).toBe('My desk');
      expect(marked()).toEqual([]);
      // The first crumb names the page's workspace, as a link to the page; clicking it shows that workspace.
      const crumb = host.querySelector<HTMLAnchorElement>('.crumbs a.ws-crumb')!;
      expect(text(crumb)).toBe('Billing');
      expect(crumb.getAttribute('href')).toBe('/app/invoice');
      click(crumb);
      await until(() => expect(workspace()).toBe('Billing'));
      expect(location.pathname).toBe('/app/invoice');
      await until(() => expect(marked()).toEqual(['Invoices']));
    });

    it('keeps the chosen workspace over a reload of the tab, and a fresh tab opens on the page\'s', async () => {
      const first = start(routes(), '/app/customer');
      await until(() => expect(text(first.host.querySelector('.app-switch .as-text b'))).toBe('Billing'));
      click(first.host.querySelector('.app-switch'));
      click([...document.querySelectorAll<HTMLButtonElement>('.ws-pop .ws-tile, .ws-item')].find(item => text(item) === 'My desk')!);
      await until(() => expect(text(first.host.querySelector('.app-switch .as-text b'))).toBe('My desk'));
      void first.router.navigate('/app/invoice');
      await until(() => expect(location.pathname).toBe('/app/invoice'));
      const kept = Object.entries({ ...sessionStorage }).find(([key]) => key.endsWith('.nav.workspace'))!;
      expect(kept[1]).toBe('desk');
      // A reload: the tab's sessionStorage survives, and the workspace with it.
      stopAll();
      sessionStorage.setItem(kept[0], kept[1]);
      const again = start(routes(), '/app/invoice');
      await until(() => expect(text(again.host.querySelector('.crumbs .cur'))).toBe('Invoices'));
      expect(text(again.host.querySelector('.app-switch .as-text b'))).toBe('My desk');
      // A fresh tab (no sessionStorage) opens on the page's own workspace.
      stopAll();
      const fresh = start(routes(), '/app/invoice');
      await until(() => expect(text(fresh.host.querySelector('.crumbs .cur'))).toBe('Invoices'));
      expect(text(fresh.host.querySelector('.app-switch .as-text b'))).toBe('Billing');
    });

    it('opens on the page\'s workspace when sessionStorage is blocked', async () => {
      const real = Object.getOwnPropertyDescriptor(window, 'sessionStorage')!;
      Object.defineProperty(window, 'sessionStorage', { configurable: true, get() { throw new DOMException('blocked', 'SecurityError'); } });
      try {
        const { host } = start(routes(), '/app/invoice');
        await until(() => expect(text(host.querySelector('.crumbs .cur'))).toBe('Invoices'));
        expect(text(host.querySelector('.app-switch .as-text b'))).toBe('Billing');
        // Switching still works; nothing is remembered.
        click(host.querySelector('.app-switch'));
        click([...document.querySelectorAll<HTMLButtonElement>('.ws-pop .ws-tile, .ws-item')].find(item => text(item) === 'My desk')!);
        await until(() => expect(text(host.querySelector('.app-switch .as-text b'))).toBe('My desk'));
      } finally { Object.defineProperty(window, 'sessionStorage', real); }
    });

    it('marks no shortcut on a new record page, and shows a page crumb that repeats the workspace\'s name once', async () => {
      const schema = declared();
      schema.body.workspaces[0].label = 'Invoices';
      const { host } = start(routes(schema), '/app/invoice/new');
      await until(() => expect(host.querySelector('.crumbs .cur')).not.toBeNull());
      expect(host.querySelectorAll('.sidebar [aria-current="page"], .sidebar .nav-sc.active, .sidebar .nav-sec.on').length).toBe(0);
      // The page's "Invoices" crumb repeats the workspace crumb: they are one, opening the list and showing the workspace.
      const links = [...host.querySelectorAll<HTMLAnchorElement>('.crumbs a')];
      expect(links.map(link => [text(link), link.getAttribute('href'), link.classList.contains('ws-crumb')])).toEqual([['Invoices', '/app/invoice', true]]);
      click(host.querySelector('.app-switch'));
      click([...document.querySelectorAll<HTMLButtonElement>('.ws-pop .ws-item')].find(item => text(item) === 'My desk')!);
      await until(() => expect(text(host.querySelector('.app-switch .as-text b'))).toBe('My desk'));
      history.back();
      await until(() => expect(location.pathname).toBe('/app/invoice/new'));
      await until(() => expect(text(host.querySelector('.app-switch .as-text b'))).toBe('My desk'));
      click(host.querySelector('.crumbs a.ws-crumb'));
      await until(() => expect(location.pathname).toBe('/app/invoice'));
      await until(() => expect(text(host.querySelector('.app-switch .as-text b'))).toBe('Invoices'));
    });

    it('opens the prompt an endpoint returns from its shortcut', async () => {
      const { host, sent } = start(routes(), '/app/customer');
      await until(() => expect(byText(host, '.nav-sc', 'Quick customer')).toBeTruthy());
      click(byText(host, '.nav-sc', 'Quick customer'));
      await until(() => expect(requests(sent, 'POST', /\/api\/_services\/app\.quick_customer$/).length).toBeGreaterThan(0));
    });

    it('offers Customize in the switcher to people who may customize workspaces', async () => {
      const { host } = start([...routes(), ['GET', /\/api\/_settings\/me$/, screen.settings_me], ['GET', /\/api\/_controls\/workspaces$/, listing]], '/app/invoice');
      await until(() => expect(host.querySelector('.app-switch')).not.toBeNull());
      click(host.querySelector('.app-switch'));
      await until(() => expect(text(document.querySelector('.ws-pop .ws-edit'))).toBe('Customize'));
    });

    // GET /api/_settings/me reports customize_workspaces; the switcher never asks the route to find out.
    const me = (customize: boolean): Recorded => {
      const value = copy(screen.settings_me);
      value.body.customize_workspaces = customize;
      return value;
    };
    const openSwitcher = async (settings: Recorded) => {
      const started = start([...routes(), ['GET', /\/api\/_settings\/me$/, settings], ['GET', /\/api\/_controls\/workspaces$/, listing]], '/app/invoice');
      await until(() => expect(started.host.querySelector('.app-switch')).not.toBeNull());
      click(started.host.querySelector('.app-switch'));
      await until(() => expect(document.querySelectorAll('.ws-pop .ws-item').length).toBe(3));
      return started;
    };

    it('shows Customize when settings say the person may customize, without asking the route', async () => {
      const { sent } = await openSwitcher(me(true));
      await until(() => expect(text(document.querySelector('.ws-pop .ws-edit'))).toBe('Customize'));
      expect(requests(sent, 'GET', /\/api\/_controls\/workspaces$/)).toEqual([]);
    });

    it('hides Customize when settings say the person may not, without asking the route', async () => {
      const { sent } = await openSwitcher(me(false));
      // The route would answer here, so a probe would show the button.
      await flush();
      expect(document.querySelector('.ws-pop .ws-edit')).toBeNull();
      expect(requests(sent, 'GET', /\/api\/_controls\/workspaces$/)).toEqual([]);
    });

  });

  describe('the Explorer ledger reports', () => {
    it('shows a Ledger reports view only when a ledger report exists, searchable, in the same cards', async () => {
      const { host } = start(routes(), '/?explorer=ledger');
      await until(() => expect(host.querySelector('.ex-card')).not.toBeNull());
      expect([...host.querySelectorAll('.ex-views button')].map(text)).toEqual(['Reports', 'Ledger reports', 'Data', 'Dashboards']);
      expect([...host.querySelectorAll('.ex-card b')].map(text)).toEqual(['Balances']);
      expect(host.querySelector('.ex-card')!.getAttribute('href')).toBe('/reports/Balances');
      expect((host.querySelector('.ev-explorer .ex-tools') as HTMLElement).hidden).toBe(false);
      stopAll();
      const plain = declared();
      plain.body.reports = plain.body.reports.filter((report: any) => report.source_kind !== 'ledger');
      const again = start(routes(plain), '/?explorer=ledger');
      await until(() => expect(again.host.querySelector('.ex-views')).not.toBeNull());
      expect([...again.host.querySelectorAll('.ex-views button')].map(text)).toEqual(['Reports', 'Data', 'Dashboards']);
      // An old link to the view opens Reports.
      expect(text(again.host.querySelector('.ex-views [aria-pressed="true"], .ex-views [aria-checked="true"], .ex-views .on'))).toBe('Reports');
    });
  });

  describe('the navigation icons', () => {
    it('maps each kind to one icon of the icon set, and the shell and Explorer views too', () => {
      const kinds = Object.keys(KIND_ICONS) as ShortcutKind[];
      expect(kinds).toEqual(['list', 'board', 'report', 'dashboard', 'prompt', 'link']);
      // One icon per kind, never shared between kinds.
      expect(new Set(Object.values(KIND_ICONS)).size).toBe(kinds.length);
      for (const name of [...Object.values(KIND_ICONS), ...Object.values(SHELL_ICONS), ...Object.values(EXPLORER_ICONS)]) expect(ICONS[name], name).toBeDefined();
      expect(kindOf({ kind: 'model', view: 'list' })).toBe('list');
      expect(kindOf({ kind: 'model', view: 'board' })).toBe('board');
      expect(kindOf({ kind: 'report' })).toBe('report');
      expect(kindOf({ kind: 'api' })).toBe('prompt');
      expect(kindOf({ kind: 'url' })).toBe('link');
      // The editor's added shortcuts have no kind, only a spec.
      expect(kindOf({ model: 'task', view: 'board' })).toBe('board');
      expect(kindOf({ url: 'https://example.com' })).toBe('link');
    });

    it('gives every shortcut its kind\'s icon, whatever the model, and a filtered list the list icon', () => {
      const nav = workspaceNav(declared().body as AppSchema, links);
      const icons = nav.workspaces.slice(0, 2).map(workspace => workspace.sections.map(section => section.items.map(item => [item.kind, item.icon])));
      expect(icons).toEqual([
        [[['list', 'list'], ['board', 'square-kanban'], ['list', 'list']], [['list', 'list'], ['list', 'list'], ['prompt', 'sticky-note']]],
        [[['report', 'chart-column'], ['link', 'link'], ['link', 'link']]],
      ]);
      // Group icons stay as declared.
      expect(nav.workspaces[0].sections.map(section => section.icon)).toEqual(['file-text', 'layers']);
    });

    it('draws the kind\'s icon at the start of each shortcut row in the parent\'s colour, the active row a white card, and in the collapsed sidebar with a tooltip', async () => {
      const { host } = start(routes(), '/app/invoice?tab=issued');
      await until(() => expect(host.querySelector('.nav-sc.active')).not.toBeNull());
      const rows = [...host.querySelectorAll<HTMLElement>('.nav-sc')];
      expect(rows.map(row => row.getAttribute('data-kind'))).toEqual(['list', 'board', 'list', 'list', 'list', 'prompt']);
      for (const row of rows) {
        // The icon comes first, in place of the dot bullet.
        expect(row.firstElementChild!.classList.contains('nav-ic')).toBe(true);
        expect(row.firstElementChild!.innerHTML).toBe(Icon(KIND_ICONS[row.getAttribute('data-kind') as ShortcutKind]).innerHTML);
        expect(row.querySelector('.nav-dot')).toBeNull();
      }
      const active = host.querySelector('.nav-sc.active')!;
      expect(active.firstElementChild!.classList.contains('nav-ic')).toBe(true);
      // The icon takes the parent's colour; the active row is a white card with a border and the list card's corners,
      // with no drop shadow, marked on the guide line.
      const css = node.getBuiltinModule('node:fs').readFileSync(`${node.cwd()}/src/evlet/ui/styles.css`, 'utf8');
      expect(css).toContain('.nav-sc .nav-ic{color:var(--nav-tint,var(--fg-3))}');
      expect(css).toContain('.sidebar .nav-item.active{background:var(--side-on);color:var(--fg);border-radius:var(--r-card);box-shadow:inset 0 0 0 1px var(--border-strong)}');
      expect(css).not.toMatch(/\.sidebar \.nav-item\.active{[^}]*shadow-sm/);
      expect(css).toContain('.nav-item.nav-sc.active::before{');
      expect((active.closest('.nav-sec') as HTMLElement).style.getPropertyValue('--nav-tint')).toMatch(/^var\(--t-[a-z]+\)$/);
      // Collapsed: the same icons, each with its name in a tooltip.
      click(host.querySelector('.side-edge'));
      await until(() => expect(host.querySelector('.app.collapsed')).not.toBeNull());
      const board = byText(host, '.nav-sc', 'Board')!;
      expect(board.querySelector('svg.nav-ic')).not.toBeNull();
      board.dispatchEvent(new MouseEvent('mouseenter'));
      await until(() => expect(text(document.querySelector('.tip'))).toBe('Board'));
    });

    it('shows the kind\'s icon beside each item in the workspace editor, with no icon picker', async () => {
      const editorRoutes: Route[] = [...routes(), ['GET', /\/api\/_settings\/me$/, screen.settings_me], ['GET', /\/api\/_controls\/workspaces$/, { status: 200, etag: null, body: { items: [
        { key: 'billing', label: 'Billing', source: 'declared', app: 'app', override: null, changed_by: null, changed_at: null,
          declared: declared().body.workspaces[0], effective: declared().body.workspaces[0] }], problems: [] } }]];
      const { host } = start(editorRoutes, '/app/invoice');
      await until(() => expect(host.querySelector('.app-switch')).not.toBeNull());
      click(host.querySelector('.app-switch'));
      await until(() => expect(document.querySelector('.ws-pop .ws-edit')).not.toBeNull());
      click(document.querySelector('.ws-pop .ws-edit'));
      await until(() => expect(document.querySelectorAll('.wse-item').length).toBe(6));
      const kinds = [...document.querySelectorAll('.wse-item .wse-kind')].map(icon => icon.innerHTML);
      expect(kinds).toEqual(['list', 'board', 'list', 'list', 'list', 'prompt'].map(kind => Icon(KIND_ICONS[kind as ShortcutKind]).innerHTML));
      expect(document.querySelector('.wse-modal [aria-label*="icon" i]')).toBeNull();
    });
  });

  describe('the top bar', () => {
    it('puts the history button on the right, between search and notifications, and the breadcrumb above the page title', async () => {
      const { host } = start(routes(), '/app/invoice');
      await until(() => expect(host.querySelector('.page-crumbs .cur')).not.toBeNull());
      const history = host.querySelector<HTMLElement>('.topbar .rec-btn')!;
      expect(history.parentElement!.classList.contains('top-actions')).toBe(true);
      expect(history.previousElementSibling!.classList.contains('top-search')).toBe(true);
      // The breadcrumb is not in the top bar: it is a small line in the main area, directly above the list's title,
      // "Billing / Invoices" with a slash between, the workspace crumb first.
      expect(host.querySelector('.topbar .crumbs, .topbar nav[aria-label="Breadcrumbs"]')).toBeNull();
      const crumbs = host.querySelector<HTMLElement>('.view .ev-list > nav.page-crumbs')!;
      expect(crumbs.nextElementSibling!.classList.contains('ph')).toBe(true);
      expect([...crumbs.children].map(child => text(child))).toEqual(['Billing', '/', 'Invoices']);
      expect(crumbs.querySelector('a.ws-crumb')).not.toBeNull();
      expect(history.querySelector('svg')!.innerHTML).toBe(Icon(SHELL_ICONS.history).innerHTML);
      expect(history.getAttribute('aria-label')).toBe('Recent records');
      history.dispatchEvent(new MouseEvent('mouseenter'));
      await until(() => expect(text(document.querySelector('.tip'))).toBe('Recent records'));
      // Arrow down still opens its menu.
      press(history, 'ArrowDown');
      await until(() => expect(document.querySelector('.rec-pop')).not.toBeNull());
    });

    it('shows one search button in the top bar and puts the Explorer button at the end of the palette\'s field', async () => {
      const { host } = start(routes(), '/app/invoice');
      await until(() => expect(host.querySelector('.top-search')).not.toBeNull());
      const box = host.querySelector<HTMLElement>('.top-search')!;
      const buttons = [...box.querySelectorAll<HTMLButtonElement>('button')];
      expect(buttons.map(button => [button.className, button.getAttribute('aria-label')])).toEqual([['ts-search', 'Search']]);
      // No Explorer part, no divider, and no Explorer button anywhere in the top bar.
      expect(box.querySelector('.ts-explorer, .ts-div')).toBeNull();
      expect(host.querySelector('.topbar [aria-label="Explorer"]')).toBeNull();
      buttons[0].dispatchEvent(new MouseEvent('mouseenter'));
      // jsdom is not a Mac: the key reads Ctrl+K (duplicate.test.ts covers both).
      await until(() => expect(text(document.querySelector('.tip'))).toBe('Search Ctrl+K'));
      click(buttons[0]);
      await until(() => expect(document.querySelector('.palette')).not.toBeNull());
      // In the palette: an icon-only Explorer button right after the field, so Tab reaches it from there.
      const field = document.querySelector<HTMLInputElement>('.palette .pal-in input')!;
      const explorer = document.querySelector<HTMLButtonElement>('.palette .pal-in .pal-ex')!;
      expect(field.nextElementSibling).toBe(explorer);
      expect(explorer.tagName).toBe('BUTTON');
      expect(explorer.getAttribute('tabindex')).toBeNull();
      expect(explorer.getAttribute('aria-label')).toBe('Explorer');
      expect(text(explorer)).toBe('');
      expect(explorer.querySelector('svg')!.innerHTML).toBe(Icon(SHELL_ICONS.explorer).innerHTML);
      explorer.dispatchEvent(new MouseEvent('mouseenter'));
      await until(() => expect(text(document.querySelector('.tip'))).toBe('Explorer G E'));
      explorer.dispatchEvent(new MouseEvent('mouseleave'));
      explorer.dispatchEvent(new Event('focus'));
      await until(() => expect(text(document.querySelector('.tip'))).toBe('Explorer G E'));
    });

    it('marks a URL shortcut only on its own address, so the Explorer is never marked twice', async () => {
      const schema = declared();
      schema.body.workspaces[1].groups[0].items.push({ key: 'url:all_reports', kind: 'url', label: 'All reports', url: '/?explorer=reports' });
      const nav = workspaceNav(schema.body as AppSchema, links);
      const label = (path: string) => activeShortcut(nav, path)?.item.label ?? null;
      expect(label('/?explorer=reports')).toBe('All reports');
      expect(label('/?explorer=data')).toBeNull();
      expect(label('/?explorer=reports&q=stock')).toBeNull();
      expect(label('/')).toBeNull();

      const { host } = start(routes(schema), '/?explorer=data');
      await until(() => expect(host.querySelector('.ex-card')).not.toBeNull());
      // The top bar has no Explorer button to mark.
      expect(host.querySelector('.top-search .ts-explorer')).toBeNull();
      expect(host.querySelectorAll('.sidebar .active, .sidebar [aria-current="page"]').length).toBe(0);
    });
  });
});

// The workspace editor (docs/ui.md, Customizing workspaces): reorder, hide and rename, add a shortcut, reset, and
// the server's 422 problems beside the rows they name. It talks to the Controls workspace routes.
describe('the workspace editor', () => {
  afterEach(stopAll);

  const billing: WorkspaceSchema = { key: 'billing', label: 'Billing', icon: 'receipt', app: 'app', source: 'declared', groups: [
    { key: 'invoices', label: 'Invoices', icon: null, items: [
      { key: 'model:invoice', kind: 'model', label: 'Invoices', model: 'invoice', view: 'list', filters: null },
      { key: 'model:invoice:board', kind: 'model', label: 'Board', model: 'invoice', view: 'board', filters: null },
    ] },
    { key: 'people', label: 'Customers', icon: null, items: [
      { key: 'model:customer', kind: 'model', label: 'Customers', model: 'customer', view: 'list', filters: null },
    ] },
  ] };
  const entry = (override: ListingItem['override'] = null): ListingItem => ({ key: 'billing', label: 'Billing', source: 'declared', app: 'app', override,
    changed_by: override ? 'admin' : null, changed_at: override ? 1 : null, declared: billing, effective: billing });

  describe('the editor model', () => {
    it('lays a saved override over the declared groups, keeping hidden rows and declared labels', () => {
      const view = editable(entry({ label: 'Money', groups: [{ key: 'people', items: [{ key: 'model:invoice:board', hidden: true }, { shortcut: { url: '/docs', label: 'Docs' } }] }] }));
      expect(view.label).toBe('Money');
      expect(view.groups.map(group => [group.key, group.items.map(item => [item.key ?? item.shortcut?.url, item.label, item.hidden])])).toEqual([
        ['people', [['model:invoice:board', 'Board', true], ['/docs', 'Docs', false], ['model:customer', 'Customers', false]]],
        ['invoices', [['model:invoice', 'Invoices', false]]],
      ]);
    });

    it('sends only what differs, and a view equal to the declared one is a reset', () => {
      const view = editable(entry());
      expect(isDeclared(view, entry())).toBe(true);
      view.groups.reverse();
      view.groups[1].items[0].label = 'All invoices';
      view.groups[1].items[1].hidden = true;
      expect(overrideOf(view)).toEqual({ groups: [
        { key: 'people', items: [{ key: 'model:customer' }] },
        { key: 'invoices', items: [{ key: 'model:invoice', label: 'All invoices' }, { key: 'model:invoice:board', hidden: true }] },
      ] });
      expect(isDeclared(view, entry())).toBe(false);
    });

    it('makes keys for new workspaces and places 422 problems on their rows', () => {
      expect(keyOf('Sales desk', new Set(['sales_desk']))).toBe('sales_desk_2');
      expect(keyOf('2026 plan', new Set())).toBe('w_2026_plan');
      const found = problemsAt({ 'groups.0.items.2.shortcut': 'Unknown model', 'groups.1.label': 'Too long', label: 'Empty', _form: 'Send an object' });
      expect(found.form).toEqual(['Name: Empty', 'Send an object']);
      expect([...found.at]).toEqual([['groups.0.items.2', ['Unknown model']], ['groups.1', ['Too long']]]);
    });
  });

  describe('the editor dialog', () => {
    function routes(answer: (sent: Sent) => any) {
      const schema = copy(invoice.schema);
      schema.body.workspaces = [billing];
      return [
        ['GET', /\/api\/auth\/session$/, invoice.session],
        ['GET', /\/api\/schema$/, schema],
        ['GET', /\/api\/invoice\?/, invoice.invoices],
        ['GET', /\/api\/invoice\/(measures|aggregate|list_tabs)/, { status: 200, etag: null, body: { measures: {}, items: [], group_by: [] } }],
        ['GET', /\/api\/customer\?/, screen.customers_page1],
        ['GET', /\/api\/_settings\/me$/, screen.settings_me],
        ['GET', /\/api\/_controls\/workspaces$/, { status: 200, etag: null, body: { items: [entry()], problems: [] } }],
        ['PUT', /\/api\/_controls\/workspaces\/[a-z_0-9]+$/, answer],
        ['DELETE', /\/api\/_controls\/workspaces\/billing$/, { status: 200, etag: null, body: { items: [entry()], problems: [] } }],
      ] as Route[];
    }
    const ok = { status: 200, etag: null, body: { items: [entry({ groups: [] })], problems: [] } };
    async function open(answer: (sent: Sent) => any = () => ok) {
      const started = start(routes(answer), '/app/invoice');
      await until(() => expect(started.host.querySelector('.app-switch')).not.toBeNull());
      click(started.host.querySelector('.app-switch'));
      await until(() => expect(document.querySelector('.ws-pop .ws-edit')).not.toBeNull());
      click(document.querySelector('.ws-pop .ws-edit'));
      await until(() => expect(document.querySelector('.wse')).not.toBeNull());
      return started;
    }
    const groups = () => [...document.querySelectorAll('.wse-group')].map(group => [
      (group.querySelector('.wse-gh .wse-name') as HTMLInputElement).value,
      [...group.querySelectorAll('.wse-item .wse-name')].map(input => (input as HTMLInputElement).value)]);
    const save = () => click(byText(document.body, '.modal-f button', 'Save'));
    const body = (sent: Sent[], method: string) => { const sentBody = requests(sent, method, /_controls\/workspaces\//).pop()!.body; return typeof sentBody === 'string' ? JSON.parse(sentBody) : sentBody; };

    it('reorders, hides and renames, then saves the override and reloads the sidebar', async () => {
      const { sent } = await open();
      expect(groups()).toEqual([['Invoices', ['Invoices', 'Board']], ['Customers', ['Customers']]]);
      // Move the Customers group up with the keyboard.
      const grip = document.querySelectorAll<HTMLElement>('[data-drag-handle="ws-group"]')[1];
      press(grip, ' ');
      press(grip, 'ArrowUp');
      press(grip, ' ');
      expect(groups().map(group => group[0])).toEqual(['Customers', 'Invoices']);
      click(document.querySelector('[aria-label="Hide Board"]'));
      typeInto(document.querySelectorAll<HTMLInputElement>('.wse-item .wse-name')[1], 'All invoices');
      save();
      await until(() => expect(requests(sent, 'PUT', /_controls\/workspaces\/billing$/)).toHaveLength(1));
      expect(body(sent, 'PUT')).toEqual({ groups: [
        { key: 'people', items: [{ key: 'model:customer' }] },
        { key: 'invoices', items: [{ key: 'model:invoice', label: 'All invoices' }, { key: 'model:invoice:board', hidden: true }] },
      ] });
      // The sidebar follows the schema read again after the save.
      await until(() => expect(requests(sent, 'GET', /\/api\/schema$/).length).toBe(2));
      await until(() => expect(document.querySelector('.toast')?.textContent).toContain('Saved Billing'));
    });

    it('adds a shortcut and shows the server\'s 422 problem beside it', async () => {
      const { sent } = await open(() => ({ status: 422, etag: null, body: { error: 'Check the workspace', fields: { 'groups.1.items.1.shortcut': 'Unknown model nope' } } }));
      click(byText(document.querySelectorAll('.wse-group')[1] as HTMLElement, '.wse-add', 'Add shortcut'));
      const form = document.querySelector('.wse-new')!;
      const opens = form.querySelector<HTMLSelectElement>('select[aria-label="Opens"]')!;
      opens.value = 'url';
      opens.dispatchEvent(new Event('change', { bubbles: true }));
      await until(() => expect(form.querySelector('input[aria-label="Address"]')).not.toBeNull());
      typeInto(form.querySelector<HTMLInputElement>('input[aria-label="Address"]')!, '/docs');
      typeInto(form.querySelector<HTMLInputElement>('input[aria-label="Label"]')!, 'Docs');
      click(byText(form as HTMLElement, 'button', 'Add'));
      expect(groups()[1]).toEqual(['Customers', ['Customers', 'Docs']]);
      save();
      await until(() => expect(text(document.querySelectorAll('.wse-group')[1].querySelectorAll('.wse-item')[1].querySelector('.wse-err'))).toBe('Unknown model nope'));
      expect(body(sent, 'PUT').groups[1].items[1]).toEqual({ shortcut: { url: '/docs', label: 'Docs' } });
    });

    it('resets to the declared workspace after asking', async () => {
      const { sent } = await open();
      click(byText(document.body, '.modal-f button', 'Reset to declared'));
      await until(() => expect(byText(document.body, '.modal-f button', /^Reset$/)).toBeTruthy());
      click(byText(document.body, '.modal-f button', /^Reset$/));
      await until(() => expect(requests(sent, 'DELETE', /_controls\/workspaces\/billing$/)).toHaveLength(1));
    });
  });
});
