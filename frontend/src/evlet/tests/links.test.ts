// Link fields: search and quick create, filters and filter groups, going to the linked record, and titles.
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { createClient } from '../api';
import { RecordStore } from '../model/record';
import { SchemaIndex, type AppSchema, type FieldSchema, type ModelSchema } from '../model/schema';
import { quickCreate, quickCreateFields, quickCreateValues } from '../app/quick-create';
import { apiLinks, BaseField, setLinkSource, localField, type LinkSource } from '../ui/fields';
import { matchRanges } from '../ui/core';
import { cleanup, key, render } from './ui-helpers';
import { type Sent, id, responses, server } from './server';
import { cell } from '../reactive';
import { createRouter } from '../router';
import { InlineValue } from '../ui/inline';
import { AppClient } from '../app/client';

describe("Link search", () => {
  // The Link dropdown over the search route (GET /api/<model>/search): each option's title with its subtext
  // below it, the form values the Link reads, and "Create new <Model>" with the quick form.
  const ref = (path: string) => ({ $expr: 'ref', args: [path] });
  const field = (name: string, label: string, extra: Partial<FieldSchema> = {}): FieldSchema =>
    ({ name, label, type: 'text', required: false, read_only: false, ...extra });
  const model = (name: string, fields: FieldSchema[], extra: Partial<ModelSchema> = {}): ModelSchema =>
    ({ name, label: name[0].toUpperCase() + name.slice(1), plural: name, title_field: 'title', fields, list_fields: ['title'], ...extra });

  const schema = (create = true): AppSchema => ({ models: [
    model('group', [field('title', 'Title')]),
    model('warehouse', [field('title', 'Title')]),
    model('item', [field('title', 'Title', { required: true }), field('code', 'Code', { required: true, default_kind: 'static' }),
      field('group', 'Group', { type: 'link', target: 'group' }), field('notes', 'Notes')],
    { permissions: { create, update: true, delete: false } }),
    model('order', [field('title', 'Title'), field('group', 'Group', { type: 'link', target: 'group' }),
      field('warehouse', 'Warehouse', { type: 'link', target: 'warehouse' }),
      field('item', 'Item', { type: 'link', target: 'item', inputs: ['warehouse'] })],
    { behavior: { item: { filters: { group: ref('group') } } } }),
  ] } as AppSchema);

  const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
    new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } });

  function backend(create = true) {
    const sent: Sent[] = [];
    const index = new SchemaIndex(schema(create));
    const fetch = async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = new URL(String(input), 'http://127.0.0.1');
      const body = init.body === undefined ? undefined : JSON.parse(String(init.body));
      sent.push({ method: init.method ?? 'GET', url: decodeURIComponent(String(input)), headers: {}, body });
      if (url.pathname === '/api/item/search') return json({ items: [
        { id: 'i-box', title: 'Box 40 x 40', subtext: 'In stock: 12 box' }, { id: 'i-tape', title: 'Packing tape' }] });
      if (url.pathname === '/api/item' && init.method === 'POST')
        return json({ id: 'i-new', title: body.title, code: 'C-9', group: body.group ?? null, notes: null }, 201, { etag: '"1"' });
      return json({ items: [], total: 0, limit: 20, offset: 0 });
    };
    const api = createClient({ fetch: fetch as typeof globalThis.fetch });
    const store = new RecordStore({ api, schema: index, model: 'order' });
    return { store, api, index, sent };
  }

  const options = () => [...document.querySelectorAll('.link-pop [role="option"]')];
  const open = async (host: HTMLElement) => {
    host.querySelector<HTMLButtonElement>('.in-link')!.click();
    await new Promise(resolve => setTimeout(resolve, 0));
  };

  let store: RecordStore | null = null;
  afterEach(() => { store?.dispose(); store = null; cleanup(); setLinkSource(null); });

  describe('the Link dropdown over the search route', () => {
    it('shows each title with its subtext below, and sends the form values the Link reads', async () => {
      const made = backend();
      store = made.store;
      setLinkSource(apiLinks(made.api, made.index));
      await store.create({ group: 'g-pack', warehouse: 'w-dubai' });
      const host = render(() => BaseField({ field: store!.field('item') }));
      await open(host);
      const first = options()[0];
      expect(first.querySelector('.link-title')!.textContent).toBe('Box 40 x 40');
      expect(first.querySelector('.link-sub')!.textContent).toBe('In stock: 12 box');
      // An option without a subtext shows its title alone.
      expect(options()[1].querySelector('.link-sub')).toBeNull();
      // The filter's value and the option's input, by their form paths.
      expect(made.sent.at(-1)!.url).toBe('/api/item/search?link=order.item&limit=8&values={"warehouse":"w-dubai","group":"g-pack"}');
      // Without a quick form, no "Create new".
      expect(document.querySelector('.link-create')).toBeNull();
      options()[0].dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(store.field('item').value.peek()).toBe('i-box');
    });

    it('marks where the typed text matches, in the title and the subtext', async () => {
      const made = backend();
      store = made.store;
      setLinkSource(apiLinks(made.api, made.index));
      await store.create({ group: 'g-pack', warehouse: 'w-dubai' });
      const host = render(() => BaseField({ field: store!.field('item') }));
      await open(host);
      const input = document.querySelector<HTMLInputElement>('.link-search input')!;
      input.value = 'bx';
      input.dispatchEvent(new Event('input'));
      await new Promise(resolve => setTimeout(resolve, 0));
      // The characters in order, each in its own mark; the text and its order are unchanged.
      expect([...options()[0].querySelectorAll('.link-title mark.hit')].map(mark => mark.textContent)).toEqual(['B', 'x']);
      expect(options()[0].querySelector('.link-title')!.textContent).toBe('Box 40 x 40');
      expect(options()[0].querySelector('.link-sub mark.hit')!.textContent).toBe('b');
      expect(options()[1].querySelector('mark')).toBeNull();
    });

    it('finds the match ranges as the search ranks them: the text itself first, else its characters in order, shortest stretch', () => {
      expect(matchRanges('Box 40 x 40', '40')).toEqual([[4, 6]]);
      expect(matchRanges('Box 40 x 40', 'BOX')).toEqual([[0, 3]]);
      expect(matchRanges('Project Alpha', 'prj')).toEqual([[0, 2], [3, 4]]);
      expect(matchRanges('a b ab', 'ab')).toEqual([[4, 6]]);
      expect(matchRanges('Packing tape', 'p t')).toEqual([[0, 1], [8, 9]]);
      expect(matchRanges('Packing tape', 'zz')).toEqual([]);
      expect(matchRanges('Packing tape', '  ')).toEqual([]);
    });

    it('offers "Create new" last, with the typed text and the filter values, and selects what was created', async () => {
      const made = backend();
      store = made.store;
      const asked: unknown[] = [];
      setLinkSource(apiLinks(made.api, made.index, { quickCreate: async (target, text, values) => { asked.push([target, text, values]); return { id: 'i-new', title: text }; } }));
      await store.create({ group: 'g-pack' });
      const host = render(() => BaseField({ field: store!.field('item') }));
      await open(host);
      const input = document.querySelector<HTMLInputElement>('.link-search input')!;
      input.value = 'Crate';
      input.dispatchEvent(new Event('input'));
      await new Promise(resolve => setTimeout(resolve, 0));
      expect(options().map(option => option.textContent)).toEqual(['BBox 40 x 40In stock: 12 box', 'PPacking tape', 'Create new item “Crate”']);
      // The arrow keys reach it, after the results.
      key(input, 'ArrowUp');
      expect(input.getAttribute('aria-activedescendant')).toBe(options()[2].id);
      key(input, 'Enter');
      await new Promise(resolve => setTimeout(resolve, 0));
      expect(asked).toEqual([['item', 'Crate', { group: 'g-pack' }]]);
      expect(document.querySelector('.link-pop')).toBeNull();
      expect(store.field('item').value.peek()).toBe('i-new');
      expect(host.querySelector('.in-link')!.textContent).toContain('Crate');
    });

    it('hides "Create new" from a person who may not create the target', async () => {
      const made = backend(false);
      store = made.store;
      setLinkSource(apiLinks(made.api, made.index, { quickCreate: async () => null }));
      await store.create({ group: 'g-pack' });
      const host = render(() => BaseField({ field: store!.field('item') }));
      await open(host);
      expect(options()).toHaveLength(2);
      expect(document.querySelector('.link-create')).toBeNull();
    });
  });

  describe('the quick-create form', () => {
    it('starts with the typed title and the filter values, and shows the fields it needs', () => {
      const item = schema().models.find(entry => entry.name === 'item')!;
      expect(quickCreateValues(item, 'Crate', { group: 'g-pack', nothing: 1 })).toEqual({ title: 'Crate', group: 'g-pack' });
      // The title, required fields without a default, and the prefilled ones; not the code (it has a default) or notes.
      expect(quickCreateFields(item, ['group'])).toEqual(['title', 'group']);
    });

    it('creates the record through the create route and resolves with it', async () => {
      const made = backend();
      const created = quickCreate({ api: made.api, schema: made.index }, 'item', 'Crate', { group: 'g-pack' });
      await new Promise(resolve => setTimeout(resolve, 0));
      const dialog = document.querySelector<HTMLElement>('.quick-create')!;
      expect(dialog.querySelector('h2')!.textContent).toBe('New item');
      expect([...dialog.querySelectorAll('[data-field]')].map(node => node.getAttribute('data-field'))).toEqual(['title', 'group']);
      expect(dialog.querySelector<HTMLInputElement>('[data-field="title"] input')!.value).toBe('Crate');
      [...dialog.querySelectorAll<HTMLButtonElement>('.modal-f button')].find(button => button.textContent === 'Create item')!.click();
      expect(await created).toEqual({ id: 'i-new', title: 'Crate' });
      const post = made.sent.find(item => item.method === 'POST')!;
      expect(post.url).toBe('/api/item');
      expect(post.body).toMatchObject({ title: 'Crate', group: 'g-pack' });
      expect(document.querySelector('.quick-create')).toBeNull();
    });

    it('resolves null when it is closed without saving', async () => {
      const made = backend();
      const created = quickCreate({ api: made.api, schema: made.index }, 'item', '', {});
      await new Promise(resolve => setTimeout(resolve, 0));
      document.querySelector<HTMLButtonElement>('.quick-create .modal-h .icon-btn')!.click();
      expect(await created).toBeNull();
      expect(made.sent.some(item => item.method === 'POST')).toBe(false);
    });
  });
});

describe("Link filters", () => {
  // Link filters that read other fields of the form (Ref): the picker searches with the current,
  // unsaved values, and a field change clears the Links that no longer fit, with a note.
  const ref = (path: string) => ({ $expr: 'ref', args: [path] });
  const field = (name: string, label: string, target?: string): FieldSchema =>
    ({ name, label, type: target ? 'link' : 'text', required: false, read_only: false, ...(target ? { target } : {}) });
  const model = (name: string, fields: FieldSchema[], extra: Partial<ModelSchema> = {}): ModelSchema =>
    ({ name, label: name, plural: name, title_field: 'title', fields, list_fields: ['title'], ...extra });

  const schema: AppSchema = { models: [
    model('company', [field('title', 'Title')]),
    model('branch', [field('title', 'Title'), field('company', 'Company', 'company'), field('open', 'Open')]),
    model('floor', [field('title', 'Title'), field('branch', 'Branch', 'branch')]),
    model('visit', [field('title', 'Title'), field('company', 'Company', 'company'), field('branch', 'Branch', 'branch'),
      field('floor', 'Floor', 'floor'), field('open_branch', 'Open branch', 'branch')], {
      children: [{ name: 'stops', model: 'visit_stop', label: 'Stops', link: 'evlet_owner' }],
      behavior: {
        branch: { filters: { company: ref('company') } },
        floor: { filters: { branch: ref('branch') } },
        open_branch: { filters: { company: ref('company'), open: true } },
      } }),
    model('visit_stop', [field('branch', 'Branch', 'branch')], { child_only: true, behavior: { branch: { filters: { company: ref('parent.company') } } } }),
  ] } as AppSchema;

  // Records the list route answers, filtered as the server would.
  const records: Record<string, Array<Record<string, unknown>>> = {
    company: [{ id: 'c-harbor', title: 'Harbor Trading' }, { id: 'c-summit', title: 'Summit Services' }],
    branch: [{ id: 'b-port', title: 'Port office', company: 'c-harbor', open: true },
      { id: 'b-dock', title: 'Dock office', company: 'c-harbor', open: false },
      { id: 'b-hill', title: 'Hill office', company: 'c-summit', open: true },
      { id: 'b-shared', title: 'Shared office', company: 'c-summit', open: true }],
    floor: [{ id: 'f-port', title: 'Port floor 1', branch: 'b-port' }, { id: 'f-hill', title: 'Hill floor 1', branch: 'b-hill' }],
  };

  function backend() {
    const sent: Sent[] = [];
    const fetch = async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = new URL(String(input), 'http://127.0.0.1');
      sent.push({ method: init.method ?? 'GET', url: String(input), headers: {}, body: undefined });
      const name = url.pathname.split('/')[2];
      let filters = JSON.parse(url.searchParams.get('filters') ?? '{}') as Record<string, unknown>;
      // The search route applies the Link's declared filters with the form values it was sent, by path.
      const searching = url.pathname.endsWith('/search');
      if (searching && url.searchParams.get('link')) {
        const [source, field] = url.searchParams.get('link')!.split('.');
        const values = JSON.parse(url.searchParams.get('values') ?? '{}') as Record<string, unknown>;
        const declared = schema.models.find(item => item.name === source)!.behavior![field].filters!;
        filters = Object.fromEntries(Object.entries(declared).map(([key, value]) => [key, (value as { $expr?: string; args?: string[] })?.$expr === 'ref' ? values[(value as { args: string[] }).args[0]] : value]));
      }
      const items = (records[name] ?? []).filter(item => Object.entries(filters).every(([key, value]) =>
        key === 'id__in' ? (value as string[]).includes(item.id as string) : item[key] === value));
      const body = searching ? { items: items.map(item => ({ id: item.id, title: item.title })) } : { items, total: items.length, limit: 20, offset: 0 };
      return new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
    };
    const api = createClient({ fetch: fetch as typeof globalThis.fetch });
    const store = new RecordStore({ api, schema, model: 'visit' });
    return { store, api, sent };
  }

  const lists = (sent: Sent[]) => sent.map(item => decodeURIComponent(item.url)).filter(url => url.includes('filters=') || url.includes('/search'));

  let store: RecordStore | null = null;
  afterEach(() => { store?.dispose(); store = null; cleanup(); setLinkSource(null); });

  describe('Links whose filters read another field', () => {
    it('clears a dependent Link that no longer fits, with a note, and keeps one that still fits', async () => {
      const made = backend();
      store = made.store;
      await store.create({ company: 'c-harbor', branch: 'b-port' });
      store.field('company').set('c-summit');
      await store.idle();
      expect(store.field('branch').value.peek()).toBeNull();
      expect(store.field('branch').note.peek()).toBe('Cleared because Company changed');
      // The browser did not hold the branch, so it asked the list route with the new values.
      expect(lists(made.sent)).toContain('/api/branch?limit=1&offset=0&filters={"company":"c-summit","id__in":["b-port"]}');

      store.field('branch').set('b-hill');
      expect(store.field('branch').note.peek()).toBeNull();
      // Choosing the same company again keeps a branch that fits.
      store.field('company').set('c-summit');
      await store.idle();
      expect(store.field('branch').value.peek()).toBe('b-hill');
      expect(store.field('branch').note.peek()).toBeNull();
    });

    it('clears chained Links: company, then branch, then floor', async () => {
      const made = backend();
      store = made.store;
      await store.create({ company: 'c-harbor', branch: 'b-port', floor: 'f-port' });
      store.field('company').set('c-summit');
      await store.idle();
      expect(store.field('branch').value.peek()).toBeNull();
      expect(store.field('floor').value.peek()).toBeNull();
      expect(store.field('floor').note.peek()).toBe('Cleared because Branch changed');
    });

    it('clears a Link when the field it reads is emptied, without asking the server', async () => {
      const made = backend();
      store = made.store;
      await store.create({ company: 'c-harbor', branch: 'b-port' });
      made.sent.length = 0;
      store.field('company').set(null);
      await store.idle();
      expect(store.field('branch').value.peek()).toBeNull();
      expect(made.sent).toEqual([]);
    });

    it('checks every filter of a Link, literal values included', async () => {
      const made = backend();
      store = made.store;
      await store.create({ company: 'c-summit', open_branch: 'b-hill' });
      // Dock office belongs to Harbor Trading but is closed.
      store.field('company').set('c-harbor');
      await store.idle();
      expect(store.field('open_branch').value.peek()).toBeNull();
      expect(lists(made.sent)).toContain('/api/branch?limit=1&offset=0&filters={"company":"c-harbor","open":true,"id__in":["b-hill"]}');
    });

    it('clears the Links of child rows that read the parent', async () => {
      const made = backend();
      store = made.store;
      await store.create({ company: 'c-summit', children: { stops: [{ branch: 'b-hill' }, { branch: 'b-shared' }] } });
      const [first, second] = store.table('stops').rows.peek();
      // Port office fits the new company; the others do not.
      first.field('branch').set('b-port');
      store.field('company').set('c-harbor');
      await store.idle();
      expect(first.field('branch').value.peek()).toBe('b-port');
      expect(second.field('branch').value.peek()).toBeNull();
      expect(second.field('branch').note.peek()).toBe('Cleared because Company changed');
    });

    it('shows the note under the field', async () => {
      const made = backend();
      store = made.store;
      await store.create({ company: 'c-harbor', branch: 'b-port' });
      const host = render(() => BaseField({ field: store!.field('branch') }));
      const note = host.querySelector<HTMLElement>('.fld-note')!;
      expect(note.hidden).toBe(true);
      store.field('company').set('c-summit');
      await store.idle();
      expect(note.hidden).toBe(false);
      expect(note.textContent).toBe('Cleared because Company changed');
    });
  });

  describe('the Link picker', () => {
    it('searches only records that fit the current, unsaved values', async () => {
      const made = backend();
      store = made.store;
      setLinkSource(apiLinks(made.api, new SchemaIndex(schema)));
      await store.create({ company: 'c-harbor' });
      store.field('company').set('c-summit');
      const host = render(() => BaseField({ field: store!.field('branch') }));
      host.querySelector<HTMLButtonElement>('.in-link')!.click();
      await new Promise(resolve => setTimeout(resolve, 0));
      const options = [...document.querySelectorAll('[role="option"]')].map(option => option.textContent);
      expect(options).toEqual(['HHill office', 'SShared office']);
      // The search names the Link and sends the form value its filter reads; the server applies the filter.
      expect(lists(made.sent).at(-1)).toBe('/api/branch/search?link=visit.branch&limit=8&values={"company":"c-summit"}');
    });

    it('asks for the referenced field first when it is empty', async () => {
      const made = backend();
      store = made.store;
      setLinkSource(apiLinks(made.api, new SchemaIndex(schema)));
      await store.create({});
      const host = render(() => BaseField({ field: store!.field('branch') }));
      host.querySelector<HTMLButtonElement>('.in-link')!.click();
      await new Promise(resolve => setTimeout(resolve, 0));
      expect(document.querySelector('.link-status')!.textContent).toBe('Choose Company first.');
      expect(document.querySelectorAll('[role="option"]')).toHaveLength(0);
      expect(lists(made.sent)).toEqual([]);
    });

    it('searches a child row with the parent value', async () => {
      const made = backend();
      store = made.store;
      setLinkSource(apiLinks(made.api, new SchemaIndex(schema)));
      await store.create({ company: 'c-harbor', children: { stops: [{}] } });
      const row = store.table('stops').rows.peek()[0];
      const host = render(() => BaseField({ field: row.field('branch') }));
      host.querySelector<HTMLButtonElement>('.in-link')!.click();
      await new Promise(resolve => setTimeout(resolve, 0));
      expect([...document.querySelectorAll('[role="option"]')].map(option => option.textContent)).toEqual(['PPort office', 'DDock office']);
      expect(lists(made.sent).at(-1)).toBe('/api/branch/search?link=visit_stop.branch&limit=8&values={"parent.company":"c-harbor"}');
    });
  });
});

describe("Link filter groups", () => {
  // Link filters as a list of groups, with Refs that read a Table column (unsaved rows included) or read through a
  // Link: the picker sends the form values they read, and the server applies the filters (evlet/search.py).
  const ref = (path: string) => ({ $expr: 'ref', args: [path] });
  const field = (name: string, label: string, target?: string): FieldSchema =>
    ({ name, label, type: target ? 'link' : 'text', required: false, read_only: false, ...(target ? { target } : {}) });
  const model = (name: string, fields: FieldSchema[], extra: Partial<ModelSchema> = {}): ModelSchema =>
    ({ name, label: name, plural: name, title_field: 'title', fields, list_fields: ['title'], ...extra });

  const schema: AppSchema = { models: [
    model('unit', [field('title', 'Title')]),
    model('item', [field('title', 'Title'), field('unit', 'Unit', 'unit'), field('sale_unit', 'Sell in', 'unit')], {
      children: [{ name: 'packs', model: 'item_packs', label: 'Packs', link: 'evlet_owner' }],
      behavior: { sale_unit: { filters: [{ id: ref('unit') }, { id__in: ref('packs.unit') }] } } }),
    model('item_packs', [field('unit', 'Unit', 'unit')], { child_only: true }),
    model('order', [field('title', 'Title')], { children: [{ name: 'lines', model: 'order_lines', label: 'Lines', link: 'evlet_owner' }] }),
    model('order_lines', [field('item', 'Item', 'item'), field('unit', 'Unit', 'unit')], {
      child_only: true, behavior: { unit: { filters: [{ id: ref('item.unit') }, { id__in: ref('item.packs.unit') }] } } }),
  ] } as AppSchema;

  function backend(name: string) {
    const sent: Sent[] = [];
    const fetch = async (input: RequestInfo | URL, init: RequestInit = {}) => {
      sent.push({ method: init.method ?? 'GET', url: String(input), headers: {}, body: undefined });
      const searching = new URL(String(input), 'http://127.0.0.1').pathname.endsWith('/search');
      const body = searching ? { items: [{ id: 'u-kg', title: 'kg' }] } : { items: [], total: 0, limit: 20, offset: 0 };
      return new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
    };
    const api = createClient({ fetch: fetch as typeof globalThis.fetch });
    setLinkSource(apiLinks(api, new SchemaIndex(schema)));
    return { store: new RecordStore({ api, schema, model: name }), sent };
  }

  const requests = (sent: Sent[]) => sent.map(item => decodeURIComponent(item.url)).filter(url => url.includes('filters=') || url.includes('/search'));
  const open = async (target: Parameters<typeof BaseField>[0]['field']) => {
    const host = render(() => BaseField({ field: target }));
    host.querySelector<HTMLButtonElement>('.in-link')!.click();
    await new Promise(resolve => setTimeout(resolve, 0));
  };

  let store: RecordStore | null = null;
  afterEach(() => { store?.dispose(); store = null; cleanup(); setLinkSource(null); });

  describe('a Link whose filters are groups', () => {
    it('sends a Table column as the values of its rows, unsaved rows included', async () => {
      const made = backend('item');
      store = made.store;
      await store.create({ unit: 'u-kg', children: { packs: [{ unit: 'u-bag' }] } });
      store.table('packs').add({ unit: 'u-box' });
      store.table('packs').add({ unit: 'u-bag' });
      store.table('packs').add({});
      await open(store.field('sale_unit'));
      expect(requests(made.sent).at(-1)).toBe('/api/unit/search?link=item.sale_unit&limit=8&values={"unit":"u-kg","packs.unit":["u-bag","u-box"]}');
      expect([...document.querySelectorAll('[role="option"]')].map(option => option.textContent)).toEqual(['Kkg']);
    });

    it('sends the Link a Ref reads through; the server reads the rest', async () => {
      const made = backend('order');
      store = made.store;
      await store.create({ children: { lines: [{ item: 'i-flour' }] } });
      await open(store.table('lines').rows.peek()[0].field('unit'));
      expect(requests(made.sent).at(-1)).toBe('/api/unit/search?link=order_lines.unit&limit=8&values={"item":"i-flour"}');
    });

    it('asks for the Link first when every group reads it', async () => {
      const made = backend('order');
      store = made.store;
      await store.create({ children: { lines: [{}] } });
      await open(store.table('lines').rows.peek()[0].field('unit'));
      expect(document.querySelector('.link-status')!.textContent).toBe('Choose Item first.');
      expect(requests(made.sent)).toEqual([]);
    });

    it('leaves the check of a chosen value to the server when the Link changes', async () => {
      const made = backend('order');
      store = made.store;
      await store.create({ children: { lines: [{ item: 'i-flour', unit: 'u-kg' }] } });
      const line = store.table('lines').rows.peek()[0];
      line.field('item').set('i-milk');
      await store.idle();
      expect(line.field('unit').value.peek()).toBe('u-kg');
      expect(requests(made.sent)).toEqual([]);
    });
  });
});

describe("Link go-to", () => {
  // Going to the linked record: a read-only Link value is a link to its record; an editable one
  // keeps its picker and shows the ↗ arrow over the record's mark on hover. Only for a value whose
  // target this person can open (its model is in their schema); the record route still decides.
  // jsdom does not load stylesheets, so the hover rules are read from disk (as avatar-centring does).
  const node = (globalThis as any).process;
  const readFileSync = (path: string, encoding: string): string => node.getBuiltinModule('node:fs').readFileSync(path, encoding);

  const routes = { home: '/', list: '/m/:model', record: '/m/:model/:id' } as const;
  let stops: Array<() => void> = [];
  beforeEach(() => { history.replaceState(null, '', '/'); });
  afterEach(() => { stops.splice(0).forEach(stop => stop()); cleanup(); });

  function started() {
    const router = createRouter(routes);
    stops.push(router.start());
    return router;
  }

  const titles: Record<string, string> = { 'c-harbor': 'Harbor Trading' };
  // What the app's LinkSource answers: titles, and hrefs only for models the role can read.
  const links = (readable = new Set(['customer'])): LinkSource => ({
    search: async () => [{ id: 'c-summit', title: 'Summit Services' }],
    title: (_model, id) => cell<string | null>(titles[id] ?? null),
    href: (model, id) => readable.has(model) ? `/m/${model}/${id}` : null,
  });
  const customer = (value: unknown, extra: Partial<FieldSchema> = {}) =>
    localField({ name: 'customer', label: 'Customer', type: 'link', target: 'customer', ...extra }, value);
  const click = (element: Element, init: MouseEventInit = {}) => element.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ...init }));
  const settle = () => new Promise(resolve => setTimeout(resolve, 0));

  describe('go to the linked record', () => {
    it('shows a read-only Link as a link that opens the record in the page', async () => {
      const router = started();
      const host = render(() => BaseField({ field: customer('c-harbor', { read_only: true }), links: links() }));
      expect(host.querySelector('button.in-link')).toBeNull();
      const link = host.querySelector<HTMLAnchorElement>('a.link-to')!;
      expect(link.getAttribute('href')).toBe('/m/customer/c-harbor');
      expect(link.textContent).toContain('Harbor Trading');
      expect(host.querySelector('.link-go')).toBeNull();
      click(link);
      await settle();
      expect(router.route.peek()).toMatchObject({ name: 'record', params: { model: 'customer', id: 'c-harbor' } });
    });

    it('leaves Cmd or Ctrl click and a middle click to the browser, for a new tab', () => {
      started();
      const host = render(() => BaseField({ field: customer('c-harbor', { read_only: true }), links: links() }));
      const link = host.querySelector<HTMLAnchorElement>('a.link-to')!;
      let prevented = 0;
      const count = (event: Event) => { if (event.defaultPrevented) prevented++; };
      document.addEventListener('click', count);
      click(link, { metaKey: true });
      click(link, { ctrlKey: true });
      click(link, { button: 1 });
      document.removeEventListener('click', count);
      expect(prevented).toBe(0);
      expect(location.pathname).toBe('/');
    });

    it('turns into a link when an editable Link becomes locked, and back', () => {
      const field = customer('c-harbor');
      const host = render(() => BaseField({ field, links: links() }));
      expect(host.querySelector('button.in-link')).not.toBeNull();
      field.rules.set({ ...field.rules.peek(), locked: true });
      expect(host.querySelector('button.in-link')).toBeNull();
      expect(host.querySelector('a.link-to')?.getAttribute('href')).toBe('/m/customer/c-harbor');
      field.rules.set({ ...field.rules.peek(), locked: false });
      expect(host.querySelector('a.link-to')).toBeNull();
      expect(host.querySelector('button.in-link')).not.toBeNull();
    });

    it('keeps the picker when editable and adds the arrow with an Open hint', async () => {
      const router = started();
      const host = render(() => BaseField({ field: customer('c-harbor'), links: links() }));
      const button = host.querySelector<HTMLButtonElement>('button.in-link')!;
      const arrow = host.querySelector<HTMLAnchorElement>('a.link-go')!;
      expect(arrow.getAttribute('href')).toBe('/m/customer/c-harbor');
      expect(arrow.getAttribute('aria-label')).toBe('Open Harbor Trading');
      expect(arrow.querySelector('.link-go-hint')?.textContent).toBe('Open Harbor Trading');
      expect(arrow.querySelector('svg')?.outerHTML).toContain('M7 7h10v10');
      // The arrow is its own link, not inside the picker's button, and for the mouse only: Tab never stops on it.
      expect(button.contains(arrow)).toBe(false);
      expect(arrow.tabIndex).toBe(-1);
      // A click on the field still edits it.
      click(button);
      expect(document.querySelector('.link-pop')).not.toBeNull();
      expect(router.route.peek()?.name).toBe('home');
      // A click on the arrow opens the record.
      click(arrow);
      await settle();
      expect(router.route.peek()).toMatchObject({ name: 'record', params: { model: 'customer', id: 'c-harbor' } });
    });

    it('shows the arrow and hint on hover only, nudged unless motion is reduced', () => {
      const css = readFileSync(`${node.cwd()}/src/evlet/ui/styles.css`, 'utf8');
      expect(css).toMatch(/\.link-go\{[^}]*opacity:0;pointer-events:none/);
      expect(css).toContain('.in-link-box:hover>.link-go,.link-go:focus-visible{opacity:1;pointer-events:auto}');
      expect(css).toContain('.in-link-box:has(>.link-go):hover .org-mark,.in-link-box:has(>.link-go:focus-visible) .org-mark{visibility:hidden}');
      expect(css).toContain('.link-go:hover>.link-go-hint,.link-go:focus-visible>.link-go-hint{opacity:1}');
      expect(css).toMatch(/\.link-go:hover>svg,\.link-go:focus-visible>svg\{transform:translate\(2px,-2px\)\}/);
      expect(css).toMatch(/prefers-reduced-motion:reduce\)\{\.link-go,\.link-go>svg,\.link-go-hint\{transition:none\}\.link-go:hover>svg,\.link-go:focus-visible>svg\{transform:none\}\}/);
    });

    it('shows no arrow or link without a value', () => {
      const field = customer(null);
      const host = render(() => [BaseField({ field, links: links() }), BaseField({ field: customer(null, { read_only: true }), links: links() })]);
      expect(host.querySelector('.link-go')).toBeNull();
      expect(host.querySelector('a.link-to')).toBeNull();
      // Choosing a record shows it.
      field.set('c-harbor');
      expect(host.querySelector('a.link-go')?.getAttribute('aria-label')).toBe('Open Harbor Trading');
    });

    it('shows no arrow or link when the target model cannot be read', () => {
      const none = links(new Set());
      const host = render(() => [BaseField({ field: customer('c-harbor'), links: none }), BaseField({ field: customer('c-harbor', { read_only: true }), links: none }),
        InlineValue({ field: customer('c-harbor', { read_only: true }), links: none }), InlineValue({ field: customer('c-harbor'), links: none })]);
      expect(host.querySelector('.link-go')).toBeNull();
      expect(host.querySelector('a')).toBeNull();
      expect(host.textContent).toContain('Harbor Trading');
    });

    it('links a read-only InlineValue, not one inside its edit button', () => {
      const host = render(() => [InlineValue({ field: customer('c-harbor', { read_only: true }), links: links() }),
        InlineValue({ field: customer('c-harbor'), links: links() })]);
      const [readOnly, editable] = [...host.querySelectorAll('.iv')];
      expect(readOnly.querySelector('a.link-to')?.getAttribute('href')).toBe('/m/customer/c-harbor');
      expect(editable.querySelector('button.fval a')).toBeNull();
      // Editable at rest: the arrow sits beside the edit button, which still edits on click.
      const arrow = editable.querySelector<HTMLAnchorElement>('.iv-go > a.link-go')!;
      expect(arrow.getAttribute('href')).toBe('/m/customer/c-harbor');
      expect(arrow.getAttribute('aria-label')).toBe('Open Harbor Trading');
      click(editable.querySelector('button.fval')!);
      expect(editable.querySelector('.fval-edit button.in-link')).not.toBeNull();
    });

    it('gives hrefs from apiLinks only for models in the role\'s schema with a page of their own', () => {
      const model = (name: string, extra: Partial<ModelSchema> = {}): ModelSchema =>
        ({ name, label: name, plural: name, title_field: 'title', fields: [], list_fields: [], ...extra });
      const schema = new SchemaIndex({ models: [model('customer'), model('order_line', { child_only: true })] } as AppSchema);
      const source = apiLinks(createClient({ fetch: async () => new Response('{}') }), schema, { recordHref: (name, id) => `/app/${name}/${id}` });
      expect(source.href?.('customer', '7')).toBe('/app/customer/7');
      expect(source.href?.('order_line', '7')).toBeNull();
      expect(source.href?.('supplier', '7')).toBeNull();
      expect(apiLinks(createClient({ fetch: async () => new Response('{}') }), schema).href).toBeUndefined();
    });
  });
});

describe("Link titles", () => {
  // Link titles are read in batches: one list request per target model, then kept for the session.
  const schema = new SchemaIndex(responses.schema.body);
  // Titles asked in one turn go out together on the next timer turn.
  const wait = () => new Promise(resolve => setTimeout(resolve, 0));
  const reply = (items: Array<Record<string, unknown>>) => ({ status: 200, body: { items, total: items.length, limit: 100, offset: 0 }, etag: null });

  describe('link titles', () => {
    it('reads every title a page asks for with one request per model and keeps them', async () => {
      const stub = server([
        ['GET', /\/api\/customer\?/, sent => {
          const ids: string[] = JSON.parse(new URL(sent.url, 'http://x').searchParams.get('filters')!).id__in;
          return reply(ids.filter(item => item !== id(4)).map(item => ({ id: item, title: `Customer ${parseInt(item, 32)}` })));
        }],
        ['GET', /\/api\/product\?/, reply([{ id: id(1), title: 'Support hours' }])],
        ['GET', /\/api\/customer\/0000000000009$/, { status: 200, body: { id: id(9), title: 'Read already' }, etag: '"c9"' }],
      ]);
      const api = new AppClient({ fetch: stub.fetch });
      const links = apiLinks(api, schema);
      // A record being read (a calculation lookup, say) gives its title without another request.
      const reading = api.get('customer', id(9));
      const titles = [3, 1, 4, 3, 2, 9].map(n => links.title('customer', id(n)));
      const product = links.title('product', id(1));
      await reading;
      await wait();
      expect(titles.map(title => title.peek())).toEqual(['Customer 3', 'Customer 1', `#${id(4)}`, 'Customer 3', 'Customer 2', 'Read already']);
      expect(product.peek()).toBe('Support hours');
      const lists = stub.sent.filter(item => !/\/[0-9a-z]{13}$/.test(item.url)).map(item => decodeURIComponent(item.url.replace(/^.*\/api\//, '')));
      expect(lists).toEqual([`customer?limit=4&offset=0&filters={"id__in":${JSON.stringify([1, 2, 3, 4].map(id))}}`,
        `product?limit=1&offset=0&filters={"id__in":["${id(1)}"]}`]);
      // Kept for the session: asking again sends nothing.
      links.title('customer', id(2));
      await wait();
      expect(stub.sent).toHaveLength(3);
    });

    it('updates held title and record cells after a rename without another list request', async () => {
      const stub = server([
        ['GET', /\/api\/customer\/0000000000001$/, { status: 200, body: { id: id(1), title: 'Before' }, etag: '"1"' }],
        ['PATCH', /\/api\/customer\/0000000000001$/, { status: 200, body: { id: id(1), title: 'After' }, etag: '"2"' }],
      ]);
      const api = new AppClient({ fetch: stub.fetch }), links = apiLinks(api, schema);
      await api.get('customer', id(1));
      const title = links.title('customer', id(1)), record = links.record!('customer', id(1));
      expect(title.peek()).toBe('Before');
      await api.update('customer', id(1), { title: 'After' }, '"1"');
      expect(title.peek()).toBe('After');
      expect(record.peek()?.title).toBe('After');
      expect(stub.sent).toHaveLength(2);
      window.dispatchEvent(new Event('evlet-session-ended'));
      expect(title.peek()).toBeNull(); expect(record.peek()).toBeNull();
      expect((api as any).listeners.size).toBe(0);
    });

    it('does not repopulate a cleared link source with a late list response', async () => {
      let finish!: (reply: any) => void;
      const stub = server([['GET', /\/api\/customer\?/, () => new Promise(resolve => { finish = resolve; })]]);
      const api = new AppClient({ fetch: stub.fetch }), links = apiLinks(api, schema);
      const title = links.title('customer', id(1));
      await wait(); links.clear!();
      finish(reply([{ id: id(1), title: 'Previous session' }]));
      await wait();
      expect(title.peek()).toBeNull();
    });
  });
});
