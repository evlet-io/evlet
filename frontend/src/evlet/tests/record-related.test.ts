// Related records on a record page, and which of them a role sees.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { adminRoutes, click, recorded, requests, screen, start, stopAll, text, until, type Route } from './screens-helpers';
import { type Sent } from './server';
import { cell, scope } from '../reactive';
import { relatedPages, whenVisible } from '../app/related-data';

// Related records on a record page: a section after more information that is always open. A badge names each
// relation, with a count from one read once the section shows (a placeholder until then). A badge opens the
// relation's records in a dialog: pages of twenty, a search, Go to list for the filtered list, and New with the
// Link filled in.
describe('related records', () => {
  // A stand-in IntersectionObserver whose elements come into view only when the test says so.
  const watched = new Set<{ show(): void }>();
  class FakeObserver {
    private elements: Element[] = [];
    constructor(private callback: IntersectionObserverCallback) {}
    observe(element: Element) { this.elements.push(element); watched.add(this); }
    disconnect() { watched.delete(this); }
    show() { this.callback(this.elements.map(target => ({ target, isIntersecting: true }) as IntersectionObserverEntry), this as never); }
  }
  const scrollIntoView = () => [...watched].forEach(observer => observer.show());

  afterEach(() => { vi.unstubAllGlobals(); watched.clear(); stopAll(); });

  const template = screen.orders_open.body.items[0];
  const orders = Array.from({ length: 30 }, (_, index) => ({ ...template, id: `00000000000${String(index + 10).padStart(2, '0')}`, title: `Order ${index + 1}` }));
  const page = (items: unknown[]) => (sent: Sent) => {
    const query = new URL(sent.url, 'http://127.0.0.1').searchParams;
    const limit = Number(query.get('limit')), offset = Number(query.get('offset') ?? 0);
    return { status: 200, etag: null, body: { items: items.slice(offset, offset + limit), total: items.length, limit, offset } };
  };
  const counted = (count: number) => ({ status: 200, etag: null, body: { counts: { 'order.customer': count, 'quote.customer': 0 } } });
  const routes = (count = 12, counts: Route[2] = counted(count)): Route[] => [...adminRoutes(), ['GET', /\/api\/customer\/0000000000001$/, { ...recorded.customer, status: 200 }],
    ['GET', /\/api\/customer\/0000000000001\/related$/, counts],
    ['GET', /\/api\/customer\/0000000000001\/related\/order\.customer/, page(orders.slice(0, count))],
    ['GET', /\/api\/customer\/0000000000001\/related\/quote\.customer/, page([])],
    ['GET', /\/api\/order\?/, screen.orders_open]];
  const related = (sent: Sent[]) => requests(sent, 'GET', /\/related\//).map(item => item.url.replace(/^.*\/related\//, ''));
  const dialog = () => document.querySelector<HTMLElement>('.modal.ev-rel-dialog');
  const titles = () => [...dialog()!.querySelectorAll('.ev-row-link')].map(text);
  const relatedRow = (host: Element) => host.querySelector<HTMLElement>('.ev-rel[data-section="Related"]');
  const counts = (sent: Sent[]) => requests(sent, 'GET', /\/related$/).length;
  const chips = (host: Element) => [...host.querySelectorAll('.ev-rel-chip')].map(chip => chip.getAttribute('aria-label'));
  const button = (label: string) => [...dialog()!.querySelectorAll<HTMLButtonElement>('.modal-f button')].find(item => text(item) === label) ?? null;
  /** Open the dialog of the relation whose badge reads `label`. */
  async function openBadge(host: Element, label = 'Orders') {
    await until(() => expect(relatedRow(host)).not.toBeNull());
    click([...host.querySelectorAll('.ev-rel-chip')].find(chip => chip.getAttribute('aria-label')!.startsWith(`${label}:`)) ?? null);
    await until(() => expect(dialog()).not.toBeNull());
  }

  it('is always open: a badge per relation, counted in one read once the section shows, and no rows on the page', async () => {
    vi.stubGlobal('IntersectionObserver', FakeObserver);
    const { host, sent } = start(routes(), '/app/customer/0000000000001');
    await until(() => expect(relatedRow(host)).not.toBeNull());
    // A grey section heading that does not fold, then a badge per relation with a placeholder count.
    expect(relatedRow(host)!.querySelector('h2.ev-more-label button')).toBeNull();
    expect(chips(host)).toEqual(['Orders: loading', 'Quotes: loading']);
    expect(relatedRow(host)!.querySelectorAll('.ev-rel-n .ev-sk')).toHaveLength(2);
    expect(counts(sent)).toBe(0);
    scrollIntoView();
    await until(() => expect(chips(host)).toEqual(['Orders: 12', 'Quotes: 0']));
    expect([...host.querySelectorAll('.ev-rel-n')].map(text)).toEqual(['12', '0']);
    expect(host.querySelector('.ev-rel-chip.is-zero')?.getAttribute('aria-label')).toBe('Quotes: 0');
    // One read for every count; the page lists no related rows itself.
    expect(counts(sent)).toBe(1);
    expect(related(sent)).toEqual([]);
    expect(host.querySelector('.ev-related')).toBeNull();
  });

  it('opens a badge in a dialog of its records, and shows a dash when the counts cannot be read', async () => {
    const { host, sent } = start(routes(12, { status: 500, etag: null, body: { error: 'Broken' } }), '/app/customer/0000000000001');
    await until(() => expect(chips(host)).toEqual(['Orders: not loaded', 'Quotes: not loaded']));
    expect([...host.querySelectorAll('.ev-rel-n')].map(text)).toEqual(['–', '–']);
    await openBadge(host);
    expect(text(dialog()!.querySelector('.modal-h h2'))).toBe('Orders');
    await until(() => expect(titles()).toHaveLength(12));
    expect(related(sent)).toEqual(['order.customer?limit=20&offset=0']);
    expect(dialog()!.querySelector('.ev-pager')).toBeNull();
  });

  it('pages through the relation twenty at a time', async () => {
    const { host, sent } = start(routes(30), '/app/customer/0000000000001');
    await openBadge(host);
    // The table draws the rows in view; the pager counts the page.
    await until(() => expect(dialog()!.querySelector('.ev-pager')).not.toBeNull());
    const pager = () => dialog()!.querySelector('.ev-pager')!;
    const [previous, next] = [...pager().querySelectorAll<HTMLButtonElement>('button')];
    expect(text(pager().querySelector('.num'))).toBe('1–20 of 30');
    expect(previous.disabled).toBe(true);
    click(next);
    await until(() => expect(titles()).toEqual(orders.slice(20).map(order => order.title)));
    expect(text(pager().querySelector('.num'))).toBe('21–30 of 30');
    expect(next.disabled).toBe(true);
    expect(related(sent)).toEqual(['order.customer?limit=20&offset=0', 'order.customer?limit=20&offset=20']);
  });

  it('searches with the same Link condition on the list route', async () => {
    const { host, sent } = start(routes(), '/app/customer/0000000000001');
    await openBadge(host);
    await until(() => expect(titles()).toHaveLength(12));
    const input = dialog()!.querySelector<HTMLInputElement>('input[type="search"]')!;
    input.value = 'acme';
    input.dispatchEvent(new Event('input'));
    await until(() => expect(requests(sent, 'GET', /\/api\/order\?/)).toHaveLength(1));
    const query = new URL(requests(sent, 'GET', /\/api\/order\?/)[0].url, 'http://127.0.0.1').searchParams;
    expect(query.get('q')).toBe('acme');
    expect(JSON.parse(query.get('filters')!)).toEqual([['customer', 'eq', '0000000000001']]);
  });

  it('opens a row, and says when a relation has none', async () => {
    const { host } = start(routes(), '/app/customer/0000000000001');
    await openBadge(host, 'Quotes');
    await until(() => expect(text(dialog()!.querySelector('.ev-related-empty'))).toBe('No quotes yet.'));
    click(dialog()!.querySelector('.modal-h .icon-btn'));
    await until(() => expect(dialog()).toBeNull());
    await openBadge(host);
    await until(() => expect(titles()).toHaveLength(12));
    click(dialog()!.querySelector('.ev-row-link'));
    await until(() => expect(location.pathname).toBe(`/app/order/${orders[0].id}`));
    expect(dialog()).toBeNull();
  });

  it('Go to list opens the related list filtered to this record, as a filter that can be removed', async () => {
    const { host, sent } = start(routes(), '/app/customer/0000000000001');
    await openBadge(host);
    click(button('Go to list'));
    await until(() => expect(location.pathname).toBe('/app/order'));
    expect(JSON.parse(new URLSearchParams(location.search).get('f')!)).toEqual([['customer', 'eq', '0000000000001']]);
    await until(() => expect(host.querySelector('.filter-chip')).not.toBeNull());
    expect(text(host.querySelector('.filter-chip'))).toMatch(/^Customer/);
    const listed = requests(sent, 'GET', /\/api\/order\?/).pop()!;
    expect(JSON.parse(new URL(listed.url, 'http://127.0.0.1').searchParams.get('filters')!)).toEqual({ customer: '0000000000001' });
    click(host.querySelector('.filter-chip button'));
    await until(() => expect(host.querySelector('.filter-chip')).toBeNull());
    expect(new URLSearchParams(location.search).get('f')).toBeNull();
  });

  it('New opens the related model\'s new form with the Link filled in', async () => {
    const { host } = start(routes(), '/app/customer/0000000000001');
    await openBadge(host);
    click(button('New'));
    await until(() => expect(location.pathname).toBe('/app/order/new'));
    expect(new URLSearchParams(location.search).get('customer')).toBe('0000000000001');
    expect(dialog()).toBeNull();
  });

  it('reloads only the pages already shown after a save, at the page they were on', async () => {
    const asked: string[] = [];
    const version = cell('"1"');
    const pages = relatedPages([{ name: 'a', label: 'A', model: 'x', link: 'y', limit: 10 }, { name: 'b', label: 'B', model: 'x', link: 'y', limit: 10 }],
      async (name, { offset }) => { asked.push(`${name}@${offset}`); return { items: [], total: 0 }; }, version, () => 'Not loaded.');
    pages('a').load(5);
    version.set('"2"');
    await Promise.resolve();
    expect(asked).toEqual(['a@5', 'a@5']);
  });

  it('reloads the counts after a save once they were read, and not before', async () => {
    let reads = 0;
    const version = cell('"1"');
    const pages = relatedPages([{ name: 'a', label: 'A', model: 'x', link: 'y', limit: 10 }], async () => ({ items: [], total: 0 }), version, () => 'Not loaded.',
      async () => ({ a: ++reads }));
    version.set('"2"');
    await Promise.resolve();
    expect(reads).toBe(0);
    pages.ensureCounts();
    pages.ensureCounts();
    await until(() => expect(pages('a').count.peek()).toBe(1));
    version.set('"3"');
    await until(() => expect(pages('a').count.peek()).toBe(2));
    expect(reads).toBe(2);
  });
});

describe('related visibility', () => {
  afterEach(() => vi.unstubAllGlobals());

  function observer() {
    let notify!: IntersectionObserverCallback;
    const disconnect = vi.fn();
    vi.stubGlobal('IntersectionObserver', class {
      constructor(callback: IntersectionObserverCallback) { notify = callback; }
      observe() {}
      disconnect = disconnect;
    });
    return { disconnect, show: () => notify([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver) };
  }

  it('loads once even if the browser delivers another queued visible notification', () => {
    const watching = observer(), load = vi.fn();
    const dispose = scope(() => whenVisible(document.createElement('section'), load));
    watching.show();
    watching.show();
    expect(load).toHaveBeenCalledTimes(1);
    expect(watching.disconnect).toHaveBeenCalled();
    dispose();
  });

  it('ignores an already queued notification after the record has closed', () => {
    const watching = observer(), load = vi.fn();
    const dispose = scope(() => whenVisible(document.createElement('section'), load));
    dispose();
    watching.show();
    expect(load).not.toHaveBeenCalled();
    expect(watching.disconnect).toHaveBeenCalled();
  });

  it('cancels the fallback microtask when its record closes before it runs', async () => {
    vi.stubGlobal('IntersectionObserver', undefined);
    const load = vi.fn();
    const dispose = scope(() => whenVisible(document.createElement('section'), load));
    dispose();
    await Promise.resolve();
    expect(load).not.toHaveBeenCalled();
    const stop = scope(() => whenVisible(document.createElement('section'), load));
    await Promise.resolve();
    expect(load).toHaveBeenCalledTimes(1);
    stop();
  });
});
