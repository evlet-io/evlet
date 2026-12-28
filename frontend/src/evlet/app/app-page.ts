// App pages: a page an app draws itself inside the desk's main area (evlet.Page, docs/reference/ui-shell.md#app-pages). The sidebar,
// top bar and breadcrumb stay around it. The page's script is an ES module served from the app; its
// default export draws into the element it gets and may return a cleanup function:
//
//   export default function overview(el, page) {
//     page.title('Overview');
//     page.api.service('atlas.overview').then(data => { el.textContent = data.role; });
//   }
//
// The script sees only the small, frozen `page` object below; every call goes through the same /api routes and
// checks as the rest of the desk.

import { html } from '../dom';
import { ApiError } from '../api';
import { onCleanup } from '../reactive';
import { EmptyState } from '../ui/base';
import { toast } from '../ui/layers';
import { confirmText } from './prompts';
import type { AppContext, Crumb } from './context';

export interface PageInfo { key: string; title: string; icon: string | null; url: string }

let importer = (url: string): Promise<{ default?: unknown }> => import(/* @vite-ignore */ url);
/** Replace how page scripts are fetched (tests). */
export function setPageImporter(load: typeof importer) { importer = load; }

export const pagesOf = (ctx: AppContext): PageInfo[] => ctx.schema.schema.pages ?? [];

function query(params: Record<string, unknown> = {}) {
  const entries = Object.entries(params).filter(([, value]) => value !== undefined && value !== null);
  return entries.length ? '?' + new URLSearchParams(entries.map(([key, value]) => [key, String(value)])).toString() : '';
}

/** The object a page script gets. Every method goes through the desk's API client (session, CSRF, errors). */
function pageApi(ctx: AppContext, info: PageInfo, item: string | null, alive: () => boolean) {
  const api = ctx.api;
  const request = async (method: string, path: string, body?: unknown, ifMatch?: string | null) => {
    if (!path.startsWith('/api/')) throw new Error('Page requests go to /api/ paths');
    const answer = await api.request<unknown>(method, path, { ...(body === undefined ? {} : { body }), ...(ifMatch ? { ifMatch } : {}) });
    return { data: answer.data, etag: answer.etag ?? null };
  };
  const etagOf = async (model: string, id: string) => (await api.get(model, id)).etag ?? null;
  return Object.freeze({
    key: info.key,
    item,
    user: Object.freeze({ id: ctx.user.id, username: ctx.user.username, role: ctx.user.role }),
    api: Object.freeze({
      /** An @api endpoint: GET with params in the query, or POST with them as the body. */
      service: async (name: string, params: Record<string, unknown> = {}, method: 'GET' | 'POST' = 'GET') =>
        (await request(method, `/api/_services/${name}${method === 'GET' ? query(params) : ''}`, method === 'POST' ? params : undefined)).data,
      get: async (model: string, id: string) => (await api.get(model, id)).data,
      list: (model: string, params: Record<string, unknown> = {}) => api.list(model, params),
      create: async (model: string, values: Record<string, unknown>) => (await api.create(model, values)).data,
      update: async (model: string, id: string, changes: Record<string, unknown>) => (await api.update(model, id, changes, await etagOf(model, id))).data,
      move: async (model: string, id: string, key: string, values: Record<string, unknown> = {}) => (await api.move(model, id, key, await etagOf(model, id), values)).data,
      action: async (model: string, id: string, name: string, values: Record<string, unknown> = {}) => (await api.action(model, id, name, values, await etagOf(model, id))).data,
      note: (model: string, id: string, text: string) => api.addNote(model, id, text),
      request,
    }),
    /** The desk address of a record, or of another app page ('atlas.project', id). */
    href: (model: string, id?: string) => model.includes('.') ? `/app/_page/${model}${id ? '/' + encodeURIComponent(id) : ''}`
      : id ? ctx.router.href('record', { model, id }) : ctx.router.href('list', { model }),
    /** Open an address inside the desk (a record, a list or an app page) without reloading. */
    go: (href: string) => { if (alive()) void ctx.router.navigate(href); },
    title: (text: string, crumbs: Crumb[] = []) => { if (alive()) { ctx.crumbs.set([...crumbs, { label: text }]); document.title = text; } },
    toast: (text: string, tone?: 'ok' | 'info' | 'error') => { if (alive()) toast(String(text), tone ? { tone } : {}); },
    confirm: (text: string) => confirmText(String(text)),
    error: (failure: unknown) => failure instanceof ApiError ? failure.message : failure instanceof Error ? failure.message : String(failure),
  });
}

export function AppPage(ctx: AppContext, key: string, item: string | null): HTMLElement {
  const info = pagesOf(ctx).find(page => page.key === key);
  if (!info) {
    ctx.crumbs.set([{ label: 'Not available' }]);
    return html`<div class="page">${ctx.crumbBar?.()}${EmptyState({ icon: 'search', tint: 'slate', title: 'This page is not available',
      text: 'The address may be wrong, or your role cannot open it.' })}</div>` as HTMLElement;
  }
  ctx.crumbs.set([{ label: info.title }]);
  const body = html`<div class="ev-app-page" data-page=${info.key}></div>` as HTMLElement;
  const root = html`<div class="page wide">${ctx.crumbBar?.()}${body}</div>` as HTMLElement;
  let alive = true, cleanup: unknown = null;
  onCleanup(() => {
    alive = false;
    if (typeof cleanup === 'function') { try { (cleanup as () => void)(); } catch (failure) { console.error(failure); } }
  });
  importer(info.url).then(module => {
    if (!alive) return;
    if (typeof module.default !== 'function') throw new Error(`${info.url} has no default export to draw the page`);
    cleanup = module.default(body, pageApi(ctx, info, item, () => alive));
  }).catch(failure => {
    console.error(failure);
    if (alive) body.replaceChildren(EmptyState({ icon: 'alert-triangle', tint: 'rose', title: 'This page could not open',
      text: failure instanceof Error ? failure.message : String(failure) }));
  });
  return root;
}
