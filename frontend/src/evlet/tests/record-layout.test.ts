// How a record page fits its frame: folded sections, the compact layout and document records.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { byText, click, recorded, requests, screen, start, stopAll, text, until, type Route, invoice, lastToast, headText, typeInto, typeRich } from './screens-helpers';
import { copy, type Recorded, type Sent } from './server';
import { openForm } from '../app/prompts';
import { SchemaIndex } from '../model/schema';
import { type AppContext } from '../app/context';

// Collapsible sections on the generated record page: the first section is the primary area, which never folds; the
// others are "more information" rows that open and close. The app's starting state, the person's saved choice and
// Reset layout, a #field link, and a refused create that opens the section with the error.
describe('folded sections', () => {
  afterEach(stopAll);

  function schema() {
    const value = copy(screen.schema);
    value.body.models.find((model: any) => model.name === 'order').layout = [
      { label: 'Main', fields: ['title', 'customer', 'stage'], collapsible: false, collapsed: false },
      { label: 'Dates', fields: ['issued', 'due'], collapsible: true, collapsed: true },
      { label: 'Notes', fields: ['reason', 'remark'], collapsible: true, collapsed: 'empty' },
      { label: 'Totals', fields: ['total', 'line_count'], collapsible: true, collapsed: false },
    ];
    // No summary strip, so Totals keeps its values in the form (a value shows once per view).
    value.body.models.find((model: any) => model.name === 'order').summary = false;
    return value;
  }
  const routes = (extra: Route[] = []): Route[] => [
    ['GET', /\/api\/auth\/session$/, recorded.session], ['GET', /\/api\/schema$/, schema()],
    ['GET', /\/api\/order\/0000000000001$/, recorded.detail],
    ['GET', /\/api\/order\/0000000000001\/lines\/lines\?/, recorded.lines_page],
    ['GET', /\/api\/customer\/0000000000001$/, { ...recorded.customer, status: 200 }],
    ['GET', /\/api\/product\/0000000000001$/, { ...recorded.product, status: 200 }],
    ...extra,
  ];
  const memory = () => {
    const storage = new Map<string, string>();
    return { storage, store: { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => void storage.set(key, value),
      removeItem: (key: string) => void storage.delete(key) } as unknown as Storage };
  };
  const section = (host: Element, title: string) => host.querySelector<HTMLElement>(title === 'Main' ? '.ev-cmp-main' : `.ev-more-row[data-section="${title}"]`)!;
  const expanded = (host: Element, title: string) => section(host, title).querySelector('.ev-more-toggle')?.getAttribute('aria-expanded') ?? 'plain';

  it('starts each section as the app says, remembers the person’s choice and resets it from the More menu', async () => {
    const { storage, store } = memory();
    const { host } = start(routes(), '/app/order/0000000000001', { storage: store });
    await until(() => expect(section(host, 'Dates')).not.toBeNull());
    // Main can't collapse; Dates starts closed; Notes is empty on this record, so it starts closed; Totals starts open.
    expect(['Main', 'Dates', 'Notes', 'Totals'].map(title => expanded(host, title))).toEqual(['plain', 'false', 'false', 'true']);
    // Closed, a row sums its values up on one line.
    expect(text(section(host, 'Dates').querySelector('.ev-more-sum'))).toMatch(/^Issued: .+ · Due: .+$/);
    // Reason applies only to some stages, so the line leaves it out here.
    expect(text(section(host, 'Notes').querySelector('.ev-more-sum'))).toBe('Remark: Not set');
    // Read-only and locked fields fold the same way: the section's contents are hidden.
    expect(section(host, 'Dates').querySelector<HTMLElement>('.ev-more-body')!.hidden).toBe(true);
    click(section(host, 'Dates').querySelector('.ev-more-toggle'));
    expect(expanded(host, 'Dates')).toBe('true');
    const key = [...storage.keys()].find(name => name.endsWith('.form.order.open'))!;
    expect(JSON.parse(storage.get(key)!)).toEqual({ Dates: true });
    stopAll();

    const again = start(routes(), '/app/order/0000000000001', { storage: store }).host;
    await until(() => expect(section(again, 'Dates')).not.toBeNull());
    expect(expanded(again, 'Dates')).toBe('true');
    click(again.querySelector('[aria-label="More actions"]'));
    click(byText(document.body, '[role="menuitem"]', 'Reset layout'));
    expect(expanded(again, 'Dates')).toBe('false');
    expect(JSON.parse(storage.get(key)!)).toEqual({});
  });

  it('Reset layout puts every section back to its starting state at once, on the same page', async () => {
    // A time-ordered text id (with letters), as every new record has.
    const textId = '01hff1w8vgqwf';
    const retext = (source: any) => JSON.parse(JSON.stringify(source).split('0000000000001').join(textId));
    const { store } = memory();
    const { host } = start(retext(routes()).map((route: any, index: number) => [route[0], new RegExp(routes()[index][1].source.split('0000000000001').join(textId)), route[2]]),
      `/app/order/${textId}`, { storage: store });
    await until(() => expect(section(host, 'Dates')).not.toBeNull());
    const starting = ['plain', 'false', 'false', 'true'];
    expect(['Main', 'Dates', 'Notes', 'Totals'].map(title => expanded(host, title))).toEqual(starting);
    for (const title of ['Dates', 'Notes', 'Totals']) click(section(host, title).querySelector('.ev-more-toggle'));
    expect(['Main', 'Dates', 'Notes', 'Totals'].map(title => expanded(host, title))).toEqual(['plain', 'true', 'true', 'false']);
    click(host.querySelector('[aria-label="More actions"]'));
    const reset = byText<HTMLButtonElement>(document.body, '[role="menuitem"]', 'Reset layout')!;
    expect(reset.getAttribute('aria-disabled') === 'true' || reset.disabled).toBe(false);
    click(reset);
    await until(() => expect(['Main', 'Dates', 'Notes', 'Totals'].map(title => expanded(host, title))).toEqual(starting));
    expect(['Dates', 'Notes', 'Totals'].map(title => section(host, title).querySelector<HTMLElement>('.ev-more-body')!.hidden)).toEqual([true, true, false]);
  });

  it('opens the section of a #field link and focuses the field', async () => {
    const { host } = start(routes(), '/app/order/0000000000001#due');
    await until(() => expect(section(host, 'Dates')).not.toBeNull());
    await until(() => expect(expanded(host, 'Dates')).toBe('true'));
    expect(section(host, 'Dates').contains(document.activeElement)).toBe(true);
    expect(document.activeElement!.closest('[data-field]')!.getAttribute('data-field')).toBe('due');
  });

  it('a new record opens sections that start closed when empty; a refused create opens the section with the error', async () => {
    const { host, sent } = start(routes([['POST', /\/api\/order$/, { status: 422, etag: null, body: { error: 'Validation failed', fields: { issued: 'Use a date this year' } } }]]),
      '/app/order/new?title=T');
    await until(() => expect(section(host, 'Dates')).not.toBeNull());
    expect(expanded(host, 'Notes')).toBe('true');
    expect(expanded(host, 'Dates')).toBe('false');
    click(byText(host, '.ev-savebar button', /^Create/));
    await until(() => expect(requests(sent, 'POST', /\/api\/order$/)).toHaveLength(1));
    await until(() => expect(expanded(host, 'Dates')).toBe('true'));
    expect(text(section(host, 'Dates').querySelector('.fs-err'))).toBe('1 error');
    await until(() => expect(document.activeElement!.closest('[data-field]')?.getAttribute('data-field')).toBe('issued'));
  });
});

// A compact record layout (Meta.layout starting with evlet.Main, Section descriptions and Meta.cards), over the
// responses recorded for the Shipment model (compact_* in screens-fixture.json): the record page draws cards, the Main
// card without a heading, "more information" rows with a one-line summary while closed, and no tabs.
describe('the compact layout', () => {
  afterEach(() => { vi.unstubAllGlobals(); stopAll(); });

  const shipment = screen.compact_shipment_detail.body.id as string;
  const routes: Route[] = [
    ['GET', /\/api\/auth\/session$/, recorded.session],
    ['GET', /\/api\/schema$/, screen.compact_schema],
    ['GET', new RegExp(`/api/shipment/${shipment}/measures$`), screen.compact_measures],
    ['GET', new RegExp(`/api/shipment/${shipment}$`), screen.compact_shipment_detail],
    ['GET', /\/api\/parcel\?/, screen.compact_parcels],
    ['GET', /\/api\/shipment\?/, { status: 200, etag: null, body: { items: [screen.compact_shipment_detail.body], total: 1, limit: 50, offset: 0 } }],
  ];

  /** The recorded schema with the shipment changed: files on, opening in a side panel, a Meta.panel. */
  function shipmentSchema(change: Record<string, unknown>): Recorded {
    const body = copy(screen.compact_schema).body;
    Object.assign(body.models.find((item: { name: string }) => item.name === 'shipment'), change);
    return { ...screen.compact_schema, body };
  }
  const withSchema = (schema: Recorded): Route[] => [routes[0], ['GET', /\/api\/schema$/, schema],
    ['GET', new RegExp(`/api/shipment/${shipment}/attachments$`), { status: 200, etag: null, body: [] }], ...routes.slice(2)];

  describe('a compact record page', () => {
    it('sends cards, the Main area and section descriptions in the schema', () => {
      const model = screen.compact_schema.body.models.find((item: { name: string }) => item.name === 'shipment');
      expect(model.cards).toEqual(['total', 'parcels', 'weight']);
      expect(model.record_layout.blocks.filter((block: { main?: boolean }) => block.main)).toEqual([
        { kind: 'section', name: 'Shipment', label: 'Shipment', main: true }, { kind: 'table', name: 'stops', main: true }]);
      expect(model.layout.find((group: { label: string }) => group.label === 'Charges').description).toBe('What the shipment is worth and what it costs.');
    });

    it('opens the record and shows its fields, table and sections in order', async () => {
      const { host } = await start(routes, `/app/shipment/${shipment}`);
      await until(() => expect(text(host.querySelector('.doc-head h1'))).toContain('Spring order'));
      await until(() => expect(host.querySelector('[data-field="carrier"]')).not.toBeNull());
      expect(host.querySelector('[data-field="declared"]')).not.toBeNull();
      expect(host.querySelector('[data-section="Charges"]')).not.toBeNull();
    });

    it('shows Meta.cards at the top instead of the summary strip, measures included', async () => {
      const { host } = await start(routes, `/app/shipment/${shipment}`);
      await until(() => expect(host.querySelectorAll('.ev-cards .stat-card')).toHaveLength(3));
      const cards = [...host.querySelectorAll('.ev-cards .stat-card')].map(card => text(card));
      expect(cards[0]).toContain('Total');
      expect(cards[0]).toContain('1,235.50');
      await until(() => expect(text(host.querySelectorAll('.ev-cards .stat-card')[1])).toContain('2'));
      expect(text(host.querySelectorAll('.ev-cards .stat-card')[2])).toContain('11.5');
      // The list page's number cards, above the white card and not inside it; plain labels, no "Calculated" caption.
      const row = host.querySelector('.ev-cards')!;
      expect(row.classList.contains('sum')).toBe(true);
      expect(row.getAttribute('data-count')).toBe('3');
      expect(row.nextElementSibling!.classList.contains('ev-cmp-card')).toBe(true);
      expect(host.querySelector('.ev-cmp-card .ev-cards')).toBeNull();
      expect(text(row.querySelector('.stat-card > span'))).toBe('Total');
      expect(row.querySelector('.stat-card > em')).toBeNull();
      expect(text(row)).not.toContain('Calculated');
    });

    it('has no tabs, keeps the header to the title and badges, and the side column to Attachments and Activity', async () => {
      const { host } = await start(routes, `/app/shipment/${shipment}`);
      await until(() => expect(host.querySelector('.ev-cmp-main')).not.toBeNull());
      expect(host.querySelector('[role="tablist"]')).toBeNull();
      expect(host.querySelector('.doc-head .rec-meta')).toBeNull();
      // The Main fields have no heading; the state of the record is not a tab or section title.
      expect(host.querySelector('.ev-cmp-main h3:not(.ev-cmp-th h3)')).toBeNull();
      // No Record info block: key fields stay in the form (carrier is a Main field), the times are in the footer.
      const blocks = [...host.querySelectorAll('.doc-side .side-sec h4')].map(text);
      expect(blocks.every(title => ['Attachments', 'Activity'].includes(title))).toBe(true);
      expect(blocks).not.toContain('Record info');
      expect(host.querySelector('.doc-side [data-field]')).toBeNull();
      expect(host.querySelector('.ev-cmp-main [data-field="carrier"]')).not.toBeNull();
      // The footer row sits under the card: the ID with Copy, and Copy link.
      const footer = host.querySelector('.ev-cmp-card + .ev-rec-foot')!;
      expect(text(footer.querySelector('.ev-rf-id .mono'))).toBe(shipment);
      expect([...footer.querySelectorAll('button')].map(button => button.getAttribute('aria-label')).slice(-2)).toEqual(['Copy record ID', 'Copy link']);
    });

    it('ends the breadcrumb row with the side column drawer button, which opens and closes it', async () => {
      const { host } = await start(withSchema(shipmentSchema({ attachments: true })), `/app/shipment/${shipment}`);
      await until(() => expect(host.querySelector('.ev-crumb-row .ev-side-toggle button')).not.toBeNull());
      const row = host.querySelector('.ev-crumb-row')!;
      expect(row.lastElementChild!.classList.contains('ev-side-toggle')).toBe(true);
      const button = row.querySelector<HTMLButtonElement>('.ev-side-toggle button')!;
      // The panel-right icon (the shell's sidebar toggle mirrored, for the column on the right) and the column's name.
      expect(button.querySelector('svg')!.innerHTML).toContain('M15 3v18');
      expect(button.textContent!.trim()).toMatch(/^(Activity|Attachments)$/);
      const aside = host.querySelector<HTMLElement>('.doc-side')!;
      expect(button.getAttribute('aria-controls')).toBe(aside.id);
      expect(button.getAttribute('aria-pressed')).toBe('false');
      const doc = host.querySelector('.doc')!;
      button.click();
      await until(() => expect(doc.classList.contains('side-open')).toBe(true));
      expect(button.getAttribute('aria-pressed')).toBe('true');
      expect(host.querySelector('.ev-side-drawer-scrim')!.classList.contains('show')).toBe(true);
      // Esc closes it, and so does a click on the scrim.
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      await until(() => expect(doc.classList.contains('side-open')).toBe(false));
      button.click();
      await until(() => expect(doc.classList.contains('side-open')).toBe(true));
      (host.querySelector('.ev-side-drawer-scrim') as HTMLElement).click();
      await until(() => expect(doc.classList.contains('side-open')).toBe(false));
    });

    it('folds the side column to its edge from a round button like the sidebar\'s, remembered per user', async () => {
      localStorage.clear();
      const opened = async () => {
        const { host } = start(withSchema(shipmentSchema({ attachments: true })), `/app/shipment/${shipment}`, { storage: localStorage });
        await until(() => expect(host.querySelector('.doc > .doc-side-edge')).not.toBeNull());
        return host;
      };
      let host = await opened();
      const doc = host.querySelector('.doc')!, edge = host.querySelector<HTMLButtonElement>('.doc > .doc-side-edge')!;
      // The sidebar's edge button look (side-edge), on the side column's edge, controlling it.
      expect(edge.classList.contains('side-edge')).toBe(true);
      expect(edge.getAttribute('aria-controls')).toBe(host.querySelector('.doc-side')!.id);
      expect(edge.getAttribute('aria-expanded')).toBe('true');
      expect(edge.getAttribute('aria-label')).toMatch(/^Collapse (attachments|activity)/);
      expect(doc.classList.contains('side-collapsed')).toBe(false);
      edge.click();
      expect(doc.classList.contains('side-collapsed')).toBe(true);
      expect(edge.getAttribute('aria-expanded')).toBe('false');
      expect(edge.getAttribute('aria-label')).toMatch(/^Expand (attachments|activity)/);
      expect(Object.entries(localStorage).find(([name]) => name.endsWith('.sideCollapsed'))?.[1]).toBe('true');
      // Another record page (after a reload, say) opens folded. Folded, the named button by the breadcrumb unfolds it.
      stopAll();
      host = await opened();
      expect(host.querySelector('.doc')!.classList.contains('side-collapsed')).toBe(true);
      host.querySelector<HTMLButtonElement>('.ev-crumb-row .ev-side-toggle button')!.click();
      expect(host.querySelector('.doc')!.classList.contains('side-collapsed')).toBe(false);
      expect(host.querySelector('.doc')!.classList.contains('side-open')).toBe(false);
      localStorage.clear();
    });

    it('shows the selection on the table title line: the count, Duplicate and Delete, with the row placeholder below', async () => {
      const { host } = await start(routes, `/app/shipment/${shipment}`);
      await until(() => expect(host.querySelector('.ev-cmp-table tbody tr[data-key]')).not.toBeNull());
      const title = host.querySelector('.ev-cmp-table .ev-cmp-th')!;
      expect(title.querySelector('.ev-cmp-sel')).toBeNull();
      (host.querySelector('.ev-cmp-table tbody tr[data-key] [role="checkbox"]') as HTMLElement).click();
      await until(() => expect(text(title.querySelector('.ev-cmp-sel'))).toBe('1 selected'));
      // Title, count, "1 selected", Duplicate, then Delete (red, outlined).
      expect([...title.querySelectorAll('button')].slice(0, 2).map(text)).toEqual(['Duplicate', 'Delete']);
      expect(title.querySelector('.btn.ev-cmp-del.danger-soft')).not.toBeNull();
      // Focus and Columns are for the mouse: Tab goes from the field before the table to its first cell.
      expect([...title.querySelectorAll<HTMLButtonElement>('.ev-cmp-tools button')].map(button => button.tabIndex)).toEqual([-1, -1]);
      byText(title, 'button', 'Duplicate')!.click();
      await until(() => expect(text(title.querySelector('.ev-cmp-count'))).toBe('2'));
      byText(title, 'button', 'Delete')!.click();
      // Delete asks first.
      expect(document.querySelector('.modal-wrap h2')?.textContent).toBe('Delete 1 row?');
      document.querySelector<HTMLButtonElement>('.modal-wrap [data-primary]')!.click();
      await until(() => expect(text(title.querySelector('.ev-cmp-count'))).toBe('1'));
      expect(title.querySelector('.ev-cmp-sel')).toBeNull();
    });

    it('shows an empty Main table as its header and Add row placeholder, without totals, and a click on it starts the table', async () => {
      const { host } = await start(routes, `/app/shipment/${shipment}`);
      await until(() => expect(host.querySelector('.ev-cmp-table tbody tr[data-key]')).not.toBeNull());
      const block = host.querySelector('.ev-cmp-table')!, title = block.querySelector('.ev-cmp-th')!;
      (block.querySelector('tbody tr[data-key] [role="checkbox"]') as HTMLElement).click();
      await until(() => expect(byText(title, 'button', 'Delete')).not.toBeNull());
      byText(title, 'button', 'Delete')!.click();
      document.querySelector<HTMLButtonElement>('.modal-wrap [data-primary]')!.click();
      await until(() => expect(text(title.querySelector('.ev-cmp-count'))).toBe('0'));
      // No "No stops yet" box: the table stays, with its header and the placeholder row, and no total line or totals.
      expect(block.querySelector('.ev-cmp-empty')).toBeNull();
      expect(block.classList.contains('is-empty')).toBe(false);
      expect(block.querySelectorAll('thead th[data-key]').length).toBeGreaterThan(0);
      expect(block.querySelector('tbody tr[data-key]')).toBeNull();
      expect(block.querySelector('tfoot')).toBeNull();
      expect(block.querySelector('.g-sum')).toBeNull();
      const placeholder = block.querySelector<HTMLElement>('tbody tr.g-addrow-end')!;
      expect(text(placeholder.querySelector('.g-add'))).toBe('Add row');
      [...placeholder.querySelectorAll<HTMLElement>('td')].pop()!.click();
      await until(() => expect(text(title.querySelector('.ev-cmp-count'))).toBe('1'));
      expect(block.querySelector('tbody tr[data-key]')).not.toBeNull();
    });

    it('shows a Main table compactly with its row count and an Add row as its last row, and lists the rest as more information', async () => {
      const { host } = await start(routes, `/app/shipment/${shipment}`);
      await until(() => expect(host.querySelector('.ev-cmp-th')).not.toBeNull());
      expect(text(host.querySelector('.ev-cmp-th h3'))).toBe('Stops');
      expect(text(host.querySelector('.ev-cmp-th .ev-cmp-count'))).toBe('1');
      // Add is the table's own last row now, not a link on the title line.
      expect(host.querySelector('.ev-cmp-th .ev-cmp-add')).toBeNull();
      expect(text(host.querySelector('.ev-cmp-table tbody tr.g-addrow-end .g-add'))).toBe('Add row');
      expect(text(host.querySelector('.ev-more-label'))).toBe('More information');
      // One card holds the Main area and more information; the key cards sit above it.
      const card = host.querySelector('.ev-cmp-card')!;
      expect(card.previousElementSibling!.classList.contains('ev-cards')).toBe(true);
      expect(card.querySelector('.ev-cmp-main')).not.toBeNull();
      expect(card.querySelector('.ev-more')).not.toBeNull();
      const rows = [...host.querySelectorAll('.ev-more-row')].map(row => text(row.querySelector('.ev-more-toggle')));
      expect(rows).toEqual(['Charges', 'Notes', 'Parcels']);
      expect(text(host.querySelector('[data-section="Charges"] .ev-more-desc'))).toBe('What the shipment is worth and what it costs.');
    });

    it('summarises a closed section on one line', async () => {
      const { host } = await start(routes, `/app/shipment/${shipment}`);
      await until(() => expect(host.querySelector('[data-section="Charges"]')).not.toBeNull());
      const charges = host.querySelector('[data-section="Charges"]')!;
      // Notes is empty and starts closed (collapsed='empty'): its one line lists the field as Not set.
      expect(host.querySelector('[data-section="Notes"]')!.classList.contains('closed')).toBe(true);
      expect(text(host.querySelector('[data-section="Notes"] .ev-more-sum'))).toBe('Notes: Not set');
      // Sections start closed: Charges opens and closes from its title.
      expect(charges.classList.contains('closed')).toBe(true);
      (charges.querySelector('.ev-more-toggle') as HTMLButtonElement).click();
      await until(() => expect(charges.classList.contains('closed')).toBe(false));
      (charges.querySelector('.ev-more-toggle') as HTMLButtonElement).click();
      await until(() => expect(charges.classList.contains('closed')).toBe(true));
      const summary = charges.querySelector('.ev-more-sum') as HTMLElement;
      expect(summary.hidden).toBe(false);
      // Total is a key card, so the row leaves it out: a value shows once per view.
      expect(text(summary)).toMatch(/^Declared value: 1,200(\.0+)? · Fee: 35\.5\d*$/);
      expect(host.querySelector('.ev-cmp-card [data-field="total"]')).toBeNull();
      expect(summary.title).toBe(text(summary));
      expect(charges.querySelector('.ev-more-toggle')!.getAttribute('aria-expanded')).toBe('false');
      // The fields stay in the page while closed, so a #field address or an error can still open the row.
      expect(charges.querySelector('[data-field="declared"]')).not.toBeNull();
    });

    it('has a muted subtitle of its first key fields the primary area does not show, and a lock while the role cannot change it', async () => {
      // Carrier, a key field, is in the primary area, so the subtitle leaves it out.
      const plain = await start(routes, `/app/shipment/${shipment}`);
      await until(() => expect(plain.host.querySelector('.ev-cmp-main [data-field="carrier"]')).not.toBeNull());
      expect(plain.host.querySelector('.doc-head .doc-sub')).toBeNull();
      stopAll();
      const { host } = await start(withSchema(shipmentSchema({ key_fields: ['carrier', 'fee'] })), `/app/shipment/${shipment}`);
      await until(() => expect(text(host.querySelector('.doc-head .doc-sub'))).toMatch(/^35\.5/));
      expect(host.querySelector('.doc-head .doc-lock')).toBeNull();
      stopAll();
      const readOnly = await start(withSchema(shipmentSchema({ permissions: { create: true, delete: true, update: false } })), `/app/shipment/${shipment}`);
      await until(() => expect(readOnly.host.querySelector('.doc-head .doc-status .doc-lock')?.getAttribute('aria-label')).toBe('Read only'));
    });

    it('shows the record image left of the title when the schema names one, and nothing without it', async () => {
      const { host } = await start(routes, `/app/shipment/${shipment}`);
      await until(() => expect(host.querySelector('.doc-head h1')).not.toBeNull());
      expect(host.querySelector('.doc-head .doc-img')).toBeNull();
      stopAll();
      const body = copy(screen.compact_shipment_detail).body;
      body.photo = '/files/spring.png';
      const model = { image: 'photo', fields: [...screen.compact_schema.body.models.find((item: { name: string }) => item.name === 'shipment').fields, { name: 'photo', label: 'Photo', type: 'image' }] };
      const withImage = withSchema(shipmentSchema(model)).map(route => String(route[1]) === String(new RegExp(`/api/shipment/${shipment}$`))
        ? [route[0], route[1], { ...screen.compact_shipment_detail, body }] as Route : route);
      const second = await start(withImage, `/app/shipment/${shipment}`);
      await until(() => expect(second.host.querySelector('.doc-head .doc-mark .doc-img img')?.getAttribute('src')).toBe('/files/spring.png'));
      expect(second.host.querySelector('.doc-head .doc-img img')!.getAttribute('alt')).toBe('Spring order');
      stopAll();
      // An Image field's value is an attachment id: the saved image comes from the record's attachments route.
      const saved = copy(screen.compact_shipment_detail).body;
      saved.photo = '12';
      const third = await start(withSchema(shipmentSchema(model)).map(route => String(route[1]) === String(new RegExp(`/api/shipment/${shipment}$`))
        ? [route[0], route[1], { ...screen.compact_shipment_detail, body: saved }] as Route : route), `/app/shipment/${shipment}`);
      await until(() => expect(third.host.querySelector('.doc-head .doc-img img')?.getAttribute('src')).toBe(`/api/shipment/${shipment}/attachments/12`));
      const { imageSource } = await import('../app/record-compact');
      expect(imageSource({ url: 'https://example.test/a.png' })).toBe('https://example.test/a.png');
      expect(imageSource('01j7kzz1hre6c')).toBeNull();
      expect(imageSource('//elsewhere.test/a.png')).toBeNull();
      expect(imageSource(null)).toBeNull();
    });

    it('counts the rows of a closed Table row', async () => {
      const { rowsText, rowNoun } = await import('../app/record-compact');
      expect(rowsText(0)).toBe('No rows');
      expect(rowsText(1)).toBe('1 row');
      expect(rowsText(14)).toBe('14 rows');
      expect(rowNoun('Milestones')).toBe('milestone');
      expect(rowNoun('Address')).toBe('row');
    });
  });

  // The list's side panel draws the same record view as the page: the same card, Main and more information, the same
  // side column behind the same drawer button (at the end of the panel's top line), with Meta.panel hiding parts of it.
  describe('a compact record in a side panel', () => {
    /** A ResizeObserver whose callbacks a test calls with each observed element's width. */
    function measured() {
      const observers: Array<{ callback: ResizeObserverCallback; targets: Element[] }> = [];
      vi.stubGlobal('ResizeObserver', class {
        entry: { callback: ResizeObserverCallback; targets: Element[] };
        constructor(callback: ResizeObserverCallback) { observers.push(this.entry = { callback, targets: [] }); }
        observe(target: Element) { this.entry.targets.push(target); }
        unobserve() {} disconnect() {}
      });
      return (target: Element, width: number) => {
        for (const item of observers) if (item.targets.includes(target)) item.callback([{ target, contentRect: { width } } as unknown as ResizeObserverEntry], {} as ResizeObserver);
      };
    }
    const panel = (host: Element) => host.querySelector<HTMLElement>('.ev-panel')!;

    it('renders the page\'s record view, with the side column behind the drawer button in a narrow panel', async () => {
      const resize = measured();
      const { host } = await start(withSchema(shipmentSchema({ attachments: true, open_in: 'panel' })), `/app/shipment?open=${shipment}`);
      await until(() => expect(panel(host)?.querySelector('.ev-cmp-card')).toBeTruthy());
      const doc = panel(host).querySelector<HTMLElement>('.doc')!;
      // The same view: the compact card, its cards, Main, more information and the footer row; no tabs.
      expect(doc.classList.contains('doc-compact')).toBe(true);
      expect(doc.classList.contains('doc-panel')).toBe(true);
      expect(panel(host).querySelector('[role="tablist"]')).toBeNull();
      expect(panel(host).querySelectorAll('.ev-cards .stat-card')).toHaveLength(3);
      expect([...panel(host).querySelectorAll('.ev-more-row')].map(row => text(row.querySelector('.ev-more-toggle')))).toEqual(['Charges', 'Notes', 'Parcels']);
      expect(panel(host).querySelector('.ev-cmp-card + .ev-rec-foot')).not.toBeNull();
      // The same side column, in the frame, with the drawer button on the title row, before Expand and Close.
      expect(panel(host).querySelector('.doc > .doc-side .side-sec h4') && text(panel(host).querySelector('.doc > .doc-side .side-sec h4'))).toBe('Attachments');
      const bar = panel(host).querySelector('.doc-head .doc-tools')!;
      expect([...bar.querySelectorAll('button')].map(button => button.getAttribute('aria-label'))).toEqual([expect.stringMatching(/side panel|attachments/i), 'Open full page', 'Close (Esc)']);
      const toggle = bar.querySelector<HTMLButtonElement>('.ev-side-toggle button')!;
      expect(toggle.getAttribute('aria-controls')).toBe(panel(host).querySelector('.doc-side')!.id);
      expect(panel(host).querySelector('.ev-crumb-row')).toBeNull();
      // Narrow or wide is the frame's own width, not the window's: a 480 px panel folds the side column into the drawer,
      // a wide one shows it beside the main column, as the page does.
      resize(doc, 480);
      resize(doc.querySelector('.doc-main')!, 444);
      expect([...doc.classList].filter(name => /^doc-(narrow|m|s|xs)$/.test(name))).toEqual(['doc-narrow', 'doc-m', 'doc-s']);
      // The narrow layout (screens.css doc-s) keys the card grid on how many cards there are.
      expect(panel(host).querySelector('.doc.doc-s > .doc-main .ev-cards[data-count="3"]')).not.toBeNull();
      toggle.click();
      await until(() => expect(doc.classList.contains('side-open')).toBe(true));
      // Escape closes the drawer first, not the panel.
      toggle.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      await until(() => expect(doc.classList.contains('side-open')).toBe(false));
      expect(panel(host)).not.toBeNull();
      resize(doc, 1000);
      resize(doc.querySelector('.doc-main')!, 590);
      expect([...doc.classList].filter(name => /^doc-(narrow|m|s|xs)$/.test(name))).toEqual(['doc-m']);
    });

    it('reads as one white section: header with subtitle and panel buttons, a line, flat key cards, fields two to a row', async () => {
      const { host } = await start(withSchema(shipmentSchema({ open_in: 'panel', key_fields: ['carrier', 'fee'] })), `/app/shipment?open=${shipment}`);
      await until(() => expect(panel(host)?.querySelector('.ev-cmp-card')).toBeTruthy());
      const head = panel(host).querySelector('.ev-panel-head .doc-head')!;
      expect(text(head.querySelector('h1'))).toContain('Spring order');
      await until(() => expect(text(head.querySelector('.doc-sub'))).toMatch(/^35\.5/));
      expect([...head.querySelectorAll('.doc-tools button')].map(button => button.getAttribute('aria-label'))).toEqual(['Open full page', 'Close (Esc)']);
      // No separate type line above the header while the panel sits beside the list.
      expect(panel(host).querySelector('.ev-panel-bar')).toBeNull();
      // Vitest hands CSS imports over empty, so the source is read from disk (vitest runs from frontend/).
      const node = (globalThis as any).process;
      const css = node.getBuiltinModule('node:fs').readFileSync(`${node.cwd()}/src/evlet/app/screens.css`, 'utf8') as string;
      expect(css).toMatch(/\.doc-panel\.doc-compact \.doc-main\{background:var\(--surface\)\}/);
      expect(css).toMatch(/\.doc-panel \.ev-cmp-card\{[^}]*border:0/);
      expect(css).toMatch(/\.doc-panel \.ev-cards>\.stat-card\{[^}]*border:0/);
      expect(css).toMatch(/\.doc-panel \.ev-cmp-grid \.fs-g\{grid-template-columns:repeat\(2,minmax\(0,1fr\)\)\}/);
    });

    it('leaves the key cards out of the panel with Meta.panel_summary = False, and the full page keeps them', async () => {
      const { host } = await start(withSchema(shipmentSchema({ open_in: 'panel', panel: { blocks: ['summary'] } })), `/app/shipment?open=${shipment}`);
      await until(() => expect(panel(host)?.querySelector('.ev-cmp-card')).toBeTruthy());
      expect(panel(host).querySelector('.ev-cards')).toBeNull();
      expect(panel(host).querySelector('.ev-cmp-main [data-field="carrier"]')).not.toBeNull();
      byText(panel(host).querySelector('.ev-panel-more')!, 'button', 'Open full page')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await until(() => expect(location.pathname).toBe(`/app/shipment/${shipment}`));
      await until(() => expect(host.querySelectorAll('.ev-cards .stat-card')).toHaveLength(3));
    });

    it('runs a table row\'s heading and tools across the top and gives the table the full width; a section keeps its heading on the left', async () => {
      const model = screen.compact_schema.body.models.find((item: { name: string }) => item.name === 'shipment');
      const blocks = model.record_layout.blocks.map((block: { kind: string; main?: boolean }) => block.kind === 'table' ? { ...block, main: false } : block);
      const { host } = await start(withSchema(shipmentSchema({ attachments: true, record_layout: { blocks } })), `/app/shipment/${shipment}`);
      await until(() => expect(host.querySelector('.ev-more-row[data-section="Stops"]')).not.toBeNull());
      const row = host.querySelector<HTMLElement>('.ev-more-row[data-section="Stops"]')!;
      if (row.classList.contains('closed')) row.querySelector<HTMLButtonElement>('.ev-more-toggle')!.click();
      await until(() => expect(row.querySelector('.grid')).not.toBeNull());
      expect(row.classList.contains('ev-more-wide')).toBe(true);
      expect(row.querySelector('.ev-more-l .ev-more-tools [aria-haspopup="dialog"]')).not.toBeNull();
      expect(row.querySelector('.ev-cmp-th-tools')).toBeNull();
      expect(host.querySelector('.ev-more-row[data-section="Charges"]')!.classList.contains('ev-more-wide')).toBe(false);
    });

    it('hides what Meta.panel leaves out of the shared view, and the full page shows it', async () => {
      const { host } = await start(withSchema(shipmentSchema({ attachments: true, open_in: 'panel', panel: { sections: ['Charges'], blocks: ['summary', 'files', 'info'] } })),
        `/app/shipment?open=${shipment}`);
      await until(() => expect(panel(host)?.querySelector('.ev-cmp-card')).toBeTruthy());
      expect(panel(host).querySelector('.ev-cards')).toBeNull();
      expect([...panel(host).querySelectorAll('.ev-more-row')].map(row => text(row.querySelector('.ev-more-toggle')))).toEqual(['Notes', 'Parcels']);
      expect(panel(host).querySelector('[data-field="declared"]')).toBeNull();
      expect(panel(host).querySelector('.ev-rec-foot')).toBeNull();
      // Nothing left for the side column: no column and no drawer button.
      expect(panel(host).querySelector('.doc-side')).toBeNull();
      expect(panel(host).querySelector('.ev-side-toggle')).toBeNull();
      const note = panel(host).querySelector('.ev-panel-more')!;
      expect(text(note)).toContain('Some parts of this shipment show only on the full page.');
      byText(note, 'button', 'Open full page')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await until(() => expect(location.pathname).toBe(`/app/shipment/${shipment}`));
      await until(() => expect(host.querySelectorAll('.ev-cards .stat-card')).toHaveLength(3));
      expect([...host.querySelectorAll('.ev-more-row')].map(row => text(row.querySelector('.ev-more-toggle')))).toEqual(['Charges', 'Notes', 'Parcels']);
      expect(text(host.querySelector('.doc-side .side-sec h4'))).toBe('Attachments');
    });
  });
});

// The record view of a transaction document over responses recorded from the engine as an editor:
// State steps and rules (void and reopen take a remark), Sequence, measures, meaning metadata, files and the
// activity.
describe('document records', () => {
  afterEach(stopAll);

  // The draft that is issued and paid in part, and the invoice that is voided.
  const draft = invoice.invoice_draft.body.id, voided = invoice.invoice_void.body.id;
  const path = (id: number, rest = '$') => new RegExp(`/api/invoice/${id}${rest}`);
  // The draft's activity as it was when the draft was read; every other detail replays the issued invoice's.
  const routes = (detail: Recorded = invoice.invoice_draft, activity = detail === invoice.invoice_draft ? invoice.invoice_draft_activity : invoice.invoice_activity): Route[] => [
    ['GET', /\/api\/auth\/session$/, invoice.session],
    ['GET', /\/api\/schema$/, invoice.schema],
    ['GET', path(detail.body.id), detail],
    ['GET', /\/api\/invoice\/[0-9a-z]{13}\/measures$/, invoice.invoice_record_measures],
    ['GET', /\/api\/invoice\/[0-9a-z]{13}\/related\/payment\.invoice/, invoice.invoice_related_payments],
    ['GET', /\/api\/invoice\/[0-9a-z]{13}\/related$/, { status: 200, etag: null, body: { counts: { 'payment.invoice': 1 } } }],
    ['GET', /\/api\/invoice\/[0-9a-z]{13}\/activity/, activity],
    ['GET', /\/api\/invoice\/[0-9a-z]{13}\/attachments$/, invoice.invoice_attachments],
    ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
    ['GET', new RegExp(`/api/payment/${invoice.invoice_payment.body.id}$`), invoice.invoice_payment],
  ];
  /** The record's "more information" rows, by title. */
  const rows = (host: Element) => [...host.querySelectorAll('.ev-more-row, .ev-rel')].map(row => text(row.querySelector(':is(.ev-more-toggle, .ev-rel-toggle)')));
  /** Open a "more information" row by its title. */
  const openRow = (host: Element, title: string) => click(host.querySelector(`[data-section="${title}"] :is(.ev-more-toggle, .ev-rel-toggle)`));
  const banner = (host: Element) => text(host.querySelector('.inv-banner > div'));

  it('displays server-owned action inputs without validating or submitting them', async () => {
    const submissions: Record<string, unknown>[] = [];
    // A form of a few fields (a move's remark and asked fields, an action's arguments) in the prompt modal.
    const ctx = { api: {}, schema: new SchemaIndex({ version: 1, ui_version: 1, models: [] }), user: null, links: null } as unknown as AppContext;
    void openForm(ctx, { title: 'Approve', fields: [
      { name: 'reason', label: 'Reason', type: 'text', required: true, read_only: false },
      { name: 'issuer', label: 'Issuer', type: 'text', required: true, read_only: true, default: 'Server' },
      { name: 'pending', label: 'Pending value', type: 'text', required: true, read_only: true },
      { name: 'flag', label: 'Flag', type: 'boolean', required: false, read_only: true, default: false },
      { name: 'number', label: 'Number', type: 'integer', required: false, read_only: true, default: 0 },
    ], run: async values => { submissions.push(values); return null; } });
    await until(() => expect(document.querySelector('.modal.prompt')).not.toBeNull());
    const dialog = document.querySelector('.modal')!;
    const issuer = dialog.querySelector<HTMLInputElement>('[data-field="issuer"] input')!;
    expect(issuer.disabled).toBe(true);
    expect(issuer.value).toBe('Server');
    expect(dialog.querySelector<HTMLInputElement>('[data-field="pending"] input')!.disabled).toBe(true);
    expect(dialog.querySelector<HTMLButtonElement>('[data-field="flag"] button')!.disabled).toBe(true);
    expect(dialog.querySelector<HTMLInputElement>('[data-field="number"] input')!.value).toBe('0');
    click(byText(dialog, '.modal-f button', 'Approve'));
    expect(submissions).toHaveLength(0);
    expect(text(dialog.querySelector('[data-field="reason"] .err'))).toBe('Reason is required');
    expect(text(dialog.querySelector('[data-field="pending"] .err'))).toBe('');
    typeInto(dialog.querySelector<HTMLInputElement>('[data-field="reason"] input')!, 'Reviewed');
    issuer.disabled = false;
    typeInto(issuer, 'Forged');
    click(byText(dialog, '.modal-f button', 'Approve'));
    await until(() => expect(submissions).toEqual([{ reason: 'Reviewed' }]));
    expect(document.querySelector('.modal')).toBeNull();
  });

  it('shows a draft: number to come, status flow, the move, key fields, measures, activity and related records', async () => {
    const { host } = start(routes(), `/app/invoice/${draft}`);
    await until(() => expect(text(host.querySelector('.doc-head h1'))).toBe('Draft invoice'));
    expect(host.querySelector('.doc-head h1')!.classList.contains('mono')).toBe(false);
    expect(text(host.querySelector('.rec-meta'))).toContain('Number assigned on issued');
    expect(banner(host)).toBe('Draft. Everything can change until it is issued.');
    expect([...host.querySelectorAll('.stepper .step')].map(text)).toEqual(['Draft', 'Issued', 'Paid', 'Void']);
    expect(host.querySelector('.stepper .step.cur')!.textContent).toBe('Draft');
    const issue = byText(host, '.doc-head button', 'Issue')!;
    expect(issue.classList.contains('primary')).toBe(true);
    expect(issue.hasAttribute('data-blocked')).toBe(false);
    // Record payment is listed for this role but blocked by its condition.
    expect(byText(host, '.doc-head button', 'Record payment')!.getAttribute('aria-disabled')).toBe('true');
    // No tabs: the Lines grid is in the primary area, the rest is more information, Activity is in the side column.
    expect(host.querySelector('[role="tablist"]')).toBeNull();
    expect(text(host.querySelector('.ev-cmp-main .ev-cmp-th'))).toMatch(/^Lines2/);
    expect(rows(host)).toEqual(['Amounts', 'Related']);
    // E3: the header's stage bar shows and moves the State, so the read form leaves it out.
    await until(() => expect(host.querySelector('.ev-cmp-card .ff')).not.toBeNull());
    expect(host.querySelector('.ev-cmp-card .ff[data-field="status"]')).toBeNull();
    // Key fields make the subtitle; the summary keeps what the header doesn't: per-record measures.
    // The customer is in the primary area, so the subtitle leaves it out: a value shows once per view.
    await until(() => expect(text(host.querySelector('.ev-cmp-main [data-field="customer"]'))).toContain('Al Sahra Trading'));
    expect(text(host.querySelector('.doc-head .doc-sub'))).not.toContain('Al Sahra Trading');
    await until(() => expect([...host.querySelectorAll('.sum-t')].map(item => `${text(item.querySelector('span'))}=${text(item.querySelector('b'))}`))
      .toEqual(['Payments=1', 'Paid=AED 500.00']));
    // Activity: the activity grouped by day, newest first, actors named from the page's users, field
    // changes old and new and Table rows counted.
    await until(() => expect(host.querySelectorAll('.tl-item')).toHaveLength(3));
    const items = [...host.querySelectorAll('.tl-item .hd')].map(item => headText(item));
    expect(items).toEqual(['sara attached signed-copy.pdf', 'sara changed it', 'sara created this record']);
    const changed = host.querySelectorAll('.tl-item')[1];
    expect([...changed.querySelectorAll('.ev-diff')].map(text)).toEqual(['Total AED 0.00 AED 2,680.00', 'Lines 2 added']);
    expect(host.querySelector('.ev-partial')).toBeNull();
    expect(text(host.querySelector('.eff-note'))).toContain('Append-only history');
    expect(host.querySelector('.composer .rt-surface')).not.toBeNull();
    // The side column: the record's files and its activity. The Related section counts related records while closed.
    await until(() => expect(text(byText(host, '.side-sec', /^Attachments/))).toContain('signed-copy.pdf'));
    await until(() => expect([...host.querySelectorAll('.ev-rel-chip')].map(chip => chip.getAttribute('aria-label')).join(' · ')).toContain('Payments: 1'));
    click(host.querySelector('.ev-rel-chip'));
    // A payment has no text field, so its title is its id.
    await until(() => expect(text(document.querySelector('.ev-rel-dialog .ev-row-link'))).toBe(String(invoice.invoice_payment.body.id)));
  });

  it('paints the record first, then fills the number cards and related counts, each with a placeholder until then', async () => {
    let measured!: () => void, counted!: () => void;
    const measures = new Promise<Recorded>(resolve => { measured = () => resolve(copy(invoice.invoice_record_measures)); });
    const counts = new Promise<Recorded>(resolve => { counted = () => resolve({ status: 200, etag: null, body: { counts: { 'payment.invoice': 1 } } }); });
    const slow = routes().map((route): Route => String(route[1]).includes('measures') ? [route[0], route[1], () => measures]
      : String(route[1]).endsWith('related$/') ? [route[0], route[1], () => counts] : route);
    const { host, sent } = start(slow, `/app/invoice/${draft}`);
    await until(() => expect(text(host.querySelector('.doc-head h1'))).toBe('Draft invoice'));
    // The record's values show while the cards' derived numbers and the counts are still on their way.
    await until(() => expect(requests(sent, 'GET', /\/measures$/)).toHaveLength(1));
    const recordRead = sent.findIndex(item => new RegExp(`/api/invoice/${draft}$`).test(item.url));
    expect(sent.findIndex(item => /\/measures$/.test(item.url))).toBeGreaterThan(recordRead);
    expect(text(host.querySelector('.ev-cmp-main [data-field="customer"]'))).toContain('Al Sahra Trading');
    expect([...host.querySelectorAll('.sum-t b')].every(value => value.querySelector('.ev-sk') && text(value) === 'Loading')).toBe(true);
    expect(host.querySelectorAll('.sum-t')).toHaveLength(2);
    await until(() => expect(host.querySelector('.ev-rel-chip .ev-sk')).not.toBeNull());
    expect([...host.querySelectorAll('.ev-rel-chip')].map(chip => chip.getAttribute('aria-label'))).toEqual(['Payments: loading']);
    measured();
    await until(() => expect([...host.querySelectorAll('.sum-t b')].map(text)).toEqual(['1', 'AED 500.00']));
    counted();
    await until(() => expect(text(host.querySelector('.ev-rel-n'))).toBe('1'));
    // Counting and the cards only read.
    expect(sent.filter(item => item.method !== 'GET')).toEqual([]);
  });

  it('explains a blocked move instead of running it', async () => {
    const { host, sent } = start(routes(invoice.invoice_draft_blocked), `/app/invoice/${draft}`);
    await until(() => expect(byText(host, '.doc-head button', 'Issue')).not.toBeNull());
    const issue = byText(host, '.doc-head button', 'Issue')!;
    expect(issue.getAttribute('aria-disabled')).toBe('true');
    click(issue);
    expect(lastToast()).toBe('The condition for this move is not met');
    // The bar offers only moves this person can take now: with the guard not met, Issued is a plain step.
    expect(byText(host, '.stepper .step', 'Issued')!.querySelector('button')).toBeNull();
    click(byText(host, '.stepper .step', 'Issued'));
    expect(requests(sent, 'POST', /moves/)).toHaveLength(0);
  });

  it('issues through the move route, then shows the number and the lock', async () => {
    const { host, sent } = start([...routes(), ['POST', path(draft, '/moves/issue$'), invoice.invoice_issued]], `/app/invoice/${draft}`);
    await until(() => expect(byText(host, '.doc-head button', 'Issue')).not.toBeNull());
    click(byText(host, '.doc-head button', 'Issue'));
    await until(() => expect(text(host.querySelector('.doc-head h1'))).toBe(invoice.invoice_issued.body.number));
    const move = requests(sent, 'POST', /moves\/issue$/)[0];
    expect(move.headers['if-match']).toBe(invoice.invoice_draft.etag);
    expect(move.body).toEqual({});
    expect(host.querySelector('.doc-head h1')!.classList.contains('mono')).toBe(true);
    expect(lastToast()).toBe(`Issue done. Number ${invoice.invoice_issued.body.number}.`);
    expect(banner(host)).toBe('Issued and locked. Only remarks can change.');
    // Locked: only the field declared versioned=False stays editable.
    const editable = [...host.querySelectorAll('.ev-cmp-card .ff')].filter(item => item.querySelector('button.fval')).map(item => item.getAttribute('data-field'));
    expect(editable).toEqual(['remarks']);
    // The number shows in the header (here the title); the form leaves it out, so no stray row repeats it.
    expect(host.querySelector('.ev-cmp-card [data-field="number"]')).toBeNull();
    // The banner says it is locked once; the fields carry no lock of their own.
    expect(host.querySelector('.ff[data-field="customer"] .ff-hint')).toBeNull();
    expect(host.querySelectorAll('.ev-cmp-card .ff-hint:not(.calc):not(.init)')).toHaveLength(0);
    expect(host.querySelector('.ev-more-row[data-section="Postings"]')).toBeNull();
    expect(text(host.querySelector('.ev-cmp-main .g-lock'))).toContain('Locked.');
  });

  it('records a payment through the prompt its inputs open, checking the inputs first', async () => {
    let submitted: Sent | null = null;
    const { host, sent } = start([...routes(invoice.invoice_issued_detail),
      ['POST', path(draft, '/actions/record_payment$'), copy(invoice.invoice_action_prompt)],
      ['POST', /\/api\/_prompts\/fixture-payment-ticket\/submit$/, item => { submitted = item; return copy(invoice.invoice_action_submit); }]], `/app/invoice/${draft}`);
    await until(() => expect(byText(host, '.doc-head button', 'Record payment')).not.toBeNull());
    click(byText(host, '.doc-head button', 'Record payment'));
    await until(() => expect(document.querySelector('.modal.prompt')).not.toBeNull());
    // The action is sent without inputs (with the record's revision) and answers its prompt.
    const opened = requests(sent, 'POST', /actions\/record_payment$/)[0];
    expect(opened.body).toEqual({});
    expect(opened.headers['if-match']).toBe(invoice.invoice_issued_detail.etag);
    const dialog = document.querySelector('.modal')!;
    expect([...dialog.querySelectorAll('.fld label')].map(item => text(item).replace('*', '').trim())).toEqual(['Amount', 'Paid on']);
    (document.activeElement as HTMLElement | null)?.blur();
    const [amount, paidOn] = [...dialog.querySelectorAll<HTMLInputElement>('.fld input')];
    typeInto(amount, '500');
    typeInto(paidOn, '10-11-2026');
    click(byText(dialog, '.modal-f button', 'Record payment'));
    await until(() => expect(submitted).not.toBeNull());
    expect(submitted!.body.values).toEqual({ amount: '500.00', paid_on: '2026-11-10' });
    await until(() => expect(document.querySelector('.modal')).toBeNull());
  });

  it('voids through the void move, whose dialog asks for the required remark under its label', async () => {
    const before = invoice.invoice_void_before;
    const { host, sent } = start([...routes(before), ['POST', path(voided, '/moves/void$'), invoice.invoice_void]], `/app/invoice/${voided}`);
    await until(() => expect(byText(host, '.stepper .step', 'Void')!.querySelector('button')).not.toBeNull());
    click(byText(host, '.stepper .step', 'Void')!.querySelector('button'));
    await until(() => expect(document.querySelector('.modal.prompt')).not.toBeNull());
    const dialog = document.querySelector('.modal')!;
    expect(text(dialog.querySelector('h2'))).toBe('Void');
    expect(text(dialog.querySelector('.fld label')).replace('*', '').trim()).toBe('Reason');
    click(byText(dialog, '.modal-f button', 'Void'));
    expect(text(dialog.querySelector('.err'))).toBe('Reason is required');
    expect(invoice.invoice_void_reason_missing.body.fields).toHaveProperty('remark');
    expect(requests(sent, 'POST', /moves/)).toHaveLength(0);
    typeInto(dialog.querySelector('textarea')!, 'Customer cancelled the order');
    click(byText(dialog, '.modal-f button', 'Void'));
    await until(() => expect(banner(host)).toMatch(/^Void( on [^.]+)?\./));
    const request = requests(sent, 'POST', /moves\/void$/)[0];
    expect(request.body).toEqual({ remark: 'Customer cancelled the order' });
    expect(request.headers['if-match']).toBe(before.etag);
    expect(host.querySelector('.stepper .step.cur')!.classList.contains('lost')).toBe(true);
    expect(lastToast()).toBe('Moved to Void');
    // The reversal rows show beside the posted ones.
  });

  it('reopens an issued invoice as admin with a required remark', async () => {
    const before = invoice.invoice_reopen_before, reopened = invoice.invoice_reopen, id = before.body.id;
    const admin: Route[] = routes(before).map(route => route[1].source.includes('session') ? ['GET', route[1], invoice.invoice_admin_session] : route);
    const { host, sent } = start([...admin, ['POST', path(id, '/moves/reopen$'), reopened]], `/app/invoice/${id}`);
    await until(() => expect(byText(host, '.stepper .step', 'Draft')!.querySelector('button')).not.toBeNull());
    click(byText(host, '.stepper .step', 'Draft')!.querySelector('button'));
    await until(() => expect(document.querySelector('.modal.prompt')).not.toBeNull());
    const dialog = document.querySelector('.modal')!;
    expect(text(dialog.querySelector('h2'))).toBe('Reopen');
    click(byText(dialog, '.modal-f button', 'Reopen'));
    expect(text(dialog.querySelector('.err'))).toBe('Remark is required');
    expect(invoice.invoice_reopen_remark_missing.status).toBe(422);
    expect(requests(sent, 'POST', /moves/)).toHaveLength(0);
    typeInto(dialog.querySelector('textarea')!, 'Wrong customer');
    click(byText(dialog, '.modal-f button', 'Reopen'));
    await until(() => expect(banner(host)).toBe('Draft. Everything can change until it is issued.'));
    const request = requests(sent, 'POST', /moves\/reopen$/)[0];
    expect(request.body).toEqual({ remark: 'Wrong customer' });
    expect(request.headers['if-match']).toBe(before.etag);
    // It posted before, so it is kept: the More menu offers no Delete.
    expect(reopened.body._deletable).toBe(false);
    click(host.querySelector('.doc-head button[aria-label="More actions"]'));
    expect([...document.querySelectorAll('[role="menuitem"]')].map(text)).not.toContain('Delete');
    (document.activeElement as HTMLElement | null)?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    // The number stays; the reversal rows show beside the posted ones.
    expect(reopened.body.number).toBe(before.body.number);
  });

  it('offers no reopen to a role the rule does not name', async () => {
    const { host } = start(routes(invoice.invoice_reopen_editor), `/app/invoice/${invoice.invoice_reopen_editor.body.id}`);
    await until(() => expect(byText(host, '.stepper .step', 'Void')!.querySelector('button')).not.toBeNull());
    expect(byText(host, '.stepper .step', 'Draft')!.querySelector('button')).toBeNull();
    expect(banner(host)).toBe('Issued and locked. Only remarks can change.');
  });

  it('offers no upload and no remove on a locked record, whose files the server refuses to change', async () => {
    const { host } = start(routes(invoice.invoice_issued_detail), `/app/invoice/${draft}`);
    await until(() => expect(text(byText(host, '.side-sec', /^Attachments/))).toContain('signed-copy.pdf'));
    expect(host.querySelector('.ev-upload')).toBeNull();
    expect(host.querySelector('.ev-file-remove')).toBeNull();
    expect(invoice.invoice_attachment_locked.status).toBe(409);
  });

  it('shows a changed Link in the history as the linked record title, never as an amount', async () => {
    const activity = copy(invoice.invoice_draft_activity);
    const customer = invoice.invoice_customer.body.id;
    activity.body.items[1].data.fields = { customer: { old: null, new: customer }, ...activity.body.items[1].data.fields };
    const { host } = start(routes(invoice.invoice_draft, activity), `/app/invoice/${draft}`);
    await until(() => expect(host.querySelectorAll('.tl-item')).toHaveLength(3));
    const changed = host.querySelectorAll('.tl-item')[1];
    await until(() => expect([...changed.querySelectorAll('.ev-diff')].map(text)[0]).toBe('Customer empty Al Sahra Trading'));
    expect(text(changed)).not.toContain('Invalid amount');
  });

  it('shows the issued invoice activity as the engine records it: moves, numbers, actions and people', async () => {
    const { host } = start(routes(invoice.invoice_issued_detail), `/app/invoice/${draft}`);
    await until(() => expect(host.querySelectorAll('.tl-item')).toHaveLength(invoice.invoice_activity.body.items.length));
    const heads = [...host.querySelectorAll('.tl-item .hd')].map(item => headText(item));
    expect(heads).toEqual([
      'The system logged a message to the customer',
      'sara planned a follow-up',
      'sara completed a follow-up',
      'sara planned a follow-up',
      'sara added a note',
      'sara ran Record payment',
      `sara assigned the number ${invoice.invoice_issued.body.number}`,
      'sara moved it from Draft to Issued',
      'sara attached signed-copy.pdf',
      'sara changed it',
      'sara created this record',
    ]);
    const items = [...host.querySelectorAll('.tl-item')];
    // A logged message keeps its subject; follow ups show the due date, the assignee and whether they are done.
    expect(text(items[0].querySelector('.note'))).toBe('Balance duePayment reminder logged');
    expect(text(items[1].querySelector('.ev-fu'))).toBe('Due 30-11-2026 · Open');
    expect(text(items[3].querySelector('.ev-fu'))).toBe('Due 15-11-2026 for sara · Done');
    expect(text(items[2].querySelector('.note'))).toBe('Balance due by the end of the month');
    expect(text(items[5].querySelector('.ev-diff'))).toBe('Remarks empty Paid 500.00 on 2026-11-10');
    // The move lists what else it changed.
    expect(text(items[7].querySelector('.ev-diff'))).toBe('Outstanding AED 0.00 AED 2,680.00');
    expect(host.querySelector('.ev-partial')).toBeNull();
  });

  it('adds a note through the activity route and reloads the history', async () => {
    let reloaded = false;
    const { host, sent } = start([...routes(invoice.invoice_issued_detail),
      ['POST', path(draft, '/activity$'), () => { reloaded = true; return copy(invoice.invoice_activity_note); }]], `/app/invoice/${draft}`);
    await until(() => expect(host.querySelector('.composer .rt-surface')).not.toBeNull());
    typeRich(host.querySelector<HTMLElement>('.composer .rt-surface')!, 'Customer asked for a copy by email');
    click(byText(host, '.composer button', 'Save note'));
    await until(() => expect(lastToast()).toBe('Note added'));
    expect(reloaded).toBe(true);
    expect(requests(sent, 'POST', /\/activity$/)[0].body).toEqual({ kind: 'note', html: '<p>Customer asked for a copy by email</p>' });
    await until(() => expect(requests(sent, 'GET', /\/activity/)).toHaveLength(2));
    expect(host.querySelector('.composer .rt-surface')!.textContent).toBe('');
  });

  it('shows a viewer the activity, with no note box', async () => {
    const viewerRoutes: Route[] = [
      ['GET', /\/api\/auth\/session$/, invoice.invoice_viewer_session],
      ['GET', /\/api\/schema$/, invoice.invoice_viewer_schema],
      ...routes(invoice.invoice_viewer_detail, invoice.invoice_viewer_activity).slice(2),
    ];
    const { host, sent } = start(viewerRoutes, `/app/invoice/${draft}`);
    await until(() => expect(host.querySelectorAll('.tl-item')).toHaveLength(invoice.invoice_viewer_activity.body.items.length));
    expect(host.querySelector('.composer')).toBeNull();
    // The viewer reads every field these entries name, so none is marked partial.
    expect([...host.querySelectorAll('.tl-item')].filter(item => item.querySelector('.ev-partial'))).toHaveLength(0);
    expect(requests(sent, 'POST', /\/activity$/)).toHaveLength(0);
    expect(invoice.invoice_viewer_note_refused.status).toBe(403);
  });

  it('names the AI assistant a change came through, after the person', async () => {
    const activity = copy(invoice.invoice_draft_activity);
    activity.body.items[1].via = 'Claude';
    const { host } = start(routes(invoice.invoice_draft, activity), `/app/invoice/${draft}`);
    await until(() => expect(host.querySelectorAll('.tl-item')).toHaveLength(3));
    const items = [...host.querySelectorAll('.tl-item .hd')].map(item => headText(item));
    expect(items).toEqual(['sara attached signed-copy.pdf', 'sara changed it via Claude', 'sara created this record']);
  });

  it('shows emails from a personal mailbox, without an address the reader may not see', async () => {
    const activity = copy(invoice.invoice_draft_activity);
    const first = activity.body.items[0];
    activity.body.items = [{ ...first, id: 900, kind: 'message', data: { text: 'Can you ship Monday?', subject: 'Order', party: 'buyer@acme.test', direction: 'in', source: 'mailbox' } },
      { ...first, id: 901, kind: 'message', partial: true, data: { text: 'Thanks', subject: 'Re: Order', party: null, direction: 'out', source: 'mailbox' } }];
    activity.body.total = 2;
    const { host } = start(routes(invoice.invoice_draft, activity), `/app/invoice/${draft}`);
    await until(() => expect(host.querySelectorAll('.tl-item')).toHaveLength(2));
    const items = [...host.querySelectorAll('.tl-item .hd')].map(item => headText(item));
    expect(items).toEqual(['sara received an email from buyer@acme.test', 'sara sent an email to a contact']);
    expect(text(host.querySelector('.tl-item .note .subj'))).toBe('Order');
  });
});
