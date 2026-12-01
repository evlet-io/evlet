// Creating records: required fields checked first, one create per click, the life of a new record, recovery
// choices after a failed create, keyboard create and remembered values.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createClient } from '../api';
import { cell, scope } from '../reactive';
import { RecordStore } from '../model/record';
import { canonicalCreate, CREATE_RETRY_MS, prepareCreate } from '../model/create-attempt';
import { apply } from '../model/unsaved';
import { DEFAULT_LIMITS, keepChanges, keepCreateAttempts, LocalUnsaved, instanceKey } from '../app/unsaved';
import { UnsavedBar } from '../app/unsaved-bar';
import { byText, click, stopAll, lastToast, recorded, screen, start, typeInto, until, requests, type Route, adminRoutes, text, press } from './screens-helpers';
import { copy, id, responses, type Recorded } from './server';
import { setRegion } from '../model/format';
import { cleanup } from './ui-helpers';
import { flush } from './app-helpers';

describe('one create per request', () => {
  const stops: Array<() => void> = [];
  afterEach(() => { stops.splice(0).forEach(stop => stop()); stopAll(); localStorage.clear(); vi.restoreAllMocks(); });
  const user = { id: 7, username: 'editor', role: 'editor' };

  function fixture(options: { storage?: Storage | null; keep?: boolean; model?: string; schema?: any; user?: typeof user; apiBase?: string } = {}) {
    const sent: Array<{ key: string; body: any; init: RequestInit }> = [];
    const records = new Map<string, any>(), bodies = new Map<string, string>();
    let lose = true, status = 201, pending: (() => Promise<void>) | null = null;
    const fetcher = vi.fn(async (_url: RequestInfo | URL, init: RequestInit = {}) => {
      const headers = new Headers(init.headers), key = headers.get('Idempotency-Key')!;
      const body = JSON.parse(String(init.body));
      sent.push({ key, body, init });
      if (pending) await pending();
      if (records.has(key) && bodies.get(key) !== init.body)
        return new Response(JSON.stringify({ error: 'This Idempotency-Key was already used with different values' }), { status: 409 });
      if (status === 422) return new Response(JSON.stringify({ error: 'Invalid title', fields: { title: 'Change it' } }), { status });
      if (!records.has(key)) { records.set(key, { ...body, id: id(records.size + 1) }); bodies.set(key, String(init.body)); }
      if (lose) { lose = false; throw new TypeError('response lost after commit'); }
      return new Response(JSON.stringify(records.get(key)), { status: 201, headers: { etag: '"saved"' } });
    });
    const api = createClient({ fetch: fetcher as typeof fetch, base: options.apiBase });
    api.csrf = 'csrf-test';
    const schema = options.schema ?? copy(responses.schema.body);
    const model = options.model ?? 'customer';
    const store = new RecordStore({ api, schema, model, user: options.user ?? user });
    stops.push(() => store.dispose());
    const unsaved = new LocalUnsaved('receipt-test', (options.user ?? user).username, options.storage === undefined ? localStorage : options.storage);
    const ctx: any = { api, unsaved, me: cell({ prefs: { keep_unsaved: options.keep ?? true }, unsaved: { enabled: true, count: 0, limits: DEFAULT_LIMITS } }) };
    keepCreateAttempts(ctx, store.meta as any, store);
    return { store, api, ctx, sent, records, fetcher, next: (values: { lose?: boolean; status?: number; pending?: (() => Promise<void>) | null }) => {
      if (values.lose !== undefined) lose = values.lose;
      if (values.status !== undefined) status = values.status;
      if ('pending' in values) pending = values.pending!;
    } };
  }

  it('persists before sending, never automatically retries, and recovers one committed record after a lost response', async () => {
    const f = fixture();
    await f.store.create({ title: 'One record', credit_days: 30 });
    f.next({ pending: async () => {
      expect(f.ctx.unsaved.get('customer').createAttempt.key).toBe(f.sent.at(-1)!.key);
    } });
    expect(await f.store.save()).toBe(false);
    expect(f.sent).toHaveLength(1); expect(f.records.size).toBe(1);
    expect(await f.store.save()).toBe(true);
    expect(f.sent).toHaveLength(2); expect(f.sent[1].key).toBe(f.sent[0].key);
    expect(f.sent[1].body).toEqual(f.sent[0].body); expect(f.records.size).toBe(1);
    expect(f.sent[0].init.credentials).toBe('same-origin');
    expect(new Headers(f.sent[0].init.headers).get('X-CSRF-Token')).toBe('csrf-test');
    expect(f.store.lastSavedId).toBe(id(1));
  });

  it('restores an attempted browser draft through the actual Restore button with defaults/prefills and its original key', async () => {
    const f = fixture();
    await f.store.create({ title: 'Initial prefill', credit_days: 30 });
    expect(await f.store.save()).toBe(false);
    const old = f.sent[0]; f.store.dispose();
    const restored = new RecordStore({ api: f.api, schema: copy(responses.schema.body), model: 'customer', user });
    stops.push(() => restored.dispose());
    await restored.create({ credit_days: 90 });
    keepCreateAttempts(f.ctx, restored.meta as any, restored);
    let bar!: Node;
    stops.push(scope(() => { bar = UnsavedBar(f.ctx, restored.meta as any, restored, { isNew: true }); }));
    document.body.append(bar);
    click(byText(document, 'button', 'Restore'));
    expect(restored.field('title').value.peek()).toBe('Initial prefill');
    expect(restored.field('credit_days').value.peek()).toBe(30);
    expect(await restored.save()).toBe(true);
    expect(f.sent[1].key).toBe(old.key); expect(f.sent[1].body).toEqual(old.body);
    expect(f.records.size).toBe(1);
  });

  it('after a lost create and a 409 for edited values, sends the first body again, opens that record and keeps the edits as a draft', async () => {
    const f = fixture(); await f.store.create({ title: 'Sent', credit_days: 30 });
    expect(await f.store.save()).toBe(false);
    const attempt = f.store.createAttempt!;
    expect(attempt.original).toBeUndefined();
    f.store.field('title').set('Changed');
    expect(await f.store.save()).toBe(true);
    // The edited retry got 409 under the same key; the original body then replayed the committed record.
    expect(f.sent).toHaveLength(3);
    expect(f.sent.map(item => item.key)).toEqual([attempt.key, attempt.key, attempt.key]);
    expect(f.sent[1].body.title).toBe('Changed');
    expect(f.sent[2].body).toEqual(f.sent[0].body);
    expect(f.records.size).toBe(1);
    expect(f.store.lastSavedId).toBe(id(1)); expect(f.store.lastCreatedKey).toBe(attempt.key);
    expect(f.store.field('title').value.peek()).toBe('Sent');
    expect(f.store.createReplayed).toContain('Your later edits were not applied. They are kept as a draft of a new record');
    expect(f.store.formError.peek()).toBeNull();
    // The receipt is gone; the edited values are this browser's ordinary new-record draft.
    const kept = f.ctx.unsaved.get('customer');
    expect(kept.createAttempt).toBeUndefined();
    expect(kept.changes.values.title).toBe('Changed');
    expect(f.ctx.unsaved.hasAttempt('customer', attempt.key)).toBe(false);
  });

  it('keeps the original body in the receipt across later edits, and it survives a reload', async () => {
    const f = fixture(); await f.store.create({ title: 'Sent' });
    expect(await f.store.save()).toBe(false);
    const first = f.store.createAttempt!;
    for (const title of ['Second', 'Third']) {
      f.store.field('title').set(title);
      // A second lost answer: the server never saw these values commit, the key stays uncertain.
      f.records.clear();
      f.next({ lose: true });
      await f.store.save();
    }
    expect(f.store.createAttempt!.original).toBe(first.body);
    expect(JSON.parse(f.store.createAttempt!.body).title).toBe('Third');
    expect(f.ctx.unsaved.get('customer').createAttempt.original).toBe(first.body);
    expect(prepareCreate({ title: 'Fourth' }, f.store.createAttempt, user.id, f.store.createAttempt!.endpoint).original).toBe(first.body);
  });

  it('reports the earlier create as before when the first body also gets 409', async () => {
    const f = fixture(); await f.store.create({ title: 'Sent' });
    expect(await f.store.save()).toBe(false);
    // Another body sent under the key committed (here: a receipt whose first body differs from it).
    f.store.createAttempt = { ...f.store.createAttempt!, original: canonicalCreate({ title: 'Never committed' }) };
    f.store.field('title').set('Changed');
    expect(await f.store.save()).toBe(false);
    expect(f.store.formError.peek()).toContain('already created this record');
    expect(f.store.createReplayed).toBeNull();
    expect(f.records.size).toBe(1);
    expect(f.ctx.unsaved.get('customer').createAttempt.key).toBe(f.sent[0].key);
  });

  it('refuses expiry and account/server changes instead of allocating a fresh key', async () => {
    const f = fixture(); await f.store.create({ title: 'Sent' }); await f.store.save();
    const attempt = f.store.createAttempt!;
    vi.spyOn(Date, 'now').mockReturnValue(attempt.startedAt + CREATE_RETRY_MS);
    expect(await f.store.save()).toBe(false); expect(f.store.formError.peek()).toContain('retry period');
    expect(f.sent).toHaveLength(1); expect(f.store.createAttempt!.key).toBe(attempt.key);
    vi.restoreAllMocks();
    for (const values of [{ user: { ...user, id: 8 } }, { apiBase: 'https://different.example' }]) {
      const other = fixture(values); await other.store.create({ title: 'Sent' }); other.store.createAttempt = attempt;
      expect(await other.store.save()).toBe(false); expect(other.store.formError.peek()).toContain('another account or server');
      expect(other.sent).toHaveLength(0);
    }
  });

  it('releases a definitive first422 but never uses a retry422 to erase an earlier uncertain outcome', async () => {
    const f = fixture(); f.next({ status: 422 }); await f.store.create({ title: 'Bad' });
    expect(await f.store.save()).toBe(false); expect(f.store.createAttempt).toBeNull();
    expect(f.ctx.unsaved.get('customer').createAttempt).toBeUndefined();
    f.store.field('title').set('Good'); f.next({ status: 201, lose: true });
    expect(await f.store.save()).toBe(false); expect(f.sent[1].key).not.toBe(f.sent[0].key);
    const uncertain = f.store.createAttempt;
    f.next({ status: 422 }); expect(await f.store.save()).toBe(false);
    expect(f.store.createAttempt).toBe(uncertain);
  });

  it('lets a retry refused as invalid be corrected and created once, keeping the typed values', async () => {
    const f = fixture(); await f.store.create({ title: 'Bad', credit_days: 45 });
    // The first request never reached the server; its retry is refused as invalid.
    f.next({ pending: async () => { if (f.sent.length === 1) { f.next({ pending: null }); throw new TypeError('lost before the server'); } } });
    f.next({ lose: false });
    expect(await f.store.save()).toBe(false); expect(f.records.size).toBe(0);
    const attempt = f.store.createAttempt!;
    f.next({ status: 422 }); expect(await f.store.save()).toBe(false);
    expect(f.store.field('title').error.peek()).toBe('Change it');
    f.store.field('title').set('Good'); f.next({ status: 201 });
    expect(await f.store.save()).toBe(true);
    expect(f.records.size).toBe(1); expect(f.sent).toHaveLength(3);
    expect(f.sent.map(item => item.key)).toEqual([attempt.key, attempt.key, attempt.key]);
    expect(f.sent[2].body).toMatchObject({ title: 'Good', credit_days: 45 });
    expect(f.store.lastCreatedKey).toBe(attempt.key);
  });

  it('preserves client row keys in a restored attempted draft, including nested rows', async () => {
    const schema = copy(responses.schema.body);
    schema.models.find((model: any) => model.name === 'order').calculation = null;
    const f = fixture({ model: 'order', schema });
    await f.store.create({ title: 'Rows', children: { lines: [{ _key: 'line-a', qty: '1', rate: '2', children: { parts: [{ _key: 'part-a', hours: '3' }] } }] } });
    await f.store.save();
    const kept = f.ctx.unsaved.get('order');
    const restored = new RecordStore({ api: f.api, schema, model: 'order', user });
    stops.push(() => restored.dispose()); await restored.create();
    restored.createAttempt = kept.createAttempt; apply(restored.root, kept.changes);
    expect(restored.table('lines').rows.peek()[0].key).toBe('line-a');
    expect(restored.table('lines').rows.peek()[0].table('parts').rows.peek()[0].key).toBe('part-a');
    // Refuse at the server so this test can inspect the outgoing restored row keys without
    // substituting a fake child-id mapping for the real server's response contract.
    f.next({ status: 422 }); await restored.save();
    expect(f.sent).toHaveLength(2); expect(f.sent[1].key).toBe(f.sent[0].key); expect(f.sent[1].body).toEqual(f.sent[0].body);
  });

  it.each([{ storage: null }, { keep: false }])('permits current-tab retries when browser keeping is unavailable or off: %j', async options => {
    const f = fixture(options); await f.store.create({ title: 'Private current tab' });
    expect(await f.store.save()).toBe(false);
    expect(f.store.createNotice.peek()).toContain('Keep this tab open');
    expect(localStorage.getItem('evlet.unsaved.receipt-test.editor')).toBeNull();
    expect(await f.store.save()).toBe(true); expect(f.sent[1].key).toBe(f.sent[0].key);
  });

  it('does not send or discard an older kept copy when its receipt cannot be kept', async () => {
    const f = fixture(); f.ctx.unsaved.put('customer', { values: { title: 'Older copy' } });
    expect(f.ctx.unsaved.get('customer')).not.toBeNull();
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked'); });
    const remove = vi.spyOn(Storage.prototype, 'removeItem');
    await f.store.create({ title: 'New values' });
    expect(await f.store.save()).toBe(false); expect(f.sent).toHaveLength(0);
    expect(f.store.formError.peek()).toContain('earlier draft is unchanged'); expect(f.store.createAttempt).toBeNull();
    expect(remove).not.toHaveBeenCalled();
    expect(f.ctx.unsaved.get('customer').changes.values.title).toBe('Older copy');
  });

  it('leaves an older kept draft intact when keeping is switched off, requiring explicit Start fresh', async () => {
    const f = fixture({ keep: false });
    f.ctx.unsaved.put('customer', { values: { title: 'Earlier work' } });
    await f.store.create({ title: 'New work' });
    expect(await f.store.save()).toBe(false); expect(f.sent).toHaveLength(0);
    expect(f.store.formError.peek()).toContain('Restore it or choose Start fresh');
    expect(f.ctx.unsaved.get('customer').changes.values.title).toBe('Earlier work');
    expect(f.ctx.unsaved.remove('customer')).toBe(true); // explicit Start fresh
    expect(await f.store.save()).toBe(false); expect(f.sent).toHaveLength(1); // response intentionally lost
    expect(f.store.createNotice.peek()).toContain('Keep this tab open');
  });

  it('does not overwrite a different pending create receipt with a new request key', async () => {
    const original = fixture(); await original.store.create({ title: 'Original' }); await original.store.save();
    const other = fixture(); await other.store.create({ title: 'Another view' });
    expect(await other.store.save()).toBe(false); expect(other.sent).toHaveLength(0);
    expect(other.store.formError.peek()).toContain('another create awaiting confirmation');
    expect(other.ctx.unsaved.get('customer').createAttempt.key).toBe(original.store.createAttempt!.key);
  });

  it('protects a pending receipt from ordinary background keeping and from a different supplied key', async () => {
    const original = fixture(); await original.store.create({ title: 'Awaiting confirmation' }); await original.store.save();
    const kept = original.ctx.unsaved.get('customer');
    const other = fixture(); await other.store.create(); other.store.field('title').set('Other draft');
    expect(await keepChanges(other.ctx, other.store.meta as any, other.store, true)).toContain('create awaiting confirmation');
    const different = prepareCreate({ title: 'Other draft' }, null, user.id, kept.createAttempt.endpoint);
    expect(other.ctx.unsaved.put('customer', { values: { title: 'Other draft' } }, DEFAULT_LIMITS, different)).toContain('create awaiting confirmation');
    expect(other.ctx.unsaved.get('customer')).toEqual(kept);
    expect(other.ctx.unsaved.remove('customer', null)).toBe(false); // a stale ordinary-draft view cannot discard this receipt
    expect(other.ctx.unsaved.get('customer')).toEqual(kept);
    expect(other.ctx.unsaved.remove('customer')).toBe(true); // explicit Start fresh remains available
    expect(await keepChanges(other.ctx, other.store.meta as any, other.store, true)).toBeNull();
    expect(other.ctx.unsaved.get('customer').changes.values.title).toBe('Other draft');
    expect(other.ctx.unsaved.remove('customer', null)).toBe(true);
    expect(other.ctx.unsaved.get('customer')).toBeNull();
  });

  it('protects pending receipts from cap eviction while retaining the configured whole-draft expiry', async () => {
    const f = fixture(); const limits = { ...DEFAULT_LIMITS, browser_entries: 1, browser_days: 7 };
    f.ctx.me.set({ prefs: { keep_unsaved: true }, unsaved: { enabled: true, count: 0, limits } });
    await f.store.create({ title: 'Uncertain' }); await f.store.save();
    const kept = f.ctx.unsaved.get('customer', limits);
    expect(f.ctx.unsaved.put('order', { values: { title: 'Another model' } }, limits)).toContain('draft limit');
    expect(f.ctx.unsaved.get('customer', limits)).toEqual(kept);
    expect(f.ctx.unsaved.get('order', limits)).toBeNull();
    const clock = vi.spyOn(Date, 'now').mockReturnValue(kept.createAttempt.startedAt + 2 * 86400000);
    f.ctx.unsaved.purge(limits);
    expect(f.ctx.unsaved.get('customer', limits)).toEqual(kept);
    expect(await f.store.save()).toBe(false); expect(f.store.formError.peek()).toContain('safe retry period');
    expect(f.sent).toHaveLength(1);
    clock.mockReturnValue(kept.createAttempt.startedAt + 8 * 86400000);
    f.ctx.unsaved.purge(limits);
    expect(f.ctx.unsaved.get('customer', limits)).toBeNull();
    expect(localStorage.getItem('evlet.unsaved.receipt-test.editor')).toBeNull();
  });

  it('preserves old receipts when the browser entry limit is lowered while refusing further growth', () => {
    const local = new LocalUnsaved('limit', 'editor'), limits = { ...DEFAULT_LIMITS, browser_entries: 2 };
    for (const model of ['customer', 'order']) {
      const body = { title: model }, attempt = prepareCreate(body, null, user.id, `/api/${model}`);
      expect(local.put(model, { values: body }, limits, attempt)).toBeNull();
    }
    const reduced = { ...limits, browser_entries: 1 };
    local.purge(reduced);
    expect(local.get('customer', reduced)?.createAttempt).toBeTruthy();
    expect(local.get('order', reduced)?.createAttempt).toBeTruthy();
    expect(local.put('product', { values: { title: 'New' } }, reduced, prepareCreate({ title: 'New' }, null, user.id, '/api/product'))).toContain('draft limit');
    expect(Object.keys(JSON.parse(localStorage.getItem('evlet.unsaved.limit.editor')!))).toHaveLength(2);
  });

  it('recovers both receipts after two tabs interleave writes to the shared ordinary-draft map', () => {
    const a = new LocalUnsaved('race', 'editor', localStorage, user.id), b = new LocalUnsaved('race', 'editor', localStorage, user.id);
    const first = prepareCreate({ title: 'A' }, null, user.id, '/api/customer'), second = prepareCreate({ title: 'B' }, null, user.id, '/api/order');
    const read = Storage.prototype.getItem; let interleave = true;
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(function(this: Storage, key: string) {
      const value = read.call(this, key);
      if (key === 'evlet.unsaved.race.editor' && interleave) {
        interleave = false;
        expect(b.put('order', { values: { title: 'B' } }, DEFAULT_LIMITS, second)).toBeNull();
      }
      return value;
    });
    expect(a.put('customer', { values: { title: 'A' } }, DEFAULT_LIMITS, first)).toBeNull();
    expect(JSON.parse(localStorage.getItem('evlet.unsaved.race.editor')!).order).toBeUndefined();
    const reopened = new LocalUnsaved('race', 'editor', localStorage, user.id);
    expect(reopened.get('customer')?.createAttempt?.key).toBe(first.key);
    expect(reopened.get('order')?.createAttempt?.key).toBe(second.key);
  });

  it('exact acknowledgement cannot erase a sibling receipt inserted during ordinary-map cleanup', () => {
    const a = new LocalUnsaved('cleanup-race', 'editor'), b = new LocalUnsaved('cleanup-race', 'editor');
    const first = prepareCreate({ title: 'A' }, null, user.id, '/api/customer'), second = prepareCreate({ title: 'B' }, null, user.id, '/api/order');
    expect(a.put('customer', { values: { title: 'A' } }, DEFAULT_LIMITS, first)).toBeNull();
    const read = Storage.prototype.getItem; let interleave = true;
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(function(this: Storage, key: string) {
      const value = read.call(this, key);
      if (key === 'evlet.unsaved.cleanup-race.editor' && interleave) {
        interleave = false;
        expect(b.put('order', { values: { title: 'B' } }, DEFAULT_LIMITS, second)).toBeNull();
      }
      return value;
    });
    expect(a.remove('customer', first.key)).toBe(true);
    expect(a.get('customer')).toBeNull(); expect(a.get('order')?.createAttempt?.key).toBe(second.key);
  });

  it('retains published receipts when tabs overlap at capacity while refusing this dispatch and further growth', async () => {
    const f = fixture(), limits = { ...DEFAULT_LIMITS, browser_entries: 1 };
    f.ctx.me.set({ prefs: { keep_unsaved: true }, unsaved: { enabled: true, count: 0, limits } });
    const sibling = new LocalUnsaved('receipt-test', user.username);
    const second = prepareCreate({ title: 'Other tab' }, null, user.id, '/api/order');
    const write = Storage.prototype.setItem; let interleave = true;
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function(this: Storage, key: string, value: string) {
      if (key.startsWith('evlet.create-receipt.v1:') && !key.includes(second.key) && interleave) {
        interleave = false;
        expect(sibling.put('order', { values: { title: 'Other tab' } }, limits, second)).toBeNull();
      }
      write.call(this, key, value);
    });
    await f.store.create({ title: 'This tab' });
    expect(await f.store.save()).toBe(false); expect(f.sent).toHaveLength(0);
    expect(f.store.formError.peek()).toContain('Create was not sent');
    expect(f.ctx.unsaved.get('customer', limits)?.createAttempt).toBeTruthy(); expect(sibling.get('order', limits)?.createAttempt?.key).toBe(second.key);
    expect([...Array(localStorage.length)].map((_, index) => localStorage.key(index)).filter(key => key?.startsWith('evlet.create-receipt.v1:'))).toHaveLength(2);
    expect(sibling.put('product', { values: { title: 'Further growth' } }, limits, prepareCreate({ title: 'Further growth' }, null, user.id, '/api/product'))).toContain('draft limit');
  });

  it('keeps ledger namespaces separate for dotted usernames and account identities, and clears them on sign-out', () => {
    const a = new LocalUnsaved('tenant.one', 'editor', localStorage, 7), b = new LocalUnsaved('tenant', 'one.editor', localStorage, 7);
    const attempt = prepareCreate({ title: 'Private' }, null, 7, '/api/customer');
    expect(a.put('customer', { values: { title: 'Private' } }, DEFAULT_LIMITS, attempt)).toBeNull();
    expect(b.get('customer')).toBeNull();
    expect(new LocalUnsaved('tenant.one', 'editor', localStorage, 8).get('customer')).toBeNull();
    localStorage.removeItem('evlet.unsaved.tenant.one.editor');
    expect(a.get('customer')?.createAttempt?.key).toBe(attempt.key);
    a.clearInstance(); expect(a.get('customer')).toBeNull();
    expect([...Array(localStorage.length)].map((_, index) => localStorage.key(index)).filter(key => key?.startsWith('evlet.create-receipt.v1:'))).toHaveLength(0);
  });

  it('never resurrects an acknowledged receipt from a stale shared-map index and still reads ordinary legacy drafts', () => {
    const local = new LocalUnsaved('stale-index', 'editor');
    const attempt = prepareCreate({ title: 'Created' }, null, user.id, '/api/customer');
    expect(local.put('customer', { values: { title: 'Created' } }, DEFAULT_LIMITS, attempt)).toBeNull();
    const stale = localStorage.getItem('evlet.unsaved.stale-index.editor')!;
    expect(local.remove('customer', attempt.key)).toBe(true);
    localStorage.setItem('evlet.unsaved.stale-index.editor', stale);
    expect(local.get('customer')).toBeNull();
    expect(local.put('order', { values: { title: 'Ordinary legacy-compatible draft' } })).toBeNull();
    expect(local.get('customer')).toBeNull(); expect(local.get('order')?.changes.values?.title).toBe('Ordinary legacy-compatible draft');
    expect([...Array(localStorage.length)].map((_, index) => localStorage.key(index)).filter(key => key?.startsWith('evlet.create-receipt.v1:'))).toHaveLength(0);
  });

  it.each(['receipt', 'draft'])('removes only its acknowledged receipt and preserves a newer %s after Start fresh', async kind => {
    const first = fixture(); await first.store.create({ title: 'First pending create' });
    let finish!: () => void; first.next({ lose: false, pending: () => new Promise(resolve => { finish = resolve; }) });
    const saving = first.store.save(), firstKey = first.store.createAttempt!.key;
    expect(first.ctx.unsaved.remove('customer')).toBe(true); // another view explicitly chooses Start fresh
    const later = fixture(); await later.store.create(); later.store.field('title').set('Later draft');
    if (kind === 'receipt') await later.store.save(); else await keepChanges(later.ctx, later.store.meta as any, later.store, true);
    const newer = later.ctx.unsaved.get('customer');
    finish(); expect(await saving).toBe(true);
    expect(first.store.lastCreatedKey).toBe(firstKey);
    expect(first.ctx.unsaved.remove('customer', first.store.lastCreatedKey!)).toBe(false);
    expect(later.ctx.unsaved.get('customer')).toEqual(newer);
    if (kind === 'receipt') {
      expect(later.ctx.unsaved.remove('customer', newer.createAttempt.key)).toBe(true);
      expect(later.ctx.unsaved.get('customer')).toBeNull();
    }
  });

  it('counts receipt payload toward the storage size cap and does not claim structural drafts are recoverable', async () => {
    const f = fixture();
    const body = { title: 'x'.repeat(700) }, attempt = prepareCreate(body, null, 7, 'https://example/api/customer');
    expect(f.ctx.unsaved.put('customer', { values: body }, { ...DEFAULT_LIMITS, entry_kb: 1 }, attempt)).toContain('larger than');
    expect(f.ctx.unsaved.get('customer')).toBeNull();
    const schema = copy(responses.schema.body); schema.models.find((model: any) => model.name === 'order').calculation = null;
    const rows = fixture({ model: 'order', schema }); await rows.store.create({ title: 'Sectioned' });
    rows.store.table('lines').sections.set([{ key: 'section-a', id: null, label: 'Parts', before: null }]);
    expect(await rows.store.save()).toBe(false); expect(rows.sent).toHaveLength(1);
    expect(rows.store.createNotice.peek()).toContain('row order or sections');
    expect(rows.ctx.unsaved.get('order')).toBeNull();
  });

  it('retains receipt state across pending view disposal and still records the late acknowledged id', async () => {
    const f = fixture(); await f.store.create({ title: 'Closing' });
    let finish!: () => void; f.next({ lose: false, pending: () => new Promise(resolve => { finish = resolve; }) });
    const saving = f.store.save();
    expect(() => f.store.field('title').set('While pending')).toThrow('being saved');
    const kept = f.ctx.unsaved.get('customer'); expect(kept.createAttempt).toBeTruthy();
    f.store.dispose(); finish(); expect(await saving).toBe(true);
    expect(f.store.lastSavedId).toBe(id(1)); expect(f.ctx.unsaved.get('customer').createAttempt.key).toBe(kept.createAttempt.key);
  });

  it('compares canonical wire values including calculation metadata while retaining row order', () => {
    const body = { z: undefined, title: 'Unicode \u00e9', children: { lines: [{ _key: 'a', qty: '1' }, { _key: 'b', qty: '2' }] }, _calculation: { language: 1, model_schema_hash: 'first' } };
    const attempt = prepareCreate(body, null, 7, '/api/order');
    expect(prepareCreate({ _calculation: body._calculation, children: body.children, title: body.title }, attempt, 7, '/api/order')).toBe(attempt);
    const changed = prepareCreate({ ...body, _calculation: { ...body._calculation, model_schema_hash: 'changed' } }, attempt, 7, '/api/order');
    expect(changed).toMatchObject({ key: attempt.key, startedAt: attempt.startedAt }); expect(changed.body).not.toBe(attempt.body);
    expect(canonicalCreate(body)).not.toBe(canonicalCreate({ ...body, children: { lines: [...body.children.lines].reverse() } }));
  });
});

describe('the life of a new record', () => {
  afterEach(() => { stopAll(); localStorage.clear(); });
  const created: Recorded = { status: 201, etag: '"1"', body: { id: '0000000000001', title: 'Late create', email: null, phone: null, notes: null } };
  function deferredCreate(panel = false) {
    let resolve!: (reply: Recorded) => void;
    const schema = copy(screen.schema);
    schema.body.models.find((model: any) => model.name === 'contact').open_in = panel ? 'panel' : 'page';
    const routes: Route[] = [
      ['GET', /\/api\/auth\/session$/, recorded.session], ['GET', /\/api\/schema$/, schema],
      ['POST', /\/api\/contact$/, () => new Promise(done => { resolve = done; })],
      ['GET', /\/api\/contact\?/, { status: 200, etag: null, body: { items: [], total: 0, limit: 50, offset: 0 } }],
      ['GET', /\/api\/contact\/0000000000001$/, created],
    ];
    const app = start(routes, panel ? '/app/contact?open=new' : '/app/contact/new', { storage: localStorage });
    return { ...app, resolve: (reply = created) => resolve(copy(reply)) };
  }
  async function submit(host: Element, sent: ReturnType<typeof start>['sent']) {
    await until(() => expect(host.querySelector('input[aria-required="true"]')).not.toBeNull());
    typeInto(host.querySelector<HTMLInputElement>('input[aria-required="true"]')!, 'Late create');
    click(byText(host, '.ev-savebar button', 'Create contact'));
    await until(() => expect(requests(sent, 'POST', /contact$/)).toHaveLength(1));
  }

  it('acknowledges a late create without leaving the chosen page and removes the created draft', async () => {
    const { host, sent, router, resolve } = deferredCreate();
    await submit(host, sent);
    await router.go('docs', {});
    const draftKey = Object.keys(localStorage).find(key => key.startsWith('evlet.unsaved.') && !key.endsWith('._user'))!;
    const kept = localStorage.getItem(draftKey);
    expect(kept).toContain('Late create');
    resolve();
    await until(() => expect(lastToast()).toContain('Contact created (0000000000001)'));
    expect(location.pathname).toBe('/docs');
    // The record exists now: neither the draft nor its receipt may offer to create it again.
    expect(Object.keys(localStorage).filter(key => localStorage.getItem(key)!.includes('Late create'))).toEqual([]);
    expect(requests(sent, 'GET', /contact\/null/)).toHaveLength(0);
  });

  it('reports a refused late create without touching a closed view', async () => {
    const { host, sent, router, resolve } = deferredCreate();
    await submit(host, sent);
    await router.go('docs', {});
    resolve({ status: 422, etag: null, body: { error: 'validation', message: 'Review the form', fields: { title: 'This title already exists' } } });
    await until(() => expect(lastToast()).toContain('Contact was not saved.'));
    expect(location.pathname).toBe('/docs');
  });

  it('hands a pending panel create to its live full-page view', async () => {
    const { host, sent, resolve } = deferredCreate(true);
    await submit(host, sent);
    click(host.querySelector('.doc-tools button[aria-label="Open full page"]'));
    await until(() => expect(location.pathname).toBe('/app/contact/new'));
    await until(() => expect(host.querySelector('.ev-panel')).toBeNull());
    resolve();
    await until(() => expect(location.pathname).toBe('/app/contact/0000000000001'));
    expect(requests(sent, 'POST', /contact$/)).toHaveLength(1);
  });
});

describe('recovery choices', () => {
  const stops: Array<() => void> = [];
  afterEach(() => { stops.splice(0).forEach(stop => stop()); stopAll(); localStorage.clear(); });
  async function fixture(keep = true, duplicate = false) {
    const api = createClient(), unsaved = new LocalUnsaved('choices', 'editor', localStorage);
    const store = new RecordStore({ api, schema: responses.schema.body as any, model: 'customer' });
    await store.create({ title: duplicate ? 'Copied values' : '' }); stops.push(() => store.dispose());
    const ctx: any = { api, unsaved, me: cell({ prefs: { keep_unsaved: keep } }), router: { href: () => '/app/customer/new' } };
    return { store, unsaved, ctx, show: () => {
      let bar!: Node; stops.push(scope(() => { bar = UnsavedBar(ctx, store.meta as any, store, { isNew: true, draft: !duplicate }); })); document.body.append(bar);
    } };
  }
  const attempted = (title: string, principal: number | null = null, model = 'customer') => prepareCreate({ title }, null, principal, new URL(`/api/${model}`, location.href).href);

  it('offers recovery of an existing local copy even when future keeping is off', async () => {
    const test = await fixture(false); test.unsaved.put('customer', { values: { title: 'Earlier work' } }); test.show();
    expect(byText(document, 'button', 'Restore')).not.toBeNull(); expect(byText(document, 'button', 'Start fresh')).not.toBeNull();
    click(byText(document, 'button', 'Restore'));
    expect(test.store.field('title').value.peek()).toBe('Earlier work'); expect(test.ctx.me.peek().prefs.keep_unsaved).toBe(false);
  });

  it.each([false, true])('does not let a stale recovery bar discard a newer pending receipt (old attempted=%s)', async oldAttempted => {
    const test = await fixture(); const first = attempted('Earlier work');
    test.unsaved.put('customer', { values: { title: 'Earlier work' } }, undefined, oldAttempted ? first : null); test.show();
    test.unsaved.remove('customer'); // an explicit decision in the other tab
    const newer = attempted('Newer pending'); test.unsaved.put('customer', { values: { title: 'Newer pending' } }, undefined, newer);
    click(byText(document, 'button', 'Start fresh'));
    expect(test.unsaved.get('customer')?.createAttempt?.key).toBe(newer.key);
    expect(text(document.querySelector('.ev-unsaved'))).toContain('previous create may have succeeded');
    expect(byText(document, 'button', 'Restore')).not.toBeNull();
  });

  it('lets a duplicate review previous work separately without mixing either draft', async () => {
    const test = await fixture(false, true); test.unsaved.put('customer', { values: { title: 'Earlier work' } }); test.show();
    const link = byText<HTMLAnchorElement>(document, 'a', 'Review previous unfinished draft')!;
    expect(link.getAttribute('href')).toBe('/app/customer/new'); expect(link.target).toBe('_blank'); expect(link.rel).toContain('noopener');
    expect(byText(document, 'button', 'Restore')).toBeNull(); expect(test.store.field('title').value.peek()).toBe('Copied values');
    expect(test.unsaved.get('customer')?.changes.values?.title).toBe('Earlier work');
  });

  it('cancels the current new form without removing another pending create', async () => {
    const session = recorded.session.body;
    const unsaved = new LocalUnsaved(instanceKey(session), session.user.username, localStorage);
    const pending = attempted('Another tab', session.user.id, 'contact');
    unsaved.put('contact', { values: { title: 'Another tab' } }, undefined, pending);
    const { host } = start(adminRoutes(), '/app/contact/new', { storage: localStorage });
    await until(() => expect(byText(host, '.ev-savebar button', 'Cancel')).not.toBeNull());
    click(byText(host, '.ev-savebar button', 'Cancel'));
    await until(() => expect(location.pathname).toBe('/app/contact'));
    expect(unsaved.get('contact')?.createAttempt?.key).toBe(pending.key);
  });

  it('offers explicit review after a newly retained create loses its response, preserving the current form', async () => {
    const { host, sent } = start([...adminRoutes(), ['POST', /\/api\/contact$/, () => { throw new TypeError('Lost response'); }]], '/app/contact/new', { storage: localStorage });
    await until(() => expect(host.querySelector('input[aria-required="true"]')).not.toBeNull());
    typeInto(host.querySelector<HTMLInputElement>('input[aria-required="true"]')!, 'Pending create');
    click(byText(host, '.ev-savebar button', 'Create contact'));
    await until(() => expect(byText(host, '.inv-banner a', 'Review previous unfinished draft')).not.toBeNull());
    const link = byText<HTMLAnchorElement>(host, '.inv-banner a', 'Review previous unfinished draft')!;
    expect(link.getAttribute('href')).toBe('/app/contact/new'); expect(link.target).toBe('_blank');
    expect(host.querySelector<HTMLInputElement>('input[aria-required="true"]')!.value).toBe('Pending create');
    expect(requests(sent, 'POST', /contact$/)).toHaveLength(1);
  });

  it('opens the record a lost create made when a corrected retry gets 409, and keeps the corrected values as a draft', async () => {
    // The server's rules (evlet/business.py repeated_create): one record per key; the same body replays it, other values get 409.
    let committed: string | null = null, lost = true;
    const created = { ...recorded.customer.body, id: id(56), title: 'Acme Trading', credit_days: 30 };
    const create = (sent: { body: any; headers: Record<string, string> }) => {
      const body = JSON.stringify(sent.body);
      if (committed === null) committed = body;
      else if (committed !== body) return { status: 409, etag: null, body: { error: 'This Idempotency-Key was already used with different values' } };
      if (lost) { lost = false; throw new TypeError('Lost response'); }
      return { status: 201, etag: '"created"', body: created };
    };
    const { host, sent, router } = start([...adminRoutes(), ['POST', /\/api\/customer$/, create],
      ['GET', /\/api\/customer\/000000000001r$/, { status: 200, etag: '"created"', body: created }],
      ['GET', /\/api\/customer\?/, { status: 200, etag: null, body: { items: [], total: 0, limit: 50, offset: 0 } }]], '/app/customer/new?title=Acme%20Trading', { storage: localStorage });
    await until(() => expect(text(host.querySelector('.doc-head h1'))).toBe('New customer'));
    const days = () => host.querySelector<HTMLInputElement>('.fld[data-field="credit_days"] input')!;
    typeInto(days(), '30');
    click(byText(host, '.ev-savebar button', 'Create customer'));
    await until(() => expect(requests(sent, 'POST', /customer$/)).toHaveLength(1));
    await until(() => expect(byText(host, '.ev-savebar button', 'Create customer')?.hasAttribute('disabled')).toBe(false));
    // The answer was lost. The person corrects a value and retries under the same key.
    typeInto(days(), '60');
    click(byText(host, '.ev-savebar button', 'Create customer'));
    await until(() => expect(location.pathname).toBe('/app/customer/000000000001r'));
    const posts = requests(sent, 'POST', /customer$/);
    expect(posts).toHaveLength(3);
    expect(new Set(posts.map(post => post.headers['idempotency-key'])).size).toBe(1);
    expect(posts.map(post => post.body.credit_days)).toEqual([30, 60, 30]);
    await until(() => expect(lastToast()).toContain('Your later edits were not applied. They are kept as a draft of a new record'));
    // New offers the corrected values back.
    const session = recorded.session.body;
    const unsaved = new LocalUnsaved(instanceKey(session), session.user.username, localStorage);
    expect(unsaved.get('customer')?.createAttempt).toBeUndefined();
    expect(unsaved.get('customer')?.changes.values?.credit_days).toBe(60);
    await router.go('create', { model: 'customer' });
    await until(() => expect(byText(host, 'button', 'Restore')).not.toBeNull());
    click(byText(host, 'button', 'Restore'));
    await until(() => expect(days().value).toBe('60'));
  });
});

describe('required fields', () => {
  afterEach(() => { setRegion({}); cleanup(); });

  it('names the empty required fields and sends nothing', async () => {
    const { adminRoutes, byText, click, lastToast, requests, start, stopAll, text, until } = await import('./screens-helpers');
    try {
      const { host, sent } = start(adminRoutes(), '/app/contact/new');
      await until(() => expect(text(host.querySelector('.doc-head h1'))).toBe('New contact'));
      click(byText(host, '.ev-savebar button', /^Create/));
      await until(() => expect(lastToast()).toMatch(/^Not saved\. .+ needs attention\.$/));
      const errors = [...host.querySelectorAll('.fld .err')].map(item => text(item)).filter(Boolean);
      expect(errors).toHaveLength(1);
      expect(errors[0]).toMatch(/ is required$/);
      expect(host.querySelector('.fld .err[role="alert"]')).toBeNull();
      await flush();
      expect(requests(sent, 'POST', /\/api\/contact$/)).toHaveLength(0);
    } finally { stopAll(); }
  });
});

describe('keyboard create', () => {
  afterEach(() => { stopAll(); vi.restoreAllMocks(); });

  it.each([{ ctrlKey: true }, { metaKey: true }])('commits active textarea text before keyboard create (%j)', async modifiers => {
    const { host, sent } = start([...adminRoutes(), ['POST', /\/api\/contact$/, () => new Promise(() => {})]], '/app/contact/new');
    await until(() => expect(host.querySelector('textarea')).not.toBeNull());
    typeInto(host.querySelector<HTMLInputElement>('input[aria-required="true"]')!, 'Keyboard contact');
    const notes = host.querySelector('textarea')!;
    notes.focus(); notes.value = 'Keep these notes without requiring a blur.';
    notes.dispatchEvent(new Event('input', { bubbles: true }));
    press(notes, 'Enter', modifiers);
    await until(() => expect(requests(sent, 'POST', /\/contact$/)).toHaveLength(1));
    expect(requests(sent, 'POST', /\/contact$/)[0].body.notes).toBe(notes.value);
    press(notes, 'Enter', { ...modifiers, repeat: true });
    expect(requests(sent, 'POST', /\/contact$/)).toHaveLength(1);
  });
});

describe('remembered values', () => {
  afterEach(() => stopAll());

  it('fill a new record with what the person saved last', async () => {
    const schema = copy(screen.schema);
    const model = schema.body.models.find((item: any) => item.name === 'customer');
    model.fields.find((field: any) => field.name === 'credit_days').remember = true;
    const remembered = vi.fn(() => ({ status: 200, etag: null, body: { values: { credit_days: 60 } } }));
    const { host, sent } = start([['GET', /\/api\/auth\/session$/, adminRoutes()[0][2]], ['GET', /\/api\/schema$/, schema],
      ['GET', /\/api\/customer\/remembered$/, remembered as any]], '/app/customer/new');
    await until(() => expect(host.querySelector<HTMLInputElement>('.fld[data-field="credit_days"] input')?.value).toBe('60'));
    expect(requests(sent, 'GET', /remembered$/)).toHaveLength(1);
  });

  it('are not asked for when no field remembers', async () => {
    const { host, sent } = start(adminRoutes(), '/app/customer/new');
    await until(() => expect(host.querySelector('.fld[data-field="title"] input')).not.toBeNull());
    expect(requests(sent, 'GET', /remembered$/)).toHaveLength(0);
  });
});
