// List filters (docs/concepts/generated-ui.md, Filters): rows of field, condition and value, combined with AND.
// Rows on one child table form a group (any row, or no row). The server checks everything again.
// ?f= keeps the server's shape; a few browser conditions are translated on send (a time span becomes days in GST,
// "not equals" becomes "not in" so empty values match too).

import { each, html, type Child } from '../dom';
import { legacyRecordId } from '../ids';
import { cell, derive, effect, onCleanup, untrack, type Cell, type Readable } from '../reactive';
import { Button, FilterChip, Icon, IconButton } from '../ui/base';
import { Dropdown, rangePresets } from '../ui/pickers';
import { FieldControl, localField, type LinkSource } from '../ui/fields';
import { humanize } from '../ui/kinds';
import type { ChildSchema, FieldSchema, SchemaIndex } from '../model/schema';
import { formatOf, isStateField, type ScreenModel } from './meta';

export type Match = 'any' | 'none';
/** A row of the builder: field is a field name, or "table.field" for a child table's field. */
export interface FilterRow { id: number; field: string; op: string; value: unknown }
export interface FilterState { rows: FilterRow[]; matches: Record<string, Match> }
/** What the list routes take: an object of "field__operator" keys, or a list of conditions and child groups. */
export type ServerFilters = Record<string, unknown> | unknown[];

export interface FilterField { key: string; meta: FieldSchema; table: ChildSchema | null; label: string; group: string }

type ValueKind = 'none' | 'one' | 'two' | 'list' | 'span';
interface Condition { op: string; label: string; value: ValueKind; needs: string[] }
const condition = (op: string, label: string, value: ValueKind, needs: string[] = [op]): Condition => ({ op, label, value, needs });
const SET = [condition('set', 'is set', 'none', ['isnull']), condition('notset', 'is not set', 'none', ['isnull'])];
const TEXT = [condition('eq', 'equals', 'one'), condition('ne', 'not equals', 'one', ['nin']), condition('icontains', 'like', 'one'),
  condition('nicontains', 'not like', 'one'), ...SET, condition('in', 'in', 'list'), condition('nin', 'not in', 'list')];
const NUMBER = [condition('eq', '=', 'one'), condition('ne', '≠', 'one', ['nin']), condition('gt', '>', 'one'), condition('gte', '≥', 'one'),
  condition('lt', '<', 'one'), condition('lte', '≤', 'one'), condition('between', 'between', 'two'), ...SET];
const DATE = [condition('eq', 'on', 'one'), condition('lt', 'before', 'one'), condition('gt', 'after', 'one'), condition('between', 'between', 'two'),
  condition('timespan', 'timespan', 'span', ['between']), ...SET];
const MOMENT = [condition('lt', 'before', 'one'), condition('gt', 'after', 'one'), condition('between', 'between', 'two'), ...SET];
const LINK = [condition('eq', 'equals', 'one'), condition('ne', 'not equals', 'one', ['nin']), condition('in', 'in', 'list'), ...SET];
const CHOICE = [condition('in', 'in', 'list'), condition('nin', 'not in', 'list'), ...SET];
const CHECK = [condition('yes', 'is yes', 'none', ['eq']), condition('no', 'is no', 'none', ['eq'])];
const TAGS = [condition('contains', 'has', 'one'), ...SET];
const CONDITIONS: Record<string, Condition[]> = {
  text: TEXT, email: TEXT, url: TEXT, phone: TEXT, longtext: TEXT, richtext: TEXT,
  integer: NUMBER, decimal: NUMBER, currency: NUMBER, percent: NUMBER, duration: NUMBER,
  date: DATE, datetime: MOMENT, time: MOMENT, link: LINK, select: CHOICE, boolean: CHECK, tags: TAGS, multiselect: TAGS,
  // An Image field: there or not.
  image: SET,
};
const TEXTUAL = new Set(['text', 'email', 'url', 'phone', 'longtext', 'richtext', 'tags']);

/** The conditions a field offers: its type's, less any the server does not take for it. */
export function conditionsFor(meta: FieldSchema): Condition[] {
  const list = CONDITIONS[meta.type] ?? [];
  return meta.operators ? list.filter(item => item.needs.every(op => meta.operators!.includes(op))) : list;
}

/**
 * The condition a field starts with in the panel and the standard filters: equals for a Link or a number, the
 * choice for a Select, yes for a checkbox, a from–to range for a date or time, like for text.
 */
export function defaultOp(meta: FieldSchema): string {
  const list = conditionsFor(meta);
  const wanted = meta.type === 'boolean' ? 'yes' : meta.type === 'select' ? 'in' : meta.type === 'tags' || meta.type === 'multiselect' ? 'contains'
    : meta.type === 'date' || meta.type === 'datetime' || meta.type === 'time' ? 'between' : TEXTUAL.has(meta.type) ? 'icontains' : 'eq';
  return (list.find(item => item.op === wanted) ?? list[0])?.op ?? '';
}

/** Whether a value input holds something: not empty, and a range or list with at least one part. */
const hasValue = (value: unknown) => Array.isArray(value) ? value.some(filled) : filled(value);

/** Named time spans, by key ("this_week"), from the date range presets. */
const spanKey = (label: string) => label.toLowerCase().replace(/ /g, '_');
export const timespans = () => rangePresets().map(preset => ({ key: spanKey(preset.label), label: preset.label, range: preset.range }));

const filterable = (model: ScreenModel | null, meta: FieldSchema) => !meta.hidden && (!model || !isStateField(model, meta))
  && (meta.operators ? meta.operators.length > 0 : meta.stored !== false) && conditionsFor(meta).length > 0;

/** The fields a list can be filtered on: the model's, then each child table's that the role can read. */
export function filterFields(index: SchemaIndex, model: ScreenModel): FilterField[] {
  const own = model.fields.filter(meta => filterable(model, meta)).map(meta => ({ key: meta.name, meta, table: null, label: meta.label, group: model.label }));
  const children = (model.children ?? []).filter(table => table.filterable !== false).flatMap(table => {
    const child = index.schema.models.find(item => item.name === table.model);
    return (child?.fields ?? []).filter(meta => filterable(null, meta) && meta.name !== table.link)
      .map(meta => ({ key: `${table.name}.${meta.name}`, meta, table, label: `${table.label} → ${meta.label}`, group: table.label }));
  });
  return [...own, ...children];
}

const filled = (value: unknown) => value !== null && value !== undefined && value !== '';

/** Whether a row has a field, a condition and the value that condition needs. */
export function complete(fields: Map<string, FilterField>, row: FilterRow): boolean {
  const field = fields.get(row.field), kind = field && conditionsFor(field.meta).find(item => item.op === row.op)?.value;
  if (!kind) return false;
  if (kind === 'none') return true;
  if (kind === 'one') return filled(row.value);
  if (kind === 'span') return timespans().some(span => span.key === row.value);
  return Array.isArray(row.value) && row.value.length > 0 && (kind === 'list' || (row.value.length === 2 && row.value.every(filled)));
}

/** One row as the server's [field, operator, value]. */
function serverCondition(name: string, row: FilterRow): unknown[] {
  switch (row.op) {
    case 'set': return [name, 'isnull', false];
    case 'notset': return [name, 'isnull', true];
    case 'yes': return [name, 'eq', true];
    case 'no': return [name, 'eq', false];
    case 'ne': return [name, 'nin', [row.value]];
    case 'timespan': return [name, 'between', timespans().find(span => span.key === row.value)!.range];
    default: return [name, row.op, row.value];
  }
}

/** The complete rows, grouped as the address and the server take them; `server` turns browser conditions into server ones. */
export function encode(fields: Map<string, FilterField>, state: FilterState, server: boolean): unknown[] {
  const result: unknown[] = [];
  const groups = new Map<string, unknown[]>();
  for (const row of state.rows) {
    if (!complete(fields, row)) continue;
    const field = fields.get(row.field)!;
    const name = field.table ? field.meta.name : row.field;
    const entry = server ? serverCondition(name, row) : [name, row.op, row.value];
    if (!field.table) { result.push(entry); continue; }
    if (!groups.has(field.table.name)) {
      groups.set(field.table.name, []);
      result.push({ child: field.table.name, match: state.matches[field.table.name] ?? 'any', where: groups.get(field.table.name) });
    }
    groups.get(field.table.name)!.push(entry);
  }
  return result;
}

/** A list of only equality conditions on distinct parent fields as the shorter object form. */
export function compact(list: unknown[]): ServerFilters {
  const object: Record<string, unknown> = {};
  for (const entry of list) {
    if (!Array.isArray(entry) || entry[1] !== 'eq' || entry[0] in object || entry[2] === null) return list;
    object[entry[0] as string] = entry[2];
  }
  return object;
}

/** Rows from the address: the list form, or the object form ({"stage": "open"}). */
export function decode(fields: Map<string, FilterField>, text: string | undefined): FilterState {
  const state: FilterState = { rows: [], matches: {} };
  if (!text) return state;
  let id = 0;
  // A number (42) names the same record as '000000000001a'.
  const linkValue = (value: unknown): unknown => typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? legacyRecordId(String(value))
    : Array.isArray(value) ? value.map(linkValue) : value;
  const add = (field: string, op: string, value: unknown) => {
    const type = fields.get(field)?.meta.type;
    if (type === 'link') value = linkValue(value);
    // The server's list form, as a workspace shortcut sends it: a Boolean equality is "is yes" or "is no", a Select one "in".
    if (op === 'eq' && type === 'boolean' && typeof value === 'boolean') { op = value ? 'yes' : 'no'; value = null; }
    else if (op === 'eq' && type === 'select' && value !== null) { op = 'in'; value = [value]; }
    const row = { id: ++id, field, op, value };
    if (complete(fields, row)) state.rows.push(row);
  };
  try {
    const raw = JSON.parse(text) as unknown;
    if (Array.isArray(raw)) {
      for (const entry of raw) {
        if (Array.isArray(entry) && entry.length === 3 && typeof entry[0] === 'string' && typeof entry[1] === 'string') add(entry[0], entry[1], entry[2]);
        else if (entry && typeof entry === 'object' && typeof entry.child === 'string' && Array.isArray(entry.where)) {
          if (entry.match === 'none') state.matches[entry.child] = 'none';
          for (const item of entry.where) if (Array.isArray(item) && item.length === 3) add(`${entry.child}.${item[0]}`, String(item[1]), item[2]);
        }
      }
    } else if (raw && typeof raw === 'object') {
      for (const [name, value] of Object.entries(raw as Record<string, unknown>)) {
        const range = value as { gte?: string; lte?: string } | null;
        if (range && typeof range === 'object' && !Array.isArray(range)) add(name, 'between', [range.gte, range.lte]);
        else if (fields.get(name)?.meta.type === 'boolean') add(name, value ? 'yes' : 'no', null);
        else if (fields.get(name)?.meta.type === 'select') add(name, 'in', [value]);
        else add(name, 'eq', value);
      }
    }
  } catch { /* an address that is not JSON opens the list unfiltered */ }
  return state;
}

// ---------- labels ----------

/** "Status in Draft, Sent", "Prices → Rate > 50" or "No Prices row: Rate > 50". */
export function rowLabel(fields: Map<string, FilterField>, state: FilterState, row: FilterRow, links: LinkSource): () => string {
  const field = fields.get(row.field)!, meta = field.meta;
  const found = conditionsFor(meta).find(item => item.op === row.op)!;
  const one = (value: unknown): string => {
    if (meta.type === 'link' && meta.target && typeof value === 'string') return links.title(meta.target, value).get() ?? `#${value}`;
    if (meta.type === 'select' || meta.type === 'multiselect') return humanize(String(value));
    return TEXTUAL.has(meta.type) ? String(value) : formatOf(meta, value) || String(value);
  };
  return () => {
    const value = found.value === 'none' ? '' : found.value === 'span' ? timespans().find(span => span.key === row.value)?.label ?? ''
      : found.value === 'two' ? (row.value as unknown[]).map(one).join(' and ') : found.value === 'list' ? (row.value as unknown[]).map(one).join(', ') : one(row.value);
    const text = `${field.table ? meta.label : field.label} ${found.label}${value ? ` ${value}` : ''}`;
    if (!field.table) return text;
    return state.matches[field.table.name] === 'none' ? `No ${field.table.label} row: ${text}` : `${field.table.label} → ${text}`;
  };
}

// ---------- the builder ----------

export interface FilterBuilder {
  state: Cell<FilterState>;
  fields: FilterField[];
  byKey: Map<string, FilterField>;
  /** The complete rows: what the chips, the badge and the address show. */
  active: Readable<FilterRow[]>;
  /** The complete rows as the server takes them (a list). */
  server: Readable<unknown[]>;
  /** The complete rows for ?f= in the address, or '' for none. */
  address: Readable<string>;
  add(): void;
  remove(id: number): void;
  clear(): void;
  /** Replaces the rows with those of an address (`?f=`), as a saved filter keeps it. */
  load(text: string): void;
  /** Sets the one row of `field` with condition `op` to `value`, or removes it for an empty value (a standard filter). */
  put(field: string, op: string, value: unknown): void;
}

export function filterBuilder(index: SchemaIndex, model: ScreenModel, start: string | undefined): FilterBuilder {
  const fields = filterFields(index, model);
  const byKey = new Map(fields.map(field => [field.key, field]));
  const state = cell<FilterState>(decode(byKey, start), { name: `${model.name}.filters` });
  let next = Math.max(0, ...state.peek().rows.map(row => row.id));
  const active = derive(() => state.get().rows.filter(row => complete(byKey, row)));
  // Compared as text, so a change to a row that is not complete yet does not reload the list.
  const serverText = derive(() => JSON.stringify(encode(byKey, state.get(), true)));
  const server = derive(() => JSON.parse(serverText.get()) as unknown[]);
  const address = derive(() => { const list = encode(byKey, state.get(), false); return list.length ? JSON.stringify(list) : ''; });
  return {
    state, fields, byKey, active, server, address,
    add() { state.set({ ...state.peek(), rows: [...state.peek().rows, { id: ++next, field: '', op: '', value: null }] }); },
    remove(id) { state.set({ ...state.peek(), rows: state.peek().rows.filter(row => row.id !== id) }); },
    clear() { state.set({ rows: [], matches: {} }); },
    load(text) {
      const loaded = decode(byKey, text);
      state.set({ ...loaded, rows: loaded.rows.map(row => ({ ...row, id: ++next })) });
    },
    put(field, op, value) {
      const rows = state.peek().rows, at = rows.findIndex(row => row.field === field && row.op === op);
      const keep = hasValue(value);
      const row = { id: at >= 0 ? rows[at].id : ++next, field, op, value };
      const others = rows.filter((_, index) => index !== at);
      state.set({ ...state.peek(), rows: keep ? (at >= 0 ? rows.map((item, index) => index === at ? row : item) : [...others, row]) : others });
    },
  };
}

// ---------- standard filters ----------

/**
 * The model's fields marked standard_filter=True as small inputs beside the search box (docs/guides/lists.md). Each
 * is one row of the filters, so it shows as a chip, goes in ?f= and combines with the other rows; null without any.
 * `skip` leaves out a field the caller has fixed (the Link of a Related dialog).
 */
export function StandardFilters(builder: FilterBuilder, links: LinkSource, skip?: string): HTMLElement | null {
  const fields = builder.fields.filter(field => !field.table && field.key !== skip && field.meta.standard_filter && defaultOp(field.meta));
  if (!fields.length) return null;
  return html`<span class="ev-std-filters" role="group" aria-label="Standard filters">${fields.map(field => StandardFilter(builder, field, links))}</span>` as HTMLElement;
}

function StandardFilter(builder: FilterBuilder, field: FilterField, links: LinkSource): Child {
  const meta = field.meta, op = defaultOp(meta);
  const row = derive(() => builder.state.get().rows.find(item => item.field === field.key && item.op === op) ?? null);
  // A Select's row holds a list of one choice; the input shows the choice.
  const value = derive(() => { const found = row.get(); return found === null ? null : meta.type === 'select' && Array.isArray(found.value) ? found.value[0] ?? null : found.value; });
  const set = (next: unknown) => builder.put(field.key, op, meta.type === 'select' && filled(next) ? [next] : next);
  if (meta.type === 'boolean') return html`<label class="ev-std-filter ev-std-check"><input type="checkbox" prop:checked=${() => row.get() !== null}
    on:change=${(event: Event) => set((event.target as HTMLInputElement).checked ? true : null)}><span>${field.label}</span></label>`;
  if (TEXTUAL.has(meta.type) && meta.type !== 'tags') {
    const input = html`<input class="input" type="search" aria-label=${field.label} placeholder=${field.label} autocomplete="off"
      prop:value=${() => String(value.get() ?? '')} on:change=${(event: Event) => set((event.target as HTMLInputElement).value.trim() || null)}>`;
    return html`<span class="ev-std-filter">${input}</span>`;
  }
  // The field's own control (record picker, date picker, choice list), drawn again when the row changes elsewhere.
  const shown = derive(() => JSON.stringify(value.get() ?? null));
  // A date or time is a from–to range (two inputs); others the field's own control.
  const kind = conditionsFor(meta).find(item => item.op === op)?.value ?? 'one';
  if (kind !== 'one') return html`<span class="ev-std-filter ev-std-wide"><span class="ev-std-label">${field.label}</span>${() => { shown.get(); return untrack(() => ValueEditor({ ...field, meta: { ...meta, placeholder: field.label } }, kind, () => value.peek(), set, links)); }}</span>`;
  return html`<span class="ev-std-filter">${() => { shown.get(); return untrack(() => OneValue({ ...meta, placeholder: field.label }, () => value.peek(), set, links, field.label, 'std')); }}</span>`;
}

/** The active filters as removable chips, and Clear filters when there are any; `shown` leaves out rows an input already shows. */
export function FilterChips(builder: FilterBuilder, links: LinkSource, shown?: (row: FilterRow) => boolean): HTMLElement {
  const rows = shown ? derive(() => builder.active.get().filter(row => !shown(row))) : builder.active;
  return html`<span class="filters">${each(rows, row => row.id, row => FilterChip({
    label: () => rowLabel(builder.byKey, builder.state.get(), row(), links)(), onRemove: () => builder.remove(row().id) }))}${() => builder.active.get().length
    ? Button({ label: 'Clear filters', variant: 'ghost', size: 'small', onClick: () => builder.clear() }) : null}</span>` as HTMLElement;
}

/**
 * The row above a list's columns: its standard filters first, then the other filters' chips and Clear filters, on
 * one line. What does not fit ends in "+N more", which opens the filter panel; a phone shows two items at most.
 */
export function FilterBar(builder: FilterBuilder, links: LinkSource, onMore: () => void): HTMLElement {
  const hidden = cell(0, { name: 'filters.bar hidden' });
  const more = Button({ label: () => `+${hidden.get()} more`, variant: 'ghost', size: 'small', onClick: onMore });
  more.classList.add('ev-fbar-more');
  more.setAttribute('aria-label', 'More filters');
  // A row a standard input shows (its field, with the input's condition and, for a Select, one choice) is no chip too.
  const inputs = new Set(builder.fields.filter(field => !field.table && field.meta.standard_filter && defaultOp(field.meta)).map(field => field.key));
  const byInput = (row: FilterRow) => {
    const field = builder.byKey.get(row.field);
    if (!field || !inputs.has(row.field) || row.op !== defaultOp(field.meta)) return false;
    if (builder.state.peek().rows.find(item => item.field === row.field && item.op === row.op) !== row) return false;
    return field.meta.type !== 'select' || (Array.isArray(row.value) && row.value.length === 1);
  };
  const items = html`<div class="ev-fbar-items">${StandardFilters(builder, links)}${FilterChips(builder, links, byInput)}</div>` as HTMLElement;
  const bar = html`<div class="ev-fbar">${items}${more}</div>` as HTMLElement;
  more.hidden = true;
  const GAP = 6;
  const fit = () => {
    frame = 0;
    const list = [...items.querySelectorAll<HTMLElement>(':scope > .ev-std-filters > .ev-std-filter, :scope > .filters > *')];
    for (const item of list) item.classList.remove('ev-fit-hidden');
    more.hidden = true;
    const phone = typeof matchMedia === 'function' && matchMedia('(max-width: 760px)').matches;
    const limit = phone ? 2 : list.length;
    const widths = list.map(item => item.getBoundingClientRect().width);
    const total = widths.reduce((sum, width) => sum + width + GAP, 0) - GAP;
    if (list.length <= limit && total <= items.clientWidth + 1) { hidden.set(0); return; }
    more.hidden = false;
    const room = bar.clientWidth - more.getBoundingClientRect().width - GAP;
    let used = 0, shown = 0, full = false;
    list.forEach((item, index) => {
      if (!full && shown < limit && used + widths[index] <= room) { used += widths[index] + GAP; shown++; return; }
      full = true;
      item.classList.add('ev-fit-hidden');
    });
    hidden.set(list.length - shown);
  };
  let frame = 0;
  const schedule = () => { if (!frame) frame = typeof requestAnimationFrame === 'function' ? requestAnimationFrame(fit) : 0; };
  if (typeof ResizeObserver === 'function') { const sizes = new ResizeObserver(schedule); sizes.observe(bar); onCleanup(() => sizes.disconnect()); }
  const changes = new MutationObserver(schedule);
  changes.observe(items, { childList: true, subtree: true, characterData: true });
  onCleanup(() => { changes.disconnect(); if (frame && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(frame); });
  schedule();
  return bar;
}

/** A saved filter: the address form of the rows (`?f=`), under a name. Kept per person on the device. */
export interface SavedFilter { name: string; f: string }
export const MAX_SAVED_FILTERS = 20;

export interface FilterPanelOptions {
  /** Closes the panel; Escape inside it does the same. */
  onClose: () => void;
  /** The saved filters, usually a preference cell per list. */
  saved: Cell<SavedFilter[]>;
  /** False opens the panel without moving focus or adding a row (it came back after a record closed). */
  focus?: boolean;
}

/** Fields the panel draws at a time; the search narrows the rest. */
export const PANEL_FIELDS = 60;

/** The filter side panel: every filterable field with its value input, a search to narrow them, and the saved filters below. */
export function FilterPanel(builder: FilterBuilder, links: LinkSource, options: FilterPanelOptions): HTMLElement {
  const { onClose, saved, focus = true } = options;
  const { state } = builder;
  const update = (id: number, patch: Partial<FilterRow>) => state.set({ ...state.peek(), rows: state.peek().rows.map(row => row.id === id ? { ...row, ...patch } : row) });
  const addRow = (field: string, op: string, value: unknown) => {
    builder.add();
    const rows = state.peek().rows;
    update(rows[rows.length - 1].id, { field, op, value });
  };
  const kindOf = (meta: FieldSchema, op: string) => conditionsFor(meta).find(item => item.op === op)?.value ?? 'one';

  // One line per field: its label, the condition (the type's default until changed) and the value. Only a line with a
  // value (or a condition that needs none) is a filter row.
  const lineView = (field: FilterField) => {
    const meta = field.meta;
    const row = derive(() => state.get().rows.find(item => item.field === field.key) ?? null);
    const chosen = cell(defaultOp(meta));
    const op = derive(() => row.get()?.op ?? chosen.get());
    // A condition that needs no value (is yes, is set) shows "Any" until chosen.
    const shownOp = () => row.get() || kindOf(meta, op.get()) !== 'none' ? op.get() : null;
    const setOp = (next: string | null) => {
      if (!next) return;
      const current = row.peek(), kind = kindOf(meta, next);
      if (current) update(current.id, { op: next, value: kind === 'none' ? null : kind === kindOf(meta, current.op) ? current.value : null });
      else if (kind === 'none') addRow(field.key, next, null);
      else chosen.set(next);
    };
    const setValue = (value: unknown) => {
      const current = row.peek();
      if (!hasValue(value)) { if (current) builder.remove(current.id); return; }
      if (current) update(current.id, { value }); else addRow(field.key, op.peek(), value);
    };
    const condition = Dropdown({ value: shownOp, ariaLabel: `${field.label} condition`, className: 'fb-op', placeholder: 'Any',
      choices: () => conditionsFor(meta).map(item => ({ value: item.op, label: item.label })), onChange: setOp });
    // Built again when the condition's kind changes or the row comes or goes, so a chip removed elsewhere empties it.
    const editorKey = derive(() => `${kindOf(meta, op.get())}|${row.get()?.id ?? ''}`);
    const editor = () => { editorKey.get(); return untrack(() => ValueEditor(field, kindOf(meta, op.peek()), () => row.get()?.value ?? null, setValue, links)); };
    return html`<div class="fb-row fb-line" class:on=${() => Boolean(row.get() && complete(builder.byKey, row.get()!))} data-field=${field.key}>
      <span class="fb-name" title=${field.label}>${field.table ? meta.label : field.label}</span>${condition}<div class="fb-value">${editor}</div>
      ${() => row.get() ? IconButton({ icon: 'x', tip: `Clear ${field.label}`, size: 'small', onClick: () => builder.remove(row.peek()!.id) }) : html`<span class="fb-x"></span>`}</div>`;
  };
  // The fields in their order: the model's, then each child table's under its name, with which of its rows must match.
  const term = cell('', { name: 'filters.field search' });
  const matching = derive(() => {
    const words = term.get().toLowerCase().split(/\s+/).filter(Boolean);
    return builder.fields.filter(field => words.every(word => `${field.label} ${field.group}`.toLowerCase().includes(word)));
  });
  const shown = derive(() => matching.get().slice(0, PANEL_FIELDS));
  const tableHead = (field: FilterField) => {
    const table = field.table!, name = table.name;
    return html`<div class="fb-gh" role="group" aria-label=${`${table.label} rows`}>${Dropdown({ ariaLabel: `${table.label}: which rows`, className: 'fb-match',
      value: () => state.get().matches[name] ?? 'any', choices: () => [{ value: 'any', label: `Any ${table.label} row` }, { value: 'none', label: `No ${table.label} row` }],
      onChange: value => state.set({ ...state.peek(), matches: { ...state.peek().matches, [name]: (value ?? 'any') as Match } }) })}<span class="muted">meets all of these</span></div>`;
  };
  // A table's heading before its first field shown; each line keeps its own scope while the search changes.
  const entries = derive(() => {
    let table = '';
    return shown.get().flatMap(field => {
      const head = field.table && field.table.name !== table ? [{ key: `table:${field.table.name}`, field, head: true }] : [];
      table = field.table?.name ?? '';
      return [...head, { key: field.key, field, head: false }];
    });
  });
  const list = each(entries, entry => entry.key, entry => untrack(entry).head ? tableHead(untrack(entry).field) : lineView(untrack(entry).field));
  const search = html`<input class="input" type="search" aria-label="Find a field" placeholder="Find a field" autocomplete="off"
    on:input=${(event: Event) => term.set((event.target as HTMLInputElement).value)}>` as HTMLInputElement;
  // ---------- saved filters ----------
  const naming = cell('', { name: 'filters.save name' });
  const current = derive(() => builder.address.get());
  const save = (event: Event) => {
    event.preventDefault();
    const name = naming.peek().trim().slice(0, 60), f = current.peek();
    if (!name || !f) return;
    saved.set([...saved.peek().filter(item => item.name !== name), { name, f }].slice(-MAX_SAVED_FILTERS));
    naming.set('');
    nameInput.value = '';
  };
  const nameInput = html`<input class="input" aria-label="Name for these filters" placeholder="Name these filters" maxlength="60" autocomplete="off"
    on:input=${(event: Event) => naming.set((event.target as HTMLInputElement).value)}>` as HTMLInputElement;
  const savedList = html`<ul class="fb-saved-list">${each(() => saved.get(), item => item.name, item => html`<li class="fb-saved-item">
    <button type="button" class="fb-apply" aria-pressed=${() => String(current.get() === item().f)} on:click=${() => builder.load(item().f)}>
      <span class="tx">${() => item().name}</span></button>
    ${IconButton({ icon: 'trash-2', tip: () => `Delete ${item().name}`, size: 'small', onClick: () => saved.set(saved.peek().filter(other => other.name !== untrack(item).name)) })}</li>`)}</ul>`;

  const panel = html`<aside class="fb-dock" aria-label="Filters" tabindex="-1">
    <div class="fb-dock-head"><h2>Filters</h2><span class="grow"></span>${IconButton({ icon: 'x', tip: 'Close filters', size: 'small', onClick: onClose })}</div>
    <section class="fb fb-top" aria-label="Filter rows">
      <div class="fb-find search-field">${Icon('search', { size: 'sm' })}${search}</div>
      <div class="fb-rows">${list}</div>
      <p class="muted fb-more" role="status">${() => { const rest = matching.get().length - shown.get().length; return !matching.get().length ? 'No fields match' : rest > 0 ? `${rest} more: type to narrow` : ''; }}</p>
      <div class="fb-foot"><span class="muted">${() => { const count = builder.active.get().length; return count ? `${count} active` : 'Fill in a field to filter by it'; }}</span><span class="grow"></span>${Button({ label: 'Clear filters', variant: 'ghost', size: 'small',
        onClick: () => builder.clear() })}</div></section>
    <section class="fb-saved" aria-label="Saved filters">
      <h3>Saved filters</h3>
      <form class="fb-save" on:submit=${save}>${nameInput}${Button({ label: 'Save', icon: 'star', size: 'small', type: 'submit',
        disabled: () => !naming.get().trim() || !current.get() })}</form>
      <p class="muted fb-empty" hidden=${() => saved.get().length > 0}>${() => current.get() ? 'Name the filters above to keep them for next time, on this device.' : 'Add a filter, then save it here under a name.'}</p>
      ${savedList}</section></aside>` as HTMLElement;
  panel.addEventListener('keydown', event => {
    // Menus and pickers open outside the panel and close themselves first.
    if (event.key !== 'Escape' || event.defaultPrevented) return;
    event.preventDefault();
    onClose();
  });
  // Opening starts in the field search.
  if (focus) queueMicrotask(() => search.focus());
  return panel;
}

/** A blank field of the same type for a value input: no rules, limits or calculation of the record's field. */
function inputMeta(meta: FieldSchema, suffix: string): FieldSchema {
  return { ...meta, name: `${meta.name}-${suffix}`, required: false, read_only: false, compute: null, initial: null, applies_when: null,
    required_when: null, locked_when: null, minimum: null, maximum: null, help_text: undefined, tooltip: undefined, default: undefined, currency_source: undefined };
}

/** One value through the field's own control: the date picker, the currency input, the record picker. */
function OneValue(meta: FieldSchema, value: () => unknown, set: (value: unknown) => void, links: LinkSource, label: string, suffix = 'value'): Child {
  if (TEXTUAL.has(meta.type)) {
    const input = html`<input class="input" aria-label=${label} placeholder="Value" autocomplete="off"
      on:change=${(event: Event) => set((event.target as HTMLInputElement).value.trim() || null)}>` as HTMLInputElement;
    input.value = String(untrack(value) ?? '');
    return input;
  }
  if (meta.type === 'multiselect') return Dropdown({ value: () => (value() as string | null) ?? null, ariaLabel: label, choices: () => (meta.choices ?? []).map(choice => ({ value: choice, label: humanize(choice) })), onChange: set });
  const field = localField(inputMeta(meta, suffix), untrack(value));
  effect(() => { const next = field.value.get(); if (JSON.stringify(next ?? null) !== JSON.stringify(untrack(value) ?? null)) set(next); });
  return FieldControl(field, { links, label, goto: false }).element;
}

function ValueEditor(field: FilterField, kind: ValueKind, value: () => unknown, set: (value: unknown) => void, links: LinkSource): Child {
  const meta = field.meta, label = `${field.label} value`;
  if (kind === 'none') return null;
  if (kind === 'span') return Dropdown({ value: () => (value() as string | null) ?? null, ariaLabel: 'Time span', placeholder: 'Choose a span',
    choices: () => timespans().map(span => ({ value: span.key, label: span.label })), onChange: set });
  if (kind === 'one') return OneValue(meta, value, set, links, label);
  if (kind === 'two') {
    const part = (at: number) => () => (Array.isArray(value()) ? (value() as unknown[])[at] : null) ?? null;
    const put = (at: number) => (next: unknown) => { const both = Array.isArray(untrack(value)) ? [...(untrack(value) as unknown[])] : [null, null]; both[at] = next; set(both); };
    return html`<div class="fb-two">${OneValue({ ...meta, placeholder: 'From' }, part(0), put(0), links, `${field.label} from`, 'from')}<span class="muted">and</span>${OneValue({ ...meta, placeholder: 'To' }, part(1), put(1), links, `${field.label} to`, 'to')}</div>`;
  }
  // A list: choices to tick, records to add one by one, or values separated by commas.
  const list = () => (Array.isArray(value()) ? value() as unknown[] : []);
  if (meta.type === 'select') {
    const field = localField({ ...inputMeta(meta, 'list'), type: 'multiselect' }, untrack(list).length ? untrack(list) : null);
    effect(() => { const next = field.value.get() as unknown[] | null; if (JSON.stringify(next ?? []) !== JSON.stringify(untrack(list))) set(next ?? []); });
    return FieldControl(field, { links, label, goto: false }).element;
  }
  if (meta.type === 'link') {
    // The picker adds one record at a time and is built again empty after each.
    const added = cell(0);
    const picker = () => { added.get(); return untrack(() => OneValue(meta, () => null, id => {
      if (id !== null && !untrack(list).includes(id)) set([...untrack(list), id]);
      added.set(added.peek() + 1);
    }, links, `Add ${field.label}`, 'add')); };
    return html`<div class="fb-list">${() => list().map(id => FilterChip({ label: () => (meta.target ? links.title(meta.target, String(id)).get() : null) ?? `#${id}`,
      onRemove: () => set(untrack(list).filter(item => item !== id)) }))}${picker}</div>`;
  }
  const input = html`<input class="input" aria-label=${label} placeholder="Values, separated by commas" autocomplete="off"
    on:change=${(event: Event) => set((event.target as HTMLInputElement).value.split(',').map(item => item.trim()).filter(Boolean))}>` as HTMLInputElement;
  input.value = untrack(list).join(', ');
  return input;
}
