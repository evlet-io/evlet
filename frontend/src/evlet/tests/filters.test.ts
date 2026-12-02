// The list filter builder: fields from the schema (a model of 220 fields and a child table), the
// conditions each type offers, the address and server forms, and the builder on the list page.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SchemaIndex, type FieldSchema } from '../model/schema';
import { compact, conditionsFor, decode, encode, filterFields, PANEL_FIELDS, type FilterState } from '../app/filters';
import type { ScreenModel } from '../app/meta';
import { GroupedChoiceList } from '../ui/pickers';
import { mount } from '../dom';
import { adminRoutes, byText, click, press, recorded, screen, start, stopAll, text, typeInto, until } from './screens-helpers';
import { copy, id, type Sent } from './server';

afterEach(stopAll);

const field = (name: string, type: string, extra: Partial<FieldSchema> = {}): FieldSchema =>
  ({ name, type, label: name.replace(/_/g, ' ').replace(/^./, char => char.toUpperCase()), required: false, read_only: false, stored: true, ...extra });
const MARKETS = ['uae', 'ksa', 'oman', 'qatar', 'bahrain', 'kuwait', 'india', 'egypt', 'jordan', 'export'];
const SPECS = Array.from({ length: 150 }, (_, index) => field(`spec_${index + 1}`, 'text'));

function itemSchema() {
  const schema = copy(screen.schema.body);
  const fields = [
    field('item_code', 'text'), field('item_name', 'text'), field('item_group', 'select', { choices: ['raw material', 'spare part', 'service'] }),
    field('standard_rate', 'currency', { currency: 'AED', scale: 2 }), field('disabled', 'boolean'), field('introduced_on', 'date'),
    field('default_customer', 'link', { target: 'customer' }), field('notes', 'longtext'), field('total', 'currency', { stored: false }),
    field('secret', 'text', { hidden: true }),
    ...MARKETS.flatMap(market => [field(`${market}_price`, 'currency', { currency: 'AED', scale: 2, label: `${market.toUpperCase()} price` }),
      field(`${market}_listed`, 'boolean'), field(`${market}_launch`, 'date'), field(`${market}_lead_days`, 'integer'), field(`${market}_channel`, 'select', { choices: ['retail', 'online'] }),
      field(`${market}_vat`, 'select', { choices: ['standard', 'exempt'] })]),
    ...SPECS,
  ];
  schema.models.push({ name: 'item', label: 'Item', plural: 'Items', title_field: 'item_code', fields, list_fields: ['item_code', 'item_name', 'standard_rate'],
    search_fields: ['item_code'], permissions: { create: false, update: false, delete: false },
    children: [{ name: 'prices', model: 'item_prices', label: 'Prices', link: 'evlet_owner', filterable: true }] });
  schema.models.push({ name: 'item_prices', label: 'Price', plural: 'Prices', title_field: 'id', child_only: true, list_fields: [], permissions: { create: false, update: false, delete: false },
    fields: [field('evlet_owner', 'link', { target: 'item', hidden: true }), field('price_list', 'select', { choices: ['wholesale', 'export'] }),
      field('customer', 'link', { target: 'customer' }), field('rate', 'currency', { currency: 'AED', scale: 2 }), field('min_qty', 'integer')] });
  return schema;
}
const index = () => new SchemaIndex(itemSchema());
const item = () => index().model('item') as unknown as ScreenModel;
const keys = () => new Map(filterFields(index(), item()).map(entry => [entry.key, entry]));

describe('filter fields and conditions', () => {
  it('lists the readable stored fields, then each child table, with more than 200 in all', () => {
    const fields = filterFields(index(), item());
    expect(fields.length).toBeGreaterThan(200);
    expect(fields.map(entry => entry.key)).not.toEqual(expect.arrayContaining(['secret', 'total', 'prices.evlet_owner']));
    expect(fields.slice(0, 3).map(entry => entry.label)).toEqual(['Item code', 'Item name', 'Item group']);
    expect(fields.slice(-4).map(entry => [entry.group, entry.label])).toEqual([['Prices', 'Prices → Price list'], ['Prices', 'Prices → Customer'],
      ['Prices', 'Prices → Rate'], ['Prices', 'Prices → Min qty']]);
  });

  it('offers conditions by type, less any the server does not take for the field', () => {
    const ops = (meta: FieldSchema) => conditionsFor(meta).map(item => item.label);
    expect(ops(field('a', 'text'))).toEqual(['equals', 'not equals', 'like', 'not like', 'is set', 'is not set', 'in', 'not in']);
    expect(ops(field('a', 'currency'))).toEqual(['=', '≠', '>', '≥', '<', '≤', 'between', 'is set', 'is not set']);
    expect(ops(field('a', 'date'))).toEqual(['on', 'before', 'after', 'between', 'timespan', 'is set', 'is not set']);
    expect(ops(field('a', 'link'))).toEqual(['equals', 'not equals', 'in', 'is set', 'is not set']);
    expect(ops(field('a', 'select'))).toEqual(['in', 'not in', 'is set', 'is not set']);
    expect(ops(field('a', 'boolean'))).toEqual(['is yes', 'is no']);
    expect(ops(field('a', 'text', { operators: ['eq', 'icontains', 'isnull'] }))).toEqual(['equals', 'like', 'is set', 'is not set']);
    expect(ops(field('a', 'reference'))).toEqual([]);
  });

  it('keeps rows in the address and sends server conditions, child rows grouped by table', () => {
    const state: FilterState = { matches: { prices: 'none' }, rows: [
      { id: 1, field: 'item_group', op: 'in', value: ['service'] },
      { id: 2, field: 'introduced_on', op: 'timespan', value: 'this_month' },
      { id: 3, field: 'prices.price_list', op: 'in', value: ['wholesale'] },
      { id: 4, field: 'prices.rate', op: 'gt', value: '50' },
      { id: 5, field: 'brand', op: 'eq', value: null },
      { id: 6, field: 'item_name', op: 'ne', value: 'Bolt' },
      { id: 7, field: 'notes', op: 'set', value: null },
      { id: 8, field: 'disabled', op: 'no', value: null },
    ] };
    const map = keys();
    const address = encode(map, state, false);
    expect(address).toEqual([['item_group', 'in', ['service']], ['introduced_on', 'timespan', 'this_month'],
      { child: 'prices', match: 'none', where: [['price_list', 'in', ['wholesale']], ['rate', 'gt', '50']] },
      ['item_name', 'ne', 'Bolt'], ['notes', 'set', null], ['disabled', 'no', null]]);
    const server = encode(map, state, true);
    expect(server[1]).toEqual(['introduced_on', 'between', [expect.stringMatching(/^\d{4}-\d{2}-01$/), expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/)]]);
    expect(server.slice(3)).toEqual([['item_name', 'nin', ['Bolt']], ['notes', 'isnull', false], ['disabled', 'eq', false]]);
    const back = decode(map, JSON.stringify(address));
    expect(back.matches).toEqual({ prices: 'none' });
    expect(back.rows.map(row => [row.field, row.op, row.value])).toEqual(state.rows.filter(row => row.value !== null || ['set', 'no'].includes(row.op)).map(row => [row.field, row.op, row.value]));
    // Links made before the builder: {"field": value}, and a date range object.
    expect(decode(map, '{"item_group":"service","disabled":true,"introduced_on":{"gte":"2026-11-01","lte":"2026-11-30"}}').rows.map(row => [row.field, row.op, row.value]))
      .toEqual([['item_group', 'in', ['service']], ['disabled', 'yes', null], ['introduced_on', 'between', ['2026-11-01', '2026-11-30']]]);
    expect(decode(map, 'not json').rows).toEqual([]);
    expect(decode(map, '[["secret","eq","x"],["nope","eq",1],["item_code","between",[1]]]').rows).toEqual([]);
    expect(compact([['stage', 'eq', 'open'], ['kind', 'eq', 'b']])).toEqual({ stage: 'open', kind: 'b' });
    expect(compact([['stage', 'eq', 'open'], ['stage', 'eq', 'won']])).toHaveLength(2);
    expect(compact([['rate', 'gt', 1]])).toEqual([['rate', 'gt', 1]]);
  });

  it('searches 220 fields by words in any order and draws at most 100 at a time', () => {
    const fields = filterFields(index(), item());
    let picked = '';
    const host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => GroupedChoiceList({ choices: fields.map(entry => ({ value: entry.key, label: entry.label, group: entry.group, hint: entry.meta.type })),
      current: () => null, onPick: value => { picked = value; }, label: 'Field' }));
    const options = () => [...host.querySelectorAll('[role="option"]')].map(text);
    expect(options()).toHaveLength(100);
    expect(text(host.querySelector('[role="status"]'))).toBe(`${fields.length - 100} more: type to narrow`);
    const input = host.querySelector('input')!;
    const began = performance.now();
    typeInto(input, 'price uae');
    expect(options()).toEqual(['UAE pricecurrency']);
    typeInto(input, 'rate prices');
    expect(options()).toEqual(['Prices → Ratecurrency']);
    expect(text(host.querySelector('[role="group"] .mh'))).toBe('Prices');
    typeInto(input, 'launch');
    expect(options()).toHaveLength(10);
    press(input, 'ArrowDown');
    press(input, 'Enter');
    expect(picked).toBe('ksa_launch');
    expect(performance.now() - began).toBeLessThan(500);
    typeInto(input, 'zzz');
    expect(text(host.querySelector('[role="status"]'))).toBe('No matches');
    dispose();
  });
});

const query = (sent: Sent) => Object.fromEntries(new URL(sent.url, 'http://x').searchParams);
const itemCalls = (sent: Sent[]) => sent.filter(item => item.method === 'GET' && /\/api\/item\?/.test(item.url)).map(query);
const rows = [{ id: 1, item_code: 'A-100', item_name: 'Steel bolt', standard_rate: '12.50' }, { id: 2, item_code: 'B-200', item_name: 'Copper wire', standard_rate: '80.00' }];
const routes = () => [
  ['GET', /\/api\/auth\/session$/, recorded.session],
  ['GET', /\/api\/schema$/, { status: 200, etag: null, body: itemSchema() }],
  ['GET', /\/api\/item\?/, (sent: Sent) => {
    const filters = query(sent).filters;
    const items = filters ? rows.slice(0, 1) : rows;
    return { status: 200, etag: null, body: { items, total: items.length, limit: 50, offset: 0 } };
  }],
  ...adminRoutes().slice(2),
] as any[];

const line = (host: Element, key: string) => host.querySelector<HTMLElement>(`.fb-line[data-field="${key}"]`)!;
async function chooseCondition(host: HTMLElement, key: string, label: string) {
  click(line(host, key).querySelector('.fb-op'));
  click(byText(document.body, '.select-pop [role="option"]', label));
}
async function openPanel(host: HTMLElement) {
  await until(() => expect(host.querySelectorAll('tbody tr[data-key]')).toHaveLength(2));
  const button = byText<HTMLButtonElement>(host, '.ph-actions button', /^Filter/)!;
  click(button);
  await until(() => expect(host.querySelector('.fb-dock')).not.toBeNull());
  return button;
}

describe('the filter panel on a list', () => {
  it('lists every field with a default condition and a search to find one; only filled fields filter', async () => {
    const { host, sent } = start(routes(), '/app/item');
    const button = await openPanel(host);
    expect(button.getAttribute('aria-expanded')).toBe('true');
    // The search has the focus; the model's fields come first, at most a page of them, the rest behind the search.
    const search = host.querySelector<HTMLInputElement>('.fb-find input')!;
    await until(() => expect(document.activeElement).toBe(search));
    const names = () => [...host.querySelectorAll('.fb-line .fb-name')].map(text);
    expect(names().slice(0, 3)).toEqual(['Item code', 'Item name', 'Item group']);
    expect(names()).toHaveLength(PANEL_FIELDS);
    expect(text(host.querySelector('.fb-more'))).toMatch(/more: type to narrow$/);
    // Conditions start by type: like for text, the choice for a Select, between for a date, equals for a Link or number.
    const condition = (key: string) => text(line(host, key).querySelector('.fb-op'));
    expect([condition('item_code'), condition('item_group'), condition('introduced_on'), condition('default_customer'), condition('standard_rate'), condition('disabled')])
      .toEqual(['like', 'in', 'between', 'equals', '=', 'Any']);
    typeInto(search, 'rate prices');
    expect(names()).toEqual(['Rate']);
    typeInto(search, 'standard rate');
    expect(names()).toEqual(['Standard rate']);
    // Nothing is sent until a field has a value.
    expect(itemCalls(sent).every(call => call.filters === undefined)).toBe(true);
    await chooseCondition(host, 'standard_rate', '>');
    const value = line(host, 'standard_rate').querySelector<HTMLInputElement>('.fb-value input')!;
    typeInto(value, '20');
    value.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => expect(JSON.parse(itemCalls(sent).pop()!.filters)).toEqual([['standard_rate', 'gt', '20.00']]));
    await until(() => expect(text(host.querySelector('.filter-chip'))).toBe('Standard rate > AED 20.00'));
    expect(line(host, 'standard_rate').classList.contains('on')).toBe(true);
    expect(text(button.querySelector('.badge'))).toBe('1');

    // A child table field, under its table with which rows must match.
    typeInto(search, 'price list');
    await until(() => expect(host.querySelector('.fb-gh')).not.toBeNull());
    click(byText(line(host, 'prices.price_list'), '.fb-value .chip', 'Wholesale'));
    click(host.querySelector('.fb-match'));
    click(byText(document.body, '.select-pop [role="option"]', 'No Prices row'));
    await until(() => expect(JSON.parse(itemCalls(sent).pop()!.filters)).toEqual([['standard_rate', 'gt', '20.00'],
      { child: 'prices', match: 'none', where: [['price_list', 'in', ['wholesale']]] }]));
    await until(() => expect(JSON.parse(new URLSearchParams(location.search).get('f')!)).toEqual([['standard_rate', 'gt', '20.00'],
      { child: 'prices', match: 'none', where: [['price_list', 'in', ['wholesale']]] }]));

    // A checkbox field filters once a condition is chosen.
    typeInto(search, 'disabled');
    await chooseCondition(host, 'disabled', 'is yes');
    await until(() => expect(JSON.parse(itemCalls(sent).pop()!.filters)).toContainEqual(['disabled', 'eq', true]));

    // Removing a chip empties its line; Clear filters removes the rest.
    typeInto(search, 'standard rate');
    click(host.querySelector('.filter-chip button'));
    await until(() => expect(line(host, 'standard_rate').classList.contains('on')).toBe(false));
    expect(line(host, 'standard_rate').querySelector<HTMLInputElement>('.fb-value input')!.value).toBe('');
    click(byText(host, '.toolbar button', 'Clear filters'));
    await until(() => expect(itemCalls(sent).pop()!.filters).toBeUndefined());
    await until(() => expect(location.search).toBe(''));
  });

  it('opens a shared link with its filters on their fields, and the condition decides the value input', async () => {
    const f = JSON.stringify([['introduced_on', 'timespan', 'this_month'], ['disabled', 'no', null], ['default_customer', 'isnull', null],
      ['item_group', 'nin', ['service']], ['standard_rate', 'between', ['10.00', '90.00']]]);
    const { host, sent } = start(routes(), `/app/item?f=${encodeURIComponent(f)}`);
    await until(() => expect([...host.querySelectorAll('.filter-chip')].map(text)).toEqual(['Introduced on timespan This month', 'Disabled is no',
      'Item group not in Service', 'Standard rate between AED 10.00 and AED 90.00']));
    const sentFilters = JSON.parse(itemCalls(sent)[0].filters);
    expect(sentFilters[0]).toEqual(['introduced_on', 'between', [expect.any(String), expect.any(String)]]);
    expect(sentFilters.slice(1)).toEqual([['disabled', 'eq', false], ['item_group', 'nin', ['service']], ['standard_rate', 'between', ['10.00', '90.00']]]);
    click(byText(host, '.ph-actions button', /^Filter/));
    await until(() => expect(host.querySelectorAll('.fb-line.on')).toHaveLength(4));
    expect(line(host, 'introduced_on').querySelector('.fb-value button')!.textContent).toContain('This month');
    expect(line(host, 'disabled').querySelector('.fb-value')!.children).toHaveLength(0);
    expect(line(host, 'standard_rate').querySelectorAll('.fb-value input')).toHaveLength(2);
    // A date offers the date conditions; changing to "is set" drops the value input.
    click(line(host, 'introduced_on').querySelector('.fb-op'));
    expect([...document.querySelectorAll('.select-pop [role="option"]')].map(text)).toEqual(['on', 'before', 'after', 'between', 'timespan', 'is set', 'is not set']);
    click(byText(document.body, '.select-pop [role="option"]', 'is set'));
    await until(() => expect(line(host, 'introduced_on').querySelector('.fb-value')!.children).toHaveLength(0));
    await until(() => expect(JSON.parse(itemCalls(sent).pop()!.filters)[0]).toEqual(['introduced_on', 'isnull', false]));
  });

  it('docks beside the list with fields on top and saved filters below, kept on the device, and Escape closes it', async () => {
    const data = new Map<string, string>();
    const storage = { getItem: (key: string) => data.get(key) ?? null, setItem: (key: string, value: string) => void data.set(key, value),
      removeItem: (key: string) => void data.delete(key), clear: () => data.clear(), key: () => null, get length() { return data.size; } } as Storage;
    const { host, sent } = start(routes(), '/app/item', { storage });
    const layers = () => [...document.querySelectorAll('.scrim, .backdrop, .modal, [aria-modal="true"]')];
    await until(() => expect(host.querySelectorAll('tbody tr[data-key]')).toHaveLength(2));
    const before = layers();
    const button = await openPanel(host);
    // A side panel in the page beside the list: no overlay, backdrop or dialog.
    const dock = host.querySelector<HTMLElement>('.ev-list-row > .ev-filter-dock > .fb-dock')!;
    expect(dock.parentElement!.previousElementSibling!.classList.contains('ev-list')).toBe(true);
    expect(dock.closest('.split-main')).not.toBeNull();
    expect(layers()).toEqual(before);
    expect(button.getAttribute('aria-controls')).toBe(dock.parentElement!.id);
    expect([...dock.querySelectorAll(':scope > section')].map(section => section.getAttribute('aria-label'))).toEqual(['Filter rows', 'Saved filters']);

    await chooseCondition(host, 'standard_rate', '>');
    const value = line(host, 'standard_rate').querySelector<HTMLInputElement>('.fb-value input')!;
    typeInto(value, '20');
    value.dispatchEvent(new Event('change', { bubbles: true }));
    const f = [['standard_rate', 'gt', '20.00']];
    await until(() => expect(JSON.parse(new URLSearchParams(location.search).get('f')!)).toEqual(f));

    // Save under a name: kept per person on the device in the address form.
    const save = dock.querySelector<HTMLButtonElement>('.fb-save button')!;
    expect(save.disabled).toBe(true);
    typeInto(dock.querySelector<HTMLInputElement>('.fb-save input')!, 'Over 20');
    click(save);
    await until(() => expect([...dock.querySelectorAll('.fb-apply')].map(text)).toEqual(['Over 20']));
    await until(() => expect(JSON.parse([...data].find(([key]) => key.endsWith('.list.item.filters'))![1])).toEqual([{ name: 'Over 20', f: JSON.stringify(f) }]));

    // Apply: clearing and choosing it again brings the filter, the address and the request back.
    click(byText(dock, '.fb-foot button', 'Clear filters'));
    await until(() => expect(location.search).toBe(''));
    click(dock.querySelector('.fb-apply'));
    await until(() => expect(JSON.parse(itemCalls(sent).pop()!.filters)).toEqual(f));
    await until(() => expect(line(host, 'standard_rate').classList.contains('on')).toBe(true));

    // Delete, then Escape closes the panel and returns focus to the Filter button; the filters stay.
    click(dock.querySelector('.fb-saved-item button[aria-label="Delete Over 20"]'));
    await until(() => expect(dock.querySelectorAll('.fb-apply')).toHaveLength(0));
    press(dock.querySelector('.fb-save input')!, 'Escape');
    await until(() => expect(host.querySelector('.fb-dock')).toBeNull());
    await until(() => expect(document.activeElement).toBe(button));
    expect(JSON.parse(new URLSearchParams(location.search).get('f')!)).toEqual(f);
  });
});
