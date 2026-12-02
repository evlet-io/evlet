// Generated list pages: columns, paging, sorting, search, filters, tabs, bulk changes, the board, the list card,
// measure cards and their trends, loading states, phones, and the CSV import.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { adminRoutes, byText, click, invoice, lastToast, press, recorded, requests, screen, start, stopAll, text, typeInto, until, type Route } from './screens-helpers';
import { copy, id, type Sent, type Recorded } from './server';
import { trendValues } from '../app/meta';
import { type ImportInfo } from '../app/client';
import { PHONE_LIST } from '../app/list-page';
import { csvHeader, guessMapping } from '../app/import-dialog';
import { flush, deferred, media, restoreMedia } from './app-helpers';

describe('the list page', () => {
  afterEach(() => { vi.useRealTimers(); stopAll(); });

  const query = (sent: Sent) => Object.fromEntries(new URL(sent.url, 'http://x').searchParams);
  const listCalls = (sent: Sent[], model: string) => requests(sent, 'GET', new RegExp(`/api/${model}\\?`)).map(query);
  const rowTitles = (host: HTMLElement) => [...host.querySelectorAll('tbody tr[data-key] .ev-row-link')].map(text);

  function customers(sent: Sent) {
    const params = query(sent);
    if (params.q === 'medical') return screen.customers_search;
    if (params.order_by === '-rate') return screen.customers_by_rate_desc;
    return params.offset === '50' ? screen.customers_page2 : screen.customers_page1;
  }

  describe('generated list page', () => {
    it('offers no New or Delete for a read-only model (Meta.api = "read"), whatever the permissions say', async () => {
      const schema = copy(screen.schema);
      const customer = schema.body.models.find((model: { name: string }) => model.name === 'customer');
      Object.assign(customer, { api: 'read', permissions: { create: true, update: true, delete: true } });
      const { host } = start([['GET', /\/api\/auth\/session$/, recorded.session], ['GET', /\/api\/schema$/, schema], ['GET', /\/api\/customer\?/, customers]], '/app/customer');
      await until(() => expect(text(host.querySelector('.ev-list .summary'))).toBe('55 customers'));
      expect(byText(host, 'button', /New customer/)).toBeFalsy();
      expect(host.querySelector('thead [role="checkbox"]')).toBeNull();
    });

    it('shows the list fields with the title pinned first, the total and pages through the server', async () => {
      const { host, sent } = start([...adminRoutes(), ['GET', /\/api\/customer\?/, customers]], '/app/customer');
      await until(() => expect(text(host.querySelector('.ev-list .summary'))).toBe('55 customers'));
      expect([...host.querySelectorAll('thead th')].map(text)).toEqual(['', 'Customer name', 'Rate', 'Credit days']);
      expect(host.querySelector('thead th[data-key="title"]')!.classList.contains('stk')).toBe(true);
      expect(rowTitles(host)[0]).toBe('Al Sahra Trading');
      expect(host.querySelector<HTMLAnchorElement>(`tbody tr[data-key="${id(1)}"] a.ev-row-link`)!.getAttribute('href')).toBe('/app/customer/0000000000001');
      expect(text(host.querySelector('.ev-pager span'))).toBe('1–50 of 55');
      expect(listCalls(sent, 'customer')[0]).toMatchObject({ limit: '50', offset: '0' });

      click(host.querySelector('.ev-pager [aria-label="Next page"]'));
      await until(() => expect(text(host.querySelector('.ev-pager span'))).toBe('51–55 of 55'));
      expect(listCalls(sent, 'customer').pop()).toMatchObject({ limit: '50', offset: '50' });
      await until(() => expect(location.search).toBe('?page=2'));
      await until(() => expect(rowTitles(host)).toHaveLength(5));
    });

    it('sorts on the server by clicking a header and keeps the order in the address', async () => {
      const { host, sent } = start([...adminRoutes(), ['GET', /\/api\/customer\?/, customers]], '/app/customer');
      await until(() => expect(rowTitles(host).length).toBeGreaterThan(0));
      const rate = host.querySelector<HTMLElement>('thead th[data-key="rate"]')!;
      click(rate);
      await until(() => expect(listCalls(sent, 'customer').pop()).toMatchObject({ order_by: 'rate' }));
      click(rate);
      await until(() => expect(rowTitles(host)[0]).toBe('Trading house 55'));
      expect(listCalls(sent, 'customer').pop()).toMatchObject({ order_by: '-rate' });
      expect(rate.getAttribute('aria-sort')).toBe('descending');
      await until(() => expect(location.search).toBe('?sort=-rate'));
    });

    it('searches as you type, after a short pause, with / to focus the search', async () => {
      const { host, sent } = start([...adminRoutes(), ['GET', /\/api\/customer\?/, customers]], '/app/customer');
      await until(() => expect(rowTitles(host).length).toBeGreaterThan(0));
      press(document.body, '/');
      const input = host.querySelector<HTMLInputElement>('.toolbar input')!;
      expect(document.activeElement).toBe(input);
      typeInto(input, 'medical');
      await until(() => expect(rowTitles(host)).toEqual(['Zayed Medical Supplies', 'Bayan Medical']));
      expect(listCalls(sent, 'customer').filter(call => call.q)).toEqual([expect.objectContaining({ q: 'medical', offset: '0' })]);
      expect(text(host.querySelector('.ev-list .summary'))).toBe('2 customers');
      await until(() => expect(location.search).toBe('?q=medical'));
    });

    it('filters by a choice field with a chip that clears it', async () => {
      const { host, sent } = start([...adminRoutes(), ['GET', /\/api\/order\?/, sent => query(sent).filters ? screen.orders_open : recorded.list]], '/app/order');
      await until(() => expect(rowTitles(host)).toEqual(['Big order']));
      click(byText(host, '.ph-actions button', /^Filter/));
      // The panel lists every field with its value input; a choice field ticks its values.
      await until(() => expect(host.querySelector('.fb-line[data-field="stage"] .fb-value .chip')).not.toBeNull());
      click(byText(host, '.fb-line[data-field="stage"] .fb-value .chip', 'Open'));
      await until(() => expect(rowTitles(host)).toEqual(['Warehouse racks', 'Office fit-out']));
      expect(JSON.parse(listCalls(sent, 'order').pop()!.filters)).toEqual([['stage', 'in', ['open']]]);
      expect(text(host.querySelector('.filter-chip'))).toBe('Stage in Open');
      // Stage is a plain choice on this model; the pill appears only for a State.
      expect(host.querySelector('tbody .pill')).toBeNull();
      click(host.querySelector('.filter-chip button'));
      await until(() => expect(rowTitles(host)).toEqual(['Big order']));
      expect(listCalls(sent, 'order').pop()!.filters).toBeUndefined();
    });

    it('a link to a filtered list opens it as it was, including links made before the filter builder', async () => {
      const { host, sent } = start([...adminRoutes(), ['GET', /\/api\/order\?/, screen.orders_open]], '/app/order?f=%7B%22stage%22%3A%22open%22%7D');
      await until(() => expect(text(host.querySelector('.filter-chip'))).toBe('Stage in Open'));
      expect(JSON.parse(listCalls(sent, 'order')[0].filters)).toEqual([['stage', 'in', ['open']]]);
      await until(() => expect(new URLSearchParams(location.search).get('f')).toBe('[["stage","in",["open"]]]'));
    });

    it('shows standard filters beside the search: each a filter row that goes to the server and the address', async () => {
      const schema = copy(screen.schema);
      const order = schema.body.models.find((model: any) => model.name === 'order');
      for (const field of order.fields) if (field.name === 'reason' || field.name === 'stage') field.standard_filter = true;
      const { host, sent } = start([['GET', /\/api\/auth\/session$/, recorded.session], ['GET', /\/api\/schema$/, schema],
        ['GET', /\/api\/order\?/, sent => query(sent).filters ? screen.orders_open : recorded.list]], '/app/order');
      await until(() => expect(rowTitles(host)).toEqual(['Big order']));
      const inputs = host.querySelectorAll('.ev-std-filters .ev-std-filter');
      expect(inputs).toHaveLength(2);
      const reason = host.querySelector<HTMLInputElement>('.ev-std-filters input[aria-label="Reason"]')!;
      reason.value = 'late';
      reason.dispatchEvent(new Event('change'));
      await until(() => expect(rowTitles(host)).toEqual(['Warehouse racks', 'Office fit-out']));
      expect(JSON.parse(listCalls(sent, 'order').pop()!.filters)).toEqual([['reason', 'icontains', 'late']]);
      await until(() => expect(new URLSearchParams(location.search).get('f')).toBe('[["reason","icontains","late"]]'));
      // The input shows it, so it is no chip; the Filter button counts it, and Clear filters empties the input.
      expect(host.querySelector('.filter-chip')).toBeNull();
      expect(text(byText(host, '.ph-actions button', /^Filter/)!.querySelector('.badge'))).toBe('1');
      click(byText(host, '.toolbar button', 'Clear filters'));
      await until(() => expect(rowTitles(host)).toEqual(['Big order']));
      expect(host.querySelector<HTMLInputElement>('.ev-std-filters input[aria-label="Reason"]')!.value).toBe('');
    });

    it('shows no standard filters when no field is marked', async () => {
      const { host } = start([...adminRoutes(), ['GET', /\/api\/order\?/, recorded.list]], '/app/order');
      await until(() => expect(rowTitles(host)).toEqual(['Big order']));
      expect(host.querySelector('.ev-std-filters')).toBeNull();
    });

    it('selects rows and deletes them through the bulk bar, each with its current revision', async () => {
      let deleted: string[] = [];
      const { host, sent } = start([...adminRoutes(),
        ['GET', /\/api\/customer\?/, customers],
        // The current detail still shows what the list showed, so each record is deleted.
        ['GET', /\/api\/customer\/[0-9a-z]{13}$/, sent => ({ status: 200, etag: `"rev-${sent.url.split('/').pop()}"`,
          body: screen.customers_page1.body.items.find((row: { id: string }) => row.id === sent.url.split('/').pop()) })],
        ['DELETE', /\/api\/customer\/[0-9a-z]{13}$/, sent => { deleted.push(sent.url.split('/').pop()!); return { status: 204, etag: null, body: null }; }],
      ], '/app/customer');
      await until(() => expect(rowTitles(host).length).toBeGreaterThan(0));
      click(host.querySelector(`tbody tr[data-key="${id(1)}"] [role="checkbox"]`));
      click(host.querySelector(`tbody tr[data-key="${id(2)}"] [role="checkbox"]`));
      const bulk = host.querySelector('.bulk')!;
      expect(bulk.classList.contains('show')).toBe(true);
      expect(text(bulk.querySelector('.n'))).toBe('2 selected');
      click(byText(bulk, 'button', 'Delete'));
      expect(text(document.querySelector('.modal h2'))).toBe('Delete 2 customers?');
      click(byText(document.body, '.modal-f button', 'Delete'));
      await until(() => expect(deleted.sort()).toEqual([id(1), id(2)]));
      expect(requests(sent, 'DELETE', /customer/).map(item => item.headers['if-match']).sort()).toEqual([`"rev-${id(1)}"`, `"rev-${id(2)}"`]);
      await until(() => expect(document.querySelector('.toast')?.textContent).toContain('Deleted 2 customers'));
    });
  });

  describe('board and saved views (recorded State fixtures)', () => {
    const routes = () => [
      ['GET', /\/api\/auth\/session$/, invoice.session],
      ['GET', /\/api\/schema$/, invoice.schema],
      ['GET', /\/api\/invoice\?/, invoice.invoices],
      ['GET', /\/api\/invoice\/measures/, (sent: Sent) => copy(new URL(sent.url, 'http://x').searchParams.get('filters') ? invoice.invoice_measures_issued : invoice.invoice_measures)],
      ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
      ['GET', /\/api\/invoice\/list_tabs/, invoice.invoice_list_tabs],
      ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
    ] as any[];
    const draftId = invoice.invoice_draft.body.id, issuedNumber = invoice.invoice_locked.body.number;

    it('shows saved views per state with counts, and the declared measures', async () => {
      const { host, sent } = start(routes(), '/app/invoice');
      await until(() => expect([...host.querySelectorAll('.ev-list [role="tab"]')].map(text)).toEqual(['All invoices3', 'Draft1', 'Issued1', 'Paid0', 'Void1']));
      await until(() => expect([...host.querySelectorAll('.sum-t')].map(item => text(item.querySelector('span')) + '=' + text(item.querySelector('b')))).toEqual(['Outstanding=AED 2,680.00', 'Count=3']));
      // Each measure is its own card: an icon by function, the accents in turn, no trend line (none is declared).
      expect([...host.querySelectorAll('.sum > .stat-card')].map(card => card.className)).toEqual(['sum-t stat-card tone-blue has-ic', 'sum-t stat-card tone-teal has-ic']);
      expect([...host.querySelectorAll('.stat-card .stat-ic')]).toHaveLength(2);
      expect(host.querySelector('.stat-card .ev-spark')).toBeNull();
      // The counts come from the list tabs route; the board's aggregate is not needed for the list.
      expect(requests(sent, 'GET', /list_tabs/)).not.toHaveLength(0);
      expect(requests(sent, 'GET', /aggregate/)).toHaveLength(0);
      click(byText(host, '.ev-list [role="tab"]', /^Issued/));
      await until(() => expect(JSON.parse(listCalls(sent, 'invoice').pop()!.filters)).toEqual({ docstate: 'issued' }));
      expect(JSON.parse(query(requests(sent, 'GET', /invoice\/measures/).pop()!).filters)).toEqual({ docstate: 'issued' });
      // The state shows as a pill in the list.
      expect(text(host.querySelector('tbody .pill'))).not.toBe('');
    });

    it('offers the board only when the model names its State field in Meta.board', async () => {
      const { host } = start(routes(), '/app/invoice?view=board');
      await until(() => expect(host.querySelectorAll('.board .card').length).toBe(3));
      expect([...host.querySelectorAll('.ph .seg button')].map(text)).toEqual(['List', 'Board']);
    });

    it('opens a State model without Meta.board as a table, with no board switch, even from an old board link', async () => {
      const schema = copy(invoice.schema);
      for (const model of (schema.body as any).models) delete model.board;
      const { host } = start([['GET', /\/api\/schema$/, schema], ...routes().slice(0, 1), ...routes().slice(2)], '/app/invoice?view=board');
      await until(() => expect(host.querySelectorAll('.ev-list tbody tr').length).toBeGreaterThan(0));
      expect(host.querySelector('.board')).toBeNull();
      expect(byText(host, '.seg button', 'Board')).toBeFalsy();
      // The saved views per state stay; only the board is opt-in.
      expect(host.querySelectorAll('.ev-list [role="tab"]').length).toBe(5);
      await until(() => expect(window.location.search).not.toContain('view=board'));
    });

    it('moves a card with the keyboard through the move route, and explains a blocked move', async () => {
      const { host, sent } = start([...routes(),
        ['GET', new RegExp(`/api/invoice/${draftId}$`), invoice.invoice_draft],
        ['POST', new RegExp(`/api/invoice/${draftId}/moves/issue$`), invoice.invoice_issued],
      ], '/app/invoice?view=board');
      await until(() => expect(host.querySelectorAll('.board .card').length).toBe(3));
      const column = (label: string) => byText(host, '.col-k', new RegExp(`^${label}`))!;
      expect([...host.querySelectorAll('.col-h .pill')].map(text)).toEqual(['Draft', 'Issued', 'Paid', 'Void']);
      const draftCard = column('Draft').querySelector<HTMLElement>('.card')!;
      expect(text(draftCard.querySelector('.t'))).toBe('Draft invoice');
      press(draftCard, 'ArrowRight', { altKey: true });
      await until(() => expect(column('Issued').querySelectorAll('.card').length).toBe(2));
      await until(() => expect(requests(sent, 'POST', /moves\/issue$/)).toHaveLength(1));
      const move = requests(sent, 'POST', /moves\/issue$/)[0];
      expect(move.headers['if-match']).toBe(invoice.invoice_draft.etag);
      // The issued card moves on to Paid only for admins: this editor is told why, and nothing is sent.
      const issued = byText(column('Issued'), '.card', new RegExp(issuedNumber))!;
      press(issued, 'ArrowRight', { altKey: true });
      expect(lastToast()).toContain('Your role cannot use Mark paid');
      expect(requests(sent, 'POST', /moves\/mark_paid/)).toHaveLength(0);
    });

    it('puts a card back when the server refuses the move', async () => {
      const { host } = start([...routes(),
        ['GET', new RegExp(`/api/invoice/${draftId}$`), invoice.invoice_draft_blocked],
        ['POST', new RegExp(`/api/invoice/${draftId}/moves/issue$`), invoice.invoice_move_refused],
      ], '/app/invoice?view=board');
      await until(() => expect(host.querySelectorAll('.board .card').length).toBe(3));
      const draft = byText(host, '.col-k', /^Draft/)!;
      press(draft.querySelector('.card')!, 'ArrowRight', { altKey: true });
      await until(() => expect([...document.querySelectorAll('.toast')].map(text).join(' ')).toContain('Issue is not available: the condition for this move is not met'));
      await until(() => expect(draft.querySelectorAll('.card').length).toBe(1));
    });
  });

  describe('list tabs by a chosen field, opening on the model default (Meta.list_tabs, Meta.list_tab)', () => {
    const customerId = invoice.invoice_customer.body.id;
    const withTabs = (tabs: Record<string, string>) => {
      const schema = copy(invoice.schema);
      schema.body.models.find((model: { name: string }) => model.name === 'invoice').list_tabs = tabs;
      return schema;
    };
    const routes = (schema: unknown, extra: any[] = []) => [
      ['GET', /\/api\/auth\/session$/, invoice.session],
      ['GET', /\/api\/schema$/, schema],
      ...extra,
      ['GET', /\/api\/invoice\?/, (sent: Sent) => query(sent).q ? { status: 200, etag: null, body: { items: [], total: 0, limit: 50, offset: 0 } } : copy(invoice.invoices)],
      ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
      ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
      ['GET', /\/api\/invoice\/list_tabs/, invoice.invoice_list_tabs],
      ['GET', new RegExp(`/api/customer/${customerId}$`), invoice.invoice_customer],
    ] as any[];
    const tabNames = (host: HTMLElement) => [...host.querySelectorAll('.ev-list [role="tab"]')].map(text);
    const selected = (host: HTMLElement) => text(host.querySelector('.ev-list [role="tab"][aria-selected="true"]'));
    const filtersOf = (call: Record<string, string>) => call.filters === undefined ? undefined : JSON.parse(call.filters);

    it('opens on the default tab with nothing in the address, and puts All there when chosen', async () => {
      const { host, sent } = start(routes(withTabs({ field: 'docstate', kind: 'state', default: 'issued' })), '/app/invoice');
      await until(() => expect(selected(host)).toBe('Issued1'));
      expect(listCalls(sent, 'invoice').map(filtersOf)).toEqual([{ docstate: 'issued' }]);
      expect(location.search).toBe('');
      click(byText(host, '.ev-list [role="tab"]', /^All invoices/));
      await until(() => expect(location.search).toBe('?tab=all'));
      expect(filtersOf(listCalls(sent, 'invoice').pop()!)).toBeUndefined();
      // Back on the default tab, the address drops it again.
      click(byText(host, '.ev-list [role="tab"]', /^Issued/));
      await until(() => expect(location.search).toBe(''));
    });

    it('keeps a tab the address names on arrival, the default one too, until another is chosen', async () => {
      const { host } = start(routes(withTabs({ field: 'docstate', kind: 'state', default: 'issued' })), '/app/invoice?tab=issued');
      await until(() => expect(selected(host)).toBe('Issued1'));
      await flush();
      expect(location.search).toBe('?tab=issued');
      click(byText(host, '.ev-list [role="tab"]', /^All invoices/));
      await until(() => expect(location.search).toBe('?tab=all'));
      click(byText(host, '.ev-list [role="tab"]', /^Issued/));
      await until(() => expect(location.search).toBe(''));
    });

    it('keeps the tab from the address over the default, and Clear filters goes back to the default', async () => {
      const { host, sent } = start(routes(withTabs({ field: 'docstate', kind: 'state', default: 'issued' })), '/app/invoice?tab=all&q=zzz');
      await until(() => expect(byText(host, 'button', 'Clear filters')).toBeTruthy());
      expect(selected(host)).toMatch(/^All invoices/);
      expect(listCalls(sent, 'invoice')[0]).toMatchObject({ q: 'zzz' });
      expect(filtersOf(listCalls(sent, 'invoice')[0])).toBeUndefined();
      click(byText(host, 'button', 'Clear filters'));
      await until(() => expect(filtersOf(listCalls(sent, 'invoice').pop()!)).toEqual({ docstate: 'issued' }));
      await until(() => expect(location.search).toBe(''));
      expect(selected(host)).toMatch(/^Issued/);
    });

    it('offers All when the list is empty only because of its tab', async () => {
      const empty = { status: 200, etag: null, body: { items: [], total: 0, limit: 50, offset: 0 } };
      const { host, sent } = start(routes(withTabs({ field: 'docstate', kind: 'state', default: 'paid' }),
        [['GET', /\/api\/invoice\?.*filters=/, empty]]), '/app/invoice');
      await until(() => expect(byText(host, 'button', 'Show all invoices')).toBeTruthy());
      expect(text(host.querySelector('.dt-empty h3, .dt-empty .empty-t, .dt-empty'))).toContain('No invoices in this tab');
      click(byText(host, 'button', 'Show all invoices'));
      await until(() => expect(location.search).toBe('?tab=all'));
      expect(filtersOf(listCalls(sent, 'invoice').pop()!)).toBeUndefined();
    });

    it('shows no tabs without list_tabs, even for a model with a State', async () => {
      const schema = copy(invoice.schema);
      delete schema.body.models.find((model: { name: string }) => model.name === 'invoice').list_tabs;
      const { host, sent } = start(routes(schema), '/app/invoice?tab=issued');
      await until(() => expect(rowTitles(host).length + host.querySelectorAll('tbody tr[data-key]').length).toBeGreaterThan(0));
      expect(tabNames(host)).toEqual([]);
      expect(filtersOf(listCalls(sent, 'invoice')[0])).toBeUndefined();
      expect(requests(sent, 'GET', /list_tabs/)).toHaveLength(0);
    });

    it('makes tabs of a Link field’s most used values, labelled by title, and finds the default by its title', async () => {
      const tabs = { status: 200, etag: null, body: { field: 'customer', total: 3, items: [{ value: customerId, count: 3 }], more: false } };
      const found = { status: 200, etag: null, body: { items: [invoice.invoice_customer.body], total: 1, limit: 1, offset: 0 } };
      const { host, sent } = start(routes(withTabs({ field: 'customer', kind: 'link', default: 'Al Sahra Trading' }), [
        ['GET', /\/api\/invoice\/list_tabs/, tabs],
        ['GET', /\/api\/customer\?/, found],
      ]), '/app/invoice');
      await until(() => expect(tabNames(host)).toEqual(['All invoices3', 'Al Sahra Trading3']));
      // The default is looked up by the title first, so the list loads once, on that customer.
      expect(JSON.parse(query(requests(sent, 'GET', /\/api\/customer\?/)[0]).filters)).toEqual({ title: 'Al Sahra Trading' });
      expect(listCalls(sent, 'invoice').map(filtersOf)).toEqual([{ customer: customerId }]);
      expect(selected(host)).toBe('Al Sahra Trading3');
      expect(location.search).toBe('');
      click(byText(host, '.ev-list [role="tab"]', /^All invoices/));
      await until(() => expect(location.search).toBe('?tab=all'));
    });

    it('opens on All when a Link default names no record this person can read', async () => {
      const empty = { status: 200, etag: null, body: { items: [], total: 0, limit: 1, offset: 0 } };
      const { host, sent } = start(routes(withTabs({ field: 'customer', kind: 'link', default: 'Nobody' }), [
        ['GET', /\/api\/invoice\/list_tabs/, { status: 200, etag: null, body: { field: 'customer', total: 3, items: [{ value: customerId, count: 3 }], more: false } }],
        ['GET', /\/api\/customer\?/, empty],
      ]), '/app/invoice');
      await until(() => expect(selected(host)).toMatch(/^All invoices/));
      expect(listCalls(sent, 'invoice').map(filtersOf)).toEqual([undefined]);
      expect(location.search).toBe('');
    });
  });
});

describe('bulk changes and board totals', () => {
  afterEach(() => { vi.useRealTimers(); stopAll(); try { localStorage.clear(); } catch { /* no storage */ } });

  const query = (sent: Sent) => Object.fromEntries(new URL(sent.url, 'http://x').searchParams);
  const idOf = (sent: Sent) => sent.url.split('/').pop()!;

  describe('bulk changes', () => {
    const page = () => screen.customers_page1.body.items as Array<Record<string, unknown>>;
    const rowsShown = (host: HTMLElement) => host.querySelectorAll('tbody tr[data-key]').length;
    const pick = (host: HTMLElement, ids: number[]) => ids.forEach(n => click(host.querySelector(`tbody tr[data-key="${id(n)}"] [role="checkbox"]`)));

    it('leaves records that changed since the list loaded as they are, and says so', async () => {
      const { host, sent } = start([...adminRoutes(),
        ['GET', /\/api\/customer\?/, screen.customers_page1],
        ['GET', /\/api\/customer\/[0-9a-z]{13}$/, item => {
          const row = { ...page().find(entry => entry.id === idOf(item))! };
          if (row.id === id(2)) row.rate = '99.00';
          return { status: 200, etag: `"rev-${row.id}"`, body: row };
        }],
        ['DELETE', /\/api\/customer\/[0-9a-z]{13}$/, { status: 204, etag: null, body: null }],
      ], '/app/customer');
      await until(() => expect(rowsShown(host)).toBeGreaterThan(0));
      pick(host, [1, 2, 3]);
      click(byText(host.querySelector('.bulk')!, 'button', 'Delete'));
      click(byText(document.body, '.modal-f button', 'Delete'));
      await until(() => expect(lastToast()).toContain('Deleted 2 customers'));
      expect(requests(sent, 'DELETE', /customer/).map(idOf).sort()).toEqual([id(1), id(3)]);
      expect(lastToast()).toContain('1 customer changed since you loaded the list, so it was left as it is.');
    });

    it('runs a few at a time with progress, and stops when the page is left', async () => {
      let open = 0, most = 0;
      const waiting: Array<() => void> = [];
      const { host, sent, router } = start([...adminRoutes(),
        ['GET', /\/api\/customer\?/, screen.customers_page1],
        ['GET', /\/api\/customer\/[0-9a-z]{13}$/, async item => {
          open++; most = Math.max(most, open);
          await new Promise<void>(resolve => waiting.push(resolve));
          open--;
          return { status: 200, etag: '"r"', body: page().find(entry => entry.id === idOf(item))! };
        }],
        ['DELETE', /\/api\/customer\/[0-9a-z]{13}$/, { status: 204, etag: null, body: null }],
      ], '/app/customer');
      await until(() => expect(rowsShown(host)).toBeGreaterThan(0));
      pick(host, [1, 2, 3, 4, 5, 6, 7, 8]);
      click(byText(host.querySelector('.bulk')!, 'button', 'Delete'));
      click(byText(document.body, '.modal-f button', 'Delete'));
      await until(() => expect(waiting).toHaveLength(4));
      expect(text(host.querySelector('.ev-progress'))).toBe('Deleting 0 of 8…');
      waiting.splice(0, 2).forEach(release => release());
      await until(() => expect(text(host.querySelector('.ev-progress'))).toBe('Deleting 2 of 8…'));
      expect(most).toBe(4);

      await router.go('docs', {});
      waiting.splice(0).forEach(release => release());
      await flush();
      waiting.splice(0).forEach(release => release());
      await flush();
      expect(requests(sent, 'GET', /customer\/[0-9a-z]{13}$/).length).toBeLessThanOrEqual(6);
      expect(requests(sent, 'DELETE', /customer/).length).toBeLessThanOrEqual(2);
    });

    it('moves only records whose shown values are unchanged', async () => {
      const draftId = invoice.invoice_draft.body.id;
      const { host, sent } = start([
        ['GET', /\/api\/auth\/session$/, invoice.session],
        ['GET', /\/api\/schema$/, invoice.schema],
        ['GET', /\/api\/invoice\?/, invoice.invoices],
        ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
        ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
        ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
        ['GET', new RegExp(`/api/invoice/${draftId}$`), () => { const changed = copy(invoice.invoice_draft); changed.body.total = '1.00'; return changed; }],
        ['POST', /moves\/issue$/, invoice.invoice_issued],
      ] as Route[], '/app/invoice');
      await until(() => expect(rowsShown(host)).toBe(3));
      click(host.querySelector(`tbody tr[data-key="${draftId}"] [role="checkbox"]`));
      click(byText(host.querySelector('.bulk')!, 'button', 'Move'));
      click(byText(document.body, '.modal .ev-choices button', 'Issued'));
      await until(() => expect(lastToast()).toContain('1 invoice changed since you loaded the list, so it was left as it is.'));
      expect(requests(sent, 'POST', /moves/)).toHaveLength(0);
    });
  });

  describe('board totals and counts from the server', () => {
    const routes = (aggregate: Route[2], schema = invoice.schema): Route[] => [
      ['GET', /\/api\/auth\/session$/, invoice.session],
      ['GET', /\/api\/schema$/, schema],
      ['GET', /\/api\/invoice\?/, invoice.invoices],
      ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
      ['GET', /\/api\/invoice\/aggregate/, aggregate],
      ['GET', /\/api\/invoice\/list_tabs/, invoice.invoice_list_tabs],
      ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
    ];
    const grouped = { status: 200, etag: null, body: { group_by: ['status'], measures: ['n', 'outstanding'], items: [
      { docstate: 'draft', n: 5, outstanding: '0.00' }, { docstate: 'issued', n: 2, outstanding: '5360.10' }, { docstate: 'void', n: 1, outstanding: '0.00' }] } };

    it('shows each column’s count and the declared measure from the aggregate route', async () => {
      const { host, sent } = start(routes(grouped), '/app/invoice?view=board');
      await until(() => expect(host.querySelectorAll('.board .card').length).toBe(3));
      const head = (label: string) => byText(host, '.col-k', new RegExp(`^${label}`))!.querySelector('.col-h')!;
      await until(() => expect(text(head('Draft').querySelector('.ct'))).toBe('5'));
      expect(text(head('Issued').querySelector('.amt'))).toBe('AED 5,360.10');
      // The measure counts only issued invoices, so the draft column has none of it.
      expect(text(head('Draft').querySelector('.amt'))).toBe('AED 0.00');
      expect(text(head('Paid').querySelector('.ct'))).toBe('0');
      const call = query(requests(sent, 'GET', /aggregate/).pop()!);
      expect(call).toMatchObject({ measures: 'n:count,outstanding', group_by: 'docstate' });
    });

    it('counts the tabs with the list tabs route when the model declares no measures', async () => {
      const schema = copy(invoice.schema);
      delete schema.body.models.find((model: any) => model.name === 'invoice').measures;
      const { host, sent } = start(routes(invoice.invoice_aggregate_by_status, schema), '/app/invoice');
      await until(() => expect([...host.querySelectorAll('.ev-list [role="tab"]')].map(text)).toEqual(['All invoices3', 'Draft1', 'Issued1', 'Paid0', 'Void1']));
      expect(requests(sent, 'GET', /list_tabs/)).not.toHaveLength(0);
    });

    it('shows only the chosen column when a State tab is selected on the board', async () => {
      const { host } = start(routes(grouped), '/app/invoice?view=board&tab=issued');
      await until(() => expect(host.querySelectorAll('.board .card').length).toBe(1));
      expect([...host.querySelectorAll('.col-h .pill')].map(text)).toEqual(['Issued']);
      expect(text(host.querySelector('.ev-board-note'))).toBe('Showing issued invoices only. Choose All invoices to see every column.');
    });
  });
});

// The list page's layout (docs/ui.md#list-card): a white sidebar beside a grey main area, the tabs, search row
// and table in one sticky card whose table alone scrolls (down and sideways), and a record opened from the list
// as its own card beside it, with a gap.
describe('the list card', () => {
  afterEach(stopAll);

  // Vitest hands CSS imports over empty, so the sources are read from disk (vitest runs from frontend/).
  const node = (globalThis as any).process;
  const fs = node.getBuiltinModule('node:fs');
  const read = (path: string): string => fs.readFileSync(`${node.cwd()}/src/evlet/${path}`, 'utf8');
  const bare = (css: string) => css.replace(/\/\*[\s\S]*?\*\//g, '');
  const STYLES = bare(read('ui/styles.css')), SCREENS = bare(read('app/screens.css'));
  /** The declarations of the last rule whose selector list is exactly `selector`. */
  function rule(css: string, selector: string): string {
    const found = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(match => match[1].trim().split(/\s*,\s*/).includes(selector));
    if (!found.length) throw new Error(`No rule for ${selector}`);
    return found.map(match => match[2]).join(';');
  }

  const three = String(invoice.invoice_draft.body.id);
  function schema(): Recorded {
    const body = copy(invoice.schema).body;
    body.models.find((model: { name: string }) => model.name === 'invoice').open_in = 'panel';
    return { ...invoice.schema, body };
  }
  const routes = (): Route[] => [
    ['GET', /\/api\/auth\/session$/, invoice.session],
    ['GET', /\/api\/schema$/, schema()],
    ['GET', /\/api\/invoice\?/, invoice.invoices],
    ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
    ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
    ['GET', /\/api\/invoice\/\w+\/measures$/, invoice.invoice_record_measures],
    ['GET', /\/api\/invoice\/\w+\/related\/payment\.invoice/, invoice.invoice_related_payments],
    ['GET', /\/api\/invoice\/\w+\/activity/, invoice.invoice_activity],
    ['GET', /\/api\/invoice\/\w+\/attachments$/, invoice.invoice_attachments],
    ['GET', /\/api\/invoice\/\w{13}$/, invoice.invoice_draft],
    ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
  ];

  describe('the list card', () => {
    it('puts the tabs, the search row and the table in one card after the title and the stat cards', async () => {
      const { host } = start(routes(), '/app/invoice');
      await until(() => expect(host.querySelector('.ev-list tbody tr[data-key]')).not.toBeNull());
      const list = host.querySelector<HTMLElement>('.ev-list')!;
      const card = list.querySelector<HTMLElement>(':scope > .ev-list-card')!;
      expect(card).not.toBeNull();
      // The breadcrumb, the title and the stat cards come before the card and scroll away; the card holds the rest.
      const before = [...list.children].slice(0, [...list.children].indexOf(card)).map(child => child.className);
      expect(before.slice(0, 2)).toEqual(['crumbs page-crumbs', 'ph']);
      // The tab row comes first: the pill tabs with their More button, then the search box at its right end. The
      // toolbar under it keeps the filter chips and the count, without a second search box.
      expect([...card.children].map(child => child.classList[0])).toEqual(['ev-tab-row', 'toolbar', 'ev-list-body']);
      const row = card.querySelector<HTMLElement>(':scope > .ev-tab-row')!;
      expect([...row.children].map(child => child.className)).toEqual(['pill-row', 'search-field']);
      expect(row.querySelector(':scope > .pill-row > [role="tablist"]')).not.toBeNull();
      expect([...row.querySelector(':scope > .pill-row')!.children].map(child => child.classList[0])).toEqual(['tabs', 'tab-more']);
      expect(row.querySelector(':scope > .search-field input[type="search"]')!.getAttribute('aria-label')).toBe('Search invoices');
      expect(card.querySelectorAll('input[type="search"]')).toHaveLength(1);
      expect(card.querySelector('.toolbar input')).toBeNull();
      expect(card.querySelector('.toolbar .filters')).not.toBeNull();
      // The table, its pager, and the empty and loading states are inside the card's body.
      const body = card.querySelector<HTMLElement>(':scope > .ev-list-body')!;
      expect(body.querySelector(':scope > .table-wrap .dt')).not.toBeNull();
      expect(body.querySelector(':scope > .ev-pager')).not.toBeNull();
    });

    it('draws the list tabs as pills with each state\'s dot and count, and puts the search row first on phones', async () => {
      const { host } = start(routes(), '/app/invoice');
      await until(() => expect(host.querySelector('.ev-list-card .pill-row [role="tab"] .n')).not.toBeNull());
      const tabs = [...host.querySelectorAll<HTMLElement>('.ev-list-card .pill-row [role="tab"]')];
      // All has no dot; every state tab has one in its step's colour.
      expect(tabs[0].querySelector('.tab-dot')).toBeNull();
      for (const tab of tabs.slice(1)) expect(tab.querySelector('.tab-dot')!.className).toMatch(/^tab-dot dot-(blue|green|amber|rose|violet|teal|slate)$/);
      expect(rule(STYLES, '.pill-tabs button.on')).toContain('background:var(--accent-soft)');
      expect(rule(STYLES, '.tab-more')).toContain('border:1px dashed var(--border-strong)');
      const phones = SCREENS.slice(SCREENS.indexOf('@media (max-width:760px){\n  .ev-list-card > .ev-tab-row'));
      expect(phones).toContain('.ev-list-card > .ev-tab-row{flex-wrap:wrap}');
      expect(phones).toContain('.ev-tab-row > .search-field{order:-1;flex:1 1 100%;margin:8px 12px 0}');
      expect(phones).toContain('.ev-tab-row > .search-field .input{width:100%}');
      // A toolbar left with nothing to show on a phone (no filter chips or standard filters; the count is hidden there) takes no room.
      expect(phones).toContain('.ev-list-card > .ev-tab-row ~ .toolbar:not(:has(.filters *)):not(:has(.ev-std-filter)){display:none}');
    });

    it('ends the tab row with the search box, 240 px wide and 8 px after More, and leaves the tabs their own padding', () => {
      expect(rule(SCREENS, '.ev-list-card > .ev-tab-row')).toMatch(/display:flex;align-items:center;min-width:0;border-bottom:1px solid var\(--divider\)/);
      // The pill row keeps its 8px 12px padding (More's measuring counts it), with 8 px before the search box.
      expect(rule(SCREENS, '.ev-tab-row > .pill-row')).toMatch(/^flex:1;padding-right:8px;border-bottom:0;/);
      expect(rule(STYLES, '.pill-row')).toContain('padding:8px 12px');
      expect(rule(SCREENS, '.ev-tab-row > .search-field')).toMatch(/^flex:none;margin:0 12px 0 auto;/);
      expect(rule(SCREENS, '.ev-tab-row > .search-field .input')).toMatch(/^width:240px;/);
    });

    it('gives the list card, and the title row\'s New button, the reference card\'s 6 px corners and light shadow', () => {
      expect(rule(STYLES, ':root')).toContain('--r-card:6px');
      expect(rule(STYLES, ':root')).toContain('--shadow-sm:0 1px 2px rgba(16,24,40,.05)');
      const card = rule(SCREENS, '.ev-list-card');
      expect(card).toContain('border-radius:var(--r-card)');
      expect(card).toContain('box-shadow:var(--shadow-sm)');
      expect(rule(SCREENS, '.ev-list > .ph .btn.primary')).toBe('border-radius:var(--r-card);box-shadow:var(--shadow-sm)');
    });

    it('sticks to the top of the list\'s scrolling area and fills its height; only the table scrolls inside', () => {
      const card = rule(SCREENS, '.ev-list-card');
      expect(card).toMatch(/position:sticky/);
      expect(card).toMatch(/top:var\(--ev-card-top\)/);
      expect(card).toMatch(/height:calc\(100% \+ var\(--ev-pad-top\) - var\(--ev-card-top\)\)/);
      expect(card).toMatch(/background:var\(--surface\)/);
      expect(card).toMatch(/border:1px solid var\(--border\)/);
      expect(card).toMatch(/border-radius:var\(--r-card\)/);
      // The card clips what is wider than it; the table scrolls down and sideways in its own frame.
      expect(card).toMatch(/overflow:hidden/);
      expect(card).toMatch(/min-width:0/);
      expect(rule(SCREENS, '.ev-list-body > .table-wrap')).toMatch(/overflow:auto/);
      expect(rule(SCREENS, '.ev-list-body > .table-wrap')).toMatch(/min-height:0/);
      expect(rule(SCREENS, '.ev-list-body')).toMatch(/flex:1/);
      // The page itself never scrolls sideways.
      expect(rule(SCREENS, '.ev-list-row > .ev-list')).toMatch(/overflow-x:hidden/);
      // The table's header row stays put inside the card.
      expect(rule(STYLES, '.dt th')).toMatch(/position:sticky;top:0/);
    });
  });

  describe('the record beside the list', () => {
    it('opens as its own card beside the list card, with a gap, its own border and the card radius', async () => {
      const { host } = start(routes(), `/app/invoice?open=${three}`);
      await until(() => expect(text(host.querySelector('.ev-panel .doc-head h1'))).toBe('Draft invoice'));
      const split = host.querySelector<HTMLElement>('.ev-list-split')!;
      const side = split.querySelector<HTMLElement>(':scope > .split-side')!;
      expect(side.querySelector(':scope > .ev-panel')).not.toBeNull();
      // Its header (the title and status, then Expand and Close on the title row) is at the top of the card.
      const head = side.querySelector<HTMLElement>('.doc-main > .ev-panel-head')!;
      expect(head.querySelector('.doc-head h1')).not.toBeNull();
      expect(head.querySelector('.doc-head .doc-tools button[aria-label="Open full page"]')).not.toBeNull();
      expect(head.parentElement!.firstElementChild).toBe(head);
      // No breadcrumb in the panel: the list page has the one.
      expect(side.querySelector('.page-crumbs')).toBeNull();
      expect(host.querySelectorAll('.page-crumbs')).toHaveLength(1);

      const card = rule(SCREENS, '.ev-list-split > .split-side');
      expect(card).toMatch(/border:1px solid var\(--border\)/);
      expect(card).toMatch(/border-radius:var\(--r-lg\)/);
      expect(card).toMatch(/background:var\(--surface\)/);
      // The gap: the list's 8 px right padding, the 1 px divider and the panel's 4 px left margin.
      expect(card).toMatch(/margin:12px 16px 16px 4px/);
      expect(rule(SCREENS, '.ev-list-narrow.page')).toMatch(/padding:var\(--ev-pad-top\) 8px 16px 18px/);
      // Covering the list (narrow windows, phones), it is full size as before.
      expect(rule(SCREENS, '.ev-list-split.split-over > .split-side')).toMatch(/margin:0;border:0;border-radius:0/);
      expect(rule(SCREENS, '.ev-panel')).toMatch(/overflow:auto/);
    });
  });

  describe('the shell grounds', () => {
    it('draws a light grey sidebar and a white top bar beside a grey main area, in both themes', () => {
      expect(rule(STYLES, '.side-body')).toMatch(/background:var\(--bg-subtle\)/);
      expect(rule(STYLES, '.topbar')).toMatch(/background:var\(--surface\)/);
      expect(rule(STYLES, '.main')).toMatch(/background:var\(--page-bg\)/);
      expect(rule(STYLES, '.sidebar')).toMatch(/border-right:1px solid var\(--border\)/);
      const value = (block: string, name: string) => new RegExp(`${name}:(#[0-9a-f]{6})`).exec(block)![1];
      const light = STYLES.slice(STYLES.indexOf(':root{'), STYLES.indexOf('}', STYLES.indexOf(':root{')));
      const dark = STYLES.slice(STYLES.indexOf(':root[data-theme="dark"]{'), STYLES.indexOf('}', STYLES.indexOf(':root[data-theme="dark"]{')));
      for (const block of [light, dark]) expect(value(block, '--page-bg')).not.toBe(value(block, '--surface'));
      // The sidebar's hover and its active card stand apart from its grey ground.
      for (const block of [light, dark]) for (const name of ['--side-hover', '--side-on']) expect(value(block, name)).not.toBe(value(block, '--bg-subtle'));
    });
  });

  // The edge of pinned columns while a table scrolls sideways is one even line: unblurred 1px steps every pinned cell
  // draws at its full height (a blur fades at each cell's ends, so the edge waved at every row line), and the current,
  // hovered or edited rows keep it.
  describe('the pinned column edge', () => {
    it('is drawn without blur, the same in every row, in the list and in record tables', () => {
      const shade = /--pin-shade:([^;]+)/.exec(rule(STYLES, 'table.dt'))![1];
      // Four steps, each offset 1 px further with no blur or spread.
      expect([...shade.matchAll(/(\d)px (\S+) (\S+) /g)].map(step => step.slice(1).join(' '))).toEqual(['1 0 0', '2 0 0', '3 0 0', '4 0 0']);
      expect(rule(STYLES, '.table-wrap.scrolled .dt .stk-last')).toContain('var(--pin-shade)');
      expect(rule(STYLES, '.grid.scrolled .g .s2')).toContain('var(--pin-shade)');
      // Rows that set their own box shadow add the edge to it rather than replacing it.
      for (const selector of ['.dt tbody tr.cur td:first-child', '.g td.ed:hover', '.g td.invalid', '.g td.noted']) expect(rule(STYLES, selector)).toContain('var(--edge,0 0 transparent)');
      expect(STYLES).not.toMatch(/6px 0 10px -6px/);
    });
  });
});

// Trend lines on a list's measure cards (docs/measures.md, Trends and colours): one aggregate per measure with a
// trend, grouped by its field and grain, with the list's filters and search; missing periods filled; color= as
// the card's accent; a failure only hides the line.
describe('measure trends', () => {
  afterEach(stopAll);

  describe('trendValues', () => {
    const sum = { name: 'total', function: 'sum' };
    it('takes the last periods up to the latest one, in date order, filling gaps with 0 for counts and sums', () => {
      const items = [{ d__month: '2026-01', total: '5.00' }, { d__month: '2026-03', total: '7.50' }, { d__month: null, total: '99' }, { d__month: '2025-11', total: '1' }];
      expect(trendValues(items, 'd__month', sum, { field: 'd', grain: 'month', points: 4 })).toEqual([0, 5, 0, 7.5]);
      expect(trendValues(items, 'd__month', sum, { field: 'd', grain: 'month', points: 6 })).toEqual([0, 1, 0, 5, 0, 7.5]);
    });
    it('steps back across years and days, and leaves gaps for a lowest or highest value', () => {
      expect(trendValues([{ y: '2026', n: 3 }, { y: '2024', n: 1 }], 'y', { name: 'n', function: 'count' }, { field: 'd', grain: 'year', points: 3 })).toEqual([1, 0, 3]);
      const days = trendValues([{ d: '2026-03-01', low: '2' }], 'd', { name: 'low', function: 'min' }, { field: 'd', grain: 'day', points: 3 })!;
      expect(days.map(value => Number.isNaN(value) ? 'gap' : value)).toEqual(['gap', 'gap', 2]);
      expect(trendValues([{ d: null, n: 1 }], 'd', { name: 'n', function: 'count' }, { field: 'd', grain: 'day', points: 3 })).toBeNull();
    });
  });

  describe('measure cards with a trend', () => {
    function routes(aggregate: (sent: Sent) => any): Route[] {
      const schema = copy(invoice.schema);
      const model = schema.body.models.find((entry: any) => entry.name === 'invoice');
      const outstanding = model.measures.find((measure: any) => measure.name === 'outstanding');
      Object.assign(outstanding, { trend: { field: 'posting_date', grain: 'month', points: 3 }, color: 'green' });
      return [
        ['GET', /\/api\/auth\/session$/, invoice.session],
        ['GET', /\/api\/schema$/, schema],
        ['GET', /\/api\/invoice\?/, invoice.invoices],
        ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
        ['GET', /\/api\/invoice\/aggregate/, aggregate],
        ['GET', /\/api\/invoice\/list_tabs/, invoice.invoice_list_tabs],
      ];
    }
    const query = (sent: Sent) => Object.fromEntries(new URL(sent.url, 'http://x').searchParams);

    it('draws the trend from the aggregate route with the list filters, in the measure colour', async () => {
      const { host, sent } = start(routes(() => ({ status: 200, etag: null, body: { group_by: ['posting_date__month'], measures: ['outstanding'],
        items: [{ posting_date__month: '2026-04', outstanding: '100.00' }, { posting_date__month: '2026-06', outstanding: '40.00' }] } })), '/app/invoice?tab=issued');
      await until(() => expect(host.querySelector('.stat-card .ev-spark')).not.toBeNull());
      const card = host.querySelector('.stat-card.has-ic')!;
      expect(card.className).toContain('tone-green');
      expect(card.querySelector('.ev-spark')!.getAttribute('aria-label')).toContain('3 points, from 100 to 40, low 0, high 100');
      const asked = requests(sent, 'GET', /invoice\/aggregate/).map(query).find(item => item.group_by === 'posting_date:month')!;
      expect(asked.measures).toBe('outstanding');
      expect(JSON.parse(asked.filters)).toEqual({ docstate: 'issued' });
      // The count has no trend: no line, and the next accent in turn.
      expect(host.querySelectorAll('.stat-card .ev-spark')).toHaveLength(1);
    });

    it('hides the line when the aggregate fails', async () => {
      const { host, sent } = start(routes(() => ({ status: 500, etag: null, body: { error: 'Broken' } })), '/app/invoice');
      await until(() => expect(requests(sent, 'GET', /invoice\/aggregate/).length).toBeGreaterThan(0));
      await until(() => expect(host.querySelector('.stat-card')).not.toBeNull());
      expect(host.querySelector('.stat-card .ev-spark')).toBeNull();
    });
  });
});

describe('loading rows', () => {
  afterEach(stopAll);

  /** A list route that answers only when `release` is called. */
  const held = () => {
    const waiting: Array<() => void> = [];
    return { reply: (body: unknown) => () => new Promise(resolve => waiting.push(() => resolve(copy(body as any)))), release: () => waiting.splice(0).forEach(go => go()) };
  };
  const withTabs = () => {
    const schema = copy(invoice.schema);
    schema.body.models.find((model: { name: string }) => model.name === 'invoice').list_tabs = { field: 'docstate', kind: 'state', default: 'issued' };
    return schema;
  };
  const empty = { status: 200, etag: null, body: { items: [], total: 0, limit: 50, offset: 0 } };
  const routes = (list: (sent: Sent) => unknown, schema: unknown = invoice.schema) => [
    ['GET', /\/api\/auth\/session$/, invoice.session],
    ['GET', /\/api\/schema$/, schema],
    ['GET', /\/api\/invoice\?/, list],
    ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
    ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
    ['GET', /\/api\/invoice\/list_tabs/, invoice.invoice_list_tabs],
  ] as any[];

  it('shows loading lines, not "No invoices in this tab", until the first load finishes', async () => {
    const gate = held();
    const { host } = start(routes(gate.reply(empty), withTabs()), '/app/invoice');
    await until(() => expect(host.querySelector('.ev-list .ev-list-loading')).not.toBeNull());
    const loading = host.querySelector('.ev-list .ev-list-loading')!;
    expect(loading.getAttribute('role')).toBe('status');
    expect(loading.getAttribute('aria-label')).toBe('Loading invoices');
    expect(host.querySelector('.ev-list .empty')).toBeNull();
    expect(text(host.querySelector('.ev-list'))).not.toContain('in this tab');
    // Once the load finds nothing, the empty state for the tab shows.
    gate.release();
    await until(() => expect(text(host.querySelector('.ev-list .dt-empty'))).toContain('No invoices in this tab'));
    expect(host.querySelector('.ev-list .ev-list-loading')).toBeNull();
  });

  it('shows loading lines while another tab loads after an empty one', async () => {
    const gate = held();
    let first = true;
    const { host } = start(routes(sent => first ? (first = false, copy(empty)) : gate.reply(invoice.invoices)(), withTabs()), '/app/invoice');
    await until(() => expect(text(host.querySelector('.ev-list .dt-empty'))).toContain('No invoices in this tab'));
    click(byText(host, '.ev-list [role="tab"]', /^Draft/));
    await until(() => expect(host.querySelector('.ev-list .ev-list-loading')).not.toBeNull());
    expect(text(host.querySelector('.ev-list'))).not.toContain('in this tab');
    gate.release();
    await until(() => expect(host.querySelectorAll('.ev-list tbody tr[data-key]').length).toBe(3));
  });

  it('shows loading lines on the board before its first load, then its columns', async () => {
    const gate = held();
    const { host } = start(routes(gate.reply(invoice.invoices)), '/app/invoice?view=board');
    await until(() => expect(host.querySelector('.ev-list .ev-list-loading')).not.toBeNull());
    expect(host.querySelector('.board')).toBeNull();
    expect(host.querySelector('.col-empty')).toBeNull();
    gate.release();
    await until(() => expect(host.querySelectorAll('.board .card').length).toBe(3));
    expect(host.querySelector('.ev-list .ev-list-loading')).toBeNull();
  });
});

describe('phones', () => {
  afterEach(() => { stopAll(); restoreMedia(); });

  const routes = (): Route[] => [
    ['GET', /\/api\/auth\/session$/, invoice.session], ['GET', /\/api\/schema$/, invoice.schema],
    ['GET', /\/api\/invoice\?/, invoice.invoices], ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
    ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
  ];
  const phone = (on: boolean) => media(query => on && query === PHONE_LIST);

  it('shows a list as stacked cards instead of the table', async () => {
    phone(true);
    const { host } = start(routes(), '/app/invoice');
    await until(() => expect(host.querySelector('.ev-list .ev-compact[data-layout="cards"] .ev-crow')).not.toBeNull());
    expect(host.querySelector('.ev-list .dt')).toBeNull();
    expect(host.querySelector('.ev-crow .l1 b')?.textContent).toBeTruthy();
  });

  it('keeps the desktop table on wider screens', async () => {
    phone(false);
    const { host } = start(routes(), '/app/invoice');
    await until(() => expect(host.querySelector('.ev-list tbody tr[data-key]')).not.toBeNull());
    expect(host.querySelector('[data-layout="cards"]')).toBeNull();
  });
});

describe('tab totals', () => {
  afterEach(() => { stopAll(); vi.restoreAllMocks(); });

  it('keeps the latest tab totals when an older measure request finishes last', async () => {
    const original = deferred<any>();
    const { host, sent } = start([
      ['GET', /\/api\/auth\/session$/, invoice.session], ['GET', /\/api\/schema$/, invoice.schema],
      ['GET', /\/api\/invoice\?/, invoice.invoices],
      ['GET', /\/api\/invoice\/measures/, request => new URL(request.url, 'http://x').searchParams.has('filters') ? copy(invoice.invoice_measures_issued) : original.promise],
      ['GET', /\/api\/invoice\/list_tabs/, invoice.invoice_list_tabs],
      ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
    ], '/app/invoice');
    await until(() => expect(requests(sent, 'GET', /measures/)).toHaveLength(1));
    click(byText(host, '.ev-list [role="tab"]', /^Issued/));
    await until(() => expect(text(host.querySelector('.sum'))).toContain('Count1'));
    original.resolve(copy(invoice.invoice_measures));
    await original.promise; await flush();
    expect(text(host.querySelector('.sum'))).toContain('Count1');
    expect(location.search).toContain('tab=issued');
  });
});

describe('the CSV import', () => {
  afterEach(() => stopAll());

  const info: ImportInfo = {
    model: 'invoice', label: 'Invoices', limits: { characters: 2_000_000, rows: 5000, records: 1000 },
    columns: [{ path: 'customer', label: 'Customer', type: 'link', required: true }, { path: 'posted', label: 'Posted', type: 'date', required: true },
      { path: 'children.lines.item', label: 'Item', type: 'text', required: true, table: 'lines' }],
    saved: { mapping: { Date: 'posted' }, key: null },
  };

  it('reads the header row, quotes included', () => {
    expect(csvHeader('﻿"Customer, name",Date,"Say ""hi"""\r\nAcme,2026-03-01,x\r\n')).toEqual(['Customer, name', 'Date', 'Say "hi"']);
    expect(csvHeader('a,b')).toEqual(['a', 'b']);
  });

  it('starts from the saved mapping and fields with the same name', () => {
    expect(guessMapping(['customer', 'Date', 'Item', 'Other'], info)).toEqual({ customer: 'customer', Date: 'posted', Item: 'children.lines.item' });
  });

  it('opens from a list whose model is importable', async () => {
    const schema = copy(screen.schema);
    schema.body.models.find((item: any) => item.name === 'customer').importable = true;
    const { host } = start([['GET', /\/api\/auth\/session$/, adminRoutes()[0][2]], ['GET', /\/api\/schema$/, schema],
      ['GET', /\/api\/customer\/import$/, { status: 200, etag: null, body: { ...info, model: 'customer' } }],
      ['GET', /\/api\/customer\?/, { status: 200, etag: null, body: { items: [], total: 0, limit: 50, offset: 0 } }]], '/app/customer');
    await until(() => expect(byText(host, 'button', 'Import')).not.toBeNull());
    click(byText(host, 'button', 'Import'));
    await until(() => expect(document.querySelector('.ev-import input[type="file"]')).not.toBeNull());
  });
});
