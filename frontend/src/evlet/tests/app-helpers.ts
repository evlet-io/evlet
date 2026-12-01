// Helpers for the app screen, record, Controls and Eva tests (on top of screens-helpers.ts): a whole app
// shared by the read-only tests of one describe, reading stylesheets from disk, and small waits that need
// no real timer delay.
import { afterAll, afterEach, beforeAll, beforeEach, expect } from 'vitest';
import { mount } from '../dom';
import { App } from '../app/app';
import { AppClient } from '../app/client';
import { appRouter, type AppRouter } from '../app/context';
import { closeDialogs, closePopover } from '../ui/layers';
import { hideTip } from '../ui/tooltip';
import { until, type Route } from './screens-helpers';
import { copy, server, type Sent } from './server';

export interface Mounted { host: HTMLElement; router: AppRouter; api: AppClient; sent: Sent[]; stop: () => void }

/** Mount the app at `path` over these routes, outside screens-helpers' list (stopAll leaves it running). */
export function mountApp(routes: Route[], path: string, options: { storage?: Storage | null; dev?: boolean } = {}): Mounted {
  window.history.replaceState(null, '', path);
  const stub = server(routes.map(([method, pattern, reply]) => [method, pattern, typeof reply === 'function' ? reply : () => copy(reply)]) as any);
  const api = new AppClient({ fetch: stub.fetch });
  const router = appRouter();
  const stopRouter = router.start();
  const host = document.createElement('div');
  host.id = 'evlet-app';
  document.body.append(host);
  const dispose = mount(host, () => App({ router, api, storage: options.storage ?? null, dev: options.dev ?? true }));
  return { host, router, api, sent: stub.sent, stop: () => { closePopover(); closeDialogs(); hideTip(); dispose(); stopRouter(); host.remove(); } };
}

/**
 * One app for every test of the calling describe, for tests that only read the screen (or change separate parts
 * of it). The shared setup empties the page after each test; the app is put back, at its address, before the next.
 */
export function sharedApp(routes: () => Route[], path: string, ready: (host: HTMLElement) => void): Mounted {
  const app = {} as Mounted;
  let href = '';
  beforeAll(async () => {
    Object.assign(app, mountApp(routes(), path));
    await until(() => ready(app.host));
    href = location.href;
  });
  beforeEach(() => {
    if (!app.host.isConnected) document.body.append(app.host);
    if (location.href !== href) window.history.replaceState(window.history.state, '', href);
  });
  afterEach(() => { closePopover(); closeDialogs(); hideTip(); });
  afterAll(() => app.stop());
  return app;
}

/** Let pending requests and microtasks run: two turns of the event loop, no delay. */
export const flush = async () => { for (let turn = 0; turn < 2; turn++) await new Promise(resolve => setTimeout(resolve, 0)); };

/** A promise and its resolve, for holding a reply until the test lets it go. */
export function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (error: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

/** Pretend to be a Mac (⌘) or a Windows PC (Ctrl); `resetPlatform` puts jsdom's back. */
export const platform = (name: 'MacIntel' | 'Win32') => Object.defineProperty(navigator, 'platform', { value: name, configurable: true });
export const resetPlatform = () => { delete (navigator as any).platform; };

/** A Storage kept in memory. */
export function memoryStorage(seed: Record<string, string> = {}): Storage {
  const items = new Map(Object.entries(seed));
  return { get length() { return items.size; }, clear: () => items.clear(), getItem: key => items.get(key) ?? null, key: index => [...items.keys()][index] ?? null,
    removeItem: key => { items.delete(key); }, setItem: (key, value) => { items.set(key, String(value)); } } as Storage;
}

const setupMedia = window.matchMedia;
/** Answer matchMedia: `matches` decides each query. `restoreMedia` (after each test) puts the setup's back. */
export function media(matches: (query: string) => boolean) {
  window.matchMedia = ((query: string) => ({ matches: matches(query), media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })) as any;
}
export const restoreMedia = () => { window.matchMedia = setupMedia; };

// Vitest hands CSS imports over empty, so stylesheets are read from disk (Vitest runs from frontend/).
const node = (globalThis as any).process;
export const source = (path: string): string => node.getBuiltinModule('node:fs').readFileSync(`${node.cwd()}/src/evlet/${path}`, 'utf8');
/** The declarations of the first rule whose selector is exactly `selector`. */
export function rule(sheet: string, selector: string): string {
  const found = new RegExp(`(?:^|[}\\s])${selector.replace(/[.*+?^${}()|[\]\\>]/g, '\\$&')}\\{([^}]*)\\}`, 'm').exec(sheet);
  if (!found) throw new Error(`No ${selector} rule`);
  return found[1];
}

/** A copy of a recorded schema with `change` applied to one model. */
export function schemaWith(recorded: { status: number; body: any; etag: string | null }, model: string, change: (model: any) => void) {
  const schema = copy(recorded);
  change(schema.body.models.find((item: any) => item.name === model));
  return schema;
}

export const emptyList = (limit = 50) => ({ status: 200, etag: null, body: { items: [], total: 0, limit, offset: 0 } });

/** Expect the element's text, whitespace collapsed. */
export const expectText = (node: Element | null | undefined, wanted: string) => expect((node?.textContent ?? '').replace(/\s+/g, ' ').trim()).toBe(wanted);
