// ChildTable rows: the Add row placeholder (also per section), sections (read, drawn, renamed, moved, paged,
// summed, duplicated), the selection bar's Duplicate and Delete, the row editor, Undo, and nested rows.
import { afterEach, describe, expect, it } from 'vitest';
import { cell } from '../reactive';
import { ChildTable, rowSummary, type ChildTableControls } from '../ui/childtable';
import { RecordStore } from '../model/record';
import { buildChanges, tableChanges } from '../model/changes';
import type { AppSchema } from '../model/schema';
import { duplicateOf } from '../app/duplicate';
import { backend, bigOrder, cleanup, id, render, schema } from './ui-helpers';
import { sectionedOrder } from './childtable-helpers';

afterEach(cleanup);

const rowsIn = (host: Element) => [...host.querySelectorAll<HTMLElement>('tbody tr[data-key]:not(.g-sec)')];
// The rows of the outer table only, not of a nested table in the row editor.
const outerRows = (host: Element) => [...host.querySelectorAll<HTMLElement>(':scope > .grid > .g-body > .g-scroll > table > tbody > tr[data-key]:not(.g-sec)')];
const placeholders = (host: Element) => [...host.querySelectorAll<HTMLElement>('tbody tr.g-addrow')];
const finalAdd = (host: Element) => host.querySelector<HTMLElement>('tbody tr.g-addrow-end');
const press = (target: Element, key: string, options: KeyboardEventInit = {}) => target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...options }));
const barButton = (host: Element, label: string) => [...host.querySelectorAll<HTMLButtonElement>('.g-bar button')].find(button => button.textContent!.includes(label));
const buttonIn = (root: Element, label: string) => [...root.querySelectorAll<HTMLButtonElement>('button')].find(button => button.textContent?.trim() === label || button.getAttribute('aria-label') === label)!;
const position = (host: Element) => host.querySelector('.g-ed-pos')!.textContent;
const lastToast = () => [...document.querySelectorAll('.toast')].pop()!;
const deleteSelected = (host: Element) => {
  barButton(host, 'Delete')!.click();
  // Delete asks first; its main action confirms.
  document.querySelector<HTMLButtonElement>('.modal-wrap [data-primary]')!.click();
};

describe('the Add row placeholder', () => {
  it('is the last row, above the total line, and adds a row there with the cursor in its first editable cell', async () => {
    const { store } = await bigOrder(2);
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['qty', 'rate', 'amount'] }));
    const add = finalAdd(host)!;
    expect(add).not.toBeNull();
    // The last row of the body, after the rows (the total line is the footer).
    expect([...host.querySelectorAll('tbody tr:not(.spacer)')].at(-1)).toBe(add);
    expect(add.querySelector('.g-add')!.textContent).toBe('Add row');
    expect(add.querySelector('.g-addrow-plus')).not.toBeNull();
    // No sections in this schema, so no "or add a section"; no Add row button under the table either.
    expect(add.querySelector('.g-add-sec')).toBeNull();
    expect(host.querySelector('.g-under .g-add')).toBeNull();
    add.querySelector<HTMLButtonElement>('.g-add')!.click();
    expect(rowsIn(host)).toHaveLength(3);
    const cell = rowsIn(host)[2].querySelector('td[data-col="qty"]')!;
    expect(cell.classList.contains('editing')).toBe(true);
    expect(cell.contains(document.activeElement)).toBe(true);
  });

  it('a click anywhere on the placeholder adds a row, and Enter in a new last row with a value adds the next', async () => {
    const { store } = await bigOrder(1);
    const lines = store.table('lines');
    const host = render(() => ChildTable({ table: lines, columns: ['qty', 'rate'] }));
    finalAdd(host)!.querySelector<HTMLElement>('td')!.click();
    expect(lines.rows.peek()).toHaveLength(2);
    const input = host.querySelector<HTMLInputElement>('td.editing input')!;
    input.value = '4';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    press(input, 'Enter');
    expect(lines.rows.peek()).toHaveLength(3);
    expect(lines.rows.peek()[1].field('qty').value.peek()).toBe('4.0000');
    expect(rowsIn(host)[2].querySelector('td[data-col="qty"]')!.classList.contains('editing')).toBe(true);
    // Enter in a new row without typing anything does not pile up blank rows.
    press(host.querySelector('td.editing input')!, 'Enter');
    expect(lines.rows.peek()).toHaveLength(3);
  });

  it('Enter in a saved last row moves on without adding a row', async () => {
    const store = await sectionedOrder();
    const lines = store.table('lines');
    const host = render(() => ChildTable({ table: lines, columns: ['product', 'qty'] }));
    rowsIn(host).at(-1)!.querySelector<HTMLElement>('td[data-col="qty"]')!.click();
    press(host.querySelector('td.editing input')!, 'Enter');
    expect(lines.rows.peek()).toHaveLength(5);
  });

  it('is hidden on a locked table and at max_rows', async () => {
    const { store } = await bigOrder(2);
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['qty', 'rate'], locked: true }));
    expect(placeholders(host)).toHaveLength(0);
    expect(host.querySelector('.g-add')).toBeNull();
    cleanup();
    const full = await bigOrder(2);
    // The table's schema entry is shared with the other tests: put max_rows back after.
    const meta = full.store.table('lines').meta, max = meta.max_rows;
    meta.max_rows = 3;
    try {
      const other = render(() => ChildTable({ table: full.store.table('lines'), columns: ['qty', 'rate'] }));
      finalAdd(other)!.querySelector<HTMLButtonElement>('.g-add')!.click();
      expect(full.store.table('lines').rows.peek()).toHaveLength(3);
      expect(finalAdd(other)).toBeNull();
    } finally { meta.max_rows = max; }
  });
});

describe('adding rows to a table with sections', () => {
  it('ends each open section with its own placeholder; the last one adds to the last section and offers a section', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    const [hardware, services] = table.sections.peek();
    // Hardware's placeholder sits after its two lines, before the Services section row.
    const own = placeholders(host).filter(row => !row.classList.contains('g-addrow-end'));
    expect(own.map(row => row.dataset.add)).toEqual([hardware.key]);
    expect(own[0].previousElementSibling).toBe(rowsIn(host)[1]);
    expect(own[0].nextElementSibling!.classList.contains('g-sec')).toBe(true);
    expect(own[0].querySelector('.g-add-sec')).toBeNull();
    // The last placeholder carries "or add a section", in the next column.
    const tds = finalAdd(host)!.querySelectorAll('td');
    expect(tds[1].textContent).toBe('Add row');
    expect(tds[2].textContent).toBe('or add a section');
    // A closed section shows no placeholder.
    host.querySelector<HTMLButtonElement>('tr.g-sec .g-sec-tog')!.click();
    expect(placeholders(host).filter(row => !row.classList.contains('g-addrow-end'))).toHaveLength(0);
    expect(services.key).toBe(table.sections.peek()[1].key);
  });

  it('adds at the end of the section, and the change set\'s order keeps it there after a save and reload', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    const [first, second, third] = table.rows.peek();
    placeholders(host)[0].querySelector<HTMLButtonElement>('.g-add')!.click();
    const added = table.rows.peek()[2];
    expect(added.isNew).toBe(true);
    expect(table.rows.peek().slice(0, 4)).toEqual([first, second, added, third]);
    // Services still starts at its first line, so the new row is Hardware's third.
    expect(table.sections.peek()[1].before).toBe(third.key);
    expect(host.querySelector('tr.g-sec .g-sec-n')!.textContent).toBe('3 lines');
    // The cursor is in the new row's first editable cell (the product picker).
    expect(host.querySelector('td.editing')!.closest('tr')!.dataset.key).toBe(added.key);
    const order = tableChanges(table)!.order as string[];
    expect(order.slice(0, 5)).toEqual(['s1', first.id, second.id, added.key, 's2']);
    expect(order).toHaveLength(8);
    // The server stores rows in that order; reading it back puts the row under Hardware again.
    const reloaded = await sectionedOrder({ detailOf: lines => {
      const byId = new Map(lines.map(line => [String(line.id), line]));
      const copyOf = (({ children: _nested, ...line }) => ({ ...line, id: id(950) }))(byId.get(String(first.id))!);
      // The detail carries the first page of lines; the rest come from the lines route as before.
      return order.flatMap(item => item === added.key ? [copyOf] : byId.has(item) ? [byId.get(item)!] : []);
    } });
    const again = reloaded.table('lines');
    expect(again.rows.peek()[2].id).toBe(id(950));
    expect(again.sections.peek().map(section => [section.label, section.before])).toEqual([
      ['Hardware', again.rows.peek()[0].key], ['Services', again.rows.peek()[3].key]]);
    reloaded.dispose();
  });

  it('the last placeholder adds to the end of the last section, also a new empty one, and opens a closed one', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    // "or add a section" adds a section at the end, its label being renamed.
    finalAdd(host)!.querySelector<HTMLButtonElement>('.g-add-sec')!.click();
    await Promise.resolve();
    const input = host.querySelector<HTMLInputElement>('tr.g-sec .g-sec-input')!;
    expect(input).not.toBeNull();
    input.value = 'Delivery';
    press(input, 'Enter');
    const delivery = table.sections.peek()[2];
    expect(delivery.label).toBe('Delivery');
    // The new empty section now has the last placeholder, and Services ends with its own.
    expect(placeholders(host).filter(row => !row.classList.contains('g-addrow-end')).map(row => row.dataset.add)).toEqual(
      [table.sections.peek()[0].key, table.sections.peek()[1].key]);
    finalAdd(host)!.querySelector<HTMLButtonElement>('.g-add')!.click();
    const added = table.rows.peek().at(-1)!;
    expect(table.sections.peek()[2].before).toBe(added.key);
    const order = tableChanges(table)!.order as string[];
    expect(order.slice(-2)).toEqual([delivery.key, added.key]);
    // Into a closed last section: it opens to show the new row.
    host.querySelectorAll<HTMLButtonElement>('tr.g-sec .g-sec-tog')[2].click();
    press(host.querySelector('td.editing') ?? host, 'Escape');
    finalAdd(host)!.querySelector<HTMLButtonElement>('.g-add')!.click();
    expect(host.querySelectorAll('tr.g-sec .g-sec-tog')[2].getAttribute('aria-expanded')).toBe('true');
    expect(rowsIn(host).at(-1)!.dataset.key).toBe(table.rows.peek().at(-1)!.key);
  });
});

describe('the selection bar', () => {
  it('shows the count, then Duplicate and Delete; Duplicate copies the rows without ids after the last selected', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    let controls: ChildTableControls | null = null;
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'], controls: value => { controls = value; } }));
    const [first, second, third] = table.rows.peek();
    rowsIn(host)[0].querySelector<HTMLElement>('[role="checkbox"]')!.click();
    rowsIn(host)[2].querySelector<HTMLElement>('[role="checkbox"]')!.click();
    expect(host.querySelector('.g-selinfo')!.textContent).toBe('2 selected');
    expect(controls!.selected.peek()).toBe(2);
    barButton(host, 'Duplicate')!.click();
    const rows = table.rows.peek();
    expect(rows).toHaveLength(7);
    // Both copies directly after the last selected row (the third line, in Services), in their order.
    expect(rows.slice(0, 5).map(row => row === first || row === second || row === third ? row.key : 'copy')).toEqual([first.key, second.key, third.key, 'copy', 'copy']);
    expect(rows[3].isNew && rows[4].isNew).toBe(true);
    expect(rows[3].field('qty').value.peek()).toBe(first.field('qty').value.peek());
    expect(rows[4].field('qty').value.peek()).toBe(third.field('qty').value.peek());
    expect(tableChanges(table)!.create).toHaveLength(2);
    expect((tableChanges(table)!.create as Array<Record<string, unknown>>).every(item => !('id' in item))).toBe(true);
  });

  it('a section\'s checkbox selects the section alone; Duplicate copies it with its lines, Delete keeps its lines', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    const [first, second, third] = table.rows.peek();
    host.querySelector<HTMLElement>('tr.g-sec [role="checkbox"]')!.click();
    expect(host.querySelector('.g-selinfo')!.textContent).toBe('1 selected');
    expect(host.querySelector('tr.g-sec')!.classList.contains('sel')).toBe(true);
    expect(rowsIn(host).some(row => row.classList.contains('sel'))).toBe(false);
    barButton(host, 'Duplicate')!.click();
    expect(table.sections.peek().map(section => section.label)).toEqual(['Hardware', 'Hardware', 'Services']);
    const rows = table.rows.peek();
    expect(rows.slice(0, 2)).toEqual([first, second]);
    expect(rows[2].isNew && rows[3].isNew).toBe(true);
    expect(rows[4]).toBe(third);
    expect(table.sections.peek()[1].before).toBe(rows[2].key);
    expect(table.sections.peek()[2].before).toBe(third.key);
    const order = tableChanges(table)!.order as string[];
    expect(order.slice(0, 7)).toEqual(['s1', first.id, second.id, table.sections.peek()[1].key, rows[2].key, rows[3].key, 's2']);
    // Delete the copied section: its two lines stay, now under the first Hardware.
    host.querySelectorAll<HTMLElement>('tr.g-sec [role="checkbox"]')[0].click();
    host.querySelectorAll<HTMLElement>('tr.g-sec [role="checkbox"]')[1].click();
    expect(host.querySelector('.g-selinfo')!.textContent).toBe('1 selected');
    barButton(host, 'Delete')!.click();
    document.querySelector<HTMLButtonElement>('.modal-wrap [data-primary]')!.click();
    expect(table.sections.peek().map(section => section.label)).toEqual(['Hardware', 'Services']);
    expect(table.rows.peek()).toHaveLength(7);
    expect(host.querySelector('tr.g-sec .g-sec-n')!.textContent).toBe('4 lines');
  });

  it('Delete removes the selected rows and sections through the change set', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    const [first] = table.rows.peek();
    rowsIn(host)[0].querySelector<HTMLElement>('[role="checkbox"]')!.click();
    host.querySelectorAll<HTMLElement>('tr.g-sec [role="checkbox"]')[1].click();
    expect(host.querySelector('.g-selinfo')!.textContent).toBe('2 selected');
    barButton(host, 'Delete')!.click();
    document.querySelector<HTMLButtonElement>('.modal-wrap [data-primary]')!.click();
    expect(table.rows.peek()).toHaveLength(4);
    expect(table.sections.peek().map(section => section.label)).toEqual(['Hardware']);
    const changes = tableChanges(table)!;
    expect(changes.delete).toEqual([first.id, 's2']);
    expect(host.querySelector('.g-selinfo')).toBeNull();
  });

  it('Enter with rows selected asks to delete them; the dialog\'s Delete has the focus, Cancel keeps them, and Undo brings them back', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    const box = rowsIn(host)[0].querySelector<HTMLElement>('[role="checkbox"]')!;
    box.click();
    rowsIn(host)[1].querySelector<HTMLElement>('[role="checkbox"]')!.click();
    press(box, 'Enter');
    expect(document.querySelector('.modal-wrap h2')?.textContent).toBe('Delete 2 rows?');
    expect(document.activeElement?.textContent).toContain('Delete');
    [...document.querySelectorAll<HTMLButtonElement>('.modal-wrap button')].find(button => button.textContent === 'Cancel')!.click();
    expect(table.rows.peek()).toHaveLength(5);
    // From a cell too, not only the checkbox.
    press(host.querySelector('tbody tr[data-key]:not(.g-sec) td[data-col]')!, 'Enter');
    document.querySelector<HTMLButtonElement>('.modal-wrap [data-primary]')!.click();
    expect(table.rows.peek()).toHaveLength(3);
    [...document.querySelectorAll<HTMLButtonElement>('.toast button')].find(button => button.textContent!.includes('Undo'))!.click();
    expect(table.rows.peek()).toHaveLength(5);
  });

  it('is hidden on a locked table, with rows selected', async () => {
    const store = await sectionedOrder();
    let controls: ChildTableControls | null = null;
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty'], locked: true, controls: value => { controls = value; } }));
    rowsIn(host)[0].querySelector<HTMLElement>('[role="checkbox"]')!.click();
    expect(controls!.selected.peek()).toBe(1);
    expect(controls!.editable.peek()).toBe(false);
    expect(host.querySelector('.g-selinfo')).toBeNull();
    expect(barButton(host, 'Duplicate')).toBeUndefined();
    controls!.duplicateSelected();
    controls!.deleteSelected();
    expect(document.querySelector('.modal-wrap')).toBeNull();
    expect(store.table('lines').rows.peek()).toHaveLength(5);
    expect(placeholders(host)).toHaveLength(0);
  });
});

describe('the row editor', () => {
  it('opens from a row\'s Edit in focus view, the table cut down to its first column beside the row\'s card, and Esc closes both', async () => {
    const { store } = await bigOrder(3);
    let controls: ChildTableControls | null = null;
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty', 'rate', 'amount'], controls: value => { controls = value; } }));
    const edit = rowsIn(host)[1].querySelector<HTMLButtonElement>('.g-exp')!;
    expect(edit.getAttribute('aria-label')).toBe('Edit row 2');
    expect(edit.querySelector('svg')).not.toBeNull();
    edit.click();
    const grid = host.querySelector('.grid')!;
    expect(grid.classList.contains('max')).toBe(true);
    expect(controls!.focused.peek()).toBe(true);
    // The table stays, with its first column only, the open row marked; the card is beside it.
    expect(grid.classList.contains('g-editing')).toBe(true);
    expect(rowsIn(host)).toHaveLength(3);
    expect([...host.querySelectorAll(':scope > .grid > .g-body > .g-scroll thead th[data-key]')].map(th => th.getAttribute('data-key'))).toEqual(['product']);
    expect(rowsIn(host).map(row => row.classList.contains('open'))).toEqual([false, true, false]);
    expect(host.querySelector('.g-body > .g-scroll + .g-ed')).not.toBeNull();
    // The bar is a plain title line: no record strip.
    expect(host.querySelector('.g-rec')).toBeNull();
    expect(position(host)).toBe('2 of 3');
    expect(host.querySelector('.g-ed-badge')!.textContent).toBe('2');
    // The summary: the two values typed in times each other, and the calculated one.
    expect(host.querySelector('.g-ed-sum')!.textContent).toBe('2 × AED 2.50 = AED 5.00');
    // Every field of the row, as inputs (a row is saved with the record).
    expect([...host.querySelectorAll('.g-ed-body .fld')].length).toBeGreaterThanOrEqual(4);
    press(host.querySelector('.g-ed-main')!, 'Escape');
    expect(host.querySelector('.g-ed')).toBeNull();
    // Opened by Edit, focus view closes with the editor.
    expect(grid.classList.contains('max')).toBe(false);
  });

  it('steps with previous and next, Alt and an arrow, and a click on a row\'s title; Done closes it', async () => {
    const { store } = await bigOrder(3);
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty', 'amount'] }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('.g-exp')!.click();
    expect(buttonIn(host.querySelector('.g-ed-h')!, 'Previous row').disabled).toBe(true);
    buttonIn(host.querySelector('.g-ed-h')!, 'Next row').click();
    expect(position(host)).toBe('2 of 3');
    press(host.querySelector('.g-ed-body input')!, 'ArrowDown', { altKey: true });
    expect(position(host)).toBe('3 of 3');
    expect(buttonIn(host.querySelector('.g-ed-h')!, 'Next row').disabled).toBe(true);
    // A row's title opens it (not an inline edit), Enter on a title too; the open row's title closes the editor.
    rowsIn(host)[0].querySelector<HTMLElement>('td[data-col="product"]')!.click();
    expect(position(host)).toBe('1 of 3');
    expect(host.querySelector('td.editing')).toBeNull();
    press(rowsIn(host)[1].querySelector('td[data-col="product"]')!, 'Enter');
    expect(position(host)).toBe('2 of 3');
    rowsIn(host)[1].querySelector<HTMLElement>('td[data-col="product"]')!.click();
    expect(host.querySelector('.g-ed')).toBeNull();
    rowsIn(host)[1].querySelector<HTMLButtonElement>('.g-exp')!.click();
    buttonIn(host.querySelector('.g-ed-f')!, 'Done').click();
    expect(host.querySelector('.g-ed')).toBeNull();
  });

  it('inserts a row below and deletes a line, moving to the next one', async () => {
    const { store } = await bigOrder(3);
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('.g-exp')!.click();
    buttonIn(host.querySelector('.g-ed-f')!, 'Insert below').click();
    expect(table.rows.peek()).toHaveLength(4);
    expect(position(host)).toBe('2 of 4');
    expect(table.rows.peek()[1].isNew).toBe(true);
    const second = table.rows.peek()[2].key;
    buttonIn(host.querySelector('.g-ed-f')!, 'Delete line').click();
    expect(table.rows.peek()).toHaveLength(3);
    expect(host.querySelector('tbody tr.open')!.getAttribute('data-key')).toBe(second);
  });

  it('draws the caller\'s form for the row, and offers no Delete or Insert while locked', async () => {
    const { store } = await bigOrder(2);
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty'], locked: true,
      rowForm: (row, field) => { const qty = field('qty'); return Object.assign(document.createElement('p'), { className: 'mine', textContent: `${row.key}:${qty.editable.peek()}` }); } }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('.g-exp')!.click();
    expect(host.querySelector('.g-ed-body .mine')!.textContent).toBe(`${store.table('lines').rows.peek()[0].key}:false`);
    expect(buttonIn(host.querySelector('.g-ed-f')!, 'Delete line')).toBeUndefined();
    expect(buttonIn(host.querySelector('.g-ed-f')!, 'Done')).not.toBeUndefined();
  });

  it('sums a row up from its values when there is nothing to multiply', async () => {
    const { store } = await bigOrder(1);
    const row = store.table('lines').rows.peek()[0];
    const columns = ['qty', 'rate'].map(name => { const meta = row.field(name).meta; return { key: name, label: meta.label, width: 100, meta, calculated: false, align: 'right' as const }; });
    expect(rowSummary(row, columns)).toBe('AED 2.50');
  });
});

describe('Focus and Columns from outside the table', () => {
  it('hands its Focus and Columns to the caller; Esc leaves focus view', async () => {
    const { store } = await bigOrder(2);
    let controls: ChildTableControls | null = null;
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty'], controls: value => { controls = value; } }));
    expect(controls!.sectioned).toBe(false);
    controls!.toggleFocus();
    const grid = host.querySelector('.grid')!;
    expect(grid.classList.contains('max')).toBe(true);
    press(grid, 'Escape');
    expect(grid.classList.contains('max')).toBe(false);
    const anchor = document.createElement('button');
    document.body.append(anchor);
    controls!.columns(anchor);
    expect(document.querySelector('.cols-pop')).not.toBeNull();
  });
});

describe('section rows', () => {
  it('reads section rows from the payload, apart from the lines, each before the line that follows it', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    expect(table.rows.peek()).toHaveLength(5);
    expect(table.sections.peek().map(section => [section.label, section.before])).toEqual([['Hardware', table.rows.peek()[0].key], ['Services', table.rows.peek()[2].key]]);
    expect(table.changed.peek()).toBe(false);
  });

  it('draws a section row as a heading with its lines count and its own sums, and closes it', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    const sections = () => [...host.querySelectorAll<HTMLElement>('tr.g-sec')];
    expect(sections().map(row => row.querySelector('.g-sec-name')!.textContent)).toEqual(['Hardware', 'Services']);
    expect(sections()[0].querySelector('.g-sec-n')!.textContent).toBe('2 lines');
    expect(sections()[1].querySelector('.g-sec-n')!.textContent).toBe('3 lines');
    // Hardware sums the amounts of its two lines, in the Amount column (the column the total line sums).
    const amounts = table.rows.peek().slice(0, 2).map(row => Number(row.field('amount').value.peek()));
    // The cells after the control column: Product, Qty, Amount.
    const cells = sections()[0].querySelectorAll('td');
    expect(cells[2].textContent).toBe('');
    expect(cells[3].textContent!.replace(/[^\d.]/g, '')).toBe((amounts[0] + amounts[1]).toFixed(2));
    // Every line is drawn once there are sections, numbered across the sections.
    expect(rowsIn(host)).toHaveLength(5);
    expect(rowsIn(host)[2].querySelector('.g-exp')!.getAttribute('aria-label')).toBe('Edit row 3');
    sections()[0].querySelector<HTMLButtonElement>('.g-sec-tog')!.click();
    expect(rowsIn(host)).toHaveLength(3);
    expect(sections()[0].querySelector('.g-sec-tog')!.getAttribute('aria-expanded')).toBe('false');
  });

  it('renames, adds and deletes sections, keeping their lines, and saves them in the change set', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    let controls: ChildTableControls | null = null;
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'], controls: value => { controls = value; } }));
    expect(controls!.sectioned).toBe(true);
    host.querySelector<HTMLButtonElement>('tr.g-sec .g-sec-name')!.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    const input = host.querySelector<HTMLInputElement>('tr.g-sec .g-sec-input')!;
    input.value = 'Equipment';
    press(input, 'Enter');
    expect(table.sections.peek()[0].label).toBe('Equipment');
    // The add row offers a section too; a new one starts being renamed.
    expect(host.querySelector('.g-add-sec')!.textContent).toContain('add a section');
    controls!.addSection();
    expect(table.sections.peek().map(section => section.label)).toEqual(['Equipment', 'Services', 'New section']);
    await Promise.resolve();
    expect(host.querySelector('tr.g-sec .g-sec-input')).not.toBeNull();
    press(host.querySelector('tr.g-sec .g-sec-input')!, 'Escape');
    // Deleting Services keeps its 3 lines.
    buttonIn(host.querySelectorAll('tr.g-sec')[1], 'Delete section Services (its lines stay)').click();
    expect(table.rows.peek()).toHaveLength(5);
    const changes = tableChanges(table)!;
    expect(changes.create).toEqual([{ _key: table.sections.peek()[1].key, section: 'New section' }]);
    expect(changes.update).toEqual([{ id: 's1', section: 'Equipment' }]);
    expect(changes.delete).toEqual(['s2']);
    const order = changes.order as string[];
    expect(order[0]).toBe('s1');
    expect(order.at(-1)).toBe(table.sections.peek()[1].key);
    expect(order).toHaveLength(7);
  });

  it('moves a section to the line it is dropped before, and a line dropped on a section\'s first line joins it', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    const [first, second, third] = table.rows.peek();
    // Services moves up to start at the second line.
    table.moveSection(table.sections.peek()[1].key, second.key);
    expect(table.sections.peek()[1].before).toBe(second.key);
    // Removing the line a section starts at moves the section to the next line.
    table.remove(second);
    expect(table.sections.peek()[1].before).toBe(third.key);
    expect(first.key).toBe(table.sections.peek()[0].before);
  });

  it('puts a section dropped on another section above it', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    const names = () => [...host.querySelectorAll('tr.g-sec .g-sec-name')].map(node => node.textContent);
    // Services lifted by its handle and moved up past Hardware's two lines lands on Hardware: it goes above it.
    const handle = host.querySelectorAll<HTMLButtonElement>('tr.g-sec [data-drag-handle]')[1];
    handle.focus();
    press(handle, ' ');
    for (let step = 0; step < 3; step++) press(handle, 'ArrowUp');
    press(handle, ' ');
    expect(names()).toEqual(['Services', 'Hardware']);
    expect(table.sections.peek().map(section => section.before)).toEqual([table.rows.peek()[0].key, table.rows.peek()[0].key]);
    // The store's own call, with the section to go above.
    table.moveSection(table.sections.peek()[1].key, table.rows.peek()[0].key, table.sections.peek()[0].key);
    expect(table.sections.peek().map(section => section.label)).toEqual(['Hardware', 'Services']);
  });

  it('pages in lines only: a later page brings the section rows before its first line, and asks once', async () => {
    const store = await sectionedOrder({ page: true });
    const table = store.table('lines');
    expect(table.rows.peek()).toHaveLength(120);
    expect(store.asked).toHaveLength(1);
    expect(table.sections.peek().map(section => [section.label, section.before])).toEqual([
      ['Hardware', table.rows.peek()[0].key], ['Services', table.rows.peek()[2].key], ['Spares', table.rows.peek()[100].key]]);
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'] }));
    expect([...host.querySelectorAll('tr.g-sec .g-sec-n')].map(node => node.textContent)).toEqual(['2 lines', '98 lines', '20 lines']);
  });

  it('sums only the fields sums names, and none without it', async () => {
    const store = await sectionedOrder({ sums: null });
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty', 'amount'] }));
    const cells = host.querySelectorAll('tr.g-sec')[0].querySelectorAll('td');
    expect([...cells].slice(2).map(cell => cell.textContent)).toEqual(['', '']);
    cleanup();
    const qty = await sectionedOrder({ sums: ['qty'] });
    const other = render(() => ChildTable({ table: qty.table('lines'), columns: ['product', 'qty', 'amount'] }));
    const row = other.querySelectorAll('tr.g-sec')[0].querySelectorAll('td');
    expect(row[2].textContent).not.toBe('');
    expect(row[3].textContent).toBe('');
  });

  it('offers no section edits on a locked record', async () => {
    const store = await sectionedOrder();
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty', 'amount'], locked: true }));
    const section = host.querySelector('tr.g-sec')!;
    // The label still shows or hides the lines, but a double click does not rename it.
    expect(section.querySelector('.g-sec-name')!.textContent).toBe('Hardware');
    section.querySelector('.g-sec-name')!.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(section.querySelector('.g-sec-input')).toBeNull();
    expect(section.querySelector('.g-drag')).toBeNull();
    expect(section.querySelector('.icon-btn')).toBeNull();
    expect(host.querySelector('.g-add-sec')).toBeNull();
    // Closing a section only changes the view, so it stays.
    expect(section.querySelector('.g-sec-tog')).not.toBeNull();
  });

  it('keeps the sections in a duplicate, as {section} entries in their places', async () => {
    const store = await sectionedOrder();
    const model = store.index.model('order') as never;
    const copied = duplicateOf(model, store.root, 'Big order').values.children as Record<string, Array<Record<string, unknown>>>;
    expect(copied.lines[0]).toEqual({ section: 'Hardware' });
    expect(copied.lines[3]).toEqual({ section: 'Services' });
    expect(copied.lines.filter(item => 'section' in item)).toHaveLength(2);
    const { api } = backend();
    const fresh = new RecordStore({ api, schema: (store as unknown as { index: { schema: AppSchema } }).index.schema, model: 'order' });
    await fresh.create({ ...duplicateOf(model, store.root, 'Big order').values });
    const table = fresh.table('lines');
    expect(table.rows.peek()).toHaveLength(5);
    expect(table.sections.peek().map(section => [section.label, section.before])).toEqual([['Hardware', table.rows.peek()[0].key], ['Services', table.rows.peek()[2].key]]);
    fresh.dispose();
  });

  it('works as before when the schema has no sections', async () => {
    const { store } = await bigOrder(2);
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty'] }));
    expect(host.querySelector('tr.g-sec')).toBeNull();
    expect(host.querySelector('.g-add-sec')).toBeNull();
    expect(tableChanges(store.table('lines'))).not.toHaveProperty('order');
  });
});

describe('the row editor beside the table', () => {
  const links = { search: async () => [], title: (_model: string, key: string) => cell<string | null>(`Product ${key.slice(-1)}`) };

  it('keeps the table\'s structure on the left, by row title and never record ids', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'], links }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('.g-exp')!.click();
    expect([...host.querySelectorAll('tr.g-sec .g-sec-name')].map(node => node.textContent)).toEqual(['Hardware', 'Services']);
    const product = String(table.rows.peek()[0].field('product').value.peek());
    expect(rowsIn(host)[0].querySelector('td[data-col="product"]')!.textContent).toContain(`Product ${product.slice(-1)}`);
    expect(host.querySelector('.g-scroll')!.textContent).not.toMatch(/#[0-9a-z]{10,}/);
    expect(host.querySelector('.g-ed-ttl b')!.textContent).toBe(`Product ${product.slice(-1)}`);
    // A section row keeps its count, and the footer its line count.
    expect(host.querySelector('tr.g-sec .g-sec-n')!.textContent).toBe('2 lines');
  });

  it('a click on a section title hides or shows its rows, with the editor open or not; the open row\'s title closes the editor', async () => {
    const store = await sectionedOrder();
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'amount'], links }));
    const name = (at: number) => host.querySelectorAll<HTMLButtonElement>('tr.g-sec .g-sec-name')[at];
    // In the normal table.
    name(1).click();
    expect(outerRows(host)).toHaveLength(2);
    expect(name(1).getAttribute('aria-expanded')).toBe('false');
    name(1).click();
    expect(outerRows(host)).toHaveLength(5);
    // With the editor open.
    outerRows(host)[0].querySelector<HTMLButtonElement>('.g-exp')!.click();
    name(1).click();
    expect(outerRows(host)).toHaveLength(2);
    name(1).click();
    outerRows(host)[1].querySelector<HTMLElement>('td[data-col="product"]')!.click();
    expect(position(host)).toBe('2 of 5');
    outerRows(host)[1].querySelector<HTMLElement>('td[data-col="product"]')!.click();
    expect(host.querySelector('.g-ed')).toBeNull();
  });

  it('shows a new row\'s empty title as its placeholder, and "Not set" in empty inputs', async () => {
    const { store } = await bigOrder(1);
    const table = store.table('lines');
    const host = render(() => ChildTable({ table, columns: ['product', 'qty', 'rate', 'amount'], links }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('.g-exp')!.click();
    buttonIn(host.querySelector('.g-ed-f')!, 'Insert below').click();
    const label = table.rows.peek()[1].field('product').meta;
    expect(rowsIn(host)[1].querySelector('td[data-col="product"] .g-ph')!.textContent).toBe(label.placeholder || label.label);
    expect(host.querySelector('.g-ed-f .btn.g-ed-del')).not.toBeNull();
    expect(buttonIn(host.querySelector('.g-ed-f')!, 'Done').classList.contains('primary')).toBe(true);
  });

  it('shows the values of currency inputs in the form', async () => {
    const { store } = await bigOrder(2);
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['qty', 'rate', 'amount'] }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('.g-exp')!.click();
    expect(host.querySelector<HTMLInputElement>('.g-ed-body .fld[data-field="rate"] input')!.value).toBe('2.50');
    const empty = [...host.querySelectorAll<HTMLInputElement>('.g-ed-body input')].find(input => !input.value);
    if (empty) expect(empty.placeholder).toBe('Not set');
  });
});

describe('a derived table', () => {
  it('keeps only the row number: no selection, drag handles or Edit, and no lock line without a note', async () => {
    const { store } = await bigOrder(2);
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty'], derived: true, locked: true, lockedText: '' }));
    expect(host.querySelector('.g-ctl input[type="checkbox"]')).toBeNull();
    expect(host.querySelector('.g-drag')).toBeNull();
    expect(host.querySelector('.g-exp')).toBeNull();
    expect(rowsIn(host).map(row => row.querySelector('.g-ci-n')!.textContent)).toEqual(['1', '2']);
    expect(host.querySelector('.g-lock')).toBeNull();
    expect(host.querySelector('.g-add')).toBeNull();
  });
});

describe('undo, duplicate and nested rows', () => {
  it('Undo restores a saved line with its id and nested rows, leaving no change to save', async () => {
    const { store } = backend();
    await store.open(id(1));
    const lines = store.table('lines');
    const first = lines.rows.peek()[0];
    const host = render(() => ChildTable({ table: lines, columns: ['qty', 'rate', 'amount'] }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('[role="checkbox"]')!.click();
    deleteSelected(host);
    await store.idle();
    expect(store.field('line_count').value.peek()).toBe(119);
    lastToast().querySelector('button')!.click();
    const restored = lines.rows.peek()[0];
    expect(restored).toBe(first);
    expect(restored.id).toBe(id(1));
    expect(restored.table('parts').rows.peek()).toHaveLength(2);
    await store.idle();
    expect(store.field('line_count').value.peek()).toBe(120);
    expect(buildChanges(store.root)).toEqual({});
    expect(store.dirty.peek()).toBe(false);
  });

  it('Duplicate copies nested rows as new rows', async () => {
    const { store } = backend();
    await store.open(id(1));
    const lines = store.table('lines');
    const host = render(() => ChildTable({ table: lines, columns: ['qty', 'amount'] }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('[role="checkbox"]')!.click();
    [...host.querySelectorAll<HTMLButtonElement>('.g-bar button')].find(button => button.textContent!.includes('Duplicate'))!.click();
    const copy = lines.rows.peek()[1];
    expect(copy.isNew).toBe(true);
    expect(copy.table('parts').rows.peek().map(row => [row.isNew, row.field('hours').value.peek()])).toEqual([[true, '1.5000'], [true, '2.0000']]);
  });

  it('a row in the row editor shows its nested tables', async () => {
    const { store } = backend();
    await store.open(id(1));
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['qty', 'amount'] }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('.g-exp')!.click();
    const nested = host.querySelector('.g-ed-body .grid[data-table="parts"]')!;
    expect(nested).not.toBeNull();
    expect(nested.querySelectorAll('tbody tr[data-key]')).toHaveLength(2);
  });

  it('Undo is refused with a message while the record saves, never thrown', async () => {
    const { store } = await bigOrder(3);
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['qty', 'amount'] }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('[role="checkbox"]')!.click();
    deleteSelected(host);
    store.saving.set(true);
    const errors: unknown[] = [];
    const onError = (event: ErrorEvent) => { errors.push(event.message); event.preventDefault(); };
    window.addEventListener('error', onError);
    lastToast().querySelector('button')!.click();
    window.removeEventListener('error', onError);
    expect(errors).toEqual([]);
    expect(store.table('lines').rows.peek()).toHaveLength(2);
    expect(lastToast().textContent).toContain('The record is being saved. Try Undo again in a moment.');
  });

  it('Undo is refused once the table locked', async () => {
    const { store } = await bigOrder(3);
    const locked = cell(false);
    const host = render(() => ChildTable({ table: store.table('lines'), columns: ['qty', 'amount'], locked }));
    rowsIn(host)[0].querySelector<HTMLButtonElement>('[role="checkbox"]')!.click();
    deleteSelected(host);
    locked.set(true);
    lastToast().querySelector('button')!.click();
    expect(store.table('lines').rows.peek()).toHaveLength(2);
    expect(lastToast().textContent).toContain('The lines are locked, so the rows can’t come back.');
  });

  it('gives the first column a narrow width on small phones', async () => {
    const media = window.matchMedia;
    window.matchMedia = ((query: string) => ({ matches: query === '(max-width: 480px)', addEventListener() {}, removeEventListener() {} })) as never;
    try {
      const { store } = await bigOrder(1);
      const host = render(() => ChildTable({ table: store.table('lines'), columns: ['product', 'qty', 'amount'] }));
      const cols = [...host.querySelectorAll<HTMLElement>('col')];
      expect(parseInt(cols[0].style.width)).toBeLessThanOrEqual(72); // checkbox, a narrow drag handle and Edit
      expect(parseInt(cols[1].style.width)).toBeLessThanOrEqual(120);
    } finally { window.matchMedia = media; }
  });
});

