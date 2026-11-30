// A list that opens its records in a side panel beside it, and the panel's elements.
import { afterEach, describe, expect, it } from 'vitest';
import { byText, click, invoice, press, start, stopAll, text, until, type Route } from './screens-helpers';
import { copy, type Recorded } from './server';
import { type PanelSchema } from '../model/schema';

// A list that opens its records in a side panel (Meta.open_in = "panel" or the Controls list view), over the invoice responses recorded from the engine: the draft (3) with two lines,
// the issued invoice (2) and the void one (1).
describe('the side panel', () => {
  afterEach(stopAll);

  // Ids as the server sends them: 13-character text.
  const [three, two, one] = [invoice.invoice_draft, invoice.invoice_locked, invoice.invoice_void].map(item => String(item.body.id));
  const details: Record<string, Recorded> = { [three]: invoice.invoice_draft, [two]: invoice.invoice_locked, [one]: invoice.invoice_void };
  /** The recorded schema, with the invoice opening records in `openIn` (absent: the recorded default). */
  function schema(openIn?: 'page' | 'panel'): Recorded {
    const body = copy(invoice.schema).body;
    if (openIn) body.models.find((model: { name: string }) => model.name === 'invoice').open_in = openIn;
    return { ...invoice.schema, body };
  }
  const routes = (openIn: 'page' | 'panel' | undefined = 'panel'): Route[] => [
    ['GET', /\/api\/auth\/session$/, invoice.session],
    ['GET', /\/api\/schema$/, schema(openIn)],
    ['GET', /\/api\/invoice\?/, invoice.invoices],
    ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
    ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
    ['GET', /\/api\/invoice\/\w+\/measures$/, invoice.invoice_record_measures],
    ['GET', /\/api\/invoice\/\w+\/related\/payment\.invoice/, invoice.invoice_related_payments],
    ['GET', /\/api\/invoice\/\w+\/activity/, invoice.invoice_activity],
    ['GET', /\/api\/invoice\/\w+\/attachments$/, invoice.invoice_attachments],
    ['GET', /\/api\/invoice\/\w{13}$/, sent => copy(details[sent.url.match(/\/api\/invoice\/(\w{13})$/)![1]])],
    ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
    ['GET', new RegExp(`/api/payment/${invoice.invoice_payment.body.id}$`), invoice.invoice_payment],
  ];

  const row = (host: Element, id: string) => host.querySelector<HTMLElement>(`.ev-list tbody tr[data-key="${id}"]`);
  const panel = (host: Element) => host.querySelector<HTMLElement>('.ev-panel');
  const panelTitle = (host: Element) => text(panel(host)?.querySelector('.doc-head h1'));
  const columns = (host: Element) => [...host.querySelectorAll('.ev-list thead th')].map(text);
  const dialogTitle = () => text(document.querySelector('[role="dialog"] h2, [role="alertdialog"] h2, .modal h2'));

  /** Storage holding the person's layout preferences, as Prefs reads them. */
  function storage(values: Record<string, unknown>): Storage {
    const items = new Map(Object.entries(values).map(([key, value]) => [key, JSON.stringify(value)]));
    return { get length() { return items.size; }, clear: () => items.clear(), key: index => [...items.keys()][index] ?? null,
      getItem: key => items.get(key) ?? null, setItem: (key, value) => { items.set(key, value); }, removeItem: key => { items.delete(key); } };
  }

  /** Change the first line's quantity in the draft's Lines grid (in the panel's primary area): an unsaved change. */
  async function editFirstLine(host: HTMLElement) {
    const rows = () => [...panel(host)!.querySelectorAll<HTMLElement>('.grid tbody tr[data-key]')];
    await until(() => expect(rows()).toHaveLength(2));
    const qty = rows()[0].querySelector<HTMLElement>('td[data-col="qty"]')!;
    click(qty);
    const input = qty.querySelector('input')!;
    input.value = '7';
    press(input, 'Enter');
    press(document.activeElement!, 'Escape');
    await until(() => expect(panel(host)!.querySelector('.ev-savebar')).not.toBeNull());
  }

  it('opens a row in the panel: the list narrows, the row is current and the address names it', async () => {
    const { host } = start(routes(), '/app/invoice');
    await until(() => expect(row(host, three)).not.toBeNull());
    expect(columns(host)).toContain('Customer');
    click(row(host, three));
    await until(() => expect(location.search).toBe(`?open=${three}`));
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    // The list keeps the title, the State and the first amount, without bulk checkboxes.
    await until(() => expect(columns(host)).toEqual(['Number', 'Status', 'Total']));
    expect(row(host, three)!.getAttribute('aria-current')).toBe('true');
    expect(row(host, three)!.classList.contains('cur')).toBe(true);
    // The full page's record view, without tabs: the Lines grid in the primary area, then more information (Amounts,
    // Related), and its side column (Attachments, Activity) behind the drawer button on the title row.
    expect(panel(host)!.querySelector('[role="tablist"]')).toBeNull();
    await until(() => expect(text(panel(host)!.querySelector('.ev-cmp-main .ev-cmp-th h3'))).toBe('Lines'));
    expect([...panel(host)!.querySelectorAll('.ev-more-row, .ev-rel')].map(item => text(item.querySelector(':is(.ev-more-toggle, .ev-rel-toggle)')))).toEqual(['Amounts', 'Related']);
    const aside = panel(host)!.querySelector('.doc > .doc-side')!;
    expect(panel(host)!.querySelector('.doc-tools .ev-side-toggle button')!.getAttribute('aria-controls')).toBe(aside.id);
    await until(() => expect([...aside.querySelectorAll('.side-sec h4')].map(text)).toEqual(['Attachments', 'Activity']));
    // Record info is the footer row under the fields.
    await until(() => expect(panel(host)!.querySelector('.ev-rec-foot [data-part="created"]')).not.toBeNull());
    expect(byText(panel(host)!, '.side-sec h4', /^Record info/)).toBeNull();
    expect(byText(panel(host)!, '.side-sec h4', /^Key fields/)).toBeNull();
    // The draft's files in the panel offer the same remove as the full page.
    await until(() => expect(panel(host)!.querySelector('.ev-file-remove')).not.toBeNull());
    expect(panel(host)!.getAttribute('aria-label')).toBe('Invoice Draft invoice');
    expect(text(host.querySelector('.ev-list-split .ev-sr'))).toBe('Opened Invoice Draft invoice');
    // The divider is a separator a keyboard can move.
    const divider = host.querySelector<HTMLElement>('.split-div')!;
    expect(divider.getAttribute('role')).toBe('separator');
    expect(divider.getAttribute('aria-valuenow')).toBe('480');
  });

  it('follows the arrow keys along the list, replacing the history entry, and Back closes the panel', async () => {
    const { host } = start(routes(), '/app/invoice');
    await until(() => expect(row(host, three)).not.toBeNull());
    const before = history.length;
    click(row(host, three));
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    expect(history.length).toBe(before + 1);
    press(row(host, three)!, 'ArrowDown');
    await until(() => expect(location.search).toBe(`?open=${two}`));
    await until(() => expect(panelTitle(host)).toBe('INV-2026-00002'));
    expect(row(host, two)!.getAttribute('aria-current')).toBe('true');
    expect(document.activeElement).toBe(row(host, two));
    press(row(host, two)!, 'ArrowDown');
    await until(() => expect(location.search).toBe(`?open=${one}`));
    expect(history.length).toBe(before + 1);
    history.back();
    await until(() => expect(location.search).toBe(''));
    await until(() => expect(panel(host)).toBeNull());
  });

  it('leaving the record with unsaved changes asks', async () => {
    const { host } = start(routes(), `/app/invoice?open=${three}`);
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    await editFirstLine(host);
    expect(location.search).toBe(`?open=${three}`);
    // Another row asks: Cancel keeps the record and its change, Discard moves on.
    press(row(host, three)!, 'ArrowDown');
    await until(() => expect(dialogTitle()).toBe('Discard unsaved changes?'));
    click(byText(document, '[role="dialog"] button', 'Cancel'));
    await until(() => expect(location.search).toBe(`?open=${three}`));
    expect(panelTitle(host)).toBe('Draft invoice');
    expect(panel(host)!.querySelector('.ev-savebar')).not.toBeNull();
    click(row(host, two));
    await until(() => expect(dialogTitle()).toBe('Discard unsaved changes?'));
    click(byText(document, '[role="dialog"] button', 'Discard changes'));
    await until(() => expect(panelTitle(host)).toBe('INV-2026-00002'));
    expect(location.search).toBe(`?open=${two}`);
  });

  it('a link or a reload opens the same record; Escape closes it and returns focus to the row', async () => {
    const { host } = start(routes('page'), `/app/invoice?open=${three}`);
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    // The panel shows the same Lines grid as the page.
    await until(() => expect(panel(host)!.querySelectorAll('.grid tbody tr[data-key]')).toHaveLength(2));
    press(panel(host)!.querySelector('.doc-head')!, 'Escape');
    await until(() => expect(location.search).toBe(''));
    expect(panel(host)).toBeNull();
    await until(() => expect(document.activeElement).toBe(row(host, three)));
  });

  it('opens on the full page when the model says so; an old per-person choice is ignored and there is no menu to change it', async () => {
    const user = invoice.session.body.user.username;
    const { host } = start(routes('page'), '/app/invoice', { storage: storage({ [`evlet.${user}.openIn.invoice`]: 'panel' }) });
    await until(() => expect(row(host, three)).not.toBeNull());
    expect(host.querySelector('.ev-list button[aria-label="Open records in"]')).toBeNull();
    click(row(host, three));
    await until(() => expect(location.pathname).toBe(`/app/invoice/${three}`));
  });

  it('never shows the filter panel and the record panel together, and brings the filters back when the record closes', async () => {
    const { host } = start(routes(), `/app/invoice?f=${encodeURIComponent(JSON.stringify([["total", "gt", "0"]]))}`);
    await until(() => expect(row(host, three)).not.toBeNull());
    const filterButton = byText<HTMLButtonElement>(host, '.ph-actions button', /^Filter/)!;
    const dock = () => host.querySelector('.ev-filter-dock .fb-dock');
    expect(filterButton.classList.contains('has-filters')).toBe(true);
    click(filterButton);
    await until(() => expect(dock()).not.toBeNull());
    expect(filterButton.getAttribute('aria-expanded')).toBe('true');
    // A row opens the record and closes the filters; they stay applied and counted.
    click(row(host, three));
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    expect(dock()).toBeNull();
    expect(filterButton.getAttribute('aria-expanded')).toBe('false');
    expect(filterButton.classList.contains('has-filters')).toBe(true);
    expect(new URLSearchParams(location.search).get('open')).toBe(three);
    expect(new URLSearchParams(location.search).get('f')).not.toBeNull();
    // Back closes the record and the filter panel comes back, without taking focus.
    history.back();
    await until(() => expect(panel(host)).toBeNull());
    await until(() => expect(dock()).not.toBeNull());
    await Promise.resolve();
    expect(dock()!.contains(document.activeElement)).toBe(false);
    expect(new URLSearchParams(location.search).get('open')).toBeNull();
    expect(new URLSearchParams(location.search).get('f')).not.toBeNull();
    // Forward opens the record again and closes the filters.
    history.forward();
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    expect(dock()).toBeNull();
    // Filter closes the record and opens the filters; closing the filters leaves both closed.
    click(filterButton);
    await until(() => expect(dock()).not.toBeNull());
    expect(panel(host)).toBeNull();
    expect(new URLSearchParams(location.search).get('open')).toBeNull();
    click(filterButton);
    await until(() => expect(dock()).toBeNull());
    // A record opened without the filters open closes to the list alone.
    click(row(host, two));
    await until(() => expect(panelTitle(host)).toBe('INV-2026-00002'));
    press(panel(host)!, 'Escape');
    await until(() => expect(panel(host)).toBeNull());
    expect(dock()).toBeNull();
  });

  it('Filter asks before closing a record with unsaved changes; Cancel keeps the record, Discard opens the filters', async () => {
    const { host } = start(routes(), `/app/invoice?open=${three}`);
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    await editFirstLine(host);
    const filterButton = byText<HTMLButtonElement>(host, '.ph-actions button', /^Filter/)!;
    const dock = () => host.querySelector('.ev-filter-dock .fb-dock');
    click(filterButton);
    await until(() => expect(dialogTitle()).toBe('Discard unsaved changes?'));
    click(byText(document, '[role="dialog"] button', 'Cancel'));
    await until(() => expect(document.querySelector('[role="dialog"]')).toBeNull());
    expect(panelTitle(host)).toBe('Draft invoice');
    expect(panel(host)!.querySelector('.ev-savebar')).not.toBeNull();
    expect(dock()).toBeNull();
    expect(location.search).toContain(`open=${three}`);
    click(filterButton);
    await until(() => expect(dialogTitle()).toBe('Discard unsaved changes?'));
    click(byText(document, '[role="dialog"] button', 'Discard changes'));
    await until(() => expect(dock()).not.toBeNull());
    expect(panel(host)).toBeNull();
    expect(new URLSearchParams(location.search).get('open')).toBeNull();
  });

  it('expands to the full page with the unsaved change, without asking', async () => {
    const { host } = start(routes(), `/app/invoice?open=${three}`);
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    await editFirstLine(host);
    click(panel(host)!.querySelector('.doc-tools button[aria-label="Open full page"]'));
    await until(() => expect(location.pathname + location.search).toBe(`/app/invoice/${three}`));
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    await until(() => expect(host.querySelector('.ev-savebar')).not.toBeNull());
    expect(host.querySelector('.ev-panel')).toBeNull();
    expect(host.querySelector('.doc-side')).not.toBeNull();
  });

  it('keeps one outline button and the move in the panel, and moves the rest into More', async () => {
    const { host } = start(routes(), `/app/invoice?open=${three}`);
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    const buttons = () => [...panel(host)!.querySelectorAll('.doc-head .ph-actions button:not([aria-label="More actions"])')].map(text);
    await until(() => expect(buttons()).toEqual(['Record payment', 'Issue']));
    click(panel(host)!.querySelector('button[aria-label="More actions"]'));
    const items = () => [...document.querySelectorAll('[role="menuitem"]')].map(text);
    await until(() => expect(items()).toContain('Open full page'));
    expect(items()).toContain('Copy link');
  });

  it('offers Print in More, not as a header button, when the role may print', async () => {
    const printable = copy(schema('panel'));
    printable.body.printing = { available: true };
    printable.body.models.find((model: { name: string }) => model.name === 'invoice').prints = [{ name: 'InvoicePrint', title: 'Invoice', default: true }];
    const { host } = start(routes().map(route => String(route[1]).includes('schema') ? [route[0], route[1], printable] as Route : route), `/app/invoice?open=${three}`);
    await until(() => expect(panelTitle(host)).toBe('Draft invoice'));
    const buttons = () => [...panel(host)!.querySelectorAll('.doc-head .ph-actions button:not([aria-label="More actions"])')].map(text);
    await until(() => expect(buttons()).toEqual(['Record payment', 'Issue']));
    click(panel(host)!.querySelector('button[aria-label="More actions"]'));
    const items = () => [...document.querySelectorAll('[role="menuitem"]')].map(text);
    await until(() => expect(items()).toContain('Print'));
  });

  it('creates a record in the panel: New opens ?open=new and Cancel closes it', async () => {
    const { host } = start(routes(), '/app/invoice');
    await until(() => expect(row(host, three)).not.toBeNull());
    click(byText(host, '.ev-list .ph-actions button, .ev-list button', /New invoice/));
    await until(() => expect(location.search).toBe('?open=new'));
    await until(() => expect(panelTitle(host)).toBe('New invoice'));
    // One Cancel / Create pair: the sticky create bar, not a second one in the title row.
    const named = (label: RegExp) => [...panel(host)!.querySelectorAll('button')].filter(button => label.test(button.textContent ?? ''));
    expect(named(/^\s*Create invoice\s*$/)).toHaveLength(1);
    expect(named(/^\s*Cancel\s*$/)).toHaveLength(1);
    click(byText(panel(host)!, '.ev-savebar button', 'Cancel'));
    await until(() => expect(location.search).toBe(''));
    expect(panel(host)).toBeNull();
  });
});

// What a record shows when a list opens it in its side panel (model.panel: panel=False flags, Meta.panel or the
// Controls toggles), over the recorded invoice responses. The full page ignores it.
describe('the side panel elements', () => {
  afterEach(stopAll);

  const three = String(invoice.invoice_draft.body.id);

  function schema(panel?: PanelSchema): Recorded {
    const body = copy(invoice.schema).body;
    const model = body.models.find((item: { name: string }) => item.name === 'invoice');
    model.open_in = 'panel';
    if (panel) model.panel = panel;
    return { ...invoice.schema, body };
  }
  const routes = (panel?: PanelSchema): Route[] => [
    ['GET', /\/api\/auth\/session$/, invoice.session],
    ['GET', /\/api\/schema$/, schema(panel)],
    ['GET', /\/api\/invoice\?/, invoice.invoices],
    ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
    ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
    ['GET', /\/api\/invoice\/\w+\/measures$/, invoice.invoice_record_measures],
    ['GET', /\/api\/invoice\/\w+\/related\/payment\.invoice/, invoice.invoice_related_payments],
    ['GET', /\/api\/invoice\/\w+\/activity/, invoice.invoice_activity],
    ['GET', /\/api\/invoice\/\w+\/attachments$/, invoice.invoice_attachments],
    ['GET', new RegExp(`/api/invoice/${three}$`), invoice.invoice_draft],
    ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
    ['GET', new RegExp(`/api/payment/${invoice.invoice_payment.body.id}$`), invoice.invoice_payment],
  ];

  const panel = (host: Element) => host.querySelector<HTMLElement>('.ev-panel')!;
  /** The record's parts besides its sections: the primary area's tables, then the "more information" rows that are not sections. */
  const rows = (root: Element) => [...root.querySelectorAll('.ev-more-row, .ev-rel')].map(node => node.getAttribute('data-section'));
  const mainTables = (root: Element) => [...root.querySelectorAll('.ev-cmp-main .ev-cmp-th h3')].map(text);
  /** The layout's sections shown: Invoice (the primary area) when it has fields, and Amounts as a row. */
  const sections = (root: Element) => [...(root.querySelector('.ev-cmp-main [data-field]') ? ['Invoice'] : []), ...rows(root).filter(title => title === 'Amounts')];
  const blocks = (root: Element) => [...root.querySelectorAll('.side-sec h4')].map(node => text(node));
  const field = (root: Element, name: string) => root.querySelector(`[data-field="${name}"]`);

  async function openDraft(panelSchema?: PanelSchema) {
    const started = start(routes(panelSchema), `/app/invoice?open=${three}`);
    await until(() => expect(text(panel(started.host)?.querySelector('.doc-head h1'))).toBe('Draft invoice'));
    return started.host;
  }

  it('shows everything without model.panel, and no full page note', async () => {
    const host = await openDraft();
    await until(() => expect(mainTables(panel(host))).toEqual(['Lines']));
    expect(rows(panel(host))).toEqual(['Amounts', 'Related']);
    expect(sections(panel(host))).toEqual(['Invoice', 'Amounts']);
    await until(() => expect(blocks(panel(host))).toEqual(['Attachments', 'Activity']));
    expect(panel(host).querySelector('.ev-panel-more')).toBeNull();
  });

  it('leaves out hidden sections, fields, parts, blocks and the summary, and offers the full page', async () => {
    const host = await openDraft({ sections: ['Amounts'], fields: ['due_on'], tabs: ['activity', 'lines'], blocks: ['info', 'summary'] });
    await until(() => expect(rows(panel(host))).toEqual(['Related']));
    expect(mainTables(panel(host))).toEqual([]);
    expect(panel(host).querySelector('.sum')).toBeNull();
    expect(sections(panel(host))).toEqual(['Invoice']);
    expect(field(panel(host), 'customer')).not.toBeNull();
    expect(field(panel(host), 'due_on')).toBeNull();
    expect(field(panel(host), 'total')).toBeNull();
    expect(blocks(panel(host))).not.toContain('Activity');
    expect(panel(host).querySelector('.ev-rec-foot')).toBeNull();
    const note = panel(host).querySelector('.ev-panel-more')!;
    expect(text(note)).toContain('Some parts of this invoice show only on the full page.');
    // The full page ignores model.panel.
    click(byText(note, 'button', 'Open full page'));
    await until(() => expect(location.pathname).toBe(`/app/invoice/${three}`));
    await until(() => expect(rows(host)).toEqual(['Amounts', 'Related']));
    expect(mainTables(host)).toEqual(['Lines']);
    expect(sections(host)).toEqual(['Invoice', 'Amounts']);
    expect(field(host, 'due_on')).not.toBeNull();
  });

  it('keeps only what Meta.panel names', async () => {
    // As view_for writes Meta.panel = ("lines", "customer", "related").
    const host = await openDraft({ fields: ['due_on', 'number', 'posting_date', 'status'], sections: ['Amounts'], tabs: ['activity', 'revisions'],
      blocks: ['files', 'info', 'key_fields', 'summary'], order: ['lines', 'details', 'related'] });
    await until(() => expect(mainTables(panel(host))).toEqual(['Lines']));
    expect(rows(panel(host))).toEqual(['Related']);
    expect(sections(panel(host))).toEqual(['Invoice']);
    expect(field(panel(host), 'customer')).not.toBeNull();
    expect(field(panel(host), 'posting_date')).toBeNull();
    // The side column keeps only what Meta.panel leaves: no Attachments, Activity or Record info.
    expect(blocks(panel(host))).toEqual([]);
    expect(panel(host).querySelector('.ev-rec-foot')).toBeNull();
  });

  it('always shows a required field that is empty on a new record', async () => {
    const { host } = start(routes({ sections: ['Invoice', 'Amounts'], fields: ['customer', 'remarks'] }), '/app/invoice?open=new');
    await until(() => expect(text(panel(host)?.querySelector('.doc-head h1'))).toBe('New invoice'));
    // Customer is required and empty: it shows in its section although the panel hides both. Remarks stays hidden.
    await until(() => expect(field(panel(host), 'customer')).not.toBeNull());
    expect(sections(panel(host))).toEqual(['Invoice']);
    expect(field(panel(host), 'remarks')).toBeNull();
    expect(field(panel(host), 'due_on')).toBeNull();
  });
});
