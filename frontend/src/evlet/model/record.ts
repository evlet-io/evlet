// The record store: one open record in the browser, as cells.
//
//   const record = new RecordStore({ api, schema, model: 'order' });
//   await record.open(42);                     // loads every row
//   record.field('title').set('Renamed');      // a draft change
//   record.table('lines').add({ qty: '2' });   // the server is asked for the new totals
//   await record.idle();
//   record.field('total').value.get();         // '304.50'
//   await record.save();                       // the server's answer replaces the draft
//
// Each field has a value cell (the draft) over a server cell (the last saved value); dirty, revert and
// changes-only saves compare the two. Rows have a stable key, so a list keyed by row.key keeps its DOM.
// The server works out derive(), query= and fetch= values: after each change the store asks it for a preview of
// the draft (POST /api/_draft/{model}) and shows what it answers.

import { compare, parse } from './number';
import { ApiError, ConflictError, ValidationError, type ApiClient, type DraftResult, type FieldErrors, type RecordData, type User } from '../api';
import { batch, cell, derive, getOwner, runWithOwner, scope, untrack, type Cell, type Derive } from '../reactive';
import { buildChanges, findField } from './changes';
import { prepareCreate, type CreateAttempt } from './create-attempt';
import { dependentsOf, fitsRecord, linkScope } from './links';
import { isCalculated, isSectionRow, SchemaIndex, type AppSchema, type ChildSchema, type FieldSchema, type ModelSchema } from './schema';

/** How a form shows a field now. The record page locks fields with the record's State. */
export type Rules = { required: boolean; locked: boolean; visible: boolean };
const KEY = /^[A-Za-z0-9_-]{1,64}$/;
const NUMERIC = new Set(['decimal', 'currency', 'integer', 'percent', 'duration']);
const sameRules = (a: Rules, b: Rules) => a.required === b.required && a.locked === b.locked && a.visible === b.visible;

/** A retry with corrected values found its first create committed: that record opened instead (saveNow). */
export const REPLAYED_ORIGINAL = 'An earlier attempt already created this record with the values sent first, so it opened instead. Your later edits were not applied.';
const REPLAY_KEPT = 'They are kept as a draft of a new record: choose New to restore them.';
export const CREATED_BEFORE = 'An earlier attempt already created this record with the values sent then. Check the record list before choosing Start fresh; sending those values again opens it.';

/** Whether two field values mean the same: '' and null are both empty, '1.50' equals '1.5' for numbers, lists by content. */
export function sameValue(meta: FieldSchema | undefined, a: unknown, b: unknown): boolean {
  const empty = (value: unknown) => value === null || value === undefined || value === '';
  if (empty(a) || empty(b)) return empty(a) && empty(b);
  if (a === b) return true;
  // Lists and objects (Tags, MultiSelect, Reference) are the same when their content is.
  if (typeof a === 'object' && typeof b === 'object') return JSON.stringify(a) === JSON.stringify(b);
  if (meta && NUMERIC.has(meta.type)) {
    try { return compare(parse(a), parse(b)) === 0; } catch { return false; }
  }
  return false;
}

// ---------- fields ----------

export class Field {
  /** The draft value shown and edited in the UI. */
  readonly value: Cell<unknown>;
  /** The value as the server last returned it. */
  readonly server: Cell<unknown>;
  /** The server's or a rule's message for this field. */
  readonly error: Cell<string | null>;
  /** Why the form changed this value itself, such as "Cleared because Company changed". */
  readonly note: Cell<string | null>;
  /** Whether the field is required, locked and shown. */
  readonly rules: Cell<Rules>;
  /** Worked out by the server (derived=True or query=): shown, never edited, and not an unsaved change. */
  readonly calculated: boolean;
  /** The value came from the linked record (fetch=) in a preview: not sent, so it keeps following the Link. */
  fetched = false;
  /** Set by the user in this draft, so an empty value is sent rather than left out. */
  touched = false;
  private changed?: Derive<boolean>;
  private open?: Derive<boolean>;

  constructor(readonly row: Row, readonly meta: FieldSchema, value: unknown) {
    const name = `${row.label}.${meta.name}`;
    this.value = cell(value, { name });
    this.server = cell(value, { name: `${name} (saved)` });
    this.error = cell<string | null>(null, { name: `${name} (error)` });
    this.note = cell<string | null>(null, { name: `${name} (note)` });
    this.rules = cell<Rules>({ required: meta.required, locked: false, visible: true }, { name: `${name} (rules)`, equals: sameRules });
    this.calculated = isCalculated(meta);
  }

  get name() { return this.meta.name; }
  get label() { return this.meta.label; }

  /** True while the draft differs from the saved value. */
  get dirty(): Derive<boolean> {
    return this.changed ??= runWithOwner(this.row.owner, () => derive(
      () => !this.calculated && (this.row.isNew || !sameValue(this.meta, this.value.get(), this.server.get())),
      { name: `${this.row.label}.${this.name} (dirty)` }));
  }

  /** True when the user may change this field now. */
  get editable(): Derive<boolean> {
    return this.open ??= runWithOwner(this.row.owner, () => derive(() => {
      const rules = this.rules.get();
      const record = this.row.record;
      return !this.calculated && !this.meta.read_only && !rules.locked && record.ready.get() && !record.saving.get();
    }, { name: `${this.row.label}.${this.name} (editable)` }));
  }

  /** Change the draft. Dirty state follows at once, server values after the next preview. */
  set(value: unknown) { this.row.record.write(this, value); }
}

// ---------- rows and tables ----------

export class Row {
  readonly fields = new Map<string, Field>();
  readonly tables = new Map<string, Table>();
  readonly label: string;
  readonly path: string[];
  owner: unknown;
  readonly dispose: () => void;
  private changed?: Derive<boolean>;
  private readonly fresh: Cell<boolean>;

  constructor(readonly record: RecordStore, readonly model: ModelSchema, readonly parent: Row | null, table: string | null,
    public key: string, public id: string | null, isNew: boolean, data: Record<string, any>) {
    this.fresh = cell(isNew);
    this.path = parent ? [...parent.path, table!] : [];
    this.label = parent ? `${parent.label}.${table}[${key}]` : model.name;
    this.dispose = runWithOwner(parent?.owner ?? record.owner, () => scope(() => { this.owner = getOwner(); }));
    for (const meta of model.fields) {
      const value = Object.prototype.hasOwnProperty.call(data, meta.name) ? data[meta.name]
        : isNew && meta.default_kind === 'static' ? meta.default ?? null
        : isNew && meta.default_kind === 'user' && record.user ? (meta.type === 'integer' ? record.user.id : record.user.username) : null;
      this.fields.set(meta.name, new Field(this, meta, value));
    }
    for (const child of model.children ?? []) {
      const table = new Table(this, child, record.index.model(child.model));
      this.tables.set(child.name, table);
      // Section rows ({id, section}, or {section} from Duplicate) are kept apart, each before the row that follows it.
      const items: Array<Record<string, any>> = data.children?.[child.name] ?? [];
      // A new record may start with new rows; their _key is kept when it is valid.
      if (isNew) {
        const lines: Row[] = [], sections: TableSection[] = [];
        let pending: TableSection[] = [];
        for (const item of items) {
          if (child.sections && isSectionRow(item)) { pending.push({ key: record.claimKey(item._key), id: null, label: String(item.section), before: null }); continue; }
          const line = new Row(record, table.model, this, child.name, record.claimKey(item._key), null, true, item);
          for (const section of pending) sections.push({ ...section, before: line.key });
          pending = [];
          lines.push(line);
        }
        table.rows.set(lines);
        table.sections.set([...sections, ...pending]);
      }
      else table.replace(items as RecordData[], data.children_pages?.[child.name], {});
    }
  }

  /** Not saved yet. Reactive: dirty state follows it. */
  get isNew() { return this.fresh.get(); }
  set isNew(value: boolean) { this.fresh.set(value); }

  field(name: string): Field {
    const field = this.fields.get(name);
    if (!field) throw new Error(`${this.model.name} has no field ${name}`);
    return field;
  }

  table(name: string): Table {
    const table = this.tables.get(name);
    if (!table) throw new Error(`${this.model.name} has no table ${name}`);
    return table;
  }

  /** True when this row, its values or its tables differ from what was saved. */
  get dirty(): Derive<boolean> {
    return this.changed ??= runWithOwner(this.owner, () => derive(() => this.isNew
      || [...this.fields.values()].some(field => field.dirty.get())
      || [...this.tables.values()].some(table => table.changed.get()), { name: `${this.label} (dirty)` }));
  }

  /** Server data replaces this row's draft. */
  replace(data: RecordData | Record<string, any>, rowIds: Record<string, string>) {
    this.id = typeof data.id === 'string' ? data.id : this.id;
    this.isNew = false;
    for (const field of this.fields.values()) {
      // A field the response leaves out keeps its saved value; the draft returns to it.
      if (Object.prototype.hasOwnProperty.call(data, field.name)) field.server.set(data[field.name] ?? null);
      field.value.set(field.server.peek());
      field.touched = field.fetched = false;
      field.error.set(null);
      field.note.set(null);
    }
    for (const [name, table] of this.tables) {
      if (data.children && Object.prototype.hasOwnProperty.call(data.children, name))
        table.replace(data.children[name], data.children_pages?.[name], rowIds);
      else table.revert();
    }
  }

  revert() {
    for (const field of this.fields.values()) { field.value.set(field.server.peek()); field.touched = field.fetched = false; field.error.set(null); field.note.set(null); }
    for (const table of this.tables.values()) table.revert();
  }
}

/** A section row of a Table whose schema has sections: a heading over the lines that follow it, up to the next one.
 * `before` is the key of the first line after it (null: after the last line). */
export interface TableSection { key: string; id: string | null; label: string; before: string | null }


export class Table {
  /** The rows in their current order. Key a list by row.key. */
  readonly rows: Cell<Row[]>;
  /** Section rows, in order, for a table whose schema has sections (else always empty). */
  readonly sections = cell<TableSection[]>([]);
  /** Section rows as saved, and saved ones removed in the draft (sent as delete on save). */
  savedSections: TableSection[] = [];
  readonly removedSections = cell<string[]>([]);
  /** Saved rows removed in the draft; sent as delete on save. */
  readonly removed = cell<Row[]>([]);
  /** Rows the server holds, and whether only some of them are loaded yet. */
  readonly total = cell(0);
  readonly partial = cell(false);
  readonly error = cell<string | null>(null);
  /** Saved rows in server order. */
  saved: Row[] = [];
  // Rows a partial response left out, kept by id so the page that brings them back reuses them.
  private parked = new Map<string, Row>();
  // New rows removed in the draft, kept so restore() can bring them back until the next save.
  private dropped: Row[] = [];
  private touched?: Derive<boolean>;

  constructor(readonly owner: Row, readonly meta: ChildSchema, readonly model: ModelSchema) {
    this.rows = cell<Row[]>([], { name: `${owner.label}.${meta.name}` });
  }

  get name() { return this.meta.name; }
  private get record() { return this.owner.record; }

  /** True when rows were added, removed, moved or changed. */
  get changed(): Derive<boolean> {
    return this.touched ??= runWithOwner(this.owner.owner, () => derive(() => {
      const rows = this.rows.get();
      if (this.removed.get().length || this.removedSections.get().length) return true;
      if (JSON.stringify(this.sections.get()) !== JSON.stringify(this.savedSections)) return true;
      const kept = this.saved.filter(row => rows.includes(row));
      let saved = 0;
      for (const row of rows) {
        if (row.isNew || (row !== kept[saved++])) return true;
        if (row.dirty.get()) return true;
      }
      return false;
    }, { name: `${this.owner.label}.${this.name} (changed)` }));
  }

  /** The API path of this table: ['lines'] or ['lines', 17, 'parts']. */
  apiPath(): string[] {
    const path: string[] = [this.name];
    for (let row: Row | null = this.owner; row?.parent; row = row.parent) path.unshift([...row.parent.tables.values()].find(table => table.rows.peek().includes(row!))!.name, row.id!);
    return path;
  }

  /** Add a new row. Defaults apply at once. A valid _key in values names the row. */
  add(values: Record<string, unknown> = {}): Row {
    const record = this.record;
    record.assertEditable();
    const { _key, ...fields } = values;
    const key = record.claimKey(_key);
    const row = new Row(record, this.model, this.owner, this.name, key, null, true, fields);
    this.rows.set([...this.rows.peek(), row]);
    record.noteChange();
    return row;
  }

  remove(row: Row) {
    this.record.assertEditable();
    batch(() => {
      const rows = this.rows.peek(), next = rows[rows.indexOf(row) + 1]?.key ?? null;
      // A section that started at this line now starts at the next one.
      if (this.sections.peek().some(section => section.before === row.key)) this.sections.set(this.sections.peek().map(section => section.before === row.key ? { ...section, before: next } : section));
      this.rows.set(rows.filter(item => item !== row));
      if (row.isNew) this.dropped.push(row); else this.removed.set([...this.removed.peek(), row]);
    });
    this.record.noteChange();
  }

  /** Bring back a row removed in this draft, with its id and rows of rows, at a position. */
  restore(row: Row, at: number) {
    this.record.assertEditable();
    const removed = this.removed.peek().includes(row), dropped = this.dropped.includes(row);
    if (!removed && !dropped) throw new Error('Only a row removed from this table since the last save can be restored');
    batch(() => {
      if (removed) this.removed.set(this.removed.peek().filter(item => item !== row));
      else this.dropped = this.dropped.filter(item => item !== row);
      const rows = this.rows.peek().slice();
      rows.splice(Math.max(0, Math.min(at, rows.length)), 0, row);
      this.rows.set(rows);
    });
    this.record.noteChange();
  }

  private forgetDropped() {
    for (const row of this.dropped) row.dispose();
    this.dropped = [];
  }

  /** Move a row to a position in the current order. */
  move(row: Row, to: number) {
    this.record.assertEditable();
    const rows = this.rows.peek().filter(item => item !== row);
    if (rows.length === this.rows.peek().length || to < 0 || to > rows.length) throw new Error('Use a row of this table and a valid position');
    rows.splice(to, 0, row);
    this.rows.set(rows);
    this.record.noteChange();
  }

  // ---------- section rows ----------

  /** Add a section row before line `before` (null: after the last line). */
  addSection(label: string, before: string | null): TableSection {
    this.record.assertEditable();
    const section = { key: this.record.claimKey(), id: null, label, before };
    const list = this.sections.peek().slice(), at = before === null ? list.length : list.findIndex(item => item.before === before);
    list.splice(at < 0 ? list.length : at, 0, section);
    this.sections.set(list);
    this.record.noteChange();
    return section;
  }

  renameSection(key: string, label: string) {
    this.record.assertEditable();
    this.sections.set(this.sections.peek().map(section => section.key === key ? { ...section, label } : section));
    this.record.noteChange();
  }

  /** Remove a section row; its lines stay, under the section before it. */
  removeSection(key: string) {
    this.record.assertEditable();
    const section = this.sections.peek().find(item => item.key === key);
    if (!section) return;
    batch(() => {
      this.sections.set(this.sections.peek().filter(item => item !== section));
      if (section.id) this.removedSections.set([...this.removedSections.peek(), section.id]);
    });
    this.record.noteChange();
  }

  /** Put a section row before line `before` (null: after the last line), after any section already there, or just
   * before section `ahead` when it is given (a section dropped on another one lands above it). */
  moveSection(key: string, before: string | null, ahead?: string) {
    this.record.assertEditable();
    const section = this.sections.peek().find(item => item.key === key);
    if (!section) return;
    const rest = this.sections.peek().filter(item => item !== section), order = this.rows.peek().map(row => row.key);
    const rank = (item: TableSection) => item.before === null ? order.length : order.indexOf(item.before);
    const moved = { ...section, before };
    const at = ahead ? rest.findIndex(item => item.key === ahead) : -1;
    const list = (at >= 0 ? [...rest.slice(0, at), moved, ...rest.slice(at)] : [...rest, moved]).map((item, index) => ({ item, index })).sort((a, b) => rank(a.item) - rank(b.item) || a.index - b.index).map(entry => entry.item);
    this.sections.set(list);
    this.record.noteChange();
  }

  /** The saved state of the section rows of a payload: each anchored before the line that follows it. */
  private takeSections(items: RecordData[], keyOf: (item: RecordData) => string, appended = false): RecordData[] {
    if (!this.meta.sections) return items;
    const lines: RecordData[] = [], found: TableSection[] = [];
    let pending: TableSection[] = [];
    for (const item of items) {
      if (isSectionRow(item)) { pending.push({ key: String(item.id), id: String(item.id), label: String(item.section), before: null }); continue; }
      for (const section of pending) found.push({ ...section, before: keyOf(item) });
      pending = [];
      lines.push(item);
    }
    found.push(...pending);
    // A later page's section rows join those already read; one at the end of the previous page now has its line.
    const sections = appended ? [...this.savedSections, ...found] : found;
    this.savedSections = sections;
    this.sections.set(sections.slice());
    if (!appended) this.removedSections.set([]);
    return lines;
  }

  /** Server rows replace this table's draft; rows keep their objects by id or by the _key they were created with. */
  replace(items: RecordData[], page: { total: number; partial: boolean } | undefined, rowIds: Record<string, string>) {
    const byId = new Map<string, Row>(), current = [...this.rows.peek(), ...this.removed.peek(), ...this.parked.values()];
    // A line keeps its key across a save (a new row's _key), so a section anchors to the key the line will have.
    const keyByRowId = new Map<string, string>();
    for (const row of current) { const id = row.isNew ? rowIds[row.key] : row.id; if (id !== undefined && id !== null) keyByRowId.set(id, row.key); }
    items = this.takeSections(items, item => keyByRowId.get(item.id as string) ?? String(item.id));
    this.parked = new Map();
    this.forgetDropped();
    for (const row of current) {
      const id = row.isNew ? rowIds[row.key] : row.id;
      if (id !== undefined && id !== null) byId.set(id, row);
    }
    const next = items.map(item => {
      const existing = byId.get(item.id);
      if (existing) { byId.delete(item.id); existing.replace(item, rowIds); return existing; }
      return new Row(this.record, this.model, this.owner, this.name, String(item.id), item.id, false, item);
    });
    const placed = new Set(next), unplaced = new Set(byId.values());
    for (const row of current) if (!placed.has(row) && !unplaced.has(row)) row.dispose();
    for (const [id, row] of byId) { if (page?.partial) this.parked.set(id, row); else row.dispose(); }
    this.saved = next.slice();
    this.rows.set(next);
    this.removed.set([]);
    this.error.set(null);
    this.total.set(page?.total ?? next.length);
    this.partial.set(page?.partial ?? false);
  }

  /** Append a page of saved rows read from the lines endpoint. */
  appendSaved(items: RecordData[]) {
    items = this.takeSections(items, item => String(item.id), true);
    // Rows that shifted onto this page because others were added meanwhile are already here.
    const known = new Set(this.rows.peek().map(row => row.id));
    const rows = items.filter(item => !known.has(item.id)).map(item => {
      const parked = this.parked.get(item.id);
      if (!parked) return new Row(this.record, this.model, this.owner, this.name, String(item.id), item.id, false, item);
      this.parked.delete(item.id);
      parked.replace(item, {});
      return parked;
    });
    this.saved = [...this.saved, ...rows];
    this.rows.set([...this.rows.peek(), ...rows]);
  }

  /** Every row is loaded. */
  complete() {
    this.partial.set(false);
    for (const row of this.parked.values()) row.dispose();
    this.parked = new Map();
  }

  /** Rows a derive() preview filled (derived=True Table): shown as saved, never sent. */
  showDerived(items: Array<Record<string, any>>) {
    const record = this.record;
    batch(() => {
      for (const row of this.rows.peek()) row.dispose();
      const rows = items.filter(item => !(this.meta.sections && isSectionRow(item))).map(item => {
        const id = typeof item.id === 'string' ? item.id : null;
        return new Row(record, this.model, this.owner, this.name, record.claimKey(item._key ?? id ?? undefined), id, false, item);
      });
      this.saved = rows.slice();
      this.rows.set(rows);
      this.total.set(rows.length);
      this.partial.set(false);
    });
  }

  revert() {
    this.forgetDropped();
    for (const row of this.rows.peek()) if (row.isNew) row.dispose();
    for (const row of this.saved) row.revert();
    this.rows.set(this.saved.slice());
    this.removed.set([]);
    this.sections.set(this.savedSections.slice());
    this.removedSections.set([]);
    this.error.set(null);
  }
}

// ---------- the record ----------

export interface RecordOptions {
  api: ApiClient;
  schema: AppSchema | SchemaIndex;
  model: string;
  /** The signed-in user: fills `default=CurrentUser` fields (default_kind "user") on a new record. */
  user?: User | null;
  /** Works out a draft's server values; defaults to POST /api/_draft/{model}. A prompt asks its own route. */
  evaluate?: (record: RecordStore) => Promise<{ values: Record<string, unknown> }>;
}

const PAGE = 100;

/** Whether the server works out values of this form while it is edited: derived=True, query= or fetch=, in rows too. */
function needsPreview(index: SchemaIndex, model: ModelSchema): boolean {
  return model.fields.some(field => isCalculated(field) || field.fetch)
    || (model.children ?? []).some(child => child.read_only || needsPreview(index, index.model(child.model)));
}

export class RecordStore {
  readonly index: SchemaIndex;
  readonly meta: ModelSchema;
  readonly api: ApiClient;
  readonly user: User | null;
  /** The ETag of the saved version the draft is based on. */
  readonly etag = cell<string | null>(null, { name: 'record.etag' });
  /** The kept draft this view acknowledged; never clear an unobserved copy after Save. */
  draftRevision = 'preserve';
  /** Set when a save found the record changed on the server (409, 412, 428). Reload to continue. */
  readonly conflict = cell<ApiError | null>(null, { name: 'record.conflict' });
  /** A message for the whole form: an error the server did not tie to a field. */
  readonly formError = cell<string | null>(null, { name: 'record.formError' });
  readonly saving = cell(false, { name: 'record.saving' });
  /** Revision of local edits, including changes after dirty first becomes true. */
  readonly editVersion = cell(0, { name: 'record.edits' });
  /** What the last action returned (`_outcome`), such as a prompt to open next. */
  outcome: unknown = null;
  /** Last acknowledged save, retained even if its view closed before the answer arrived. */
  lastSavedId: string | null = null;
  /** Receipt of the acknowledged create, including when its view closed while awaiting it. */
  lastCreatedKey: string | null = null;
  /** Retained after an uncertain create; restoring a kept draft restores this too. */
  createAttempt: CreateAttempt | null = null;
  readonly createNotice = cell<string | null>(null, { name: 'record.createNotice' });
  /** Set when the last Save opened the record an earlier attempt created, not these values: what to tell the person. */
  createReplayed: string | null = null;
  /** Called after such a replay, before the draft shows the created record: keep the edits it did not apply.
   * Resolves null when they are kept, or why not. */
  onOriginalReplayed?: (attempt: CreateAttempt) => string | null;
  private saveRun: Promise<void> | null = null;
  /** Synchronous durability hook, called before the request and after a first-attempt 422. */
  onCreateAttempt?: (attempt: CreateAttempt | null, previous: CreateAttempt | null) => string | null;
  /** Every row is loaded: the record can be edited. */
  readonly ready = cell(false, { name: 'record.ready' });
  /** Set when rows could not be paged in; call loadAll() again to retry. */
  readonly loadError = cell<ApiError | null>(null, { name: 'record.loadError' });
  /** The draft differs from the saved record. */
  readonly dirty: Derive<boolean>;
  /** The form shows values only the server works out, so changes ask it for a preview. */
  readonly previews: boolean;
  private readonly evaluate: NonNullable<RecordOptions['evaluate']>;
  owner: unknown;
  private current = cell<Row | null>(null, { name: 'record.root' });
  private keys = 0;
  private claimed = new Set<string>();
  private opening = 0;
  private disposed = false;
  private readonly reads = new AbortController();
  // Link filter checks in flight: the latest ticket per field, and their promises for idle().
  private checks = new WeakMap<Field, number>();
  private checking = new Set<Promise<void>>();
  // The server preview of worked out values: a request queued for the end of this turn, the one in flight, whether the
  // draft changed while it was, and the latest request's ticket.
  private previewQueued = false;
  private previewRun: Promise<void> | null = null;
  private previewAgain = false;
  private previewTicket = 0;
  private readonly stop: () => void;

  constructor(options: RecordOptions) {
    this.api = options.api;
    this.user = options.user ?? null;
    this.index = options.schema instanceof SchemaIndex ? options.schema : new SchemaIndex(options.schema);
    this.meta = this.index.model(options.model);
    this.previews = needsPreview(this.index, this.meta);
    this.evaluate = options.evaluate ?? (record => record.preview());
    let dirty!: Derive<boolean>;
    this.stop = scope(() => {
      this.owner = getOwner();
      dirty = derive(() => this.current.get()?.dirty.get() ?? false, { name: 'record.dirty' });
    }, { name: `record ${options.model}` });
    this.dirty = dirty;
  }

  /** The record's own row; tables hang off it. */
  get root(): Row {
    const root = this.current.peek();
    if (!root) throw new Error('Open or create the record first');
    return root;
  }
  get id() { return this.current.peek()?.id ?? null; }
  field(name: string) { return this.root.field(name); }
  table(name: string) { return this.root.table(name); }
  /** Actions the user may run, and the state machine when the model has one. */
  get actions() { return this.meta.actions ?? []; }
  get state() { return this.meta.state ?? null; }

  /** Load a saved record. By default every row is paged in so the record can be edited. */
  async open(id: string, options: { loadAll?: boolean } = {}) {
    if (this.disposed) return;
    const ticket = ++this.opening;
    let response;
    try { response = await this.api.get(this.meta.name, id, this.reads.signal); }
    catch (error) { if (this.disposed || ticket !== this.opening) return; throw error; }
    // A later open (or reload) started meanwhile: its answer wins.
    if (this.disposed || ticket !== this.opening) return;
    this.applyServer(response.data, response.etag);
    if (options.loadAll !== false) await this.loadAll();
  }

  /** Start a new, unsaved record with the defaults. */
  async create(values: Record<string, unknown> = {}) {
    if (this.disposed) return;
    this.createAttempt = null;
    this.lastCreatedKey = null;
    this.createReplayed = null;
    this.createNotice.set(null);
    this.opening++;
    // Field values, and optionally children: {table: [rows]} for new rows.
    this.detach();
    batch(() => {
      this.current.peek()?.dispose();
      this.current.set(new Row(this, this.meta, null, null, 'new', null, true, values));
      this.etag.set(null);
    });
    this.attach();
  }

  /** Page in rows the detail left out (Tables over 100 rows), then let the record be edited. */
  async loadAll() {
    if (this.disposed) return;
    const ticket = this.opening;
    this.loadError.set(null);
    try {
      await this.pageIn(ticket);
    } catch (error) {
      if (this.disposed || ticket !== this.opening) return;
      if (error instanceof ApiError) this.loadError.set(error);
      throw error;
    }
    if (this.disposed || ticket !== this.opening) return;
    this.attach();
  }

  private async pageIn(ticket: number) {
    for (let tables = this.partialTables(); tables.length; tables = this.partialTables()) {
      for (const table of tables) {
        let offset = table.rows.peek().length;
        while (offset < table.total.peek()) {
          if (this.disposed || ticket !== this.opening) return;
          const page = await this.api.lines(this.meta.name, this.root.id!, table.apiPath(), { limit: PAGE, offset }, this.reads.signal);
          if (this.disposed || ticket !== this.opening) return;
          // A page also carries the section rows before its first row; offsets count real rows only.
          if (!page.items.length) break;
          table.appendSaved(page.items);
          table.total.set(page.total);
          // Pages count real rows only; section rows ride along with the rows that follow them.
          offset += page.items.filter(item => !(table.meta.sections && isSectionRow(item as Record<string, unknown>))).length;
        }
        table.complete();
      }
    }
  }

  private partialTables(): Table[] {
    const found: Table[] = [];
    const visit = (row: Row) => {
      for (const table of row.tables.values()) {
        if (table.partial.peek()) found.push(table);
        table.rows.peek().forEach(visit);
      }
    };
    visit(this.root);
    return found;
  }

  /** The server's answer replaces the draft. Rows keep their objects (and DOM) by id. */
  applyServer(data: RecordData, etag: string | null) {
    if (this.disposed) return;
    this.detach();
    batch(() => {
      const root = this.current.peek();
      if (root && (root.isNew || root.id === data.id)) root.replace(data, data._row_ids ?? {});
      else {
        root?.dispose();
        this.current.set(new Row(this, this.meta, null, null, String(data.id), data.id, false, data));
      }
      this.etag.set(etag);
      this.conflict.set(null);
      this.formError.set(null);
    });
  }

  /** Save the draft. Returns false when the server refused it; see conflict, formError and field errors. */
  save(): Promise<boolean> {
    const run = this.saveNow(), tracked = run.then(() => undefined, () => undefined);
    this.saveRun = tracked;
    void tracked.then(() => { if (this.saveRun === tracked) this.saveRun = null; });
    return run;
  }

  /** Resolves once no Save of this record is in flight (including reading its answer). */
  async settled(): Promise<void> {
    while (this.saveRun) await this.saveRun;
  }

  private async saveNow(): Promise<boolean> {
    this.assertEditable();
    const root = this.root, body = buildChanges(root);
    if (!root.isNew && !Object.keys(body).length) return true;
    const previous = this.createAttempt;
    let attempted: CreateAttempt | null = null, dispatched = false;
    this.createReplayed = null;
    this.saving.set(true);
    try {
      if (root.isNew) {
        const path = this.api.url?.(`/api/${this.meta.name}`) ?? `/api/${this.meta.name}`;
        const endpoint = new URL(path, typeof location === 'undefined' ? 'http://local.invalid' : location.href).href;
        attempted = prepareCreate(body, previous, this.user?.id ?? null, endpoint);
        this.createAttempt = attempted;
        this.createNotice.set(this.onCreateAttempt ? this.onCreateAttempt(attempted, previous)
          : 'If the connection fails, keep this tab open and retry the same values. This create is not kept across reloads.');
      }
      dispatched = true;
      const response = attempted ? await this.sendCreate(attempted)
        : await this.api.update(this.meta.name, root.id!, body, this.etag.peek(), this.draftRevision);
      this.lastSavedId = response.data.id;
      if (attempted) this.lastCreatedKey = attempted.key;
      this.createAttempt = null;
      this.createNotice.set(null);
      this.applyServer(response.data, response.etag);
    } catch (error) {
      if (!dispatched) this.createAttempt = previous;
      // A later 422 cannot prove a lost earlier request rolled back: release only a first attempt's key.
      else if (attempted && previous === null && error instanceof ValidationError && error.status === 422) {
        this.createAttempt = null;
        try { this.createNotice.set(this.onCreateAttempt?.(null, attempted) ?? null); } catch { /* no create committed */ }
      }
      this.saving.set(false);
      // The key already created a record, with the values sent before.
      if (attempted && error instanceof ConflictError && error.status === 409 && error.message.includes('Idempotency-Key')) {
        this.formError.set(CREATED_BEFORE);
        return false;
      }
      return this.refused(error);
    }
    // Saved. If paging the answer fails, loadError says so and loadAll() retries.
    try { await this.loadAll(); } catch { /* reported in loadError */ } finally { this.saving.set(false); }
    return true;
  }

  /**
   * Send a create. When a retry gets 409 because its key already created a record, resend the first body so the
   * server replays that record; the edits not applied go to onOriginalReplayed.
   */
  private async sendCreate(attempt: CreateAttempt) {
    try { return await this.api.create(this.meta.name, JSON.parse(attempt.body), attempt.key); }
    catch (error) {
      if (!(attempt.original && attempt.original !== attempt.body && error instanceof ConflictError && error.status === 409 &&
        error.message.includes('Idempotency-Key'))) throw error;
      const response = await this.api.create(this.meta.name, JSON.parse(attempt.original), attempt.key);
      let kept: string | null = 'nothing in this tab keeps them.';
      try { kept = this.onOriginalReplayed ? this.onOriginalReplayed(attempt) : kept; }
      catch (failure) { kept = failure instanceof Error ? failure.message : String(failure); }
      this.createReplayed = `${REPLAYED_ORIGINAL} ${kept === null ? REPLAY_KEPT : `They could not be kept: ${kept}`}`;
      return response;
    }
  }

  /** Run a model action on the saved record. The record must have no unsaved changes. */
  async runAction(name: string, args: Record<string, unknown> = {}): Promise<boolean> {
    return this.command(() => this.api.action(this.meta.name, this.root.id!, name, args, this.etag.peek()));
  }

  /** Move by a State rule's key; `values` hold its remark and the fields the move asks for. */
  async move(key: string, values: Record<string, unknown> = {}): Promise<boolean> {
    return this.command(() => this.api.move(this.meta.name, this.root.id!, key, this.etag.peek(), values));
  }

  private async command(send: () => Promise<{ data: any; etag: string | null }>) {
    if (this.dirty.peek()) { this.formError.set('Save or discard your changes first.'); return false; }
    this.saving.set(true);
    let response: { data: any; etag: string | null };
    try {
      response = await send();
    } catch (error) {
      this.saving.set(false);
      return this.refused(error);
    }
    // Done on the server. Reading the result again can fail; loadError says so.
    try {
      const data = response.data && 'job' in response.data && 'record' in response.data ? response.data.record : response.data;
      this.outcome = data?._outcome ?? null;
      // Routes that answer without an ETag (jobs, some actions) are read again to get one.
      if (response.etag) { this.applyServer(data, response.etag); await this.loadAll(); }
      else await this.reload();
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (!this.loadError.peek()) this.loadError.set(error);
    } finally {
      this.saving.set(false);
    }
    return true;
  }

  private refused(error: unknown): false {
    if (error instanceof ValidationError) this.showErrors(error.fields);
    else if (error instanceof ConflictError) this.conflict.set(error);
    else if (error instanceof ApiError) this.formError.set(error.message);
    else throw error;
    return false;
  }

  /** Put server field errors (lines.4.qty) on their fields; the rest go to formError. */
  showErrors(errors: FieldErrors) {
    const unplaced: string[] = [];
    batch(() => {
      for (const [path, message] of Object.entries(errors)) {
        const target = path === '_form' ? null : findField(this.root, path);
        if (target) target.error.set(message); else unplaced.push(message);
      }
      this.formError.set(unplaced.length ? unplaced.join(' ') : null);
    });
  }

  /** Discard the draft and return to the saved values. */
  async revert() {
    this.detach();
    batch(() => { this.root.revert(); this.conflict.set(null); this.formError.set(null); });
    this.attach();
  }

  /** Read the record again from the server, discarding the draft. */
  async reload() {
    await this.open(this.root.id!);
  }

  /** Ask the server to work out the draft, as a save would, without saving it. */
  async preview(): Promise<DraftResult> {
    return this.api.draft(this.meta.name, { id: this.root.id, values: buildChanges(this.root) });
  }

  /** Wait until previews and Link filter checks settle. */
  async idle() {
    while (this.previewQueued || this.previewRun || this.checking.size) await Promise.all([Promise.resolve(), this.previewRun, ...this.checking]);
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.opening++;
    this.reads.abort();
    this.detach();
    this.current.peek()?.dispose();
    this.stop();
  }

  // ---------- used by fields and tables ----------

  /** A key for a new row, unique in the record: the one asked for when valid, unused and not all digits, else n1, n2... */
  claimKey(wanted?: unknown): string {
    let key = typeof wanted === 'string' && KEY.test(wanted) && !/^\d+$/.test(wanted) && !this.claimed.has(wanted) ? wanted : '';
    while (!key || this.claimed.has(key)) key = `n${++this.keys}`;
    this.claimed.add(key);
    return key;
  }

  assertEditable() {
    const failed = this.loadError.peek();
    if (failed) throw new Error(`Some rows could not be loaded (${failed.message}). Load them again before editing.`);
    if (!this.ready.peek()) throw new Error('This record is still loading. Load every row before editing it.');
    if (this.saving.peek()) throw new Error('This record is being saved.');
  }

  write(field: Field, value: unknown) {
    if (field.calculated) throw new Error(`${field.label} is calculated`);
    this.assertEditable();
    if (field.meta.read_only) throw new Error(`${field.label} is read only`);
    const rules = field.rules.peek();
    if (rules.locked) throw new Error(`${field.label} is locked`);
    field.touched = true;
    field.fetched = false;
    batch(() => {
      field.value.set(value);
      field.error.set(null);
      field.note.set(null);
    });
    this.checkDependents(field);
    this.noteChange();
  }

  /**
   * The draft changed. A form with server values asks for a preview at once (edits commit on change, not per
   * keystroke); changes in one event-loop turn go as one request.
   */
  noteChange() {
    this.editVersion.update(version => version + 1);
    if (!this.previews) return;
    // An answer still on its way was worked out from the draft before this change: drop it, the next one follows.
    this.previewTicket++;
    if (this.previewQueued) return;
    this.previewQueued = true;
    queueMicrotask(() => { this.previewQueued = false; void this.refresh(); });
  }

  /** Ask the server for the draft's worked out values and show them, one request at a time. A failed or stale
   * answer is dropped; the save works them out again. */
  refresh(): Promise<void> {
    if (!this.previews || !this.ready.peek() || this.saving.peek() || !this.current.peek()) return Promise.resolve();
    if (this.previewRun) { this.previewAgain = true; return this.previewRun; }
    const ticket = ++this.previewTicket;
    const run = this.evaluate(this).then(result => {
      if (ticket === this.previewTicket && this.ready.peek() && !this.saving.peek() && result.values) batch(() => this.show(this.root, result.values));
    }, () => {}).finally(() => {
      this.previewRun = null;
      if (!this.previewAgain) return;
      this.previewAgain = false;
      return this.refresh();
    });
    this.previewRun = run;
    return run;
  }

  // Show what the server worked out for a row and its rows; what the person can still edit keeps its draft value.
  private show(row: Row, values: Record<string, any>) {
    for (const field of row.fields.values()) {
      if (!Object.prototype.hasOwnProperty.call(values, field.name)) continue;
      // A fetched value follows the Link until the person sets one.
      if (!field.calculated && (!field.meta.fetch || field.touched)) continue;
      const value = values[field.name] ?? null;
      if (sameValue(field.meta, field.value.peek(), value)) continue;
      field.fetched = !field.calculated;
      field.value.set(value);
    }
    for (const [name, table] of row.tables) {
      const items: Array<Record<string, any>> | undefined = values.children?.[name];
      if (!items) continue;
      if (table.meta.read_only) { table.showDerived(items); continue; }
      const byKey = new Map(items.flatMap(item => [item._key, item.id].filter(key => typeof key === 'string').map(key => [key as string, item] as const)));
      for (const line of table.rows.peek()) {
        const item = byKey.get(line.id ?? line.key);
        if (item) this.show(line, item);
      }
    }
  }

  /**
   * Clear, with a note, the Links whose filters read `changed` and no longer fit. Uses the record already held,
   * else the list route; when it cannot tell, the value stays and the server checks it on save.
   */
  private checkDependents(changed: Field) {
    for (const field of dependentsOf(changed)) {
      const check = this.recheck(field, changed);
      this.checking.add(check);
      void check.finally(() => this.checking.delete(check));
    }
  }

  private async recheck(field: Field, cause: Field) {
    const id = field.value.peek(), target = field.meta.target;
    if (id === null || id === undefined || id === '' || !target) return;
    const scope = untrack(() => linkScope(field));
    // Several groups, a Table column or a Ref through a Link: the server checks the value on save.
    if (!scope || scope.server) return;
    const ticket = (this.checks.get(field) ?? 0) + 1;
    this.checks.set(field, ticket);
    let fits: boolean | null = scope.missing.length ? false
      : fitsRecord(scope.filters, (this.api as ApiClient & { known?(model: string, id: string): RecordData | null }).known?.(target, String(id)));
    if (fits === null) {
      try {
        const page = await this.api.list(target, { filters: { ...scope.filters, id__in: [id] }, limit: 1 });
        fits = page.items.length > 0;
      } catch { return; }
    }
    // A later change asked again, or the person chose another value meanwhile.
    if (fits || this.checks.get(field) !== ticket || field.value.peek() !== id) return;
    const rules = field.rules.peek();
    if (field.calculated || field.meta.read_only || rules.locked || !this.ready.peek() || this.saving.peek()) return;
    field.touched = true;
    field.fetched = false;
    batch(() => {
      field.value.set(null);
      field.error.set(null);
      field.note.set(`Cleared because ${cause.label} changed`);
    });
    this.checkDependents(field);
    this.noteChange();
  }

  private detach() {
    this.previewAgain = false;
    this.previewTicket++;
    this.ready.set(false);
  }

  // Every row is here; the record can be edited.
  private attach() {
    if (this.disposed) return;
    this.detach();
    this.ready.set(true);
  }
}
