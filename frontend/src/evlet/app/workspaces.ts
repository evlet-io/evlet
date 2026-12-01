// Workspaces: what the sidebar shows, three levels deep (workspace > section > shortcut), and the
// apps the Explorer groups reports and models by.
//
// workspaceNav(schema, links) is the one place the sidebar's structure comes from. It maps the
// workspaces /api/schema declares (docs/ui.md, Workspaces): a model item opens its list (with its
// board view and filters in the list address), a report its page, an endpoint opens its prompt over the page, and a URL
// item its address. An older server without `workspaces` gets the fallback: one workspace per installed
// app, with Documents, Records and Reports sections. The shell only reads the returned shape.

import { cell, effect, type Cell } from '../reactive';
import type { AppSchema, ModelSchema, ReportSchema, WorkspaceItem, WorkspaceSchema } from '../model/schema';
import { TINTS, tintFor, type Tint } from '../ui/core';
import { fieldOf, groupOf, type ScreenModel } from './meta';
import { KIND_ICONS, SHELL_ICONS, kindOf, type ShortcutKind } from './nav-icons';
import type { AppContext } from './context';

export interface NavShortcut {
  key: string; label: string; href: string;
  /** What it opens. Its icon is the item's own (Shortcut(icon=...)), else the kind's (app/nav-icons.ts). */
  kind: ShortcutKind; icon: string;
  /** The model whose plain list this is: its record count can show beside it. */
  model?: string;
  /** An @api endpoint: the shortcut opens the prompt it returns over the page instead of opening an address. */
  api?: string;
  /** It opens in a new tab, with the open-externally icon: an http(s) address, or a URL item with new_tab. */
  external?: boolean;
  /** A badge filter is declared: its bounded count shows beside it (GET /api/_nav/badges). */
  badge?: boolean;
}
/** A parent: its icon on a tile in its colour, then its children, which take that colour. A link parent opens its one
 * item and has no children of its own. `title` is the bold section title above it (NavSection), if any. */
export interface NavSection { key: string; label: string; icon: string; tint?: Tint; count?: number; items: NavShortcut[];
  link?: boolean; title?: { key: string; label: string } | null }
export interface Workspace { key: string; label: string; icon: string; tint?: Tint; sections: NavSection[];
  /** Home, directly under the switcher above every section; absent without one. */ home?: NavShortcut | null;
  /** custom: added on this site in the workspace editor; absent for the fallback. */ source?: WorkspaceSchema['source'] }
export interface WorkspaceNav { workspaces: Workspace[] }

/** How a shortcut's address is made: the shell passes the router's. */
export interface NavLinks { list(model: string, query?: Record<string, string>): string; report(name: string): string }

const SECTION_ICONS: Record<string, string> = { Documents: 'file-text', Records: 'table-2', Reports: KIND_ICONS.report };

/** "sales_crm" -> "Sales crm". */
export const appLabel = (key: string) => key.replace(/_/g, ' ').replace(/^./, char => char.toUpperCase());

/** The installed app a model belongs to: the first part of its resource id, or '' for a model without one. */
export const appOf = (model: Pick<ModelSchema, 'resource'>) => typeof model.resource === 'string' && model.resource.includes('.') ? model.resource.split('.')[0] : '';

/** The app a report belongs to: the app part of an installed app's report name ("showcase.ClientCredit"),
 * else its model's app. A report with neither goes with the first app. */
export function reportApp(schema: AppSchema, report: ReportSchema): string {
  const apps = new Set(schema.models.filter(item => !item.child_only).map(appOf));
  const prefix = report.name.includes('.') ? report.name.split('.')[0] : '';
  if (prefix && apps.has(prefix)) return prefix;
  const model = report.model ? schema.models.find(item => item.name === report.model) : undefined;
  if (model) return appOf(model);
  const first = schema.models.find(item => !item.child_only);
  return first ? appOf(first) : '';
}

/** The apps in schema order, each with a label. The '' app (models without a resource id) uses fallback. */
export function appsOf(schema: AppSchema, fallback: string): Array<{ key: string; label: string }> {
  const keys = [...new Set(schema.models.filter(model => !model.child_only).map(appOf))];
  return keys.map(key => ({ key, label: key ? appLabel(key) : fallback }));
}

/** The sidebar's structure: the declared workspaces, or for a server without them the fallback.
 * fallback names the app of models without a resource id (the application's name). */
export function workspaceNav(schema: AppSchema, links: NavLinks, fallback = 'Workspace'): WorkspaceNav {
  if (!Array.isArray(schema.workspaces)) return fallbackNav(schema, links, fallback);
  return { workspaces: schema.workspaces.map((workspace): Workspace => ({
    key: workspace.key, label: workspace.label, icon: workspace.icon || SHELL_ICONS.workspace, tint: tintFor(workspace.key), source: workspace.source,
    home: workspace.home ? { ...shortcutOf(schema, workspace.home, links), icon: HOME_ICON, badge: false } : null,
    sections: workspace.groups.map((group): NavSection => {
      const items = group.items.map(item => shortcutOf(schema, item, links)), link = Boolean(group.link) && items.length === 1;
      return { key: group.key, label: group.label, icon: group.icon || (link ? items[0].icon : 'layers'), tint: tintOf(group.color, group.key),
        items, link, title: group.section ?? null };
    }).filter(section => section.items.length),
  })).filter(workspace => workspace.sections.length) };
}

/** Home's icon. */
export const HOME_ICON = 'house';

/** A parent's colour: its declared one, else a stable one from its key. */
const tintOf = (color: string | null | undefined, key: string): Tint => TINTS.includes(color as Tint) ? color as Tint : tintFor(key);

/** One declared item as a sidebar shortcut, with its own icon or its kind's. */
export function shortcutOf(schema: AppSchema, item: WorkspaceItem, links: NavLinks): NavShortcut {
  if (item.kind === 'home') return { key: item.key, label: item.label, kind: 'link', icon: HOME_ICON, href: '/' };
  const kind = kindOf(item), base = { key: item.key, label: item.label, kind, icon: item.icon || KIND_ICONS[kind] };
  switch (item.kind) {
    case 'model': {
      const model = schema.models.find(entry => entry.name === item.model) as unknown as ScreenModel | undefined;
      const query = listQuery(model, item.view, item.filters);
      return { ...base, href: links.list(item.model, query), model: plain(query) ? item.model : undefined, ...(item.badge ? { badge: true } : {}) };
    }
    case 'report': return { ...base, href: links.report(item.report) };
    case 'api': return { ...base, href: '', api: item.api };
    default: return { ...base, href: item.url, external: item.new_tab ?? /^https?:/i.test(item.url) };
  }
}

/**
 * The list address of a model shortcut: view=board, and its filters as the list keeps them. An equality on the
 * field of the list tabs (Meta.list_tabs) opens that tab; the rest go in ?f= in the form the list's filter rows
 * write back (a Boolean equality is "is yes" or "is no", a Select equality is "in"), so the address the list
 * settles on still matches the shortcut. A shortcut opens exactly what it names: without a tab of its own, on a
 * list whose default tab (Meta.list_tab) is not All, it says ?tab=all, so the default tab never applies.
 */
export function listQuery(model: ScreenModel | undefined, view: 'list' | 'board', filters: unknown[] | null): Record<string, string> {
  const query: Record<string, string> = {};
  if (view === 'board') query.view = 'board';
  const rest: unknown[] = [];
  for (const entry of filters ?? []) {
    if (!Array.isArray(entry) || entry.length !== 3) { rest.push(entry); continue; }
    const [name, op, value] = entry as [string, string, unknown];
    const meta = model ? fieldOf(model, name) : undefined;
    if (op === 'eq' && model?.list_tabs?.field === name && !query.tab && (typeof value === 'string' || typeof value === 'number')) query.tab = String(value);
    else if (op === 'eq' && meta?.type === 'boolean' && typeof value === 'boolean') rest.push([name, value ? 'yes' : 'no', null]);
    else if (op === 'eq' && meta?.type === 'select' && value !== null) rest.push([name, 'in', [value]]);
    else rest.push(entry);
  }
  if (rest.length) query.f = JSON.stringify(rest);
  const home = model?.list_tabs?.default;
  if (!query.tab && home && home !== 'all') query.tab = 'all';
  return query;
}

/** A list query with no view, filter or tab but All: the model's plain list. */
const plain = (query: Record<string, string>) => Object.entries(query).every(([key, value]) => key === 'tab' && value === 'all');

function fallbackNav(schema: AppSchema, links: NavLinks, fallback: string): WorkspaceNav {
  const models = schema.models.filter(model => !model.child_only) as unknown as ScreenModel[];
  const reports = schema.reports ?? [];
  const workspaces = appsOf(schema, fallback).map(({ key, label }): Workspace => {
    const mine = models.filter(model => appOf(model) === key);
    const sections: NavSection[] = ['Documents', 'Records'].map(group => ({
      key: group.toLowerCase(), label: group, icon: SECTION_ICONS[group],
      items: mine.filter(model => groupOf(model) === group).map(model => {
        const query = listQuery(model, 'list', null);
        return { key: `model:${model.name}`, label: model.plural, href: links.list(model.name, Object.keys(query).length ? query : undefined), kind: 'list' as const, icon: KIND_ICONS.list, model: model.name };
      }),
    })).filter(section => section.items.length);
    const own = reports.filter(report => reportApp(schema, report) === key);
    if (own.length) sections.push({ key: 'reports', label: 'Reports', icon: KIND_ICONS.report,
      items: own.map(report => ({ key: `report:${report.name}`, label: report.label, href: links.report(report.name), kind: 'report' as const, icon: KIND_ICONS.report })) });
    return { key: key || 'app', label, icon: SHELL_ICONS.workspace, tint: tintFor(key || label), sections };
  });
  return { workspaces: workspaces.filter(workspace => workspace.sections.length) };
}

/** The address parts that pick out a shortcut among others of the same page: the view, the list tab and the filters. */
const MATCHED = ['view', 'tab', 'f'];
const pathOf = (href: string) => href.split(/[?#]/)[0].replace(/\/$/, '') || '/';
const queryOf = (href: string) => new URLSearchParams(href.includes('?') ? href.slice(href.indexOf('?') + 1).split('#')[0] : '');
/** A query value compared by meaning: ?f= as parsed JSON, so spacing and escaping don't matter. */
function same(key: string, a: string | null, b: string | null): boolean {
  if (a === b) return true;
  if (key !== 'f' || a === null || b === null) return false;
  try { return JSON.stringify(JSON.parse(a)) === JSON.stringify(JSON.parse(b)); } catch { return false; }
}

/** Two queries with the same parts and values, in any order. */
function sameQuery(a: URLSearchParams, b: URLSearchParams): boolean {
  const keys = new Set([...a.keys(), ...b.keys()]);
  return [...keys].every(key => same(key, a.get(key), b.get(key)));
}

/**
 * The shortcut an address belongs to, if any: the one it opens exactly. Its path must equal the shortcut's, and
 * the view, tab and filters must be exactly the shortcut's, none more and none fewer (search, sort and page don't
 * count): "Tasks" at /m/task and "Open tasks" at /m/task?f=[...] each mark only their own address, and another
 * filter, or the list's default tab reached without ?tab=, marks neither. A record marks none: a page under a
 * list (a record, a new record) or a record open in the list's side panel (?open=). Endpoint shortcuts never match. On a tie, a shortcut of `prefer` (the workspace
 * shown) wins, so a page two workspaces share keeps the sidebar as it is.
 * A link (a URL item) matches only its own address, every query part included: "All reports" at /?explorer=reports
 * is not marked on /?explorer=data or on any other page of the root path.
 */
export function activeShortcut(nav: WorkspaceNav, path: string, prefer?: string): { workspace: Workspace; section: NavSection; item: NavShortcut } | null {
  let best: { workspace: Workspace; section: NavSection; item: NavShortcut } | null = null, score = -Infinity;
  const bare = pathOf(path), query = queryOf(path);
  for (const workspace of nav.workspaces) for (const section of workspace.sections) for (const item of section.items) {
    if (item.api || item.external || !item.href) continue;
    const target = pathOf(item.href), own = queryOf(item.href);
    if (bare !== target) continue;
    if (item.kind === 'link' ? !sameQuery(own, query) : query.has('open') || !MATCHED.every(key => same(key, own.get(key), query.get(key)))) continue;
    const mine = workspace.key === prefer ? 1 : 0;
    if (mine > score) { best = { workspace, section, item }; score = mine; }
  }
  return best;
}

/**
 * The workspace a page belongs to: the first declared one holding a shortcut to its path (a list with any tab
 * or filter, a record under it, a report) or, for a URL shortcut, to its exact address. Null for a page no
 * workspace holds (Docs, Settings, the start page). The breadcrumb names it, and a fresh tab opens on it.
 */
export function homeWorkspace(nav: WorkspaceNav, path: string): Workspace | null {
  const bare = pathOf(path), query = queryOf(path);
  return nav.workspaces.find(workspace => workspace.sections.some(section => section.items.some(item => {
    if (item.api || item.external || !item.href) return false;
    const target = pathOf(item.href);
    if (item.kind === 'link') return bare === target && sameQuery(queryOf(item.href), query);
    return bare === target || bare.startsWith(target + '/');
  }))) ?? null;
}

/** sessionStorage, or null where the browser blocks it. */
function tabStorage(): Storage | null {
  try { return typeof sessionStorage === 'undefined' ? null : sessionStorage; } catch { return null; }
}

/**
 * The workspace the sidebar shows. Only the Workspace switcher and the breadcrumb's workspace crumb change it:
 * opening a page of another workspace keeps it. It is kept per browser tab in sessionStorage, so a reload keeps
 * it and a new tab does not. A tab without one (a new tab, a pasted link, a bookmark) opens on the page's own
 * workspace, else on `fallback` (the person's last choice, kept on the device for the start page), else the
 * first. Blocked storage only means nothing is remembered.
 */
export function chosenWorkspace(user: string, nav: WorkspaceNav, path: string, fallback: Cell<string>): Cell<string> {
  const key = `evlet.${user}.nav.workspace`, storage = tabStorage();
  const known = (value: string | null | undefined): value is string => Boolean(value) && nav.workspaces.some(workspace => workspace.key === value);
  let stored: string | null = null;
  try { stored = storage?.getItem(key) ?? null; } catch { /* blocked */ }
  const start = known(stored) ? stored : homeWorkspace(nav, path)?.key ?? (known(fallback.peek()) ? fallback.peek() : nav.workspaces[0]?.key ?? '');
  const chosen = cell(start, { name: 'nav.workspace' });
  // A choice also becomes the start page's default; opening a tab on a page does not.
  let first = true;
  effect(() => {
    const value = chosen.get();
    try { storage?.setItem(key, value); } catch { /* blocked */ }
    if (!first && value) fallback.set(value);
    first = false;
  });
  return chosen;
}

// The workspaces in /api/schema change when someone saves a workspace override: the editor reads the
// schema again and hands the new list here, and the shell rebuilds the sidebar from it.
const versions = new WeakMap<AppContext, Cell<number>>();
export function workspacesVersion(ctx: AppContext): Cell<number> {
  let found = versions.get(ctx);
  if (!found) versions.set(ctx, found = cell(0, { name: 'nav.workspaces version' }));
  return found;
}
export function replaceWorkspaces(ctx: AppContext, workspaces: WorkspaceSchema[] | undefined) {
  ctx.schema.schema.workspaces = workspaces;
  const version = workspacesVersion(ctx);
  version.set(version.peek() + 1);
}

// Record counts beside models, fetched by the shell when the person turned them on in Settings.
// The Explorer reads the same numbers and never asks for its own.
const counts = new WeakMap<AppContext, Cell<Record<string, number>>>();
export function modelCounts(ctx: AppContext): Cell<Record<string, number>> {
  let found = counts.get(ctx);
  if (!found) counts.set(ctx, found = cell<Record<string, number>>({}, { name: 'nav.counts' }));
  return found;
}

// Badge counts of the shortcuts that declare a badge filter (GET /api/_nav/badges), by workspace and item key. The
// shell asks once the sidebar shows a workspace, and again on navigation at most every BADGE_EVERY ms.
export interface NavBadge { count: number; more: boolean; partial: boolean }
export const BADGE_EVERY = 30_000;
const badgeCells = new WeakMap<AppContext, Cell<Record<string, Record<string, NavBadge>>>>();
export function navBadges(ctx: AppContext): Cell<Record<string, Record<string, NavBadge>>> {
  let found = badgeCells.get(ctx);
  if (!found) badgeCells.set(ctx, found = cell<Record<string, Record<string, NavBadge>>>({}, { name: 'nav.badges' }));
  return found;
}

/** How a badge reads: nothing for 0, "99+" from the cap on, else the number found. */
export function badgeText(badge: NavBadge | undefined): string | null {
  if (!badge || (!badge.more && badge.count <= 0)) return null;
  return badge.more || badge.count > 99 ? '99+' : String(badge.count);
}

// GET /api/_settings/me says whether this person may customize workspaces (`customize_workspaces`, the
// routes' own check), so the switcher never asks the routes just to find out.
const access = new WeakMap<AppContext, Cell<boolean>>();
export function customizeAccess(ctx: AppContext): Cell<boolean> {
  let found = access.get(ctx);
  if (!found) access.set(ctx, found = cell(ctx.me.peek()?.customize_workspaces === true, { name: 'workspaces.customize' }));
  return found;
}
