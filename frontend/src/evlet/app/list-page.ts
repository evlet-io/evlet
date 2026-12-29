// The generated list page of a model: tabs, search and filters (filters.ts), measures, a table or a State board.
// Search, sort, page, view, tab and filters live in the address, so a link opens the same list. The server filters
// and sorts; the browser never works on a partial list.

import { each, html, match, when, type Child } from '../dom';
import { ApiError, type RecordData } from '../api';
import type { ListTabCounts } from './client';
import { batch, cell, derive, effect, onCleanup, untrack } from '../reactive';
import { Button, CountBadge, EmptyState, Icon, IconButton, SearchInput, SegmentedControl, SummaryStrip, type StatProps } from '../ui/base';
import { currencyIn, displayValue, placesIn, localField, stateTint, statusTint } from '../ui/fields';
import type { Tint } from '../ui/core';
import { closeDialogs, DialogFooter, MenuButton, openModal, toast } from '../ui/layers';
import { Board, BoardCard, BulkBar, PageHeader, Toolbar, type BoardColumn, type BoardTotal } from '../ui/list';
import { StatusBadge, Tabs } from '../ui/doc';
import { DataTable, emptyPrefs, type Column, type Sort, type TablePrefs } from '../ui/table';
import { can, type FieldSchema } from '../model/schema';
import type { AppContext } from './context';
import { compact, FilterBar, filterBuilder, FilterPanel, type SavedFilter } from './filters';
import { openImport } from './import-dialog';
import { displayOf, fieldOf, formatOf, identity, isStateField, keyFields, listFields, measureIcon, measureLabel, measureView, MEASURE_TONES, LIST_KEYS, lockedColor, REPORT_ICON, reportsFor, trendValues, numberField, screenModel, stateLook, stepLabel, stepOf, titleOf, type ScreenModel } from './meta';
import { SCREEN_KEYS, useShortcuts } from './shortcuts';
import { ariaKeys, withShortcut } from '../ui/shortcuts';

export const PAGE_SIZE = 50;
const BOARD_SIZE = 100;
/** Phones show a list as stacked cards (title, number, amount, status and two key fields), not the desktop table. */
export const PHONE_LIST = '(max-width: 640px)';
const phoneMedia = () => { try { return window.matchMedia?.(PHONE_LIST) ?? null; } catch { return null; } };

/** Bulk changes send at most this many requests at once. */
const BULK_AT_ONCE = 4;

/** The icon before a record's first value: a ban, a lock or a pencil by state; an empty slot otherwise. */
export function StateIcon(look: ReturnType<typeof stateLook>): HTMLElement {
  const icon = look === 'cancelled' ? ['ban', 'Cancelled'] : look === 'locked' ? ['lock', 'Locked'] : look === 'draft' ? ['pencil', 'Draft'] : null;
  return (icon ? html`<span class="ev-state-ic" role="img" aria-label=${icon[1]}>${Icon(icon[0], { size: 'xs' })}</span>`
    : html`<span class="ev-state-ic" aria-hidden="true"></span>`) as HTMLElement;
}

/** The mark before a board card's title: a coloured lock pill for a locked step with a colour, else its StateIcon. */
export function StateMark(model: ScreenModel, value: unknown): HTMLElement {
  const color = lockedColor(model, value);
  if (!color) return StateIcon(stateLook(model, value));
  const label = stepLabel(model, String(value));
  return html`<span class=${`pill ev-status ev-status-lockpill ev-state-mark b-${color}`} role="img" aria-label=${`Locked: ${label}`}>${Icon('lock', { size: 'xs', className: 'ev-status-ic' })}${label}</span>` as HTMLElement;
}

/** A list cell: status badge for the State and Meta.status, record title for links, formatted value. */
export function cellView(ctx: AppContext, model: ScreenModel, meta: FieldSchema, row: () => RecordData): Child {
  if (isStateField(model, meta) || meta.name === model.status) return StatusBadge({
    value: () => { const value = row()[meta.name]; return value === null || value === undefined ? null : String(value); },
    tint: value => statusTint(meta, value), name: meta.label, ...(isStateField(model, meta) ? { label: (value: string) => stepLabel(model, value),
      look: (value: string) => lockedColor(model, value) ? 'locked-pill' as const : 'pill' as const } : {}) });
  if (meta.type === 'link' || meta.type === 'tags' || meta.type === 'boolean' || meta.type === 'state') {
    const field = localField(meta as any, untrack(() => row()[meta.name]), {});
    effect(() => field.value.set(row()[meta.name]));
    return displayValue(field, { links: ctx.links, empty: '' });
  }
  // A Currency field whose code comes from the record (or a record it links to) shows that code.
  if (meta.type === 'currency') return () => { const value = (field: string) => row()[field];
    return displayOf(meta, row()[meta.name], currencyIn(meta, value, ctx.links), placesIn(meta, value, ctx.links)); };
  return () => formatOf(meta, row()[meta.name]);
}

export function ListPage(ctx: AppContext, name: string): HTMLElement {
  const { api, router } = ctx;
  const model = screenModel(ctx.schema, name);
  const { icon, tint } = identity(model);
  const state = model.state && fieldOf(model, model.state.field) ? model.state : null;
  const stateKeys = state ? state.steps.map(step => step.key) : [];
  // A board only when the model opts in (Meta.board) for its State field; otherwise the list is a table.
  const boarded = state && model.board === state.field ? state : null;
  const canCreate = can(model, 'create');
  const canDelete = can(model, 'delete');
  const fields = listFields(model);
  const start = router.route.peek()?.query ?? {};
  ctx.crumbs.set([{ label: model.plural }]);

  // ---------- the list's state, from and to the address ----------

  const q = cell(start.q ?? '', { name: `${name}.q` });
  const sortFromUrl = (value: string | undefined): Sort => !value ? null : value.startsWith('-') ? { key: value.slice(1), dir: 'desc' } : { key: value, dir: 'asc' };
  const sort = cell<Sort>(sortFromUrl(start.sort), { name: `${name}.sort` });
  const page = cell(Math.max(1, Number(start.page) || 1), { name: `${name}.page` });
  const view = cell<'list' | 'board'>(boarded && start.view === 'board' ? 'board' : 'list', { name: `${name}.view` });
  // ---------- list tabs: one per state of the model's State ----------
  const tabbed = Boolean(state && model.list_tabs?.field === state.field);
  const fits = (value: string | undefined): value is string => Boolean(tabbed && value && (value === 'all' || stateKeys.includes(value)));
  const tab = cell(fits(start.tab) ? start.tab : 'all', { name: `${name}.tab` });
  const filters = filterBuilder(ctx.schema, model, start.f);
  const filtering = cell(false, { name: `${name}.filter panel` });
  const selection = cell(new Set<string | number>(), { name: `${name}.selection` });
  const query = cell(q.peek(), { name: `${name}.q (debounced)` });
  let typing: ReturnType<typeof setTimeout> | undefined;
  changes(() => q.get(), () => { clearTimeout(typing); typing = setTimeout(() => batch(() => { query.set(q.peek()); page.set(1); }), 250); });
  onCleanup(() => clearTimeout(typing));

  // The saved view's State is one more condition. Only equalities on distinct fields go as the shorter object form.
  const serverFilters = derive(() => compact([...filters.server.get(), ...(tab.get() !== 'all' ? [[state!.field, 'eq', tab.get()]] : [])]));
  changes(() => filters.server.get(), () => page.set(1));
  /** The list's part of the address it last wrote, to tell its own changes from a navigation to the same list. */
  let written = '';
  const ownPart = (query: Record<string, string>) => JSON.stringify(Object.entries(query).filter(([key]) => LIST_KEYS.includes(key)).sort());
  const rewrite = cell(0, { name: `${name}.rewrite address` });
  effect(() => {
    rewrite.get();
    const params: Record<string, string> = {};
    if (query.get()) params.q = query.get();
    const order = sort.get();
    if (order) params.sort = `${order.dir === 'desc' ? '-' : ''}${order.key}`;
    if (page.get() > 1) params.page = String(page.get());
    if (view.get() === 'board') params.view = 'board';
    if (tab.get() !== 'all') params.tab = tab.get();
    if (filters.address.get()) params.f = filters.address.get();
    const href = router.href('list', { model: name }, params);
    written = ownPart(params);
    untrack(() => { if (router.route.peek()?.name === 'list' && router.route.peek()?.params.model === name && href.endsWith(router.route.peek()!.url)) return; void router.navigate(href, { replace: true }); });
  });

  // ---------- data ----------

  const rows = cell<RecordData[]>([], { name: `${name}.rows` });
  const total = cell<number | null>(null, { name: `${name}.total` });
  const loading = cell(true), failure = cell<string | null>(null);
  const reload = cell(0);
  let ticket = 0;
  effect(() => {
    const board = view.get() === 'board';
    const request = { q: query.get() || undefined, filters: serverFilters.get(), limit: board ? BOARD_SIZE : PAGE_SIZE,
      offset: board ? 0 : (page.get() - 1) * PAGE_SIZE, orderBy: board ? undefined : sort.get() ? `${sort.get()!.dir === 'desc' ? '-' : ''}${sort.get()!.key}` : undefined };
    reload.get();
    const mine = ++ticket;
    loading.set(true);
    void api.list(name, request).then(result => {
      if (mine !== ticket) return;
      batch(() => { rows.set(result.items); total.set(result.total); failure.set(null); loading.set(false); selection.set(new Set()); });
      // A page past the end (after deletes or a narrower filter) goes back to the last page.
      if (!board && !result.items.length && result.total > 0 && page.peek() > 1) page.set(Math.ceil(result.total / PAGE_SIZE));
    }, (error: unknown) => {
      if (mine !== ticket || (error instanceof ApiError && error.kind === 'aborted')) return;
      batch(() => { failure.set(error instanceof ApiError ? error.message : 'The list could not be loaded.'); loading.set(false); });
    });
  });
  const refresh = () => reload.set(reload.peek() + 1);

  // Model-level measures follow the list's filters and its search box.
  const declared = (model.measures ?? []).filter(measure => !measure.per_record);
  const measures = cell<Record<string, unknown> | null>(null), measureCurrencies = cell<Record<string, string>>({});
  if (declared.length) effect(() => {
    let active = true;
    onCleanup(() => { active = false; });
    const current = serverFilters.get(), text = query.get();
    reload.get();
    void api.measures(name, current, text).then(result => {
      if (active) batch(() => { measureCurrencies.set(result.currencies); measures.set(result.values); });
    }, () => { if (active) measures.set(null); });
  });
  // Trend lines: one aggregate per measure, asked a moment after the filters settle; a failure hides the line.
  const trended = declared.slice(0, 4).filter(measure => measure.trend);
  const trends = cell<Record<string, number[]>>({}, { name: `${name}.trends` });
  let trendTicket = 0, trendTimer: ReturnType<typeof setTimeout> | undefined;
  if (trended.length) effect(() => {
    const current = serverFilters.get(), text = query.get();
    reload.get();
    const mine = ++trendTicket;
    clearTimeout(trendTimer);
    trendTimer = setTimeout(() => {
      for (const measure of trended) {
        const trend = measure.trend!;
        void api.aggregate(name, [measure.name], [`${trend.field}:${trend.grain}`], current, text).then(result => {
          if (mine !== trendTicket) return;
          const values = trendValues(result.items, result.group_by?.[0] ?? `${trend.field}__${trend.grain}`, measure, trend);
          const next = { ...trends.peek() };
          if (values) next[measure.name] = values; else delete next[measure.name];
          trends.set(next);
        }, () => { if (mine !== trendTicket) return; const next = { ...trends.peek() }; delete next[measure.name]; trends.set(next); });
      }
    }, 250);
  });
  onCleanup(() => clearTimeout(trendTimer));
  // Board column totals by state from one aggregate: a count and the board's sum measure.
  const sumMeasure = declared.find(measure => measure.function === 'sum' && measure.field && !measure.where) ?? declared.find(measure => measure.function === 'sum' && measure.field);
  const valueField = sumMeasure?.field ? fieldOf(model, sumMeasure.field) : undefined;
  const countName = sumMeasure?.name === 'n' ? 'records' : 'n';
  const grouped = cell<Array<Record<string, unknown>> | null>(null);
  const totalsTick = cell(0);
  let aggregateTicket = 0;
  if (state) effect(() => {
    if (view.get() !== 'board') return;
    // The totals per state follow every filter but the tab.
    const others = compact(filters.server.get());
    const text = query.get();
    reload.get();
    totalsTick.get();
    const mine = ++aggregateTicket;
    void api.aggregate(name, [`${countName}:count`, ...(sumMeasure ? [sumMeasure.name] : [])], [state.field], others, text)
      .then(result => { if (mine === aggregateTicket) grouped.set(result.items); }, () => { if (mine === aggregateTicket) grouped.set(null); });
  });
  // Tab counts follow every filter but the tab, and the search box.
  const tabCounts = cell<ListTabCounts | null>(null, { name: `${name}.tab counts` });
  let countsTicket = 0;
  if (tabbed) effect(() => {
    const others = compact(filters.server.get());
    const text = query.get();
    reload.get();
    totalsTick.get();
    const mine = ++countsTicket;
    void api.listTabs(name, others, text).then(result => { if (mine === countsTicket) tabCounts.set(result); }, () => { if (mine === countsTicket) tabCounts.set(null); });
  });
  const counts = derive(() => { const result = tabCounts.get(); return result ? Object.fromEntries(result.items.map(item => [item.value, item.count])) : null; });
  const boardTotals = derive<Record<string, BoardTotal> | null>(() => {
    const items = grouped.get();
    if (!items || !state) return null;
    const amountOf = (item: Record<string, unknown> | undefined) => sumMeasure ? item?.[sumMeasure.name] ?? '0' : null;
    const all = items.reduce((sum, item) => sum + (Number(amountOf(item)) || 0), 0);
    return Object.fromEntries(stateKeys.map(value => {
      const item = items.find(entry => String(entry[state.field]) === value);
      const amount = amountOf(item);
      return [value, { count: Number(item?.[countName] ?? 0), amount: valueField && amount !== null ? displayOf(valueField, amount) : undefined,
        share: all ? (Number(amount) || 0) / all * 100 : 0 }];
    }));
  });

  // ---------- header, views and toolbar ----------

  const create = () => void router.go('create', { model: name });
  // New, with its shortcut (Alt+N, or C) in the tooltip.
  const newButton = () => {
    const button = Button({ label: `New ${model.label.toLowerCase()}`, icon: 'plus', variant: 'primary', hideLabelOnPhone: true, onClick: create,
      tip: withShortcut(`New ${model.label.toLowerCase()}`, SCREEN_KEYS.create) });
    button.setAttribute('aria-keyshortcuts', `${ariaKeys(SCREEN_KEYS.create)} C`);
    return button;
  };
  if (canCreate) ctx.createHere.set(create);
  onCleanup(() => { if (ctx.createHere.peek() === create) ctx.createHere.set(null); });

  const filterButton = Button({ label: 'Filter', icon: 'sliders-horizontal', hideLabelOnPhone: true, onClick: () => filtering.set(!filtering.peek()) });
  filterButton.setAttribute('aria-controls', `ev-${name}-filters`);
  effect(() => filterButton.setAttribute('aria-expanded', String(filtering.get())));
  filterButton.append(CountBadge({ count: () => filters.active.get().length, tone: 'filled', label: 'Active filters' }));
  effect(() => { filterButton.classList.toggle('has-filters', filters.active.get().length > 0); });

  // With list tabs each tab carries its own count, so the title has none.
  const header = PageHeader({ icon, tint, title: model.plural, count: tabbed ? undefined : () => total.get(), actions: [
    boarded ? SegmentedControl({ options: [{ value: 'list', label: 'List', icon: 'list' }, { value: 'board', label: 'Board', icon: 'kanban' }], value: view, label: 'View',
      onChange: next => batch(() => { view.set(next); selection.set(new Set()); }) }) : null,
    filters.fields.length ? filterButton : null,
    // Reports declared for this model (Report.model) open from here.
    reportsFor(ctx, name).length ? MenuButton({ label: 'Reports', icon: REPORT_ICON, hideLabelOnPhone: true, menuLabel: `${model.label} reports`,
      items: reportsFor(ctx, name).map(report => ({ label: report.label, icon: REPORT_ICON, tint: 'rose' as const, onSelect: () => void router.go('report', { report: report.name }) })) }) : null,
    // Meta.importable, for a role that may create: Import (CSV) checks the file, then creates every record or none.
    canCreate && ctx.schema.model(name)?.importable ? Button({ label: 'Import', icon: 'upload', hideLabelOnPhone: true,
      onClick: () => void openImport(ctx, name, model.plural, refresh) }) : null,
    canCreate ? newButton() : null,
  ].filter(Boolean) as Child[] });

  const tabCount = (value: string) => () => tabCounts.get() ? value === 'all' ? tabCounts.get()!.total : counts.get()![value] ?? 0 : tab.get() === value ? total.get() : null;
  /** A tab's dot: the colour its step shows in the list's badges. */
  const tabTint = (value: string): Tint | undefined => stepOf(model, value)?.color ?? stateTint(value);
  const tabs = tabbed ? () => {
    return untrack(() => Tabs({ label: `${model.plural} by ${fieldOf(model, state!.field)!.label.toLowerCase()}`, active: tab, idPrefix: `ev-${name}-views`, pills: true, tabs: [
      { id: 'all', label: `All ${model.plural.toLowerCase()}`, count: tabCount('all') },
      ...stateKeys.map(value => ({ id: value, label: stepLabel(model, value), count: tabCount(value), tint: tabTint(value) })),
    ] }));
  } : null;
  changes(() => tab.get(), () => batch(() => { page.set(1); selection.set(new Set()); }));
  // A navigation to this list with another query opens what it names, without rebuilding the page.
  changes(() => router.route.get(), () => {
    const route = router.route.peek();
    if (route?.name !== 'list' || route.params.model !== name || ownPart(route.query) === written) return;
    const next = route.query;
    batch(() => {
      q.set(next.q ?? ''); query.set(next.q ?? '');
      const order = sortFromUrl(next.sort);
      if (JSON.stringify(order) !== JSON.stringify(sort.peek())) sort.set(order);
      view.set(boarded && next.view === 'board' ? 'board' : 'list');
      tab.set(fits(next.tab) ? next.tab : 'all');
      if ((next.f ?? '') !== filters.address.peek()) { if (next.f) filters.load(next.f); else filters.clear(); }
      page.set(Math.max(1, Number(next.page) || 1));
      rewrite.set(rewrite.peek() + 1);
    });
  });

  const search = (model.search_fields ?? []).length ? SearchInput({ value: q, placeholder: `Search ${model.plural.toLowerCase()}`, label: `Search ${model.plural.toLowerCase()}` }) : null;
  if (search) {
    ctx.pageSearch.set(search.querySelector('input'));
    onCleanup(() => { if (ctx.pageSearch.peek()?.isConnected === false || ctx.pageSearch.peek() === search.querySelector('input')) ctx.pageSearch.set(null); });
  }
  const clearAll = () => batch(() => { filters.clear(); q.set(''); tab.set('all'); page.set(1); });
  // With list tabs, the search box ends the tab row, after More; the toolbar below keeps the filter chips and the count.
  const tabRow = tabs ? html`<div class="ev-tab-row">${tabs}${search}</div>` : null;
  const toolbar = Toolbar({ label: `${model.plural} tools`, left: [tabs ? null : search, FilterBar(filters, ctx.links, () => { filtering.set(true); })],
    right: [html`<span class="summary" aria-live="polite">${() => loading.get() ? 'Loading…' : total.get() === null ? '' : `${total.get()} ${total.get() === 1 ? model.label.toLowerCase() : model.plural.toLowerCase()}`}</span>`] });

  // Each measure is a card with an icon for its function, in its color= or else the next accent, with its trend line.
  const strip = declared.length ? when(() => measures.get() !== null, () => SummaryStrip(declared.slice(0, 4).map((measure, index) => ({
    label: measureLabel(measure), value: () => measureView(ctx.schema, model, measure, measures.get()?.[measure.name], measureCurrencies.get()),
    note: measure.where ? 'Filtered by a rule' : undefined, icon: measureIcon(model, measure), tone: measure.color ?? MEASURE_TONES[index],
    ...(measure.trend ? { trend: () => trends.get()[measure.name] ?? null, trendLabel: `last ${measure.trend.points} ${measure.trend.grain}s` } : {}),
  }) as StatProps))) : null;

  // ---------- table ----------

  const open = (row: RecordData) => void router.go('record', { model: name, id: String(row.id) });
  const numbered = numberField(model);
  const showNumber = numbered && numbered.name !== model.title_field && fields.some(meta => meta.name === numbered.name) ? numbered : null;
  // With a State, every row's first cell keeps room for the state icon, so the column stays aligned.
  const lookOf = (row: RecordData) => state ? stateLook(model, row[state.field]) : null;
  const isCancelled = (row: RecordData) => lookOf(row) === 'cancelled';
  const firstCell = (row: () => RecordData, content: Child) => html`<span class="ev-first">${state ? () => StateIcon(lookOf(row())) : null}<span class="ev-first-v">${content}</span></span>`;
  const columns: Column<RecordData>[] = fields.map((meta, index) => ({
    key: meta.name, label: meta.label, align: ['currency', 'decimal', 'integer', 'percent', 'duration'].includes(meta.type) ? 'right' : 'left',
    width: index === 0 ? 240 : meta.type === 'currency' ? 140 : 160, value: (row: RecordData) => row[meta.name],
    sortable: meta.stored !== false && meta.type !== 'tags' && meta.type !== 'longtext' && meta.type !== 'richtext' && meta.type !== 'image',
    render: index === 0 && meta.name === model.title_field
      ? (row: () => RecordData) => firstCell(row, html`<a class="ev-row-link" href=${() => router.href('record', { model: name, id: String(row().id) })}>${() => titleOf(model, row())}</a>`)
      : index === 0 ? (row: () => RecordData) => firstCell(row, cellView(ctx, model, meta, row)) : (row: () => RecordData) => cellView(ctx, model, meta, row),
  }));
  const onlyTab = derive(() => tab.get() !== 'all' && !query.get() && !filters.active.get().length);
  /** What a list shows while its rows load: placeholder lines, read out as "Loading projects". */
  const loadingRows = () => html`<div class="ev-list-loading" role="status" aria-label=${`Loading ${model.plural.toLowerCase()}`}>
    ${[0, 1, 2, 3, 4].map(() => html`<span class="ev-sk"></span>`)}</div>`;
  const tablePrefs = ctx.prefs.cell<TablePrefs>(`list.${name}`, emptyPrefs());
  const selectable = canDelete || Boolean(state?.rules.length);
  const amountField = fields.find(meta => meta.type === 'currency') ?? fields.find(meta => ['decimal', 'integer'].includes(meta.type));
  const table = () => DataTable<RecordData>({ columns, rows, key: row => row.id, label: model.plural, pinned: 1,
    selectable, selection, sort, serverSort: true, onOpen: row => open(row), prefs: tablePrefs, height: 640,
    rowClass: row => isCancelled(row) ? 'ev-row-cancelled' : null,
    // While rows load the table says so; it shows an empty state only once a load found nothing.
    // Empty only because of the tab: Clear filters would change nothing, so it offers All instead.
    empty: () => () => loading.get() && !failure.get() ? loadingRows()
      : onlyTab.get()
      ? EmptyState({ icon: 'search', tint: 'slate', title: `No ${model.plural.toLowerCase()} in this tab`, text: 'Choose another tab, or show them all.',
        action: Button({ label: `Show all ${model.plural.toLowerCase()}`, onClick: () => tab.set('all') }) })
      : EmptyState({ icon: 'search', tint: 'slate', title: `No ${model.plural.toLowerCase()} match`, text: 'Try a different search or clear the filters.',
        action: Button({ label: 'Clear filters', onClick: clearAll }) }) });
  changes(() => sort.get(), () => page.set(1));

  const pages = derive(() => Math.max(1, Math.ceil((total.get() ?? 0) / PAGE_SIZE)));
  const pager = html`<nav class="ev-pager" aria-label="Pages" hidden=${() => (total.get() ?? 0) <= PAGE_SIZE}>
    <span class="num">${() => { const from = (page.get() - 1) * PAGE_SIZE + 1; return `${from}–${Math.min(total.get() ?? 0, from + PAGE_SIZE - 1)} of ${total.get() ?? 0}`; }}</span>
    ${IconButton({ icon: 'chevron-left', tip: 'Previous page', disabled: () => page.get() <= 1, onClick: () => page.set(Math.max(1, page.peek() - 1)) })}
    ${IconButton({ icon: 'chevron-right', tip: 'Next page', disabled: () => page.get() >= pages.get(), onClick: () => page.set(Math.min(pages.peek(), page.peek() + 1)) })}</nav>`;

  // ---------- board ----------

  const keys = keyFields(model);
  const linkField = keys.find(meta => meta.type === 'link');
  const dateField = keys.find(meta => meta.type === 'date') ?? model.fields.find(meta => meta.type === 'date');
  const role = ctx.user.role;
  /** The rule that moves this row to a state: the first one from its current state that this role may use. */
  const ruleFor = (row: RecordData, to: string) => {
    const from = String(row[state!.field]), rules = state!.rules.filter(item => item.to === to && item.from.includes(from));
    return rules.find(item => !item.by || item.by.includes(role)) ?? rules[0];
  };
  const moveBlocked = (row: RecordData, to: string): string | null => {
    const from = String(row[state!.field]);
    const move = ruleFor(row, to);
    if (!move) return `${titleOf(model, row)} cannot move from ${stepLabel(model, from)} to ${stepLabel(model, to)}`;
    if (move.by && !move.by.includes(role)) return `Your role cannot use ${move.label}`;
    if (!can(model, 'update')) return 'You cannot change this record';
    // A move that asks for values or a remark is made from the record, where its dialog asks for them.
    const asked = [...(move.asks ?? []).map(field => fieldOf(model, field)?.label.toLowerCase() ?? field), ...(move.remark?.mode === 'required' ? [(move.remark.label ?? 'a remark').toLowerCase()] : [])];
    if (asked.length) return `Open ${titleOf(model, row)} to use ${move.label}: it asks for ${asked.join(' and ')}`;
    return null;
  };
  const setRow = (id: string, next: RecordData) => rows.set(rows.peek().map(item => item.id === id ? next : item));
  const moveRecord = async (row: RecordData, to: string): Promise<boolean> => {
    try {
      const { etag } = await api.get(name, row.id);
      const { data } = await api.move(name, row.id, ruleFor(row, to)!.key, etag);
      setRow(row.id, data);
      totalsTick.set(totalsTick.peek() + 1);
      return true;
    } catch (error) {
      toast(error instanceof ApiError ? error.message : 'The move failed.', { tone: 'error' });
      return false;
    }
  };
  // A state's tab shows that one column.
  const boardOnly = derive(() => state && tabbed ? tab.get() : 'all');
  const boardView = (only: string) => state ? Board<RecordData>({
    label: `${model.plural} by ${state.field}`, columns: stateKeys.filter(value => only === 'all' || value === only).map(value => ({ value, label: stepLabel(model, value), tint: stepOf(model, value)?.color ?? stateTint(value) }) as BoardColumn),
    cards: rows, key: row => row.id, group: row => String(row[state.field]),
    totals: () => boardTotals.get(), amounts: Boolean(valueField),
    card: row => BoardCard({ title: () => titleOf(model, row()), tint, cancelled: () => isCancelled(row()), mark: state ? () => StateMark(model, row()[state.field]) : undefined,
      company: linkField ? () => { const id = row()[linkField.name]; return id ? ctx.links.title(linkField.target!, String(id)).get() ?? '' : ''; } : undefined,
      value: valueField ? () => { const value = (field: string) => row()[field];
        return displayOf(valueField, row()[valueField.name], currencyIn(valueField, value, ctx.links), placesIn(valueField, value, ctx.links)); } : undefined,
      date: dateField ? () => formatOf(dateField, row()[dateField.name]) : undefined,
      onOpen: () => open(row()) }),
    canMove: moveBlocked,
    onMove: (row, to) => {
      const before = row;
      // Shown in the new column at once; put back if the server refuses the move.
      setRow(row.id, { ...row, [state.field]: to });
      void moveRecord(before, to).then(done => { if (!done && rows.peek().some(item => item.id === before.id)) setRow(before.id, before); });
      return null;
    },
  }) : null;

  // ---------- bulk ----------

  const chosen = () => rows.peek().filter(row => selection.peek().has(row.id));
  const noun = (count: number) => count === 1 ? model.label.toLowerCase() : model.plural.toLowerCase();
  // Bulk changes stop when the page is left, and skip records whose shown values changed since the list loaded.
  const leaving = new AbortController();
  onCleanup(() => leaving.abort());
  const progress = cell('', { name: `${name}.bulk progress` });
  const shown = [...new Set([...fields.map(meta => meta.name), ...(state ? [state.field] : [])])];
  const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  /** The record's current ETag, or null when its shown values changed since the list loaded. */
  const unchangedEtag = async (row: RecordData): Promise<string | null> => {
    const { data, etag } = await api.get(name, row.id, leaving.signal);
    return shown.every(field => same(row[field], data[field])) ? etag : null;
  };
  type Outcome = { kind: 'done' } | { kind: 'changed' } | { kind: 'refused'; text: string };
  const runBulk = async (list: RecordData[], verb: string, work: (row: RecordData) => Promise<Outcome>): Promise<Outcome[] | null> => {
    const results: Outcome[] = [];
    let next = 0;
    progress.set(`${verb} 0 of ${list.length}…`);
    const worker = async () => {
      while (next < list.length && !leaving.signal.aborted) {
        const outcome = await work(list[next++]);
        if (leaving.signal.aborted) return;
        results.push(outcome);
        progress.set(`${verb} ${results.length} of ${list.length}…`);
      }
    };
    await Promise.all(Array.from({ length: Math.min(BULK_AT_ONCE, list.length) }, worker));
    if (leaving.signal.aborted) return null;
    progress.set('');
    return results;
  };
  const report = (results: Outcome[], done: string, refusedText: string) => {
    const changed = results.filter(item => item.kind === 'changed').length;
    const refused = results.flatMap(item => item.kind === 'refused' ? [item.text] : []);
    const parts = [done];
    if (changed) parts.push(`${changed} ${noun(changed)} changed since you loaded the list, so ${changed === 1 ? 'it was left as it is' : 'they were left as they are'}.`);
    if (refused.length) parts.push(`${refused.length} ${refusedText}. ${refused[0]}`);
    toast(parts.join(' '), { icon: changed || refused.length ? 'info' : 'check' });
    refresh();
  };
  const bulkDelete = () => {
    const list = chosen();
    openModal({ title: `Delete ${list.length} ${noun(list.length)}?`, icon: 'trash-2', tint: 'rose', narrow: true,
      body: () => html`<p>This can’t be undone. Records that changed since you loaded the list, or that are locked, are left as they are.</p>`,
      footer: close => DialogFooter({ cancel: close, submit: { label: 'Delete', variant: 'danger', icon: 'trash-2', onClick: async () => {
        close();
        const results = await runBulk(list, 'Deleting', async row => {
          try {
            const etag = await unchangedEtag(row);
            if (etag === null) return { kind: 'changed' };
            if (leaving.signal.aborted) return { kind: 'refused', text: 'stopped' };
            await api.remove(name, row.id, etag);
            return { kind: 'done' };
          } catch (error) { return { kind: 'refused', text: `${titleOf(model, row)}: ${error instanceof ApiError ? error.message : 'not deleted'}` }; }
        });
        if (!results) return;
        const done = results.filter(item => item.kind === 'done').length;
        report(results, `Deleted ${done} ${noun(done)}.`, 'not deleted');
      } } }) });
  };
  const bulkMove = () => {
    const list = chosen();
    const targets = stateKeys.filter(value => list.some(row => !moveBlocked(row, value)));
    openModal({ title: `Move ${list.length} selected`, icon: 'arrow-right', tint: 'blue', narrow: true,
      body: close => targets.length ? html`<div class="ev-choices">${targets.map(value => Button({ label: stepLabel(model, value), onClick: async () => {
        close();
        const results = await runBulk(list, 'Moving', async row => {
          const why = moveBlocked(row, value);
          if (why) return { kind: 'refused', text: why };
          try {
            const etag = await unchangedEtag(row);
            if (etag === null) return { kind: 'changed' };
            if (leaving.signal.aborted) return { kind: 'refused', text: 'stopped' };
            const { data } = await api.move(name, row.id, ruleFor(row, value)!.key, etag);
            setRow(row.id, data);
            return { kind: 'done' };
          } catch (error) { return { kind: 'refused', text: `${titleOf(model, row)}: ${error instanceof ApiError ? error.message : 'not moved'}` }; }
        });
        if (!results) return;
        const done = results.filter(item => item.kind === 'done').length;
        report(results, `Moved ${done} to ${stepLabel(model, value)}.`, 'could not move');
      } }))}</div>` : html`<p>None of the selected records has a move it can make now.</p>` });
  };
  const bulk = selectable ? BulkBar({ count: () => selection.get().size, noun: model.plural.toLowerCase(), onClear: () => selection.set(new Set()), actions: [
    ...(state?.rules.length ? [{ label: 'Move', icon: 'arrow-right', onClick: bulkMove }] : []),
    ...(canDelete ? [{ label: 'Delete', icon: 'trash-2', onClick: bulkDelete }] : []),
  ] }) : null;
  onCleanup(() => closeDialogs());

  const body = () => {
    if (failure.peek()) return EmptyState({ icon: 'info', tint: 'rose', title: `${model.plural} could not be loaded`, text: () => failure.get() ?? '', action: Button({ label: 'Try again', onClick: refresh }) });
    return EmptyState({ icon, tint, title: `No ${model.plural.toLowerCase()} yet`, text: canCreate ? `Add the first ${model.label.toLowerCase()} to get started.` : `${model.plural} you can see show up here.`,
        action: canCreate ? Button({ label: `New ${model.label.toLowerCase()}`, icon: 'plus', variant: 'primary', onClick: create }) : undefined });
  };
  // ---------- phones: cards ----------

  const media = phoneMedia();
  const phone = cell(Boolean(media?.matches), { name: `${name}.phone` });
  const onPhone = () => phone.set(Boolean(media?.matches));
  media?.addEventListener?.('change', onPhone);
  onCleanup(() => media?.removeEventListener?.('change', onPhone));
  // A card's third line: the first two key fields the first two lines leave out.
  const shownOnCard = new Set([model.title_field, showNumber?.name, amountField?.name, state?.field].filter(Boolean));
  const cardFields = keyFields(model).filter(meta => !shownOnCard.has(meta.name) && fields.some(item => item.name === meta.name)).slice(0, 2);
  const cardRows = () => {
    const stateMeta = state ? fieldOf(model, state.field) : undefined;
    const element = html`<div class="ev-compact ev-cards-list" data-layout="cards" role="listbox" aria-label=${model.plural}>${each(rows, row => row.id, row => html`<div role="option" class="ev-crow"
      data-key=${String(row().id)} class:ev-row-cancelled=${() => isCancelled(row())} aria-selected="false" tabindex=${() => rows.get()[0] === row() ? '0' : '-1'}
      on:click=${() => open(row())} on:keydown=${(event: KeyboardEvent) => { if (event.key === 'Enter') { event.preventDefault(); open(row()); } }}>
      <span class="l1">${firstCell(row, html`<b>${() => titleOf(model, row())}</b>`)}${amountField ? html`<span class="num">${cellView(ctx, model, amountField, row)}</span>` : null}</span>
      <span class="l2">${showNumber ? html`<span class="mono">${() => String(row()[showNumber.name] ?? '')}</span>` : html`<span></span>`}${stateMeta ? cellView(ctx, model, stateMeta, row) : null}</span>${cardFields.length
        ? html`<span class="l3">${cardFields.map(meta => html`<span class="ev-card-kv"><span class="muted">${meta.label}</span> ${cellView(ctx, model, meta, row)}</span>`)}</span>` : null}</div>`,
      { fallback: () => () => loading.get() && !failure.get() ? loadingRows() : html`<p class="muted ev-note">No ${model.plural.toLowerCase()} match.</p>` })}</div>` as HTMLElement;
    element.addEventListener('keydown', event => {
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      const items = [...element.querySelectorAll<HTMLElement>('[role="option"]')], at = items.indexOf(event.target as HTMLElement);
      const next = items[at + (event.key === 'ArrowDown' ? 1 : -1)];
      if (at < 0 || !next) return;
      event.preventDefault();
      next.focus();
    });
    return element;
  };

  // The table and board are built once per view; loads only change their rows.
  // The board shows its empty columns only after a load: before the first one it shows the loading lines.
  const mode = derive(() => failure.get() ? 'error'
    : loading.get() && total.get() === null && view.get() === 'board' ? 'loading'
    : !loading.get() && total.get() === 0 && !query.get() && !filters.active.get().length && tab.get() === 'all' ? 'empty'
    : view.get() === 'list' && phone.get() ? 'cards' : view.get());
  const content = html`<div class="ev-list-body" role=${tabs ? 'tabpanel' : null} id=${() => tabs ? `ev-${name}-views-${tab.get()}-panel` : null} aria-labelledby=${() => tabs ? `ev-${name}-views-${tab.get()}` : null}>
    ${match(mode, { error: () => body(), empty: () => body(), loading: () => loadingRows(), list: () => [table(), pager], cards: () => [cardRows(), pager],
      board: () => [state ? html`<p class="muted ev-note ev-board-note" hidden=${() => boardOnly.get() === 'all'}>${() => `Showing ${stepLabel(model, boardOnly.get()).toLowerCase()} ${model.plural.toLowerCase()} only. Choose All ${model.plural.toLowerCase()} to see every column.`}</p>` : null,
        match(boardOnly, Object.fromEntries(['all', ...stateKeys].map(value => [value, () => boardView(value)]))), when(() => (total.get() ?? 0) > BOARD_SIZE, () => html`<p class="muted ev-note">${() => `Showing the first ${BOARD_SIZE} of ${total.get()}. Use the list or a filter to see the rest.`}</p>`)] })}</div>`;

  const list = html`<div class="page ev-list" data-model=${name} aria-busy=${() => loading.get() ? 'true' : null}>${ctx.crumbBar?.()}${header}${strip}<p class="muted ev-progress" role="status" hidden=${() => !progress.get()}>${progress}</p>
    <div class="ev-list-card" class:ev-list-card-board=${() => mode.get() === 'board'}>${tabRow}${toolbar}${content}</div>${bulk}</div>` as HTMLElement;
  // The filter panel docks beside the list, inside the page: the list narrows, nothing covers it.
  const closeFilters = () => { filtering.set(false); queueMicrotask(() => filterButton.focus()); };
  const savedFilters = ctx.prefs.cell<SavedFilter[]>(`list.${name}.filters`, []);
  const main = html`<div class="ev-list-row" class:ev-filtering=${filtering}>${list}<div class="ev-filter-dock" id=${`ev-${name}-filters`}>${when(filtering,
    () => FilterPanel(filters, ctx.links, { onClose: closeFilters, saved: savedFilters, focus: true }))}</div></div>` as HTMLElement;
  // Alt+N opens a new record (docs/reference/ui-shell.md#keyboard-shortcuts); C, / and Enter on a row are the shell's and the table's.
  useShortcuts({ root: main, actions: () => ({ create: canCreate ? { label: `New ${model.label.toLowerCase()}`, run: create } : null }),
    help: () => [...(canCreate ? [['C', `New ${model.label.toLowerCase()}`] as [string, string]] : []), ...(search ? [['/', 'Search the list'] as [string, string]] : []),
      ['Enter', `Open the focused ${model.label.toLowerCase()}`]] });
  return main;
}

/** Run `then` when `value` changes, not on the first read. */
export function changes<T>(value: () => T, then: () => void) {
  let first = true;
  effect(() => { value(); if (first) { first = false; return; } untrack(then); });
}
