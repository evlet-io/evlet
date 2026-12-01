// The record store (model/record.ts) over the recorded order: opening, rules, editing, change sets, conflicts,
// actions, derived values, the calculation day and what happens after it is disposed.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createClient } from '../api';
import { effect, scope } from '../reactive';
import { buildChanges } from '../model/changes';
import { RecordStore, sameValue, STALE_FORMULAS, calculationToday } from '../model/record';
import { CalcError } from '../model/finite';
import { type AppSchema } from '../model/schema';
import { copy, id, responses, server, withTableRules, type Sent } from './server';
import { stopAll } from './screens-helpers';
import { todayDate } from '../model/format';
import { flush, deferred } from './app-helpers';

describe('the record store', () => {
  const schema = responses.schema.body as AppSchema;
  const stores: RecordStore[] = [];
  afterEach(() => stores.splice(0).forEach(store => store.dispose()));

  // The backend as recorded: a 120-line order (the detail embeds 100), its customer and product.
  function backend(overrides: Array<[string, RegExp, any]> = []) {
    let saved = false;
    const routes: Array<[string, RegExp, any]> = [
      ...overrides,
      ['GET', /\/api\/order\/0000000000001$/, 'detail'],
      ['GET', /\/api\/order\/0000000000001\/lines\/lines\?limit=100&offset=100$/, () => responses[saved ? 'lines_page_after_update' : 'lines_page']],
      ['GET', /\/api\/customer\/0000000000001$/, { ...responses.customer, status: 200 }],
      ['GET', /\/api\/product\/0000000000001$/, { ...responses.product, status: 200 }],
      ['PATCH', /\/api\/order\/0000000000001$/, () => { saved = true; return responses.update; }],
      ['POST', /\/api\/order\/0000000000001\/actions\/close$/, () => { saved = true; return responses.action; }],
      ['POST', /\/api\/_draft\/order$/, 'draft'],
    ];
    const stub = server(routes);
    const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema, model: 'order', today: () => '2026-11-01' });
    stores.push(store);
    return { store, sent: stub.sent };
  }
  const paths = (sent: Sent[]) => sent.map(item => `${item.method} ${item.url}`);
  const line = (store: RecordStore, n: number) => store.table('lines').rows.peek().find(row => row.id === id(n))!;

  describe('opening a record', () => {
    it('pages in rows over 100, then allows edits, with calculations matching the server', async () => {
      const { store, sent } = backend();
      await store.open(id(1));
      await store.idle();
      expect(paths(sent).slice(0, 2)).toEqual(['GET /api/order/0000000000001', 'GET /api/order/0000000000001/lines/lines?limit=100&offset=100']);
      expect(paths(sent)).toContain('GET /api/customer/0000000000001');
      expect(paths(sent)).toContain('GET /api/product/0000000000001');
      const lines = store.table('lines');
      expect(lines.rows.peek()).toHaveLength(120);
      expect(lines.partial.peek()).toBe(false);
      expect(store.ready.peek()).toBe(true);
      expect(store.field('total').value.peek()).toBe('300.00');
      expect(store.field('line_count').value.peek()).toBe(120);
      expect(store.field('due').value.peek()).toBe('2026-12-16');
      expect(store.field('due').result.peek()).toEqual({ state: 'ready' });
      expect(store.dirty.peek()).toBe(false);
      expect(store.etag.peek()).toBe(responses.detail.etag);
    });

    it('refuses edits until every row is loaded', async () => {
      const { store } = backend();
      await store.open(id(1), { loadAll: false });
      expect(store.ready.peek()).toBe(false);
      expect(store.table('lines').partial.peek()).toBe(true);
      expect(() => store.field('title').set('x')).toThrow('Load every row');
      expect(() => store.table('lines').add()).toThrow('Load every row');
      await store.loadAll();
      store.field('title').set('x');
      expect(store.dirty.peek()).toBe(true);
    });

    it('names nested table paths for the lines endpoint', async () => {
      const { store } = backend();
      await store.open(id(1));
      const first = line(store, 1);
      expect(store.table('lines').apiPath()).toEqual(['lines']);
      expect(first.table('parts').apiPath()).toEqual(['lines', id(1), 'parts']);
      expect(first.table('parts').rows.peek().map(row => row.field('hours').value.peek())).toEqual(['1.5000', '2.0000']);
    });

    it('exposes field metadata from the schema for renderers', async () => {
      const { store } = backend();
      await store.open(id(1));
      const total = store.field('total'), stage = store.field('stage'), reason = store.field('reason');
      expect([total.label, total.meta.type, total.meta.scale, total.calculated]).toEqual(['Total', 'currency', 6, true]);
      expect(stage.meta.choices).toEqual(['open', 'won', 'lost']);
      expect(reason.meta.applies_when).not.toBeNull();
      expect(store.actions.map(action => action.name)).toEqual(['close']);
      expect(store.state).toBeNull();
      expect(total.editable.peek()).toBe(false);
      expect(store.field('title').editable.peek()).toBe(true);
    });

    // Tags, MultiSelect and Reference values are lists and objects. The calculation plan lists them as
    // inputs, and they must reach the form as loaded, not as empty (which made every saved record with
    // one look edited, and a save would clear it).
    it('keeps list and object values the calculation session reads, so the record opens unchanged', async () => {
      const changed = copy(schema);
      const order = changed.models.find(model => model.name === 'order')!;
      const remark = order.fields.find(field => field.name === 'remark')!;
      const extra = { tags: 'tags', kinds: 'multiselect', about: 'reference' } as const;
      for (const [name, type] of Object.entries(extra)) {
        order.fields.push({ ...remark, name, label: name, type, locked_when: null, max_length: null } as any);
        (order.calculation as any).plan.tables.$root.fields[name] = { computed: false, default: null, kind: type, maximum: null, minimum: null, required: false, scale: null, stored: true, type };
      }
      const values = { tags: ['vip', 'gulf'], kinds: ['build'], about: { model: 'customer', id: id(1) } };
      const detail = copy(responses.detail);
      Object.assign(detail.body, values);
      const stub = server([
        ['GET', /\/api\/order\/0000000000001$/, detail],
        ['GET', /\/api\/order\/0000000000001\/lines\/lines\?limit=100&offset=100$/, 'lines_page'],
        ['GET', /\/api\/customer\/0000000000001$/, { ...responses.customer, status: 200 }],
        ['GET', /\/api\/product\/0000000000001$/, { ...responses.product, status: 200 }],
      ]);
      const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema: changed, model: 'order', today: () => '2026-11-01' });
      stores.push(store);
      await store.open(id(1));
      await store.idle();
      for (const [name, value] of Object.entries(values)) expect(store.field(name).value.peek(), name).toEqual(value);
      expect(store.dirty.peek()).toBe(false);
      expect(buildChanges(store.root)).toEqual({});
      // An edit to one of them stays, and only it is sent.
      store.field('tags').set(['vip']);
      expect(store.field('tags').value.peek()).toEqual(['vip']);
      expect(buildChanges(store.root)).toEqual({ tags: ['vip'] });
      // The same list again, as a new array, is no change.
      store.field('tags').set(['vip', 'gulf']);
      expect(store.dirty.peek()).toBe(false);
    });
  });

  describe('visible_when and Table rules', () => {
    it('hide a field and a Table live: the field keeps its value, the Table reads as empty while it does not apply', async () => {
      const stub = server([
        ['GET', /\/api\/order\/0000000000001$/, 'detail'],
        ['GET', /\/api\/order\/0000000000001\/lines\/lines\?limit=100&offset=100$/, 'lines_page'],
        ['GET', /\/api\/customer\/0000000000001$/, { ...responses.customer, status: 200 }],
        ['GET', /\/api\/product\/0000000000001$/, { ...responses.product, status: 200 }],
      ]);
      const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema: withTableRules(schema), model: 'order', today: () => '2026-11-01' });
      stores.push(store);
      await store.open(id(1));
      await store.idle();
      const remark = store.field('remark'), lines = store.table('lines');
      expect(remark.rules.peek()).toEqual({ applies: true, required: false, locked: false, visible: true });
      expect(lines.rules.peek()).toEqual({ applies: true, visible: true });
      remark.set('Call first');
      store.field('stage').set('won');
      // Hidden, but its value stays and is sent with the save.
      expect(remark.rules.peek().visible).toBe(false);
      expect(remark.value.peek()).toBe('Call first');
      expect(buildChanges(store.root)).toMatchObject({ remark: 'Call first', stage: 'won' });
      expect(lines.rules.peek()).toEqual({ applies: true, visible: true });
      expect(store.field('total').value.peek()).toBe('300.00');
      store.field('stage').set('lost');
      expect(lines.rules.peek()).toEqual({ applies: false, visible: false });
      // The rows stay in the draft until the save removes them; calculations already read the Table as empty.
      expect(lines.rows.peek()).toHaveLength(120);
      expect(store.field('total').value.peek()).toBe('0.00');
      expect(store.field('line_count').value.peek()).toBe(0);
      store.field('stage').set('open');
      expect(lines.rules.peek()).toEqual({ applies: true, visible: true });
      expect(remark.rules.peek().visible).toBe(true);
      expect(store.field('total').value.peek()).toBe('300.00');
    });
  });

  describe('editing', () => {
    it('a quantity edit recalculates its amount and the total, and notifies only those readers', async () => {
      const { store } = backend();
      await store.open(id(1));
      const rows = store.table('lines').rows.peek();
      let amountRuns = 0, totalRuns = 0;
      const stop = scope(() => {
        for (const row of rows) effect(() => { row.field('amount').value.get(); amountRuns++; });
        effect(() => { store.field('total').value.get(); totalRuns++; });
      });
      amountRuns = totalRuns = 0;
      line(store, 5).field('qty').set('3');
      expect(line(store, 5).field('amount').value.peek()).toBe('7.50');
      expect(store.field('total').value.peek()).toBe('305.00');
      expect([amountRuns, totalRuns]).toEqual([1, 1]);
      stop();
    });

    it('starts a new calculation session when the engine fails to settle', async () => {
      const { store } = backend();
      await store.open(id(1));
      await store.idle();
      const failed = store.engine!;
      failed.batch = () => { failed.broken = true; throw new CalcError('CALCULATION_LIMIT_EXCEEDED', 'The document graph exceeds its node or edge limit'); };
      expect(() => line(store, 5).field('qty').set('3')).toThrow('CALCULATION_LIMIT_EXCEEDED');
      expect(store.engine).not.toBe(failed);
      expect(store.engine!.broken).toBe(false);
      line(store, 5).field('qty').set('3');
      expect(store.field('total').value.peek()).toBe('305.00');
    });

    it('tracks dirty fields and reverts to the saved values', async () => {
      const { store } = backend();
      await store.open(id(1));
      const qty = line(store, 5).field('qty');
      qty.set('1.0');
      expect(qty.dirty.peek()).toBe(false); // the same number as the saved 1.0000
      qty.set('2');
      store.field('title').set('Changed');
      expect([qty.dirty.peek(), store.dirty.peek()]).toEqual([true, true]);
      await store.revert();
      expect(qty.value.peek()).toBe('1.0000');
      expect(store.field('title').value.peek()).toBe('Big order');
      expect(store.field('total').value.peek()).toBe('300.00');
      expect(store.dirty.peek()).toBe(false);
    });

    it('a new line takes its rate from the product (initial) and updates the totals', async () => {
      const { store } = backend();
      await store.open(id(1));
      await store.idle();
      const row = store.table('lines').add({ product: id(1) });
      expect(row.isNew).toBe(true);
      expect(row.field('rate').value.peek()).toBe('250.00');
      expect(row.field('amount').value.peek()).toBe('250.00');
      expect(store.field('total').value.peek()).toBe('550.00');
      expect(store.field('line_count').value.peek()).toBe(121);
      store.table('lines').remove(row);
      expect(store.field('total').value.peek()).toBe('300.00');
      expect(store.dirty.peek()).toBe(false);
    });

    it('rules flow into field cells; a lock is decided on the saved record', async () => {
      const { store } = backend();
      await store.open(id(1));
      const reason = store.field('reason'), remark = store.field('remark');
      expect(reason.rules.peek()).toEqual({ applies: false, required: false, locked: false, visible: false });
      store.field('stage').set('lost');
      expect(reason.rules.peek()).toEqual({ applies: true, required: true, locked: false, visible: true });
      expect(reason.editable.peek()).toBe(true);
      store.field('stage').set('won');
      // The server checks locked_when on the record as saved (stage open), so remark stays editable until saved.
      expect(remark.rules.peek().locked).toBe(false);
      expect(reason.editable.peek()).toBe(false);
    });

    it('refuses writes to calculated fields', async () => {
      const { store } = backend();
      await store.open(id(1));
      expect(() => store.field('total').set('1')).toThrow('Total is calculated');
    });
  });

  describe('saving', () => {
    it('never sends a read-only Table, one the record fills itself (derived=True)', async () => {
      const derived = structuredClone(schema);
      const order = derived.models.find(model => model.name === 'order')!;
      order.children = order.children!.map(child => child.name === 'lines' ? { ...child, read_only: true } : child);
      const stub = server([
        ['GET', /\/api\/order\/0000000000001$/, 'detail'],
        ['GET', /\/api\/order\/0000000000001\/lines\/lines\?limit=100&offset=100$/, 'lines_page'],
        ['GET', /\/api\/customer\/0000000000001$/, { ...responses.customer, status: 200 }],
        ['GET', /\/api\/product\/0000000000001$/, { ...responses.product, status: 200 }],
      ]);
      const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema: derived, model: 'order', today: () => '2026-11-01' });
      stores.push(store);
      await store.open(id(1));
      await store.idle();
      store.field('title').set('Renamed');
      line(store, 2).field('qty').set('3');
      expect(buildChanges(store.root)).toEqual({ title: 'Renamed' });
    });

    it('builds a change set, saves with If-Match, and the response replaces the draft', async () => {
      const { store, sent } = backend();
      await store.open(id(1));
      store.field('title').set('Renamed');
      const lines = store.table('lines');
      line(store, 2).field('qty').set('3');
      lines.remove(line(store, 3));
      const added = lines.add({ qty: '2', rate: '1' });
      expect(added.key).toBe('n1');
      expect(buildChanges(store.root)).toEqual({
        title: 'Renamed',
        children: { lines: { create: [{ _key: 'n1', qty: '2', rate: '1' }], update: [{ id: id(2), qty: '3' }], delete: [id(3)] } },
      });
      expect(store.field('total').value.peek()).toBe('304.50');
      expect(await store.save()).toBe(true);
      const patch = sent.find(item => item.method === 'PATCH')!;
      expect(patch.headers['if-match']).toBe(responses.detail.etag);
      expect(patch.body._calculation).toEqual({ language: 'finite-v1', model_schema_hash: (schema.models.find(model => model.name === 'order')!.calculation!.model_schema_hash) });
      expect(store.etag.peek()).toBe(responses.update.etag);
      expect(store.dirty.peek()).toBe(false);
      expect(lines.rows.peek()).toHaveLength(120);
      // The new row kept its object (and so its DOM) and now has the id the server gave it.
      expect(added.id).toBe(id(121));
      expect(lines.rows.peek().includes(added)).toBe(true);
      expect(store.field('title').value.peek()).toBe('Renamed');
      expect(store.field('total').value.peek()).toBe('304.50');
    });

    it('nests change sets for rows of rows', async () => {
      const { store } = backend();
      await store.open(id(1));
      const parts = line(store, 1).table('parts');
      parts.rows.peek()[0].field('hours').set('3');
      parts.add({ hours: '1' });
      expect(buildChanges(store.root)).toEqual({ children: { lines: { update: [{ id: id(1), children: { parts: {
        create: [{ _key: 'n1', hours: '1' }], update: [{ id: id(1), hours: '3' }] } } }] } } });
    });

    it('sends nothing for an unchanged record', async () => {
      const { store, sent } = backend();
      await store.open(id(1));
      const before = sent.length;
      expect(await store.save()).toBe(true);
      expect(sent.length).toBe(before);
    });

    it('sends order when rows were moved', async () => {
      const { store } = backend();
      await store.open(id(1));
      const lines = store.table('lines');
      lines.move(line(store, 3), 0);
      const changes = buildChanges(store.root) as any;
      expect(changes.children.lines.order.slice(0, 3)).toEqual([id(3), id(1), id(2)]);
      expect(changes.children.lines.order).toHaveLength(120);
    });

    it('a new record sends every value and full row lists', async () => {
      const { store } = backend();
      await store.create({ title: 'Fresh' });
      expect(store.field('stage').value.peek()).toBe('open');
      store.table('lines').add({ qty: '2', rate: '3' });
      expect(store.field('total').value.peek()).toBe('6.00');
      expect(buildChanges(store.root)).toEqual({ title: 'Fresh', stage: 'open', children: { lines: [{ _key: 'n1', qty: '2', rate: '3' }] } });
    });

    // A ChildTable on a plain model (the Playground's Project tasks) takes only full row lists.
    describe('a table that takes only full lists', () => {
      const text = (name: string) => ({ name, type: 'text', label: name, required: false, read_only: false, default_kind: 'none' });
      const plain = { version: 1, ui_version: 1, models: [
        { name: 'project', label: 'Project', plural: 'Projects', title_field: 'name', list_fields: ['name'], fields: [text('name')],
          children: [{ name: 'tasks', model: 'projecttask', link: 'project', label: 'Tasks', min_rows: 0, max_rows: 100, row_changes: false }] },
        { name: 'projecttask', label: 'Project task', plural: 'Project tasks', title_field: 'title', list_fields: ['title', 'done'], child_only: true,
          fields: [{ ...text('project'), type: 'link', target: 'project' }, text('title'),
            { name: 'done', type: 'boolean', label: 'Done', required: true, read_only: false, default_kind: 'static', default: false }] },
      ] } as unknown as AppSchema;
      const detail = { id: id(4), name: 'Explore Evlet', children: { tasks: [{ id: id(1), title: 'Read', done: false }, { id: id(2), title: 'Try', done: true }] } };
      const open = async () => {
        const stub = server([['GET', /\/api\/project\/0000000000004$/, { status: 200, body: detail, etag: '"r1"' }],
          ['PATCH', /\/api\/project\/0000000000004$/, { status: 200, body: detail, etag: '"r2"' }]]);
        const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema: plain, model: 'project', today: () => '2026-11-01' });
        stores.push(store);
        return { store, sent: stub.sent };
      };

      it('sends saved rows by id with their changes and new rows without _key', async () => {
        const { store, sent } = await open();
        await store.open(id(4));
        const tasks = store.table('tasks');
        tasks.rows.peek()[0].field('done').set(true);
        tasks.add({ title: 'Ship' });
        expect(buildChanges(store.root)).toEqual({ children: { tasks: [{ id: id(1), done: true }, { id: id(2) }, { title: 'Ship', done: false }] } });
        expect(await store.save()).toBe(true);
        expect(sent.find(item => item.method === 'PATCH')!.body).toEqual({ children: { tasks: [{ id: id(1), done: true }, { id: id(2) }, { title: 'Ship', done: false }] } });
      });

      it('leaves out a removed row and sends nothing for an unchanged table', async () => {
        const { store } = await open();
        await store.open(id(4));
        store.field('name').set('Renamed');
        expect(buildChanges(store.root)).toEqual({ name: 'Renamed' });
        store.table('tasks').remove(store.table('tasks').rows.peek()[1]);
        expect(buildChanges(store.root)).toEqual({ name: 'Renamed', children: { tasks: [{ id: id(1) }] } });
      });

      it('a new record sends its rows without _key', async () => {
        const { store } = await open();
        await store.create({ name: 'Fresh' });
        store.table('tasks').add({ title: 'Plan' });
        expect(buildChanges(store.root)).toEqual({ name: 'Fresh', children: { tasks: [{ title: 'Plan', done: false }] } });
      });
    });

    it('fills default=CurrentUser fields with the signed-in user on a new record', async () => {
      const order = schema.models.find(model => model.name === 'order')!;
      const withOwner = { ...schema, models: schema.models.map(model => model === order ? { ...order, fields: [...order.fields,
        { name: 'owner', type: 'text', label: 'Owner', required: true, read_only: false, default_kind: 'user' },
        { name: 'author_id', type: 'integer', label: 'Author', required: false, read_only: false, default_kind: 'user' }] } : model) };
      const store = new RecordStore({ api: createClient({ fetch: server([]).fetch }), schema: withOwner, model: 'order', today: () => '2026-11-01',
        user: { id: 7, username: 'sara', role: 'editor' } });
      stores.push(store);
      await store.create({ title: 'Fresh' });
      expect([store.field('owner').value.peek(), store.field('author_id').value.peek()]).toEqual(['sara', 7]);
      expect(buildChanges(store.root)).toMatchObject({ owner: 'sara', author_id: 7 });
    });

    it('keeps the draft and reports a conflict when the record changed on the server', async () => {
      const { store } = backend([['PATCH', /\/api\/order\/0000000000001$/, 'stale_if_match']]);
      await store.open(id(1));
      store.field('title').set('Mine');
      expect(await store.save()).toBe(false);
      expect(store.conflict.peek()).toMatchObject({ status: 409, message: 'This record changed since you opened it. Reload it before saving.' });
      expect(store.field('title').value.peek()).toBe('Mine');
      expect(store.dirty.peek()).toBe(true);
    });

    it('says a record saved under other formulas needs recalculating, not that someone else changed it', async () => {
      const error = 'SCHEMA_VERSION_MISMATCH: this record was calculated with another plan; resubmit with "_calculation": {"model_schema_hash": <active>, "recalculate": true} to recalculate it';
      const { store } = backend([['PATCH', /\/api\/order\/0000000000001$/, { status: 409, body: { error }, etag: null }]]);
      await store.open(id(1));
      store.field('title').set('Mine');
      expect(await store.save()).toBe(false);
      expect(store.conflict.peek()).toBeNull();
      expect(store.formError.peek()).toBe(STALE_FORMULAS);
      expect(store.dirty.peek()).toBe(true);
    });

    it('puts server validation errors on the field of the right row', async () => {
      const { store } = backend([['PATCH', /\/api\/order\/0000000000001$/, 'validation']]);
      await store.open(id(1));
      line(store, 4).field('qty').set('13');
      expect(await store.save()).toBe(false);
      expect(line(store, 4).field('qty').error.peek()).toBe('Thirteen is not allowed');
      expect(store.formError.peek()).toBeNull();
      line(store, 4).field('qty').set('12');
      expect(line(store, 4).field('qty').error.peek()).toBeNull();
    });

    it('sends errors it cannot place to the form', async () => {
      const { store } = backend();
      await store.open(id(1));
      store.showErrors({ _form: 'One or more values are invalid', 'lines.999.qty': 'Gone' });
      expect(store.formError.peek()).toBe('One or more values are invalid Gone');
    });
  });

  describe('actions and previews', () => {
    it('runs an action on a clean record and applies the result', async () => {
      const { store, sent } = backend();
      await store.open(id(1));
      store.field('title').set('Unsaved');
      expect(await store.runAction('close', { note: 'done' })).toBe(false);
      expect(store.formError.peek()).toBe('Save or discard your changes first.');
      await store.revert();
      expect(await store.runAction('close', { note: 'done' })).toBe(true);
      const post = sent.find(item => item.url.endsWith('/actions/close'))!;
      expect(post.body).toEqual({ note: 'done' });
      expect(post.headers['if-match']).toBe(responses.detail.etag);
      expect(store.field('stage').value.peek()).toBe('won');
      expect(store.etag.peek()).toBe(responses.action.etag);
    });

    it('asks the server to evaluate a draft', async () => {
      const { store, sent } = backend();
      await store.open(id(1));
      store.field('stage').set('lost');
      const result = await store.preview();
      expect(result.states).toEqual({ reason: 'required-input' });
      expect(sent.at(-1)!.body).toMatchObject({ id: id(1), values: { stage: 'lost' } });
    });

    it('reloads from the server and forgets the draft', async () => {
      const { store } = backend();
      await store.open(id(1));
      store.field('title').set('Temp');
      await store.reload();
      expect(store.field('title').value.peek()).toBe('Big order');
      expect(store.dirty.peek()).toBe(false);
    });
  });

  describe('values', () => {
    it('compares numbers exactly and treats empty values alike', () => {
      const decimal = { name: 'qty', type: 'decimal', label: 'Qty', required: false, read_only: false };
      expect(sameValue(decimal, '1.50', '1.5')).toBe(true);
      expect(sameValue(decimal, '0.1', '0.10000000000000000001')).toBe(false);
      expect(sameValue(decimal, '', null)).toBe(true);
      expect(sameValue({ ...decimal, type: 'text' }, '1.50', '1.5')).toBe(false);
    });

    it('the recorded detail is not changed by the store', async () => {
      const before = copy(responses.detail.body);
      const { store } = backend();
      await store.open(id(1));
      line(store, 1).field('qty').set('9');
      expect(responses.detail.body).toEqual(before);
    });
  });

  describe('values the server derives (derived=True)', () => {
    // The recorded order schema, as if derive() filled the remark and each line's rate.
    const derivedSchema = (derives: string[]) => ({ ...schema, models: schema.models.map(model => model.name === 'order' ? { ...model, derives } : model) });
    function deriving(derives: string[], reply: (sent: Sent) => any) {
      const stub = server([
        ['GET', /\/api\/order\/0000000000001$/, 'detail'],
        ['GET', /\/api\/order\/0000000000001\/lines\/lines\?limit=100&offset=100$/, 'lines_page'],
        ['GET', /\/api\/customer\/0000000000001$/, { ...responses.customer, status: 200 }],
        ['GET', /\/api\/product\/0000000000001$/, { ...responses.product, status: 200 }],
        ['POST', /\/api\/_draft\/order$/, async sent => ({ status: 200, etag: null, body: await reply(sent) })],
      ]);
      const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema: derivedSchema(derives) as AppSchema, model: 'order', today: () => '2026-11-01' });
      stores.push(store);
      return { store, sent: stub.sent };
    }
    const drafts = (sent: Sent[]) => sent.filter(item => item.url.includes('/api/_draft/'));
    afterEach(() => { vi.useRealTimers(); });

    // A reply held until the test lets it go, to keep a request in flight.
    const gate = () => { let open!: () => void; const held = new Promise<void>(resolve => { open = resolve; }); return { held, open }; };

    it('asks as soon as a committed change lands, one request per turn, and shows the derived values without making them unsaved changes', async () => {
      const values = copy(responses.draft.body.values);
      const { store, sent } = deriving(['remark', 'lines.rate'], () => ({ values: { ...values, remark: 'Rate of 01-11-2026',
        children: { lines: [{ id: id(1), _key: id(1), rate: '9.99' }] } }, errors: {}, states: {}, revision: null }));
      await store.open(id(1));
      await store.idle();
      expect(store.field('remark').derived).toBe(true);
      expect(store.field('remark').editable.peek()).toBe(false);
      store.field('title').set('A');
      store.field('title').set('AB');
      store.field('title').set('ABC');
      // No pause: the three changes of this turn go as one request at its end.
      expect(drafts(sent)).toHaveLength(0);
      await Promise.resolve();
      expect(drafts(sent)).toHaveLength(1);
      await vi.waitFor(() => expect(store.field('remark').value.peek()).toBe('Rate of 01-11-2026'));
      expect(drafts(sent)).toHaveLength(1);
      expect(drafts(sent)[0].body).toMatchObject({ id: id(1), values: { title: 'ABC' } });
      expect(line(store, 1).field('rate').value.peek()).toBe('9.99');
      expect(store.field('remark').dirty.peek()).toBe(false);
      expect(buildChanges(store.root)).toEqual({ title: 'ABC' });
    });

    it('keeps one request in flight: ten changes meanwhile send exactly one more, with the latest draft', async () => {
      const values = copy(responses.draft.body.values), first = gate();
      let asked = 0;
      const { store, sent } = deriving(['remark'], async request => {
        if (++asked === 1) await first.held;
        return { values: { ...values, remark: `for ${request.body.values.title}` }, errors: {}, states: {}, revision: null };
      });
      await store.open(id(1));
      await store.idle();
      store.field('title').set('t0');
      await flush();
      expect(drafts(sent)).toHaveLength(1);
      for (let at = 1; at <= 10; at++) { store.field('title').set(`t${at}`); await flush(); }
      expect(drafts(sent)).toHaveLength(1);
      first.open();
      await vi.waitFor(() => expect(store.field('remark').value.peek()).toBe('for t10'));
      expect(drafts(sent)).toHaveLength(2);
      expect(drafts(sent)[1].body.values.title).toBe('t10');
    });

    it('drops an answer that a later change overtook', async () => {
      let answers = 0;
      const values = copy(responses.draft.body.values);
      const { store } = deriving(['remark'], () => ({ values: { ...values, remark: `answer ${++answers}` }, errors: {}, states: {}, revision: null }));
      await store.open(id(1));
      await store.idle();
      store.field('title').set('First');
      const first = store.refreshDerived();
      const second = store.refreshDerived();
      await Promise.all([first, second]);
      expect(store.field('remark').value.peek()).toBe('answer 2');
    });

    it('never shows an answer for a draft the person has changed since', async () => {
      const values = copy(responses.draft.body.values), first = gate();
      let asked = 0;
      const shown: unknown[] = [];
      const { store, sent } = deriving(['remark'], async request => {
        if (++asked === 1) await first.held;
        return { values: { ...values, remark: `for ${request.body.values.title}` }, errors: {}, states: {}, revision: null };
      });
      await store.open(id(1));
      await store.idle();
      // Every value the field shows, from here on.
      const stop = scope(() => effect(() => { shown.push(store.field('remark').value.get()); }));
      store.field('title').set('Old');
      await flush();
      store.field('title').set('New');
      await flush();
      first.open();
      await vi.waitFor(() => expect(store.field('remark').value.peek()).toBe('for New'));
      stop();
      expect(drafts(sent).map(item => item.body.values.title)).toEqual(['Old', 'New']);
      expect(shown).not.toContain('for Old');
      expect(shown.at(-1)).toBe('for New');
    });

    it('never asks the server for a model that derives nothing', async () => {
      const { store, sent } = backend();
      await store.open(id(1));
      await store.idle();
      store.field('title').set('No preview');
      await flush();
      await flush();
      expect(paths(sent).filter(path => path.includes('_draft'))).toEqual([]);
    });
  });
});

describe('after disposal', () => {
  afterEach(() => { stopAll(); vi.restoreAllMocks(); });

  it('aborts reads and never installs a detail received after disposal', async () => {
    const answer = deferred<any>();
    let signal: AbortSignal | undefined;
    const api: any = { get: (_model: string, _id: string, passed: AbortSignal) => { signal = passed; return answer.promise; } };
    const store = new RecordStore({ api, schema: responses.schema.body as any, model: 'customer' });
    const opening = store.open(id(1));
    store.dispose();
    expect(signal?.aborted).toBe(true);
    answer.resolve({ data: responses.customer.body, etag: null });
    await opening;
    expect(store.ready.peek()).toBe(false);
    expect(() => store.root).toThrow('Open or create');
  });

  it('does not append late child pages or restart calculations after disposal', async () => {
    const answer = deferred<any>();
    const stub = server([
      ['GET', /\/api\/order\/0000000000001$/, 'detail'],
      ['GET', /\/lines\/lines\?/, () => answer.promise],
    ]);
    const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema: responses.schema.body as any, model: 'order' });
    await store.open(id(1), { loadAll: false });
    const rows = store.table('lines').rows.peek();
    const loading = store.loadAll();
    store.dispose();
    answer.resolve(responses.lines_page);
    await loading;
    expect(store.table('lines').rows.peek()).toBe(rows);
    expect(rows).toHaveLength(100);
    expect(store.ready.peek()).toBe(false);
    expect(store.engine).toBeNull();
    expect(stub.sent).toHaveLength(2);
  });
});

describe('the calculation day', () => {

  it('is the day in the server zone the schema names', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-11-20T21:30:00Z'));
    try {
      expect(calculationToday('UTC')()).toBe('2026-11-20');
      expect(calculationToday('Asia/Tokyo')()).toBe('2026-11-21');
    } finally { vi.useRealTimers(); }
    // No zone, or one the browser does not know: the person's day.
    expect(calculationToday(undefined)()).toBe(todayDate());
    expect(calculationToday('Not/AZone')()).toBe(todayDate());
  });
});
