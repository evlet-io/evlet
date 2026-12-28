// The browser client for pages an app writes itself, in any framework or none. Built on its own to
// /assets/evlet-client.js, a stable address (docs/guides/custom-pages.md):
//
//   import { connect, ConflictError } from '/assets/evlet-client.js';
//   const evlet = connect();
//   const { user } = await evlet.session();
//   const { data, etag } = await evlet.get('quote', id);
//   const stop = evlet.watch(({ items, reset }) => reload(), { model: 'quote' });
//
// It is the desk's own API client (api.ts) plus what every hand-written page needs: the config block, live
// updates, previews that ignore late answers, and the prompt an action returned.

import { ApiClient, ApiError, type ClientOptions, type DraftResult, type FieldErrors } from './api';
import { readConfig, type RuntimeConfig } from './app/config';

export { ApiError, ConflictError, ValidationError } from './api';

/** A record that changed. Read it again for its values: an event never carries them. */
export interface Change { model: string; id: string; deleted: boolean }
/** reset: events were missed, so reload everything shown. */
export interface Changes { items: Change[]; reset: boolean }
export interface WatchOptions {
  /** Only this model, or these. Every model the person may read otherwise. */
  model?: string | string[];
  /** Only this record. */
  id?: string;
}
export interface Prompt {
  ticket: string; name: string; title: string; primary: string;
  models: unknown[]; values: Record<string, unknown>; errors: FieldErrors; states: Record<string, string>;
}
interface EventPage { items: Array<Partial<Change>>; cursor: string; reset: boolean; more: boolean }

/** How often changes are read when the stream is not available, and the wait after a failed read. */
const POLL_MS = 5000;

/** The events of one client: one stream, or polling when it closes, shared by every watch() and open only while there is one. */
class Feed {
  private readonly watchers = new Set<(changes: Changes) => void>();
  private source: EventSource | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private cursor: string | null = null;
  /** Counts openings, so an answer to a feed that was closed meanwhile is dropped. */
  private run = 0;

  constructor(private readonly api: PageClient) {}

  add(watcher: (changes: Changes) => void): () => void {
    this.watchers.add(watcher);
    if (this.watchers.size === 1) void this.start(++this.run);
    return () => { if (this.watchers.delete(watcher) && !this.watchers.size) this.close(); };
  }

  private close() {
    this.run += 1;
    this.cursor = null;
    clearTimeout(this.timer);
    this.source?.close();
    this.source = null;
  }

  private take(page: EventPage) {
    this.cursor = page.cursor;
    const items = page.items.filter((item): item is Change => Boolean(item.model && item.id));
    if (page.reset || items.length) this.emit({ items, reset: page.reset });
  }

  private emit(changes: Changes) {
    for (const watcher of [...this.watchers]) try { watcher(changes); } catch (error) { console.error(error); }
  }

  /** Learn where the events are now, then stream from there. `missed`: an earlier try failed, so changes may have been missed. */
  private async start(run: number, missed = false) {
    try {
      const { data } = await this.api.request<EventPage>('GET', '/api/_events');
      if (run !== this.run) return;
      this.cursor = data.cursor;
      if (missed) this.emit({ items: [], reset: true });
      if (run === this.run) this.stream(run);
    } catch (error) {
      if (run === this.run) this.retry(error, () => void this.start(run, true));
    }
  }

  private stream(run: number) {
    if (typeof EventSource !== 'function') { this.wait(() => void this.poll(run)); return; }
    const source = new EventSource(this.api.url(`/api/_events/stream?cursor=${encodeURIComponent(this.cursor ?? '')}`), { withCredentials: true });
    this.source = source;
    source.addEventListener('evlet', event => { if (run === this.run) this.take(JSON.parse((event as MessageEvent).data)); });
    // The browser reconnects by itself after a dropped connection. A refusal closes the stream for good: polling
    // goes on from the last cursor, and learns whether the session ended.
    source.addEventListener('error', () => { if (run === this.run && source.readyState === EventSource.CLOSED) void this.poll(run); });
  }

  private async poll(run: number) {
    try {
      const { data } = await this.api.request<EventPage>('GET', '/api/_events', { query: { cursor: this.cursor ?? undefined } });
      if (run !== this.run) return;
      this.take(data);
      if (run === this.run) this.wait(() => void this.poll(run), data.more ? 0 : POLL_MS);
    } catch (error) {
      if (run === this.run) this.retry(error, () => void this.poll(run));
    }
  }

  private wait(next: () => void, ms = POLL_MS) { this.timer = setTimeout(next, ms); }

  /** Signed out, or a host without events: nothing more will come, until a new watch() after everyone left. */
  private retry(error: unknown, next: () => void) {
    if (error instanceof ApiError && error.retryable) this.wait(next);
    else console.warn('Live updates stopped:', error instanceof Error ? error.message : error);
  }
}

export class PageClient extends ApiClient {
  /** What the server says about this page: where it is mounted, its realm, the theme (docs/concepts/routing.md). */
  readonly config: RuntimeConfig;
  private readonly feed = new Feed(this);

  constructor(options: ClientOptions = {}) {
    const config = readConfig();
    super({ api: config.api, ...options });
    this.config = config;
  }

  /**
   * Call `changed` when records change, with what changed but not the values. Returns the function that stops it.
   * All watches share one connection, which closes with the last of them.
   */
  watch(changed: (changes: Changes) => void, options: WatchOptions = {}): () => void {
    const models = options.model === undefined ? null : [options.model].flat();
    return this.feed.add(({ items, reset }) => {
      const own = items.filter(item => (!models || models.includes(item.model)) && (!options.id || item.id === options.id));
      if (reset || own.length) changed({ items: own, reset });
    });
  }

  /**
   * The function to call on every input of a form: after `delay` ms of quiet it sends the unsaved values to
   * POST /api/_draft/<model> and calls `show` with what the server works out (totals, errors). Nothing is saved.
   * An answer that a later call or stop() has overtaken is dropped.
   */
  preview(model: string, show: (result: DraftResult) => void, options: { delay?: number; failed?: (error: unknown) => void } = {}) {
    let turn = 0, timer: ReturnType<typeof setTimeout> | undefined;
    const send = (values: Record<string, unknown>, id: string | null = null) => {
      const own = ++turn;
      clearTimeout(timer);
      timer = setTimeout(async () => {
        try {
          const result = await this.draft(model, { id, values });
          if (own === turn) show(result);
        } catch (error) {
          if (own !== turn) return;
          if (options.failed) options.failed(error); else console.error(error);
        }
      }, options.delay ?? 200);
    };
    return Object.assign(send, { stop: () => { turn += 1; clearTimeout(timer); } });
  }
}

/** The form an action, a service or a submitted prompt asks for next, or null. Answer it with evlet.prompt(). */
export function promptOf(answer: any): Prompt | null { return answer?._outcome?.prompt ?? answer?.prompt ?? null; }

export function connect(options: ClientOptions = {}) { return new PageClient(options); }
