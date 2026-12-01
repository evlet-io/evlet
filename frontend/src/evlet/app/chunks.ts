// Screens the desk's first page does not need load as their own chunks: Docs, Eva, Reports, Settings and the
// workspace editor. Each loads once. While the browser is idle after sign-in the desk fetches them all, so they
// open at once, and offline too: the service worker keeps every chunk of the build like any other build file.

import { html, match, type Child } from '../dom';
import { cell } from '../reactive';
import { toast } from '../ui/layers';

export interface Chunk<T> { (): Promise<T>; loaded?: T }

function chunk<T>(load: () => Promise<T>): Chunk<T> {
  let pending: Promise<T> | undefined;
  // A failed load (offline, a new release replaced the files) is tried again next time.
  const get: Chunk<T> = () => pending ??= load().then(module => get.loaded = module, failure => { pending = undefined; throw failure; });
  return get;
}

export const chunks = {
  docs: chunk(() => import('./docs')),
  eva: chunk(() => import('../eva/chat')),
  evaTasks: chunk(() => import('../eva/tasks')),
  reports: chunk(() => import('./report-page')),
  settings: chunk(() => import('./settings')),
  workspaceEditor: chunk(() => import('./workspace-editor')),
};

/** Fetch every chunk once the browser is idle. */
export function prefetchChunks() {
  const idle = window.requestIdleCallback ?? ((run: () => void) => setTimeout(run, 1000));
  idle(() => { for (const load of Object.values(chunks)) load().catch(() => {}); });
}

/** A screen from its chunk: at once when the chunk is loaded, otherwise a loading line in its place until it is. */
export function loadScreen<T>(load: Chunk<T>, render: (module: T) => Child): Child {
  if (load.loaded) return render(load.loaded);
  const state = cell<'loading' | 'ready' | 'failed'>('loading');
  load().then(() => state.set('ready'), () => state.set('failed'));
  return match(state, {
    ready: () => render(load.loaded!),
    failed: () => html`<div class="page"><p class="muted" role="alert">This page could not load. Reload and try again.</p></div>`,
  }, () => html`<div class="page"><p class="muted" role="status">Loading…</p></div>`);
}

/** Run something from a chunk, such as opening a dialog; a chunk that cannot load says so. */
export function withChunk<T>(load: Chunk<T>, run: (module: T) => void) {
  load().then(run, () => toast('This could not load. Reload and try again.', { tone: 'error' }));
}
