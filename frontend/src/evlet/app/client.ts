// The API client the screens use: the framework client plus the routes the screens need and a
// cell per record holding its last detail, so the availability keys of a detail (_moves,
// _actions, _locked, _effects) are at hand next to the record store.

import { ApiClient, type ApiResponse, type ClientOptions, type Page, type RecordData, type RequestOptions, type Session } from '../api';
import type { Cell } from '../reactive';
import { CellCache } from '../cache';
import { isRecordId } from '../ids';
import type { NodeChanges } from '../model/unsaved';

// A record id in a path: the 13-character text id (any case, as ids.ts reads it), or a decimal id from an older link.
const ID = '(?:[0-7IiLlOo][0-9A-HJKMNP-TV-Za-hjkmnp-tv-zIiLlOo]{12}|[1-9][0-9]{0,11})';
const DETAIL = new RegExp(`^/api/([A-Za-z][A-Za-z0-9_]*)/(${ID})(?:/(?:moves/[^/]+|actions/[^/]+))?$`);
const READ = new RegExp(`^/api/[A-Za-z][A-Za-z0-9_]*/${ID}$`);
const NAME = /^[A-Za-z][A-Za-z0-9_.]*$/;

export interface Attachment { id: number; name: string; size: number }
/** GET /api/{model}/list_tabs: counts per tab value (records without one count in total only); more: a Link has other values. */
/** Declared measure values by name, and the currency code of each money result that has one. */
export interface MeasureValues { values: Record<string, unknown>; currencies: Record<string, string> }

export interface ListTabCounts { field: string; total: number; items: Array<{ value: string; count: number }>; more: boolean }

export class AppClient extends ApiClient {
  private readonly details = new CellCache<RecordData | null>(null);
  private generation = 0;
  private sequence = 0;
  // The ticket of the newest reply applied to each detail cell: an older reply never replaces a newer one,
  // and a later request that fails or is aborted does not hold back an earlier one that succeeded.
  private readonly applied = new WeakMap<Cell<RecordData | null>, number>();
  private readonly listeners = new Set<(model: string, id: string, data: RecordData | null) => void>();
  private readonly inflight = new Map<string, Promise<ApiResponse<RecordData>>>();

  constructor(options: ClientOptions = {}) { super(options); }

  /** The last detail the server sent for a record (from a read, save, move or action). */
  detail(model: string, id: string): Cell<RecordData | null> {
    return this.details.get(`${model}:${id}`);
  }

  /** The cached detail of a record, if any, without keeping a cache entry for it (for title lookups). */
  known(model: string, id: string): RecordData | null {
    return this.details.peek(`${model}:${id}`)?.peek() ?? null;
  }

  /** Observe accepted record replies without retaining every detail for the entire session. */
  watchDetails(listener: (model: string, id: string, data: RecordData | null) => void): () => void {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  /** A read of a record that is in flight now (GET /api/{model}/{id}), to share instead of asking again. */
  reading(model: string, id: string): Promise<ApiResponse<RecordData>> | undefined {
    return this.inflight.get(`/api/${model}/${id}`);
  }

  async request<T>(method: string, path: string, options: RequestOptions = {}): Promise<ApiResponse<T>> {
    if (method !== 'GET' || !READ.test(path) || options.query) return this.withDetail<T>(method, path, options);
    const pending = this.withDetail<T>(method, path, options);
    this.inflight.set(path, pending as Promise<ApiResponse<any>>);
    const done = () => { if (this.inflight.get(path) === pending) this.inflight.delete(path); };
    pending.then(done, done);
    return pending;
  }

  private async withDetail<T>(method: string, path: string, options: RequestOptions): Promise<ApiResponse<T>> {
    const generation = this.generation, found = DETAIL.exec(path);
    const tracked = found ? this.detail(found[1], found[2]) : null;
    const ticket = ++this.sequence;
    const response = await super.request<T>(method, path, options);
    const data = response.data as any;
    if (generation === this.generation && found && tracked && ticket > (this.applied.get(tracked) ?? 0) && data && typeof data === 'object') {
      const record = 'job' in data && 'record' in data ? data.record : data;
      if (record && typeof record.id === 'string') {
        this.applied.set(tracked, ticket);
        this.details.set(`${found[1]}:${record.id}`, record);
        for (const listener of this.listeners) listener(found[1], record.id, record);
      }
    }
    return response;
  }

  forget() { this.generation++; this.inflight.clear(); this.details.clear(); }

  /** Finish a two-step sign-in with the ticket from login and a code. */
  async secondStep(ticket: string, code: string): Promise<Session & { backup_codes?: string[] }> {
    const { data } = await this.request<Session & { backup_codes?: string[] }>('POST', '/api/auth/login', { body: { ticket, code } });
    this.csrf = data.csrf ?? '';
    return data;
  }

  /** The first password of an account that has none. With two-step sign-in required, the answer is its set-up ticket. */
  async firstPassword(password: string): Promise<{ password?: boolean; two_step?: 'code' | 'setup'; ticket?: string; secret?: string; uri?: string }> {
    const { data } = await this.request<{ password?: boolean; two_step?: 'code' | 'setup'; ticket?: string; secret?: string; uri?: string }>(
      'POST', '/api/auth/password', { body: { password } });
    return data;
  }

  /** First-run setup: the first administrator account. */
  async setup(username: string, password: string) {
    await this.request('POST', '/api/auth/setup', { body: { username, password } });
  }

  /**
   * Declared model-level measures (Phase 9), following the list's filters and search text. `currencies` names the
   * currency of each money result whose records share one (docs/guides/measures.md); counts never have one.
   */
  async measures(model: string, filters?: Record<string, unknown> | unknown[], q?: string): Promise<MeasureValues> {
    const data = (await this.request<{ measures: Record<string, unknown>; currencies?: Record<string, string> }>('GET', `/api/${model}/measures`,
      { query: { filters: filters && Object.keys(filters).length ? JSON.stringify(filters) : undefined, q: q || undefined } })).data;
    return { values: data.measures, currencies: data.currencies ?? {} };
  }

  /** Declared per-record measures (Phase 9), with the currency of each money result as for measures(). */
  async recordMeasures(model: string, id: string): Promise<MeasureValues> {
    const data = (await this.request<{ measures: Record<string, unknown>; currencies?: Record<string, string> }>('GET', `/api/${model}/${id}/measures`)).data;
    return { values: data.measures, currencies: data.currencies ?? {} };
  }

  /** An ad hoc aggregate (Phase 9): measures as `name:function:field`, grouped by fields. */
  async aggregate(model: string, measures: string[], groupBy: string[] = [], filters?: Record<string, unknown> | unknown[], q?: string) {
    return (await this.request<{ group_by: string[]; measures: string[]; items: Array<Record<string, unknown>>; currencies?: Record<string, string> }>('GET', `/api/${model}/aggregate`, { query: {
      measures: measures.join(','), group_by: groupBy.length ? groupBy.join(',') : undefined,
      filters: filters && Object.keys(filters).length ? JSON.stringify(filters) : undefined, q: q || undefined,
    } })).data;
  }

  /** Record counts for the list tabs (Meta.list_tabs), following the list's filters and search text. A Link gives its most used values. */
  async listTabs(model: string, filters?: Record<string, unknown> | unknown[], q?: string) {
    return (await this.request<ListTabCounts>('GET', `/api/${model}/list_tabs`, { query: {
      filters: filters && Object.keys(filters).length ? JSON.stringify(filters) : undefined, q: q || undefined,
    } })).data;
  }

  /** One page of a relation (Phase 10): records of another model that link to this one. */
  async related(model: string, id: string, relation: string, page: { limit?: number; offset?: number } = {}) {
    if (!NAME.test(relation)) throw new Error(`Unknown relation ${relation}`);
    return (await this.request<Page<RecordData>>('GET', `/api/${model}/${id}/related/${relation}`, { query: page })).data;
  }

  /** How many records each relation this role can see holds for the record, in one read. */
  async relatedCounts(model: string, id: string) {
    return (await this.request<{ counts: Record<string, number> }>('GET', `/api/${model}/${id}/related`)).data.counts;
  }

  /** One page of the record's activity, newest first (docs/guides/activity.md), with the names of its actors and assignees. */
  async activity(model: string, id: string, page: { limit?: number; offset?: number } = {}) {
    return (await this.request<ActivityPage>('GET', `/api/${model}/${id}/activity`, { query: page })).data;
  }

  /** Add a note to the record's activity; answers the entry as the caller sees it. */
  async addNote(model: string, id: string, text: string) {
    return (await this.request<ActivityEntry>('POST', `/api/${model}/${id}/activity`, { body: { kind: 'note', text } })).data;
  }

  /** Add a note written with the rich text composer: sanitised HTML, mentions kept (docs/guides/activity.md). */
  async addRichNote(model: string, id: string, html: string) {
    return (await this.request<ActivityEntry>('POST', `/api/${model}/${id}/activity`, { body: { kind: 'note', html } })).data;
  }

  /** Active people to mention on a record, with whether each can open it. */
  async mentionable(model: string, id: string, q: string) {
    return (await this.request<{ items: Array<{ id: number; name: string; username: string; can_read: boolean }> }>(
      'GET', `/api/${model}/${id}/mentionable`, { query: { q } })).data.items;
  }

  /** The person's inbox: mentions, newest first, and the unread count. */
  async inbox(page: { limit?: number; offset?: number } = {}) {
    return (await this.request<InboxPage>('GET', '/api/_inbox', { query: page })).data;
  }

  async inboxCount() {
    return (await this.request<{ unread: number }>('GET', '/api/_inbox/count')).data.unread;
  }

  async inboxRead(ids: number[] | 'all') {
    return (await this.request<{ unread: number }>('POST', '/api/_inbox/read', { body: ids === 'all' ? { all: true } : { ids } })).data.unread;
  }

  async attachments(model: string, id: string) {
    return (await this.request<{ items: Attachment[] }>('GET', `/api/${model}/${id}/attachments`)).data.items;
  }

  async upload(model: string, id: string, name: string, content: string) {
    return (await this.request<Attachment>('POST', `/api/${model}/${id}/attachments`, { body: { name, content } })).data;
  }

  /** The address of a record's PDF in a print design, inline for the preview or as a download. */
  printUrl(model: string, id: string, design: string, download = false) {
    return this.url(`/api/${model}/${id}/prints/${encodeURIComponent(design)}.pdf`) + (download ? '?download=1' : '');
  }

  /** Render the PDF now and keep it as an attachment of the record. */
  async fileCopy(model: string, id: string, design: string) {
    return (await this.request<Attachment>('POST', `/api/${model}/${id}/prints/${encodeURIComponent(design)}/file`)).data;
  }

  /** The values a new record suggests to this person: their last saved value of each remember=True field. */
  async remembered(model: string, signal?: AbortSignal) {
    if (!NAME.test(model)) return {};
    return (await this.request<{ values: Record<string, unknown> }>('GET', `/api/${model}/remembered`, { signal })).data.values;
  }

  /** CSV import (Meta.importable): what a CSV can fill, then a dry run (check) or the import. A file the server
   * read answers with its errors and error CSV; nothing is created while any record fails (all or nothing). */
  async importInfo(model: string) {
    if (!NAME.test(model)) throw new Error('Unknown model');
    return (await this.request<ImportInfo>('GET', `/api/${model}/import`)).data;
  }
  async importCsv(model: string, body: ImportBody, dryRun: boolean) {
    if (!NAME.test(model)) throw new Error('Unknown model');
    return (await this.request<ImportResult>('POST', `/api/${model}/import${dryRun ? '/check' : ''}`, { body })).data;
  }

  /** Check a report's filters without running it (POST /api/_reports/{name}/evaluate). */
  async evaluateReport(name: string, filters: Record<string, unknown>, revision: number) {
    return (await this.request<ReportCheck>('POST', `/api/_reports/${reportName(name)}/evaluate`, { body: { filters, revision } })).data;
  }

  /** One page of a report, run with these filters and sort. */
  async runReport(name: string, body: { filters: Record<string, unknown>; limit?: number; offset?: number; sort?: string | null; revision?: number }, signal?: AbortSignal) {
    return (await this.request<ReportPage>('POST', `/api/_reports/${reportName(name)}`, { body, signal })).data;
  }

  /** A report as a file: its CSV export, or its PDF in a print design. */
  async reportFile(name: string, kind: 'export.csv' | { print: string }, body: { filters: Record<string, unknown>; sort?: string | null }, signal?: AbortSignal) {
    const path = `/api/_reports/${reportName(name)}/${kind === 'export.csv' ? kind : `prints/${encodeURIComponent(kind.print)}`}`;
    // Print designs take the filters only; the export takes the sort too.
    return (await this.request<Blob>('POST', path, { body: kind === 'export.csv' ? body : { filters: body.filters }, file: true, signal })).data;
  }

  async removeAttachment(model: string, id: string, file: number) {
    await this.request('DELETE', `/api/${model}/${id}/attachments/${file}`);
  }

  // ---------- unsaved changes (docs/concepts/generated-ui.md, Unsaved changes) ----------

  /** The person's limits, how many entries they have, and whether they keep unsaved changes. */
  async unsavedInfo() { return (await this.request<UnsavedInfo>('GET', '/api/_unsaved')).data; }
  /** The person's own kept changes on a record, or null. */
  async unsaved(model: string, id: string, signal?: AbortSignal): Promise<UnsavedRead> {
    const response = await this.request<UnsavedRead>('GET', unsavedPath(model, id), { signal });
    return { ...response.data, etag: response.etag };
  }
  /** Keep the draft's changes apart from the record. The record itself is not written. */
  async keepUnsaved(model: string, id: string, changes: NodeChanges, baseRevision: string, signal?: AbortSignal, ifMatch?: string) {
    const response = await this.request<{ saved_at: number | null; size: number; dropped: string[] }>('PUT', unsavedPath(model, id), { body: { changes, base_revision: baseRevision }, signal, ifMatch });
    return { ...response.data, etag: response.etag };
  }
  async discardUnsaved(model: string, id: string, ifMatch?: string) {
    return (await this.request<null>('DELETE', unsavedPath(model, id), { ifMatch })).etag;
  }
}

function unsavedPath(model: string, id: string) {
  if (!NAME.test(model) || !isRecordId(id)) throw new Error('Use a model and a record id');
  return `/api/_unsaved/${model}/${id}`;
}

export interface UnsavedLimits { server_days: number; server_entries: number; browser_days: number; browser_entries: number; entry_kb: number }
export interface UnsavedInfo { limits: UnsavedLimits; count: number; enabled: boolean }
export interface UnsavedEntry { changes: NodeChanges; base_revision: string; saved_at: number; size: number; stale: boolean }
/** `dropped`: fields the person can no longer write, or "record" when they can no longer change it. */
export interface UnsavedRead { entry: UnsavedEntry | null; dropped: string[] | 'record'; /** Version of this kept draft, including its absence. */ etag?: string | null }

const reportName = (name: string) => { if (!NAME.test(name)) throw new Error(`Unknown report ${name}`); return name; };

/** What a report's filter check answers: the settled values, errors, field states and conditions. */
export interface ReportCheck { values: Record<string, unknown>; errors: Record<string, string>; states: Record<string, string>;
  rules: Record<string, { visible?: boolean; required?: boolean; read_only?: boolean }>; revision?: unknown }
/** One page of a report: cleaned rows, the row count, totals (all rows, or this page) and the filters it ran with. */
export interface ReportPage { rows: Array<Record<string, unknown>>; total: number; limit: number; offset: number; sort: string | null;
  totals?: { scope: 'all' | 'page'; values: Record<string, string | null> }; filters: Record<string, unknown>; revision?: unknown;
  /** With Report.group_by: the groups on this page with their row count and totals (of every row, or of the page). */
  groups?: { scope: 'all' | 'page'; items: Array<{ value: unknown; count: number; totals: Record<string, string | null> }> };
  /** The units of columns whose unit comes from the filters, for this run (null: no common unit, no total). */
  units?: Record<string, string | null> }

/** GET /api/<model>/import: the columns a CSV can fill and the person's saved mapping. */
export interface ImportColumn { path: string; label: string; type: string; required: boolean; table?: string; target?: string; options?: string[] }
export interface ImportInfo { model: string; label: string; columns: ImportColumn[]; saved: { mapping: Record<string, string>; key: string | null } | null;
  limits: { characters: number; rows: number; records: number } }
/** A dry run's or an import's answer. */
export interface ImportResult { dry_run: boolean; records: number; rows: number; valid: number; created: number; ids: string[];
  errors: Array<{ line: number; column: string | null; message: string }>; error_csv: string | null }
export interface ImportBody { csv: string; mapping: Record<string, string>; key?: string | null; save_mapping?: boolean; all_or_nothing?: boolean }

/** An activity entry (docs/guides/activity.md). `actor` is a user id, or null for the engine; `partial` marks an entry
 * the caller sees only in part; `done` is set on follow ups (the completing entry's id, or null). */
/** `via` names the AI assistant a person's write came through; `actor` stays the person. */
export interface ActivityEntry { id: number; kind: string; actor: number | null; at: string; data: Record<string, any>; partial?: true; done?: number | null; via?: string }
/** One inbox row. `record` is null when the person cannot open the record: then nothing about it is sent. */
export interface InboxItem { id: number; kind: string; at: number; read: boolean; actor: string; text: string
  record: { model: string; id: string; label: string; title: string } | null }
export interface InboxPage { items: InboxItem[]; total: number; unread: number }
/** A page of an activity: `users` names the actors and assignees on it by user id. */
export interface ActivityPage extends Page<ActivityEntry> { users: Record<string, string> }
