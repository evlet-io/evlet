// Unsaved changes: the save bar, leaving with changes, drafts kept in the browser, concurrent edits, restoring
// a draft and copying it out when the browser cannot keep it.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createClient, ApiError } from '../api';
import { RecordStore } from '../model/record';
import { type AppSchema } from '../model/schema';
import { apply, capture, captureNew, conflicts, isEmpty } from '../model/unsaved';
import { DEFAULT_LIMITS, LocalUnsaved, acceptDraftVersion, keepChanges, keepWhenHidden, KEEP_PAUSE_MS } from '../app/unsaved';
import { relativeTime } from '../ui/time';
import { adminRoutes, byText, click, lastToast, press, recorded, requests, screen, start, stopAll, text, typeInto, until, type Route } from './screens-helpers';
import { copy, id, responses, server, type Recorded, type Sent } from './server';
import { AppClient } from '../app/client';
import { cell, scope } from '../reactive';
import cas from './unsaved-cas-fixture.json';
import { reviewConflict } from '../app/conflict-review';
import { buildChanges } from '../model/changes';
import { backend, cleanup } from './ui-helpers';
import { copyText } from '../ui/layers';
import { flush } from './app-helpers';

// Unsaved changes kept on leave (docs/ui.md, Unsaved changes): leaving never saves the record. A saved
// record's edits go to PUT /api/_unsaved/<model>/<id>; a new record's stay in browser storage.
describe('unsaved changes', () => {
  afterEach(() => { stopAll(); localStorage.clear(); });

  const ORDER = '0000000000001';
  const rowsIn = (host: Element) => [...host.querySelectorAll<HTMLElement>('.grid tbody tr[data-key]')];
  const cellOf = (row: Element, col: string) => [...row.querySelectorAll<HTMLElement>('td[data-col]')].find(td => td.dataset.col === col)!;
  // A saved record's title is edited in the header, not in the Details form.
  const heading = (host: Element) => host.querySelector<HTMLElement>('.doc-head .doc-title');
  const dialogTitle = () => text(document.querySelector('[role="dialog"] h2, [role="alertdialog"] h2, .modal h2'));
  const bar = (host: Element) => host.querySelector('.ev-unsaved .inv-banner');

  /** /api/_settings/me with the person's unsaved changes info and preferences changed as given. */
  function me(count = 0, change: (body: any) => void = () => {}): Recorded {
    const value = copy(screen.settings_me);
    value.body.unsaved = { limits: { ...DEFAULT_LIMITS }, count, enabled: true };
    change(value.body);
    return value;
  }

  function schema(change: (models: any[]) => void = () => {}): Recorded {
    const value = copy(screen.schema);
    change(value.body.models);
    return value;
  }

  const orderRoutes = (extra: Route[] = [], settings = me()): Route[] => [
    ...extra,
    ...adminRoutes(),
    ['GET', /\/api\/_settings\/me$/, settings],
    ['GET', /\/api\/_unsaved\/order\/0000000000001$/, { status: 200, etag: '"draft0"', body: { entry: null, dropped: [] } }],
    ['GET', /\/api\/order\/0000000000001$/, recorded.detail],
    ['GET', /\/api\/order\/0000000000001\/lines\/lines\?/, recorded.lines_page],
    ['GET', /\/api\/customer\/0000000000001$/, { ...recorded.customer, status: 200 }],
    ['GET', /\/api\/product\/0000000000001$/, { ...recorded.product, status: 200 }],
    ['PATCH', /\/api\/order\/0000000000001$/, recorded.update],
  ];
  const kept = { status: 200, etag: '"draft1"', body: { saved_at: 1, size: 40, dropped: [] } };

  async function editLine(host: HTMLElement) {
    await until(() => expect(rowsIn(host).length).toBeGreaterThan(5));
    const qty = cellOf(rowsIn(host)[1], 'qty');
    click(qty);
    const input = qty.querySelector('input')!;
    input.value = '3';
    press(input, 'Enter');
    press(document.activeElement!, 'Escape');
    await until(() => expect(text(host.querySelector('.ev-savebar'))).toContain('Unsaved changes'));
  }

  describe('leaving a saved record with unsaved edits', () => {
    it('keeps the edits apart from the record, says so and never saves the record', async () => {
      const { host, sent, router } = start(orderRoutes([['PUT', /\/api\/_unsaved\/order\/0000000000001$/, kept]]), `/app/order/${ORDER}?tab=t-lines`);
      await editLine(host);
      await router.go('docs', {});
      await until(() => expect(location.pathname).toBe('/docs'));
      expect(document.querySelector('.modal')).toBeNull();
      expect(lastToast()).toBe('Unsaved changes kept, restore when you return');
      const [put] = requests(sent, 'PUT', /_unsaved\/order\/0000000000001$/);
      const line = recorded.detail.body.children.lines[1];
      expect(put.body.base_revision).toBe(recorded.detail.etag);
      expect(put.body.changes).toEqual({ children: { lines: { changed: { [line.id]: { values: { qty: '3.0000' }, base: { qty: line.qty } } } } } });
      expect(put.headers['x-csrf-token']).toBeTruthy();
      expect(requests(sent, 'PATCH', /order/)).toHaveLength(0);
    });

    it('asks as before when the changes cannot be kept, and says why', async () => {
      const refused = { status: 413, etag: null, body: { error: 'These unsaved changes are larger than 256 KB, so they are not kept. They stay in this tab until you save or close it.' } };
      const { host, router } = start(orderRoutes([['PUT', /\/api\/_unsaved\//, refused]]), `/app/order/${ORDER}?tab=t-lines`);
      await editLine(host);
      void router.go('docs', {});
      await until(() => expect(dialogTitle()).toBe('Discard unsaved changes?'));
      expect(text(document.querySelector('.modal'))).toContain('larger than 256 KB');
      click(byText(document, '[role="dialog"] button', 'Cancel'));
      await until(() => expect(location.pathname).toBe(`/app/order/${ORDER}`));
      expect(host.querySelector('.ev-savebar')).not.toBeNull();
    });

    it('a model with Meta.autosave = False keeps the leave prompt and sends nothing', async () => {
      const routes = orderRoutes().map(route => route[1].source.includes('schema') ? ['GET', /\/api\/schema$/, schema(models => { models.find(m => m.name === 'order').autosave = false; })] as Route : route);
      const { host, sent, router } = start(routes, `/app/order/${ORDER}?tab=t-lines`);
      await editLine(host);
      void router.go('docs', {});
      await until(() => expect(dialogTitle()).toBe('Discard unsaved changes?'));
      expect(text(document.querySelector('.modal'))).not.toContain('could not be kept');
      expect(requests(sent, 'PUT', /_unsaved/)).toHaveLength(0);
    });

    it('a person who turned the setting off is asked, and nothing is sent', async () => {
      const { host, sent, router } = start(orderRoutes([], me(0, body => { body.prefs.keep_unsaved = false; })), `/app/order/${ORDER}?tab=t-lines`);
      await editLine(host);
      void router.go('docs', {});
      await until(() => expect(dialogTitle()).toBe('Discard unsaved changes?'));
      expect(requests(sent, 'PUT', /_unsaved/)).toHaveLength(0);
    });

    it('hiding the tab keeps the edits without a toast or a prompt', async () => {
      const { host, sent } = start(orderRoutes([['PUT', /\/api\/_unsaved\//, kept]]), `/app/order/${ORDER}?tab=t-lines`);
      await editLine(host);
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
      await until(() => expect(requests(sent, 'PUT', /_unsaved\/order/)).toHaveLength(1));
      delete (document as any).visibilityState;
      expect(document.querySelector('.modal')).toBeNull();
    });
  });

  describe('returning to a record with kept changes', () => {
    const entry = (stale: boolean, base: unknown = recorded.detail.body.title) => ({ status: 200, etag: '"draft1"', body: { dropped: [], entry: {
      changes: { values: { title: 'Kept title' }, base: { title: base } }, base_revision: '"old"', saved_at: Math.floor(Date.now() / 1000) - 300, size: 60, stale } } });

    it('offers Restore: the edits come back unsaved and nothing is saved', async () => {
      const { host, sent } = start(orderRoutes([['GET', /\/api\/_unsaved\/order\/0000000000001$/, entry(false)]], me(1)), `/app/order/${ORDER}`);
      await until(() => expect(text(bar(host))).toContain('You have unsaved changes from 5 minutes ago.'));
      click(byText(bar(host)!, 'button', 'Restore'));
      await until(() => expect(bar(host)).toBeNull());
      expect(text(host.querySelector('.ev-savebar'))).toContain('Unsaved changes');
      expect(text(heading(host))).toContain('Kept title');
      expect(lastToast()).toContain('Save to keep them');
      expect(requests(sent, 'PATCH', /order/)).toHaveLength(0);
    });

    it('offers Discard, which deletes the kept changes', async () => {
      const { host, sent } = start(orderRoutes([['GET', /\/api\/_unsaved\/order\//, entry(false)], ['DELETE', /\/api\/_unsaved\/order\/0000000000001$/, { status: 204, etag: '"draft2"', body: null }]], me(1)),
        `/app/order/${ORDER}`);
      await until(() => expect(bar(host)).not.toBeNull());
      click(byText(bar(host)!, 'button', 'Discard'));
      await until(() => expect(requests(sent, 'DELETE', /_unsaved\/order\/0000000000001$/)).toHaveLength(1));
      expect(bar(host)).toBeNull();
      expect(host.querySelector('.ev-savebar')).toBeNull();
    });

    it('when the record was saved since, lists each field both changed and keeps the chosen value', async () => {
      const { host } = start(orderRoutes([['GET', /\/api\/_unsaved\/order\//, entry(true, 'Older title')]], me(1)), `/app/order/${ORDER}`);
      await until(() => expect(text(bar(host))).toContain('This record was saved since.'));
      click(byText(bar(host)!, 'button', 'Restore'));
      await until(() => expect(dialogTitle()).toBe('This record was saved since you left it'));
      const conflict = document.querySelector('.ev-conflict[data-path="title"]')!;
      expect(text(conflict)).toContain('Kept title');
      expect(text(conflict)).toContain(recorded.detail.body.title);
      click(byText(conflict, 'button', 'Keep saved'));
      click(byText(document, '.modal button', 'Restore'));
      await until(() => expect(document.querySelector('.modal')).toBeNull());
      expect(host.querySelector('.ev-savebar')).toBeNull();
      expect(text(heading(host))).toContain(recorded.detail.body.title);
    });

    it('says so when the person can no longer change the record', async () => {
      const { host } = start(orderRoutes([['GET', /\/api\/_unsaved\/order\//, { status: 200, etag: null, body: { entry: null, dropped: 'record' } }]], me(1)), `/app/order/${ORDER}`);
      await until(() => expect(text(bar(host))).toContain('can no longer change this record'));
    });

    it('does not ask the server when the person has no kept changes', async () => {
      const { host, sent } = start(orderRoutes([], me(0)), `/app/order/${ORDER}`);
      await until(() => expect(heading(host)).not.toBeNull());
      expect(requests(sent, 'GET', /_unsaved/)).toHaveLength(0);
    });
  });

  describe('an unsaved new record stays in the browser', () => {
    const routes = (): Route[] => [...adminRoutes(), ['GET', /\/api\/_settings\/me$/, me()]];

    it('keeps the draft on leave, offers it on the next New, and clears it on Start fresh', async () => {
      const { host, sent, router } = start(routes(), '/app/customer/new', { storage: localStorage });
      await until(() => expect(text(host.querySelector('.doc-head h1'))).toBe('New customer'));
      typeInto(host.querySelector<HTMLInputElement>('.fld[data-field="title"] input')!, 'Acme Trading');
      await router.go('docs', {});
      await until(() => expect(location.pathname).toBe('/docs'));
      expect(lastToast()).toBe('Unsaved changes kept, restore when you return');
      expect(requests(sent, 'POST', /customer/)).toHaveLength(0);
      expect(requests(sent, 'PUT', /_unsaved/)).toHaveLength(0);
      const key = Object.keys(localStorage).find(item => item.startsWith('evlet.unsaved.') && !item.endsWith('_user'))!;
      expect(JSON.parse(localStorage.getItem(key)!).customer.changes.values).toEqual({ title: 'Acme Trading' });
      await router.go('create', { model: 'customer' });
      await until(() => expect(text(bar(host))).toContain('Restore your unfinished new customer from just now?'));
      click(byText(bar(host)!, 'button', 'Restore'));
      await until(() => expect(host.querySelector<HTMLInputElement>('.fld[data-field="title"] input')!.value).toBe('Acme Trading'));
      await router.go('docs', {});
      await router.go('create', { model: 'customer' });
      await until(() => expect(bar(host)).not.toBeNull());
      click(byText(bar(host)!, 'button', 'Start fresh'));
      expect(JSON.parse(localStorage.getItem(key) ?? '{}').customer).toBeUndefined();
    });

    it('without browser storage the edit stays in the tab and leaving asks', async () => {
      const { host, router } = start(routes(), '/app/customer/new', { storage: null });
      await until(() => expect(text(host.querySelector('.doc-head h1'))).toBe('New customer'));
      typeInto(host.querySelector<HTMLInputElement>('.fld[data-field="title"] input')!, 'Acme');
      void router.go('docs', {});
      await until(() => expect(dialogTitle()).toBe('Discard unsaved changes?'));
      expect(text(document.querySelector('.modal'))).toContain('does not allow keeping them');
    });
  });

  describe('the browser store', () => {
    const memory = (): Storage => {
      const items = new Map<string, string>();
      return { get length() { return items.size; }, clear: () => items.clear(), key: index => [...items.keys()][index] ?? null,
        getItem: key => items.get(key) ?? null, setItem: (key, value) => { items.set(key, value); }, removeItem: key => { items.delete(key); } };
    };

    it('keeps one entry per model, drops expired and extra ones, and refuses oversize drafts', () => {
      const storage = memory(), store = new LocalUnsaved('acme', 'sara', storage);
      expect(store.put('quote', { values: { title: 'One' } })).toBeNull();
      expect(store.put('quote', { values: { title: 'Two' } })).toBeNull();
      expect(store.get('quote')!.changes.values).toEqual({ title: 'Two' });
      for (const name of ['a', 'b', 'c']) store.put(name, { values: { title: name } }, { ...DEFAULT_LIMITS, browser_entries: 2 });
      expect(['a', 'b', 'c', 'quote'].filter(name => store.get(name))).toHaveLength(2);
      const old = JSON.parse(storage.getItem('evlet.unsaved.acme.sara')!);
      for (const entry of Object.values<any>(old)) entry.saved_at -= 8 * 86400;
      storage.setItem('evlet.unsaved.acme.sara', JSON.stringify(old));
      store.purge();
      expect(storage.getItem('evlet.unsaved.acme.sara')).toBeNull();
      expect(store.put('big', { values: { notes: 'x'.repeat(2048) } }, { ...DEFAULT_LIMITS, entry_kb: 1 })).toContain('larger than 1 KB');
    });

    it('clears on sign-out and when another person signs in on this browser', () => {
      const storage = memory();
      const sara = new LocalUnsaved('acme', 'sara', storage);
      sara.signedIn();
      sara.put('quote', { values: { title: 'Mine' } });
      new LocalUnsaved('acme', 'sara', storage).signedIn();
      expect(sara.get('quote')).not.toBeNull();
      new LocalUnsaved('acme', 'omar', storage).signedIn();
      expect(sara.get('quote')).toBeNull();
      sara.put('quote', { values: { title: 'Again' } });
      new LocalUnsaved('other', 'sara', storage).put('quote', { values: { title: 'Elsewhere' } });
      sara.clearInstance();
      expect(sara.get('quote')).toBeNull();
      expect(new LocalUnsaved('other', 'sara', storage).get('quote')).not.toBeNull();
    });

    it('works when storage throws', () => {
      const broken = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); }, removeItem: () => { throw new Error('blocked'); },
        key: () => null, length: 0, clear: () => {} } as unknown as Storage;
      const store = new LocalUnsaved('acme', 'sara', broken);
      expect(store.available).toBe(false);
      expect(store.get('quote')).toBeNull();
      expect(store.put('quote', { values: { title: 'x' } })).toContain('no room');
      expect(() => { store.signedIn(); store.clearInstance(); store.purge(); store.remove('quote'); }).not.toThrow();
    });

    it('says how long ago', () => {
      const now = 1_000_000;
      expect([10, 300, 7200, 86400, 3 * 86400].map(ago => relativeTime(new Date((now - ago) * 1000), now * 1000))).toEqual(['just now', '5 minutes ago', '2 hours ago', 'yesterday', '3 days ago']);
    });
  });

  describe('capturing and applying changes', () => {
    const appSchema = responses.schema.body as AppSchema;
    const stores: RecordStore[] = [];
    afterEach(() => stores.splice(0).forEach(store => store.dispose()));
    async function order() {
      const stub = server([
        ['GET', /\/api\/order\/0000000000001$/, 'detail'],
        ['GET', /\/api\/order\/0000000000001\/lines\/lines\?/, 'lines_page'],
        ['GET', /\/api\/customer\/0000000000001$/, { ...responses.customer, status: 200 }],
        ['GET', /\/api\/product\/0000000000001$/, { ...responses.product, status: 200 }],
      ]);
      const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema: appSchema, model: 'order' });
      stores.push(store);
      await store.open(id(1));
      await store.idle();
      return store;
    }

    it('captures changed, added and removed rows, and puts them back on a fresh copy', async () => {
      const store = await order();
      const lines = store.table('lines');
      const [first, second] = lines.rows.peek();
      store.field('title').set('Renamed');
      first.field('qty').set('9');
      lines.remove(second);
      lines.add({ qty: '1' });
      const changes = capture(store.root);
      expect(changes.values).toEqual({ title: 'Renamed' });
      expect(changes.base).toEqual({ title: responses.detail.body.title });
      expect(changes.children!.lines.changed).toEqual({ [first.id!]: { values: { qty: '9' }, base: { qty: responses.detail.body.children.lines[0].qty } } });
      expect(changes.children!.lines.removed).toEqual([second.id]);
      expect(changes.children!.lines.added).toHaveLength(1);
      const again = await order();
      expect(conflicts(again.root, changes)).toEqual([]);
      expect(apply(again.root, JSON.parse(JSON.stringify(changes)))).toBe(0);
      expect(again.field('title').value.peek()).toBe('Renamed');
      expect(again.table('lines').rows.peek().length).toBe(lines.rows.peek().length);
      expect(again.dirty.peek()).toBe(true);
      expect(isEmpty(capture((await order()).root))).toBe(true);
    });

    it('finds fields both sides changed, and skips the ones kept as saved', async () => {
      const store = await order();
      const changes = { values: { title: 'Mine', remark: 'Mine too' }, base: { title: 'Before', remark: store.field('remark').server.peek() } };
      const found = conflicts(store.root, changes);
      expect(found.map(item => [item.path, item.mine, item.saved])).toEqual([['title', 'Mine', responses.detail.body.title]]);
      apply(store.root, changes, new Set(['title']));
      expect(store.field('title').value.peek()).toBe(responses.detail.body.title);
      expect(store.field('remark').value.peek()).toBe('Mine too');
    });

    it('a new record keeps the fields the person set and every row', async () => {
      const stub = server([]);
      const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema: appSchema, model: 'order' });
      stores.push(store);
      await store.create();
      store.field('title').set('Draft');
      store.table('lines').add({ qty: '2' });
      const changes = captureNew(store.root);
      expect(changes.values).toEqual({ title: 'Draft' });
      expect(changes.children!.lines.added![0].values!.qty).toBe('2');
    });
  });

  describe('the personal setting', () => {
    it('Appearance has "Keep unsaved changes when I leave a record", on by default', async () => {
      const { host, sent } = start([...adminRoutes(), ['GET', /\/api\/_settings\/me$/, me()],
        ['PATCH', /\/api\/_settings\/me\/prefs$/, screen.settings_prefs]], '/settings/appearance');
      const toggle = () => host.querySelector<HTMLButtonElement>('[aria-label="Keep unsaved changes"]');
      await until(() => expect(toggle()).not.toBeNull());
      expect(toggle()!.getAttribute('aria-checked')).toBe('true');
      click(toggle());
      // Opening the page also remembers it as the last settings page.
      await until(() => expect(requests(sent, 'PATCH', /prefs$/).map(item => item.body)).toContainEqual({ keep_unsaved: false }));
    });
  });
});

describe('drafts edited at once', () => {
  // Recorded from the real compare-and-set routes (unsaved-cas-fixture.json).
  const recorded = cas;
  const stops: Array<() => void> = [];
  afterEach(() => { stops.splice(0).forEach(stop => stop()); vi.useRealTimers(); });
  const path = /\/api\/_unsaved\/customer\/0000000000001$/;
  const refused = (): Recorded => ({ status: 412, etag: null, body: { error: 'The kept draft changed' } });
  async function setup(existing = false) {
    let version = 0, durable = existing ? 'Other tab' : '', first: (() => void) | null = null, postpone = false;
    const commit = (request: Sent): Recorded => {
      if (request.headers['if-match'] !== `"draft${version}"`) return refused();
      durable = request.method === 'DELETE' ? '' : request.body.changes.values.title; version++;
      return { status: request.method === 'DELETE' ? 204 : 200, etag: `"draft${version}"`, body: request.method === 'DELETE' ? null : { saved_at: 1, size: 40, dropped: [] } };
    };
    const stub = server([
      ['GET', path, () => ({ status: 200, etag: `"draft${version}"`, body: { entry: durable ? { changes: { values: { title: durable } }, base_revision: '"record0"', saved_at: 1, size: 40, stale: false } : null, dropped: [] } })],
      ['PUT', path, request => postpone && !first ? new Promise(resolve => { first = () => resolve(commit(request)); }) : commit(request)],
      ['DELETE', path, commit],
    ]);
    const api = new AppClient({ fetch: stub.fetch }), ctx: any = { api, me: cell(null) };
    const store = new RecordStore({ api, schema: responses.schema.body as any, model: 'customer' });
    store.applyServer({ id: id(1), title: 'Original', rate: '1.00', credit_days: 30 }, '"record0"');
    await store.loadAll(); stops.push(() => store.dispose());
    return { api, ctx, store, sent: stub.sent, durable: () => durable, release: () => first!(), postpone: () => { postpone = true; }, replace: (title: string) => { durable = title; version++; } };
  }

  it('keeps the newest acknowledged draft when an aborted older write reaches the server last', async () => {
    vi.useFakeTimers();
    const test = await setup(); test.postpone();
    let keeper!: ReturnType<typeof keepWhenHidden>;
    stops.push(scope(() => { keeper = keepWhenHidden(test.ctx, test.store.meta as any, test.store, false, () => test.store.dirty.peek()); }));
    test.store.field('title').set('Older draft'); await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS + 5000);
    expect(keeper.state.peek().kind).toBe('failed');
    test.store.field('title').set('Newest draft'); await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS);
    expect(keeper.state.peek().kind).toBe('kept'); expect(test.durable()).toBe('Newest draft');
    test.release(); await vi.advanceTimersByTimeAsync(0);
    expect(test.durable()).toBe('Newest draft'); expect(keeper.state.peek().kind).toBe('kept');
    expect(test.sent.filter(request => request.method === 'GET')).toHaveLength(1);
    expect(test.sent.filter(request => request.method === 'PUT').map(request => request.headers['if-match'])).toEqual(['"draft0"', '"draft0"']);
  });

  it('retains the expected version after a lost response and never refreshes it to overwrite another copy', async () => {
    vi.useFakeTimers();
    const test = await setup(); test.postpone(); test.store.field('title').set('Earlier');
    const pending = keepChanges(test.ctx, test.store.meta as any, test.store, false);
    await vi.advanceTimersByTimeAsync(5000); expect(await pending).toContain('did not answer');
    test.release(); await vi.advanceTimersByTimeAsync(0); expect(test.durable()).toBe('Earlier');
    test.store.field('title').set('Still open');
    expect(await keepChanges(test.ctx, test.store.meta as any, test.store, false)).toContain('Another tab or an earlier request');
    expect(await keepChanges(test.ctx, test.store.meta as any, test.store, false)).toContain('Another tab or an earlier request');
    expect(test.durable()).toBe('Earlier'); expect(test.store.field('title').value.peek()).toBe('Still open');
    expect(test.sent.filter(request => request.method === 'GET')).toHaveLength(1);
  });

  it('requires acknowledging an existing kept draft before overwriting it', async () => {
    const test = await setup(true); test.store.field('title').set('My draft');
    expect(await keepChanges(test.ctx, test.store.meta as any, test.store, false)).toContain('Restore or discard');
    expect(test.sent.filter(request => request.method === 'PUT')).toHaveLength(0);
    acceptDraftVersion(test.store, '"draft0"');
    expect(await keepChanges(test.ctx, test.store.meta as any, test.store, false)).toBeNull();
    expect(test.durable()).toBe('My draft');
  });

  it('uses the returned version for late-save cleanup and preserves a newer copy', async () => {
    const test = await setup(); test.postpone(); test.store.field('title').set('Saved now');
    const pending = keepChanges(test.ctx, test.store.meta as any, test.store, false);
    await vi.waitFor(() => expect(test.sent.filter(request => request.method === 'PUT')).toHaveLength(1));
    test.store.applyServer({ id: id(1), title: 'Saved now', rate: '1.00', credit_days: 30 }, '"record1"'); await test.store.loadAll();
    test.release(); test.replace('Newer other-tab draft');
    expect(await pending).toBeNull(); expect(test.durable()).toBe('Newer other-tab draft');
    expect(test.sent.find(request => request.method === 'DELETE')?.headers['if-match']).toBe('"draft1"');
  });

  it('reads a new empty draft version after an intentional normal save', async () => {
    const test = await setup(); test.store.field('title').set('First');
    expect(await keepChanges(test.ctx, test.store.meta as any, test.store, false)).toBeNull();
    test.store.applyServer({ id: id(1), title: 'First', rate: '1.00', credit_days: 30 }, '"record1"'); await test.store.loadAll();
    test.replace(''); test.store.field('title').set('Next edit');
    expect(await keepChanges(test.ctx, test.store.meta as any, test.store, false)).toBeNull(); expect(test.durable()).toBe('Next edit');
    expect(test.sent.filter(request => request.method === 'GET')).toHaveLength(2);
  });

  // Headers and bodies recorded through the real SQLite/ASGI draft routes.
  it('uses the real draft version contract for reads, conditional writes and deletes', async () => {
    const stub = server([['GET', path, recorded.empty], ['PUT', path, recorded.kept], ['DELETE', path, recorded.deleted]]);
    const api = new AppClient({ fetch: stub.fetch });
    const empty = await api.unsaved('customer', id(1)); expect(empty).toEqual({ ...recorded.empty.body, etag: recorded.empty.etag });
    const kept = await api.keepUnsaved('customer', id(1), recorded.read_kept.body.entry.changes, recorded.read_kept.body.entry.base_revision, undefined, empty.etag!);
    expect(kept).toEqual({ ...recorded.kept.body, etag: recorded.kept.etag });
    expect(await api.discardUnsaved('customer', id(1), kept.etag!)).toBe(recorded.deleted.etag);
    expect(stub.sent[1].headers['if-match']).toBe(recorded.empty.etag);
    expect(stub.sent[2].headers['if-match']).toBe(recorded.kept.etag);
  });

  it('preserves unobserved kept drafts during record Save and sends only the acknowledged draft version', async () => {
    const detail = { ...responses.customer, status: 200, etag: '"record-saved"' };
    const stub = server([['PATCH', /\/api\/customer\/0000000000001$/, detail]]);
    const api = new AppClient({ fetch: stub.fetch });
    const store = new RecordStore({ api, schema: responses.schema.body as any, model: 'customer' });
    stops.push(() => store.dispose());
    store.applyServer(detail.body, '"record0"'); await store.loadAll();
    store.field('title').set('First save'); expect(await store.save()).toBe(true);
    expect(stub.sent[0].headers['x-evlet-draft-revision']).toBe('preserve');
    expect(stub.sent[0].headers['if-match']).toBe('"record0"');
    acceptDraftVersion(store, recorded.kept.etag);
    store.field('title').set('Second save'); expect(await store.save()).toBe(true);
    expect(stub.sent[1].headers['x-evlet-draft-revision']).toBe(recorded.kept.etag);
    expect(stub.sent[1].headers['if-match']).toBe('"record-saved"');
    await api.update('customer', id(1), { title: 'Legacy API caller' }, '"record-saved"');
    expect(stub.sent[2].headers['x-evlet-draft-revision']).toBeUndefined();
  });

  // The server's draft tokens (evlet/unsaved.py): one clock per account numbers copies and clearings;
  // an empty-state token stays valid until that same record is kept, saved or discarded.
  function accountDrafts() {
    let clock = 0;
    const entries = new Map<string, { version: number; title: string }>(), cleared = new Map<string, number>();
    const recordOf = (request: Sent) => /customer\/(\d+)$/.exec(request.url)![1];
    const token = (key: string) => entries.has(key) ? `"unsaved-${entries.get(key)!.version}"` : `"unsaved-empty-${clock}"`;
    const matches = (key: string, expected: string | undefined) => {
      const entry = entries.get(key);
      if (entry) return expected === `"unsaved-${entry.version}"`;
      const found = /^"unsaved-empty-(\d+)"$/.exec(expected ?? '');
      return Boolean(found) && Number(found![1]) >= (cleared.get(key) ?? 0) && Number(found![1]) <= clock;
    };
    const clear = (key: string) => { cleared.set(key, ++clock); entries.delete(key); };
    const stub = server([
      ['GET', /\/api\/_unsaved\/customer\/\d+$/, request => {
        const key = recordOf(request), entry = entries.get(key);
        return { status: 200, etag: token(key), body: { entry: entry ? { changes: { values: { title: entry.title } }, base_revision: '"record0"', saved_at: 1, size: 40, stale: false } : null, dropped: [] } };
      }],
      ['PUT', /\/api\/_unsaved\/customer\/\d+$/, request => {
        const key = recordOf(request);
        if (!matches(key, request.headers['if-match'])) return refused();
        entries.set(key, { version: ++clock, title: request.body.changes.values.title });
        return { status: 200, etag: token(key), body: { saved_at: 1, size: 40, dropped: [] } };
      }],
      ['DELETE', /\/api\/_unsaved\/customer\/\d+$/, request => {
        const key = recordOf(request);
        if (!matches(key, request.headers['if-match'])) return refused();
        clear(key);
        return { status: 204, etag: token(key), body: null };
      }],
      ['PATCH', /\/api\/customer\/\d+$/, request => {
        const key = recordOf(request), keep = entries.get(key);
        const remove = matches(key, request.headers['x-evlet-draft-revision']);
        clear(key);
        if (!remove && keep) entries.set(key, keep);
        return { status: 200, etag: `"record-${key}-saved"`, body: { id: id(Number(key)), title: request.body.title, rate: '1.00', credit_days: 30 } };
      }],
    ]);
    const api = new AppClient({ fetch: stub.fetch }), ctx: any = { api, me: cell(null) };
    const open = async (record: number) => {
      const store = new RecordStore({ api, schema: responses.schema.body as any, model: 'customer' });
      store.applyServer({ id: id(record), title: 'Original', rate: '1.00', credit_days: 30 }, '"record0"');
      await store.loadAll(); stops.push(() => store.dispose());
      return store;
    };
    return { ctx, api, open, sent: stub.sent, kept: (record: number) => entries.get(String(record).padStart(13, '0'))?.title };
  }

  it('keeps a draft with the empty version read at open after another tab kept and saved a different record', async () => {
    const drafts = accountDrafts();
    const first = await drafts.open(1), second = await drafts.open(2);
    // Tab A opens record 1 and accepts its empty draft version.
    acceptDraftVersion(first, (await drafts.api.unsaved('customer', id(1))).etag);
    // Tab B keeps, saves and keeps record 2 again, moving the account's clock.
    second.field('title').set('Other tab');
    expect(await keepChanges(drafts.ctx, second.meta as any, second, false)).toBeNull();
    expect(await second.save()).toBe(true);
    second.field('title').set('Other tab again');
    expect(await keepChanges(drafts.ctx, second.meta as any, second, false)).toBeNull();
    // Tab A's first keep of record 1 succeeds with the version it accepted.
    first.field('title').set('Tab A');
    expect(await keepChanges(drafts.ctx, first.meta as any, first, false)).toBeNull();
    expect(drafts.kept(1)).toBe('Tab A'); expect(drafts.kept(2)).toBe('Other tab again');
  });

  it('still pauses keeping when another tab kept the same record', async () => {
    const drafts = accountDrafts();
    const first = await drafts.open(1), other = await drafts.open(1);
    acceptDraftVersion(first, (await drafts.api.unsaved('customer', id(1))).etag);
    other.field('title').set('Other tab');
    expect(await keepChanges(drafts.ctx, other.meta as any, other, false)).toBeNull();
    first.field('title').set('Tab A');
    expect(await keepChanges(drafts.ctx, first.meta as any, first, false)).toContain('Another tab or an earlier request');
    expect(drafts.kept(1)).toBe('Other tab');
  });

  it('removes a copy kept while a Save was in flight once that Save finishes, also with the view closed', async () => {
    let finishKeep!: () => void, finishSave!: () => void;
    const durable: { title: string | null } = { title: null };
    const stub = server([
      ['GET', path, () => ({ status: 200, etag: '"unsaved-empty-0"', body: { entry: null, dropped: [] } })],
      ['PUT', path, request => new Promise(resolve => { finishKeep = () => { durable.title = request.body.changes.values.title; resolve({ status: 200, etag: '"unsaved-1"', body: { saved_at: 1, size: 40, dropped: [] } }); }; })],
      ['DELETE', path, request => { if (request.headers['if-match'] !== '"unsaved-1"') return refused(); durable.title = null; return { status: 204, etag: '"unsaved-empty-2"', body: null }; }],
      // The Save was sent before the keep was acknowledged, so it could not clear that copy.
      ['PATCH', /\/api\/customer\/0000000000001$/, () => new Promise(resolve => { finishSave = () => resolve({ status: 200, etag: '"record1"', body: { id: id(1), title: 'Saved', rate: '1.00', credit_days: 30 } }); })],
    ]);
    const api = new AppClient({ fetch: stub.fetch }), ctx: any = { api, me: cell(null) };
    const store = new RecordStore({ api, schema: responses.schema.body as any, model: 'customer' });
    store.applyServer({ id: id(1), title: 'Original', rate: '1.00', credit_days: 30 }, '"record0"');
    await store.loadAll(); stops.push(() => store.dispose());
    store.field('title').set('Saved');
    const keeping = keepChanges(ctx, store.meta as any, store, false);
    await vi.waitFor(() => expect(stub.sent.filter(request => request.method === 'PUT')).toHaveLength(1));
    const saving = store.save();
    await vi.waitFor(() => expect(stub.sent.filter(request => request.method === 'PATCH')).toHaveLength(1));
    finishKeep(); await vi.waitFor(() => expect(store.draftRevision).toBe('"unsaved-1"'));
    await flush();
    expect(durable.title).toBe('Saved'); expect(stub.sent.filter(request => request.method === 'DELETE')).toHaveLength(0);
    finishSave();
    expect(await saving).toBe(true); expect(await keeping).toBeNull();
    expect(durable.title).toBeNull();
    expect(stub.sent.find(request => request.method === 'DELETE')?.headers['if-match']).toBe('"unsaved-1"');
  });
});

describe('drafts that survive failures', () => {
  const draftApi = (methods: Record<string, unknown>) => ({ unsaved: vi.fn().mockResolvedValue({ entry: null, dropped: [], etag: '"draft0"' }), ...methods });
  const stops: Array<() => void> = [];
  afterEach(() => { stops.splice(0).forEach(stop => stop()); stopAll(); vi.useRealTimers(); });
  async function saved(api: any = {}) {
    const store = new RecordStore({ api, schema: responses.schema.body as any, model: 'customer' });
    store.applyServer({ id: id(1), title: 'Original', rate: '1.00', credit_days: 30 }, '"old"');
    await store.loadAll(); stops.push(() => store.dispose()); return store;
  }

  describe('visible bounded draft keeping', () => {
    it('deduplicates background and leave attempts and aborts a timed-out request', async () => {
      vi.useFakeTimers();
      const keepUnsaved = vi.fn(() => new Promise(() => {}));
      const store = await saved(); store.field('title').set('Waiting');
      const ctx: any = { api: draftApi({ keepUnsaved }), me: cell(null) };
      const first = keepChanges(ctx, store.meta as any, store, false), second = keepChanges(ctx, store.meta as any, store, false);
      await vi.advanceTimersByTimeAsync(0);
      expect(keepUnsaved).toHaveBeenCalledOnce();
      await vi.advanceTimersByTimeAsync(5000);
      expect(await first).toContain('did not answer in time'); expect(await second).toBe(await first);
      expect((keepUnsaved.mock.calls[0] as any[])[4].aborted).toBe(true);
    });

    it('removes a late kept copy when a normal Save already completed', async () => {
      let finish!: (value: any) => void;
      const keepUnsaved = vi.fn(() => new Promise(resolve => { finish = resolve; })), discardUnsaved = vi.fn().mockResolvedValue(undefined);
      const store = await saved(); store.field('title').set('Saved now');
      const keeping = keepChanges({ api: draftApi({ keepUnsaved, discardUnsaved }), me: cell(null) } as any, store.meta as any, store, false);
      await until(() => expect(keepUnsaved).toHaveBeenCalledOnce());
      store.applyServer({ id: id(1), title: 'Saved now', rate: '1.00', credit_days: 30 }, '"new"'); await store.loadAll();
      finish({ dropped: [], saved_at: 1, size: 1, etag: '"draft1"' }); await keeping;
      expect(discardUnsaved).toHaveBeenCalledExactlyOnceWith('customer', id(1), '"draft1"');
      expect(store.dirty.peek()).toBe(false);
    });

    it('debounces edits, serializes attempts and never calls a record save', async () => {
      vi.useFakeTimers();
      const pending: Array<(value: any) => void> = [];
      const keepUnsaved = vi.fn(() => new Promise(resolve => pending.push(resolve)));
      const store = await saved();
      const ctx: any = { api: draftApi({ keepUnsaved }), me: cell(null) };
      let keeper!: ReturnType<typeof keepWhenHidden>;
      stops.push(scope(() => { keeper = keepWhenHidden(ctx, store.meta as any, store, false, () => store.dirty.peek()); }));
      store.field('title').set('First');
      await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS - 1);
      expect(keepUnsaved).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);
      expect(keeper.state.peek().kind).toBe('keeping');
      store.field('title').set('Second');
      await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS);
      expect(keepUnsaved).toHaveBeenCalledTimes(1);
      pending[0]({ dropped: [], saved_at: 1, size: 1, etag: '"draft1"' });
      await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS);
      expect(keepUnsaved).toHaveBeenCalledTimes(2);
      expect(keepUnsaved.mock.calls[1].slice(0, 4)).toMatchObject(['customer', id(1), { values: { title: 'Second' } }, '"old"']);
      pending[1]({ dropped: [], saved_at: 2, size: 1, etag: '"draft2"' }); await vi.advanceTimersByTimeAsync(0);
      expect(keeper.state.peek().kind).toBe('kept');
      expect(store.dirty.peek()).toBe(true); expect(store.etag.peek()).toBe('"old"');
    });

    it('shows a failed background attempt and lets the person retry while the record stays unsaved', async () => {
      vi.useFakeTimers();
      const keepUnsaved = vi.fn().mockRejectedValueOnce(new ApiError('Connection lost', 0, 'network')).mockResolvedValue({ dropped: [], etag: '"draft1"' });
      const store = await saved();
      let keeper!: ReturnType<typeof keepWhenHidden>;
      stops.push(scope(() => { keeper = keepWhenHidden({ api: draftApi({ keepUnsaved }), me: cell(null) } as any, store.meta as any, store, false, () => store.dirty.peek()); }));
      store.field('title').set('Keep me'); await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS);
      expect(keeper.state.peek()).toMatchObject({ kind: 'failed' });
      expect(keeper.state.peek().text).toContain('Connection lost');
      await keeper.retry();
      expect(keeper.state.peek().kind).toBe('kept'); expect(store.field('title').value.peek()).toBe('Keep me');
    });

    it('does not claim the last copy includes text still being edited and respects disabled keeping', async () => {
      vi.useFakeTimers();
      const keepUnsaved = vi.fn().mockResolvedValue({ dropped: [], etag: '"draft1"' }), me = cell<any>(null);
      const store = await saved();
      const frame = document.createElement('div'); frame.innerHTML = '<div class="fld"><textarea></textarea></div>';
      let keeper!: ReturnType<typeof keepWhenHidden>;
      stops.push(scope(() => { keeper = keepWhenHidden({ api: draftApi({ keepUnsaved }), me } as any, store.meta as any, store, false, () => store.dirty.peek()); keeper.watch(frame); }));
      store.field('title').set('Committed'); await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS);
      frame.querySelector('textarea')!.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS);
      expect(keeper.state.peek().text).toContain('Latest text is not kept');
      expect(keepUnsaved).toHaveBeenCalledTimes(1);
      me.set({ prefs: { keep_unsaved: false }, unsaved: { enabled: false } });
      store.field('title').set('Stay in this tab'); await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS);
      expect(keepUnsaved).toHaveBeenCalledTimes(1);
      expect(keeper.state.peek().kind).toBe('idle');
    });
    it('keeps a committed field when the tab is hidden while another field is being typed in', async () => {
      vi.useFakeTimers();
      const keepUnsaved = vi.fn().mockResolvedValue({ dropped: [], etag: '"draft1"' });
      const store = await saved();
      const frame = document.createElement('div'); frame.innerHTML = '<div class="fld"><textarea></textarea></div>';
      let keeper!: ReturnType<typeof keepWhenHidden>;
      stops.push(scope(() => { keeper = keepWhenHidden({ api: draftApi({ keepUnsaved }), me: cell(null) } as any, store.meta as any, store, false, () => store.dirty.peek()); keeper.watch(frame); }));
      store.field('title').set('Committed A');
      frame.querySelector('textarea')!.dispatchEvent(new Event('input', { bubbles: true }));
      const visibility = Object.getOwnPropertyDescriptor(document, 'visibilityState');
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      try {
        document.dispatchEvent(new Event('visibilitychange'));
        await vi.advanceTimersByTimeAsync(0);
      } finally {
        if (visibility) Object.defineProperty(document, 'visibilityState', visibility); else delete (document as any).visibilityState;
      }
      expect(keepUnsaved).toHaveBeenCalledOnce();
      expect((keepUnsaved.mock.calls[0] as any[])[2]).toMatchObject({ values: { title: 'Committed A' } });
      expect(keeper.state.peek()).toMatchObject({ kind: 'pending', text: expect.stringContaining('Latest text is not kept') });
    });

    it('does not mark one invalid field kept when another field commits', async () => {
      vi.useFakeTimers();
      const keepUnsaved = vi.fn().mockResolvedValue({ dropped: [], etag: '"draft1"' });
      const store = await saved();
      const frame = document.createElement('div'); frame.innerHTML = '<div class="fld"><input aria-invalid="true"><textarea></textarea></div>';
      const first = frame.querySelector('input')!, second = frame.querySelector('textarea')!;
      let keeper!: ReturnType<typeof keepWhenHidden>;
      stops.push(scope(() => { keeper = keepWhenHidden({ api: draftApi({ keepUnsaved }), me: cell(null) } as any, store.meta as any, store, false, () => store.dirty.peek()); keeper.watch(frame); }));
      first.value = 'invalid still visible'; first.dispatchEvent(new Event('input', { bubbles: true })); first.dispatchEvent(new Event('change', { bubbles: true }));
      second.dispatchEvent(new Event('input', { bubbles: true })); store.field('title').set('Other field committed'); second.dispatchEvent(new Event('change', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS);
      // The committed field is kept; the status still says the invalid text is not.
      expect(keepUnsaved).toHaveBeenCalledOnce();
      expect((keepUnsaved.mock.calls[0] as any[])[2]).toMatchObject({ values: { title: 'Other field committed' } });
      expect(keeper.state.peek()).toMatchObject({ kind: 'pending', text: expect.stringContaining('Latest text is not kept') });
      first.removeAttribute('aria-invalid'); store.field('rate').set('2.00'); first.dispatchEvent(new Event('change', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(KEEP_PAUSE_MS);
      expect(keeper.state.peek().kind).toBe('kept'); expect(keepUnsaved).toHaveBeenCalledTimes(2);
    });

  });

  describe('reviewing a concurrent change', () => {
    const latest = { status: 200, etag: '"new"', body: { id: id(1), title: 'Saved elsewhere', rate: '2.00', credit_days: 45 } };
    async function edited(reply: any = latest) {
      const stub = server([['GET', /\/api\/customer\/0000000000001$/, reply]]);
      const store = await saved(createClient({ fetch: stub.fetch }));
      store.field('title').set('My draft'); store.conflict.set(new ApiError('Changed', 412, 'conflict'));
      return { store, sent: stub.sent };
    }

    it('shows both values and leaves the original draft and revision intact on Cancel', async () => {
      const { store, sent } = await edited(); reviewConflict(store);
      await until(() => expect(document.querySelector('.ev-conflict')).not.toBeNull());
      expect(text(document.querySelector('.ev-conflict'))).toContain('My draft');
      expect(text(document.querySelector('.ev-conflict'))).toContain('Saved elsewhere');
      click(byText(document, '.modal button', 'Cancel'));
      expect(store.field('title').value.peek()).toBe('My draft'); expect(store.etag.peek()).toBe('"old"');
      expect(sent.every(request => request.method === 'GET')).toBe(true);
    });

    it.each(['Keep yours', 'Keep saved'])('applies the chosen comparison as an unsaved draft (%s)', async choice => {
      const { store, sent } = await edited(); reviewConflict(store);
      await until(() => expect(document.querySelector('.ev-conflict')).not.toBeNull());
      click(byText(document, '.ev-conflict button', choice));
      click(byText(document, '.modal button', 'Apply comparison'));
      await until(() => expect(document.querySelector('.modal')).toBeNull());
      expect(store.field('title').value.peek()).toBe(choice === 'Keep yours' ? 'My draft' : 'Saved elsewhere');
      expect(store.field('rate').value.peek()).toBe('2.00'); expect(store.etag.peek()).toBe('"new"');
      expect(store.dirty.peek()).toBe(choice === 'Keep yours');
      expect(sent.every(request => request.method === 'GET')).toBe(true);
    });

    it('keeps the draft intact when the latest record cannot be read', async () => {
      const { store } = await edited({ status: 503, etag: null, body: { error: 'Unavailable' } }); reviewConflict(store);
      await until(() => expect(text(document.querySelector('[role="alert"]'))).toContain('could not be read'));
      expect(store.field('title').value.peek()).toBe('My draft'); expect(store.etag.peek()).toBe('"old"');
      expect((byText(document, '.modal button', 'Apply comparison') as HTMLButtonElement).disabled).toBe(true);
    });

    it('does not silently merge a row deletion over another person’s saved row', async () => {
      const stub = server([
        ['GET', /\/api\/order\/0000000000001$/, responses.detail],
        ['GET', /\/lines\/lines\?/, responses.lines_page],
        ['GET', /\/api\/customer\/0000000000001$/, { ...responses.customer, status: 200 }],
        ['GET', /\/api\/product\/0000000000001$/, { ...responses.product, status: 200 }],
      ]);
      const store = new RecordStore({ api: createClient({ fetch: stub.fetch }), schema: responses.schema.body as any, model: 'order' });
      stops.push(() => store.dispose());
      await store.open(id(1));
      const table = store.table('lines'); table.remove(table.rows.peek()[0]);
      const revision = store.etag.peek();
      reviewConflict(store);
      await until(() => expect(text(document.querySelector('[role="alert"]'))).toContain('row additions, deletions'));
      expect((byText(document, '.modal button', 'Apply comparison') as HTMLButtonElement).disabled).toBe(true);
      expect(table.rows.peek()).toHaveLength(119); expect(store.etag.peek()).toBe(revision);
      click(byText(document, '.modal button', 'Discard my changes and reload'));
      const confirm = [...document.querySelectorAll('.modal')].at(-1)!;
      expect(text(confirm)).toContain('Discard this draft?');
      click(byText(confirm, 'button', 'Cancel'));
      expect(table.rows.peek()).toHaveLength(119); expect(store.dirty.peek()).toBe(true);
    });
  });
});

describe('restoring a record', () => {
  afterEach(cleanup);

  it('brings back a removed saved row with its id and nested rows, and nothing is left to save', async () => {
    const { store } = backend();
    await store.open(id(1));
    const lines = store.table('lines'), first = lines.rows.peek()[0];
    lines.remove(first);
    expect(buildChanges(store.root)).toEqual({ children: { lines: { delete: [id(1)] } } });
    await store.idle();
    expect(store.field('total').value.peek()).toBe('297.50');
    lines.restore(first, 0);
    expect(lines.rows.peek()[0]).toBe(first);
    expect(first.table('parts').rows.peek()).toHaveLength(2);
    await store.idle();
    expect(store.field('total').value.peek()).toBe('300.00');
    expect(buildChanges(store.root)).toEqual({});
    expect(store.dirty.peek()).toBe(false);
  });

  it('brings back a removed new row, and refuses rows it did not remove', async () => {
    const { store } = backend();
    await store.open(id(1));
    const lines = store.table('lines');
    const row = lines.add({ qty: '2', rate: '10.00' });
    await store.idle();
    expect(store.field('total').value.peek()).toBe('320.00');
    lines.remove(row);
    await store.idle();
    expect(store.field('total').value.peek()).toBe('300.00');
    lines.restore(row, 120);
    expect(lines.rows.peek()[120]).toBe(row);
    await store.idle();
    expect(store.field('total').value.peek()).toBe('320.00');
    row.field('qty').set('3');
    await store.idle();
    expect(store.field('total').value.peek()).toBe('330.00');
    expect(() => lines.restore(lines.rows.peek()[0], 0)).toThrow('Only a row removed');
  });

  it('adds a row with rows of rows as new rows that take part in the totals', async () => {
    const { store } = backend();
    await store.open(id(1));
    const lines = store.table('lines');
    const row = lines.add({ qty: '1', rate: '5.00', children: { parts: [{ hours: '1.5' }, { hours: '2' }] } });
    expect(row.table('parts').rows.peek().map(part => [part.isNew, part.field('hours').value.peek()])).toEqual([[true, '1.5'], [true, '2']]);
    await store.idle();
    expect(store.field('total').value.peek()).toBe('305.00');
    row.field('qty').set('2');
    await store.idle();
    expect(store.field('total').value.peek()).toBe('310.00');
    const created = (buildChanges(store.root) as any).children.lines.create[0];
    expect(created.children.parts).toHaveLength(2);
  });
});

describe('copying a draft out', () => {
  const original = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  afterEach(() => {
    stopAll();
    if (original) Object.defineProperty(navigator, 'clipboard', original);
    else Reflect.deleteProperty(navigator, 'clipboard');
  });
  const clipboard = (value: unknown) => Object.defineProperty(navigator, 'clipboard', { value, configurable: true });
  it.each([false, true])('offers the exact selected draft when automatic copying is unavailable (denied=%s)', async denied => {
    clipboard(denied ? { writeText: async () => { throw new Error('Denied'); } } : undefined);
    const draft = '{"notes":"Keep <all> my edits", "rows":[1,2]}';
    await copyText(draft, 'your changes');
    const field = document.querySelector<HTMLTextAreaElement>('[role="dialog"] textarea')!;
    await until(() => expect(document.activeElement).toBe(field));
    expect(field.value).toBe(draft); expect(field.readOnly).toBe(true);
    expect(field.selectionStart).toBe(0); expect(field.selectionEnd).toBe(draft.length);
    expect(lastToast()).not.toContain('Copied');
  });
  it('reports successful copying only after the browser accepts the text', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined); clipboard({ writeText });
    await copyText('Exact record ID', 'the record ID');
    expect(writeText).toHaveBeenCalledWith('Exact record ID');
    expect(lastToast()).toBe('Copied the record ID');
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  });
});
