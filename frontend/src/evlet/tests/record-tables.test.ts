// Tables on a record page: read-only tables and the declared totals under a table.
import { afterEach, describe, expect, it } from 'vitest';
import { byText, click, invoice, start, stopAll, text, until, screen, type Route } from './screens-helpers';
import { copy, type Recorded } from './server';
import { change } from './ui-helpers';
import { sections, type ScreenModel } from '../app/meta';

// A child table that is read only on the record page stays read only when it is expanded: in focus
// view and in the row editor. Replays the recorded invoice (a draft, and the same invoice issued and
// locked by its State).
describe('read-only tables', () => {
  afterEach(stopAll);

  const id = invoice.invoice_draft.body.id;
  const detailPath = new RegExp(`/api/invoice/${id}$`);

  type Setup = { detail?: Recorded; schema?: Recorded };

  async function openLines({ detail = invoice.invoice_draft, schema = invoice.schema }: Setup = {}) {
    const { host } = start([
      ['GET', /\/api\/auth\/session$/, invoice.session],
      ['GET', /\/api\/schema$/, schema],
      ['GET', detailPath, detail],
      ['GET', /\/api\/invoice\/[0-9a-z]{13}\/(measures|related|activity|attachments)/, { status: 200, etag: null, body: { items: [], total: 0, limit: 50, offset: 0 } }],
      ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
    ], `/app/invoice/${id}`);
    // The Lines table is in the record's primary area.
    await until(() => expect(host.querySelectorAll('.grid tbody tr[data-key]')).toHaveLength(2));
    return host;
  }

  const grid = (host: Element) => host.querySelector<HTMLElement>('.grid')!;
  const enterFocus = (host: Element) => {
    click(byText(grid(host), '.g-bar button', /Focus/));
    expect(grid(host).classList.contains('max')).toBe(true);
  };
  const openRow = (host: Element) => {
    click(grid(host).querySelector('tbody tr[data-key] .g-exp')!);
    const panel = grid(host).querySelector<HTMLElement>('.g-ed-main');
    expect(panel).not.toBeNull();
    return panel!;
  };
  const buttons = (root: Element) => [...root.querySelectorAll('button')].map(text);
  /** The row editor's value controls: inputs, and the buttons that open a choice or a link. */
  const controls = (panel: Element, field: string) =>
    [...panel.querySelectorAll<HTMLInputElement | HTMLButtonElement>(`.fld[data-field="${field}"] :is(input, textarea, select, button.input)`)];
  const cellOf = (host: Element, col: string) => grid(host).querySelector<HTMLElement>(`tbody tr[data-key] td[data-col="${col}"]`)!;

  /** Everything the expanded views show for a read-only table: no add, move or remove, no editable value. */
  function expectReadOnly(host: Element) {
    for (const focus of [false, true]) {
      if (focus) enterFocus(host);
      expect(grid(host).querySelector('.g-add')).toBeNull();
      expect(cellOf(host, 'qty').getAttribute('aria-readonly')).toBe('true');
      click(cellOf(host, 'qty'));
      expect(grid(host).querySelector('td.editing')).toBeNull();
      // Rows still open, to read them.
      const panel = openRow(host);
      expect(text(panel.querySelector('.g-ed-pos'))).toBe('1 of 2');
      for (const label of ['Delete line', 'Insert below']) expect(buttons(panel)).not.toContain(label);
      for (const field of ['item', 'qty', 'rate']) {
        expect(controls(panel, field).length).toBeGreaterThan(0);
        expect(controls(panel, field).every(control => control.disabled)).toBe(true);
      }
      click(byText(panel, 'button', 'Done'));
    }
  }

  it('stays read only in focus view and the row editor when a State locks the record', async () => {
    const host = await openLines({ detail: invoice.invoice_issued_detail });
    expect(text(grid(host).querySelector('.g-lock'))).toContain('Locked.');
    expectReadOnly(host);
    // The lock shows once, under the table, not beside each field of the row editor.
    expect(text(openRow(host).querySelector('.fld[data-field="qty"] label'))).not.toContain('locked');
    expect(text(grid(host).querySelector('.g-lock'))).toContain('Locked.');
  });

  it('stays read only for a record the server reports locked, as a cancelled one is', async () => {
    const cancelled = copy(invoice.invoice_draft);
    cancelled.body._locked = true;
    const host = await openLines({ detail: cancelled });
    expectReadOnly(host);
  });

  it('stays read only without write permission on the record', async () => {
    const schema = copy(invoice.schema);
    schema.body.models.find((model: { name: string }) => model.name === 'invoice').permissions.update = false;
    const host = await openLines({ schema });
    expectReadOnly(host);
  });

  it('keeps a read-only line field read only in the row editor, and the rest editable', async () => {
    const schema = copy(invoice.schema);
    const lines = schema.body.models.find((model: { name: string }) => model.name === 'invoice_lines');
    lines.fields.find((field: { name: string }) => field.name === 'qty').read_only = true;
    const host = await openLines({ schema });
    enterFocus(host);
    expect(cellOf(host, 'qty').getAttribute('aria-readonly')).toBe('true');
    const panel = openRow(host);
    expect(controls(panel, 'qty').every(control => control.disabled)).toBe(true);
    // Read only while the lines are editable: this field keeps its own lock.
    expect(text(panel.querySelector('.fld[data-field="qty"] label'))).toContain('read only');
    expect(controls(panel, 'rate').every(control => !control.disabled)).toBe(true);
    expect(buttons(panel)).toEqual(expect.arrayContaining(['Delete line', 'Insert below']));
  });

  it('stays editable in focus view and the row editor when the record is editable', async () => {
    const host = await openLines();
    enterFocus(host);
    expect(grid(host).querySelector('.g-add')).not.toBeNull();
    const panel = openRow(host);
    expect(buttons(panel)).toEqual(expect.arrayContaining(['Delete line', 'Insert below', 'Done']));
    for (const field of ['item', 'qty', 'rate']) expect(controls(panel, field).every(control => !control.disabled)).toBe(true);
    const qty = controls(panel, 'qty')[0] as HTMLInputElement;
    qty.value = '5';
    qty.dispatchEvent(new Event('input', { bubbles: true }));
    qty.dispatchEvent(new Event('change', { bubbles: true }));
    qty.dispatchEvent(new FocusEvent('blur'));
    // The table shows only its first column beside the open row; Done brings the other columns back.
    click(byText(panel, 'button', 'Done'));
    await until(() => expect(text(cellOf(host, 'qty'))).toContain('5'));
  });
});

// Table(totals=...): the declared fields of the record under its table, as a stack in the declared order, over the
// responses recorded for the Bill model and its Quick bill prompt (totals_* in screens-fixture.json).
describe('table totals', () => {
  afterEach(stopAll);

  const bill = screen.totals_bill.body.id as string, empty = screen.totals_empty.body.id as string;
  const routes: Route[] = [
    ['GET', /\/api\/auth\/session$/, screen.totals_session],
    ['GET', /\/api\/schema$/, screen.totals_schema],
    ['GET', new RegExp(`/api/bill/${bill}$`), screen.totals_bill],
    ['GET', new RegExp(`/api/bill/${empty}$`), screen.totals_empty],
    ['POST', new RegExp(`/api/bill/${bill}/actions/quick_bill$`), screen.totals_prompt],
  ];
  /** The stack's shown lines as [label, value] ("" for a line edited in place), and whether the last is emphasized. */
  const lines = (root: ParentNode) => [...root.querySelectorAll<HTMLElement>('.g-totals .g-tl')].filter(line => !line.hidden)
    .map(line => [text(line.querySelector('span')), text(line.querySelector('b'))]);
  const line = (root: ParentNode, name: string) => root.querySelector<HTMLElement>(`.g-totals .g-tl[data-field="${name}"]`)!;
  const switchOf = (host: Element, name: string) => host.querySelector<HTMLElement>(`[data-field="${name}"] button[role=switch]`)!;

  async function open(id = bill) {
    const started = start(routes, `/app/bill/${id}`);
    await until(() => expect(started.host.querySelector('[data-table-block="lines"]')).not.toBeNull());
    return started.host;
  }

  it('shows the declared fields in order, the last emphasized, and leaves them out of the form', async () => {
    const host = await open();
    await until(() => expect(host.querySelector('.g-totals')).not.toBeNull());
    // Freight applies only once shipped; the discount is edited in its line.
    expect(lines(host)).toEqual([['Net total', 'AED 250.00'], ['Discount %', ''], ['Discount', 'AED 0.00'], ['Grand total', 'AED 250.00']]);
    expect(line(host, 'discount_percent').querySelector('input')).not.toBeNull();
    expect(line(host, 'grand_total').classList.contains('gt')).toBe(true);
    expect(host.querySelectorAll('.g-sum')).toHaveLength(0);
    // Each shows once: not among the record's fields, not under Other.
    for (const name of ['net_total', 'discount_percent', 'discount', 'freight', 'handling', 'grand_total'])
      expect(host.querySelectorAll(`[data-field="${name}"]:not(.g-tl)`)).toHaveLength(0);
    expect(host.querySelector('.ev-more-row[data-section="Other"]')).toBeNull();
    // The total line under the columns stays as it is.
    expect(text(host.querySelector('tfoot'))).toContain('AED 250.00');
  });

  it('recalculates the lines below at once as the discount is typed', async () => {
    const host = await open();
    await until(() => expect(line(host, 'discount_percent')?.querySelector('input')).toBeTruthy());
    change(line(host, 'discount_percent').querySelector('input')!, '10');
    await until(() => expect(lines(host).slice(2)).toEqual([['Discount', 'AED 25.00'], ['Grand total', 'AED 225.00']]));
  });

  it('adds and drops lines as their applies_when and visible_when turn', async () => {
    // A new bill: nothing is saved while the switches change. Its first row brings the totals.
    const { host } = start(routes, '/app/bill/new');
    await until(() => expect(host.querySelector('[data-table-block="lines"] .g-addrow')).not.toBeNull());
    click(host.querySelector('[data-table-block="lines"] .g-addrow'));
    await until(() => expect(host.querySelector('.g-totals')).not.toBeNull());
    expect(line(host, 'freight').hidden).toBe(true);
    expect(line(host, 'handling').hidden).toBe(true);
    click(switchOf(host, 'shipped'));
    await until(() => expect(line(host, 'freight').hidden).toBe(false));
    expect(line(host, 'handling').hidden).toBe(false);
    expect(lines(host).map(([label]) => label)).toEqual(['Net total', 'Discount %', 'Discount', 'Freight', 'Handling', 'Grand total']);
    click(switchOf(host, 'shipped'));
    await until(() => expect(line(host, 'freight').hidden).toBe(true));
    expect(line(host, 'handling').hidden).toBe(true);
  });

  it('shows a locked field as a read-only line', async () => {
    const host = await open();
    await until(() => expect(line(host, 'discount_percent')?.querySelector('input')).toBeTruthy());
    click(switchOf(host, 'approved'));
    await until(() => expect(line(host, 'discount_percent').querySelector('input')).toBeNull());
    expect(text(line(host, 'discount_percent').querySelector('b'))).toBe('0.00%');
  });

  it('shows no totals stack while the table is hidden by its rule', async () => {
    // A new bill: nothing is saved while the switch changes.
    const { host } = start(routes, '/app/bill/new');
    await until(() => expect(host.querySelector('[data-table-block="lines"] .g-addrow')).not.toBeNull());
    click(host.querySelector('[data-table-block="lines"] .g-addrow'));
    await until(() => expect(host.querySelector('.g-totals')).not.toBeNull());
    const block = () => host.querySelector<HTMLElement>('[data-table-block="lines"]')!;
    expect(block().hidden).toBe(false);
    click(switchOf(host, 'hide_lines'));
    // The whole block hides, its totals stack with it; the totals fields show nowhere else.
    await until(() => expect(block().hidden).toBe(true));
    expect(block().contains(host.querySelector('.g-totals'))).toBe(true);
    expect(host.querySelectorAll('[data-field="grand_total"]:not(.g-tl)')).toHaveLength(0);
    click(switchOf(host, 'hide_lines'));
    await until(() => expect(block().hidden).toBe(false));
  });

  it('shows no totals while the table has no rows', async () => {
    const host = await open(empty);
    expect(host.querySelector('.g-totals')).toBeNull();
  });

  it('shows the same stack under a prompt table', async () => {
    const host = await open();
    click(byText(host, '.doc-head button', 'Quick bill'));
    await until(() => expect(document.querySelector('.modal.prompt .prompt-table')).not.toBeNull());
    const sheet = document.querySelector<HTMLElement>('.modal.prompt')!;
    expect(sheet.querySelector('.g-totals')).toBeNull();
    click(sheet.querySelector('.prompt-table .g-addrow'));
    await until(() => expect(sheet.querySelector('.g-totals')).not.toBeNull());
    expect(lines(sheet).map(([label]) => label)).toEqual(['Net total', 'Discount %', 'Grand total']);
    expect(line(sheet, 'grand_total').classList.contains('gt')).toBe(true);
    expect(sheet.querySelectorAll('.ff[data-field="discount_percent"], .fld[data-field="discount_percent"]')).toHaveLength(0);
  });

  it('places the totals fields as usual for a role that cannot read the table', () => {
    const bill = (screen.totals_schema.body.models as ScreenModel[]).find(model => model.name === 'bill')!;
    const placed = (model: ScreenModel) => sections(model).map(section => [section.label, section.fields.map(field => field.name)]);
    // A block that names a totals field keeps it for that role; the browser drops it while the table shows.
    const named = { ...bill, layout: [...bill.layout!, { label: 'Money', fields: ['discount_percent'] }] } as ScreenModel;
    expect(placed(named)).toEqual([['Details', ['title', 'shipped', 'approved', 'hide_lines']]]);
    // Without the table (the role cannot read its rows), the field shows where the block puts it, the rest under Other.
    expect(placed({ ...named, children: [] })).toEqual([['Details', ['title', 'shipped', 'approved', 'hide_lines']], ['Money', ['discount_percent']],
      ['Other', ['net_total', 'discount', 'freight', 'handling', 'grand_total']]]);
  });
});
