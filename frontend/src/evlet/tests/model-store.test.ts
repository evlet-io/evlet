// The record store over the recorded order backend: conflicts, failed loads and saves, late answers, lookups,
// defaults, row keys, locks, nested errors; and hidden unstored intermediates and column=False (intermediate-fixture.json).
import { afterEach, describe, expect, it } from 'vitest';
import fixture from './intermediate-fixture.json';
import { ConflictError, createClient } from '../api';
import { buildChanges } from '../model/changes';
import { RecordStore } from '../model/record';
import type { AppSchema, ModelSchema } from '../model/schema';
import { listFields, type ScreenModel } from '../app/meta';
import { gridPrefs } from '../ui/table';
import { currencyFor, currencyIn } from '../ui/fields';
import { ChildTable } from '../ui/childtable';
import { cleanup, render } from './ui-helpers';
import { copy, id, responses, server } from './server';

const schema = responses.schema.body as AppSchema;
const stores: RecordStore[] = [];
afterEach(() => stores.splice(0).forEach(store => store.dispose()));

function backend(overrides: Array<[string, RegExp, any]> = []) {
  let saved = false;
  const stub = server([
    ...overrides,
    ['GET', /\/api\/order\/0000000000001$/, 'detail'],
    ['GET', /\/api\/order\/0000000000001\/lines\/lines\?limit=100&offset=100$/, () => responses[saved ? 'lines_page_after_update' : 'lines_page']],
    ['GET', /\/api\/customer\/0000000000001$/, { ...responses.customer, status: 200 }],
    ['GET', /\/api\/product\/0000000000001$/, { ...responses.product, status: 200 }],
    ['PATCH', /\/api\/order\/0000000000001$/, () => { saved = true; return responses.update; }],
    ['POST', /\/api\/order\/0000000000001\/actions\/close$/, () => { saved = true; return responses.action; }],
  ]);
  const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema, model: 'order', today: () => '2026-11-01' });
  stores.push(store);
  return { store, sent: stub.sent };
}
const line = (store: RecordStore, n: number) => store.table('lines').rows.peek().find(row => row.id === id(n))!;

describe('record store', () => {
  it('a 409 without a JSON body is a conflict', async () => {
    const { store } = backend([['PATCH', /\/api\/order\/0000000000001$/, { status: 409, body: undefined, etag: null }]]);
    await store.open(id(1));
    store.field('title').set('x');
    expect(await store.save()).toBe(false);
    expect(store.conflict.peek()).toBeInstanceOf(ConflictError);
  });

  it('a failed page load leaves a retryable error, not a record that looks still loading', async () => {
    let fail = true;
    const { store } = backend([['GET', /lines\/lines\?limit=100&offset=100$/, () => fail ? { status: 500, body: { error: 'boom' }, etag: null } : responses.lines_page]]);
    await expect(store.open(id(1))).rejects.toMatchObject({ status: 500 });
    expect(store.ready.peek()).toBe(false);
    expect(store.loadError.peek()).toMatchObject({ retryable: true });
    expect(() => store.field('title').set('x')).toThrow('could not be loaded');
    fail = false;
    await store.loadAll();
    expect(store.loadError.peek()).toBeNull();
    expect(store.ready.peek()).toBe(true);
  });

  it('a save that succeeds keeps succeeding when paging its answer fails', async () => {
    let fail = false;
    const { store } = backend([['GET', /lines\/lines\?limit=100&offset=100$/, () => fail ? { status: 503, body: { error: 'busy' }, etag: null } : responses.lines_page]]);
    await store.open(id(1));
    store.field('title').set('Renamed');
    fail = true;
    expect(await store.save()).toBe(true);
    expect(store.field('title').value.peek()).toBe('Renamed');
    expect(store.loadError.peek()).toMatchObject({ status: 503 });
    expect(store.saving.peek()).toBe(false);
  });

  it('ignores the answer of an older open', async () => {
    let calls = 0, release!: () => void;
    const old = copy(responses.detail);
    old.body.title = 'Old';
    const held = new Promise<void>(resolve => { release = resolve; });
    const { store } = backend([['GET', /\/api\/order\/0000000000001$/, async () => {
      calls++;
      if (calls === 1) { await held; return old; }
      return responses.detail;
    }]]);
    const first = store.open(id(1), { loadAll: false });
    await store.open(id(1), { loadAll: false });
    release();
    await first;
    expect(store.field('title').value.peek()).toBe('Big order');
  });

  it('retries a lookup that failed, and reads lookups again after reload', async () => {
    let available = false;
    const { store, sent } = backend([['GET', /\/api\/customer\/0000000000002$/, () => available
      ? { status: 200, body: { ...responses.customer.body, id: id(2), credit_days: 10 }, etag: null }
      : { status: 503, body: { error: 'busy' }, etag: null }]]);
    await store.open(id(1));
    await store.idle();
    store.field('customer').set(id(2));
    await store.idle();
    expect(store.field('due').result.peek().state).toBe('pending');
    available = true;
    store.field('title').set('Again');
    await store.idle();
    expect(store.field('due').value.peek()).toBe('2026-11-11');
    const before = sent.filter(item => item.url.endsWith('/api/customer/0000000000001')).length;
    await store.reload();
    await store.idle();
    expect(sent.filter(item => item.url.endsWith('/api/customer/0000000000001')).length).toBe(before + 1);
  });

  it('a response without a field does not clear it', async () => {
    const partial = copy(responses.update);
    delete partial.body.title;
    const { store } = backend([['PATCH', /\/api\/order\/0000000000001$/, partial]]);
    await store.open(id(1));
    store.field('remark').set('note');
    expect(await store.save()).toBe(true);
    expect(store.field('title').value.peek()).toBe('Big order');
  });

  it('a new record sends a default the user cleared as null', async () => {
    const { store } = backend();
    await store.create({ title: 'Fresh' });
    store.field('stage').set(null);
    expect(buildChanges(store.root)).toMatchObject({ title: 'Fresh', stage: null });
  });

  it('a digit-only _key never collides with a saved row', async () => {
    const { store } = backend();
    await store.open(id(1));
    const added = store.table('lines').add({ _key: '5', qty: '1', rate: '1' });
    const keys = store.table('lines').rows.peek().map(row => row.key);
    expect(new Set(keys).size).toBe(keys.length);
    expect(added.key).not.toMatch(/^\d+$/);
    expect(store.field('line_count').value.peek()).toBe(121);
    expect((buildChanges(store.root) as any).children.lines.create[0]._key).toBe(added.key);
  });

  it('refuses writes to fields that do not apply or are read only', async () => {
    const { store } = backend();
    await store.open(id(1));
    expect(() => store.field('reason').set('why')).toThrow('does not apply');
  });

  it('after an action the saved lock applies', async () => {
    const { store } = backend();
    await store.open(id(1));
    expect(await store.runAction('close')).toBe(true);
    expect(store.field('remark').rules.peek().locked).toBe(true);
    expect(() => store.field('remark').set('x')).toThrow('locked');
  });

  it('new rows nest full children and land errors by key at depth', async () => {
    const { store } = backend();
    await store.open(id(1));
    const added = store.table('lines').add({ qty: '1' });
    const part = added.table('parts').add({ hours: '1' });
    store.showErrors({ [`lines.${id(1)}.parts.${id(2)}.hours`]: 'A', [`lines.${added.key}.qty`]: 'B', [`lines.${added.key}.parts.${part.key}.hours`]: 'C' });
    expect(line(store, 1).table('parts').rows.peek()[1].field('hours').error.peek()).toBe('A');
    expect([added.field('qty').error.peek(), part.field('hours').error.peek(), store.formError.peek()]).toEqual(['B', 'C', null]);
  });
});

const billSchema = { version: 1, ui_version: 1, ...(fixture as any) } as AppSchema;
const model = (name: string) => billSchema.models.find(item => item.name === name) as ModelSchema;
const offline = (async () => { throw new Error('No requests expected'); }) as typeof globalThis.fetch;
afterEach(cleanup);

async function newBill() {
  const store = new RecordStore({ api: createClient({ fetch: offline }), schema: billSchema, model: 'bill', today: () => '2026-11-11' });
  stores.push(store);
  await store.create({});
  return store;
}

describe('hidden unstored intermediates', () => {
  it('are not fields of the row, yet every formula on the row works out, those that read them too', async () => {
    expect(model('bill_items').fields.map(field => field.name)).not.toContain('tax_exact');
    const store = await newBill();
    const row = store.table('items').add({ qty: '2', price: '10' });
    expect(row.fields.has('tax_exact')).toBe(false);
    expect(row.field('net').value.peek()).toBe('20.00');
    expect(row.field('gross').value.peek()).toBe('21.00');
    expect(store.field('tax_total').value.peek()).toBe('1.00');
    row.field('qty').set('3');
    expect(row.field('gross').value.peek()).toBe('31.50');
    expect(store.field('tax_total').value.peek()).toBe('1.50');
    expect(store.field('net_total').value.peek()).toBe('30.00');
  });
});

describe('column=False', () => {
  it('keeps a currency source out of the default list and Table columns, and amounts still show in its currency', async () => {
    const bill = model('bill') as unknown as ScreenModel;
    expect(model('bill').fields.find(field => field.name === 'code')?.column).toBe(false);
    expect(listFields(bill).map(field => field.name)).not.toContain('code');
    expect(gridPrefs(model('bill_items').fields).hidden).toEqual(['code']);
    const store = await newBill();
    const row = store.table('items').add({ qty: '1', price: '1.5' });
    expect(currencyFor(row.field('net'), null)()).toBe('KWD');
    const net = model('bill').fields.find(field => field.name === 'net_total')!;
    expect(currencyIn(net, name => ({ code: 'USD' } as Record<string, unknown>)[name], null)).toBe('USD');
  });

  it('starts hidden in a Table grid, the Columns menu shows it, and Reset columns hides it again', async () => {
    const store = await newBill();
    store.table('items').add({ qty: '1', price: '2' });
    const host = render(() => ChildTable({ table: store.table('items') }));
    const headers = () => [...host.querySelectorAll('thead th[data-key]')].map(th => th.getAttribute('data-key'));
    expect(headers()).not.toContain('code');
    expect(headers()).toContain('net');
    [...host.querySelectorAll<HTMLButtonElement>('.g-bar button')].find(button => button.textContent!.includes('Columns'))!.click();
    const menu = document.querySelector('.cols-pop')!;
    [...menu.querySelectorAll<HTMLButtonElement>('button')].find(button => button.getAttribute('aria-label') === 'Show Code')!.click();
    expect(headers()).toContain('code');
    [...menu.querySelectorAll<HTMLButtonElement>('button')].find(button => button.textContent!.includes('Reset columns'))!.click();
    expect(headers()).not.toContain('code');
  });

  it('a list still shows a field the model names in Meta.list_fields', () => {
    const bill = ({ ...model('bill'), list_fields: ['title', 'code'] }) as unknown as ScreenModel;
    expect(listFields(bill).map(field => field.name)).toEqual(['title', 'code']);
  });
});
