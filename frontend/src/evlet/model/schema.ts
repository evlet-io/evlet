// The parts of GET /api/schema the model runtime and renderers use.
// Python is the source of truth; this only names the shapes it sends.

import type { CurrencyDisplay } from './format';

export type Expression = Record<string, unknown> | null;

/** How a value looks (look= on a field, or what a script's look method returns). */
export type Look = 'strong' | 'muted' | 'success' | 'warning' | 'danger';

export interface FieldSchema {
  name: string;
  type: string;
  label: string;
  required: boolean;
  read_only: boolean;
  hidden?: boolean;
  /** remember=True: a new record suggests the person's last saved value (GET /api/<model>/remembered). */
  remember?: boolean;
  help_text?: string;
  /** The fields help_text names, as "per {uom}" names uom ({parent.currency}: a field of the record that owns a
   * Table row). The browser fills them in as the values change; a Table row shows such help as subtext. */
  help_fields?: string[];
  /** Text behind a ? icon at the right end of the input. */
  tooltip?: string;
  /** The model script's methods for this field (docs/model-scripts.md). */
  script?: { on_change?: string; tooltip?: string; look?: string; control?: string };
  /** A fixed look for the value. */
  look?: Look;
  placeholder?: string;
  /** A unit shown after the input, such as % or days. */
  suffix?: string;
  /** Integer(grouping=False): shown without thousands separators, such as a year. */
  grouping?: boolean;
  /** Decimal(display_scale=2): shown with at most this many places and no trailing zeros (display only). */
  display_scale?: number;
  scale?: number | null;
  /** A Currency field's code when it is fixed (on the field, or an app setting read by the server). */
  currency?: string;
  /** Where a Currency field's code comes from on the record: a field, or a field of the record a Link points at. */
  currency_source?: { field: string; link?: string; model?: string };
  minimum?: string | number | null;
  maximum?: string | number | null;
  max_length?: number;
  choices?: string[];
  /** Select colors: a badge colour for some choices. */
  colors?: Record<string, string>;
  /** Options Controls hid from new values; records that hold one keep it. */
  retired_choices?: string[];
  /** Full width in the form, from a Controls layout. */
  wide?: boolean;
  target?: string;
  /** A Link's form paths its Option reads (Ref in where=); the dropdown sends their values with each search. */
  inputs?: string[];
  default?: unknown;
  default_kind?: string;
  stored?: boolean;
  /** No two records may hold the same value: Duplicate leaves it empty. */
  unique?: boolean;
  compute?: Expression;
  initial?: Expression;
  applies_when?: Expression;
  required_when?: Expression;
  locked_when?: Expression;
  visible_when?: Expression;
  /** What a list filter may use on the field (evlet/query.py); empty when it cannot be filtered. */
  operators?: string[];
  /** copy=False: Duplicate leaves this value out of the new record. Absent means it is copied. */
  copy?: boolean;
  /** column=False: left out of a list's and a Table's default columns. Absent means it is one. */
  column?: boolean;
}

/** row_changes false: the parent's save takes only full row lists without _key (a ChildTable on a plain model). */
export interface ChildSchema { name: string; model: string; label: string; link: string; min_rows?: number; max_rows?: number; row_changes?: boolean
  /** Whether list filters may match the parent on these rows. */
  filterable?: boolean
  /** Table(copy=False): Duplicate leaves these rows out of the new record. Absent means they are copied. */
  copy?: boolean
  /** The record fills these rows itself on every save (derived=True): read only, and never sent. */
  read_only?: boolean
  /** Table(sections=True): the rows may include section rows {id, section}, headings that group the rows below them. */
  sections?: boolean
  /** Row fields each section row sums over its own rows. Absent: a section shows no sums. */
  section_sums?: string[]
  /** Table(totals=...): fields of the owning record shown under the table, in order, in place of the inferred totals. */
  totals?: string[] }

/** A section row in a record's children: {id, section}. It has none of the row fields. */
export const isSectionRow = (item: Record<string, unknown>) => typeof item.section === 'string' && Object.keys(item).every(key => key === 'id' || key === 'section' || key === '_key');
export interface ActionSchema { name: string; label: string; arguments?: Array<{ name: string; type: string; required: boolean; default?: unknown }> }

/** A State (docs/states-actions.md): its steps in order and the rules between them, keyed for the move route. */
export interface StateSchema {
  field: string;
  default?: string;
  steps: Array<{ key: string; label: string; color: string | null; lock: boolean; release: boolean; final: boolean }>;
  rules: Array<{ key: string; from: string[]; to: string; label: string; by?: string[]; primary?: boolean; remark?: { mode: string; label: string | null } | null; asks?: string[] }>;
  show?: 'badge' | 'bar' | 'none';
}

export interface CalculationSchema {
  language: string;
  numeric_profile: string;
  model_schema_hash: string;
  /** Per target: local_universal (the browser may compute it) or unavailable. */
  capabilities: Record<string, string>;
  /** The plan to evaluate in the browser, present only when every result can be computed locally. */
  plan?: any;
}

/** Hidden names by kind in a list's side panel. Display only: permissions never read it. */
export interface PanelSchema { sections?: string[]; fields?: string[]; tabs?: string[]; blocks?: string[]; order?: string[] }

export interface ListTabsSchema { field: string; kind: 'state' | 'select' | 'link'; default: string }

export interface ModelSchema {
  name: string;
  label: string;
  plural: string;
  /** The model's docstring, '' when it has none. */
  description?: string;
  /** "<app>.<Class>" for a model an installed app declares; the Explorer and the workspaces read the app from it. */
  resource?: string;
  title_field: string;
  fields: FieldSchema[];
  list_fields: string[];
  search_fields?: string[];
  /** Form sections. collapsible and collapsed come from evlet.Section or a Controls layout (absent from older servers). */
  layout?: Array<{ label: string; fields: string[]; wide?: string[]; collapsible?: boolean; collapsed?: boolean | 'empty';
    /** rows: across then down; columns: down the left column, then the right. */ flow?: 'rows' | 'columns';
    /** evlet.Main: a group of the record page's main zone, which never collapses. */ main?: boolean;
    /** Main(title=...): the main group shows its label as a small heading. */ heading?: boolean;
    /** Section(description=...): a line of text under the title. */ description?: string }>;
  /** Rows per page and default order, from a Controls list view. */
  page_size?: number;
  order_by?: string;
  /** How the list opens a record: the full page (default) or a side panel beside the list. */
  open_in?: 'page' | 'panel';
  /** The list's tabs (Meta.list_tabs, Meta.list_tab or a Controls list view): the field whose values are the tabs and
   * the tab the list opens on ("all", a value, or for a Link the linked record's title). Absent: no tabs. */
  list_tabs?: ListTabsSchema;
  /** The State field a list board groups by (Meta.board); without it the list has no board. */
  board?: string;
  /** Meta.autosave: false keeps the "Discard your changes?" prompt instead of keeping unsaved changes. */
  autosave?: boolean;
  /** Fields and Tables declared derived=True: what the server's derive() fills ("field", "table" or "table.field"). The form previews them on the
   * server when the person pauses. Absent when the model derives nothing. */
  derives?: string[];
  /** Meta.summary: false leaves the record page's summary strip out. Absent means shown when it has values. */
  summary?: boolean;
  /** Meta.side_blocks: the record page's side blocks in order ('key_fields', 'related', 'files', 'info'). Absent means all. */
  side_blocks?: string[];
  /** Meta.focus: the field a new record's form puts the cursor in. Absent, or a field this role cannot edit: the
   * first editable field. Display only. */
  focus?: string;
  /** Meta.image: the Image field shown as the record's avatar or thumbnail. Absent when none, or the role cannot read it. */
  image?: string;
  /** Meta.duplicate: false hides the record's Duplicate action. Absent means Duplicate shows to roles that may create. */
  duplicate?: boolean;
  /** What a record opened in a list's side panel leaves out, by kind: panel=False flags, Meta.panel or the Controls
   * toggles. order is the order Meta.panel names tabs and blocks in. Absent means the panel shows everything. */
  panel?: PanelSchema;
  /** Every block of the record page in drawing order (Meta.layout). Absent from older servers: the first section is the
   * main zone, the other sections follow, and every Table joins the main zone. */
  record_layout?: RecordLayout;
  /** The model script (Meta.script): its address and the method run when a record opens. */
  script?: { url: string; on_open?: string };
  /** Scripts other apps add (evlet.Extend), in app install order: their on_change hooks ("field" or "table.field"). */
  extensions?: Array<{ url: string; on_open?: string; on_change?: Record<string, string> }>;
  children?: ChildSchema[];
  actions?: ActionSchema[];
  permissions?: { create: boolean; update: boolean; delete: boolean };
  /** Meta.importable, for a role that may create: the list offers Import (CSV). */
  importable?: boolean;
  /** "read" when the model's Meta.api is "read": no screen offers a write, for any role. Absent means "full". */
  api?: 'read';
  child_only?: boolean;
  calculation?: CalculationSchema;
  state?: StateSchema;
  /** Print designs the role may print a record of this model with, the default first. */
  prints?: PrintSchema[];
  /**
   * Per-field behavior. `filters` are a Link's selection filters: one group, or a list of groups any one of
   * which may match. Each value is a literal, or `{"$expr": "ref", "args": ["company"]}` for another field of
   * the form (`parent.company` from a row, `packs.unit` for a Table column, `item.unit` through a Link; see
   * model/links.ts). `filters_blocked` means they read a field the role cannot, so only the server applies them.
   */
  behavior?: Record<string, { filters?: Record<string, unknown> | Array<Record<string, unknown>>; filters_blocked?: boolean } & Record<string, unknown>>;
}

/** A filter condition of a layout block: [field, operator, value], where the value may be
 * `{"$expr": "ref", "args": ["field"]}` for that field of the record. */
export type LayoutCondition = [string, string, unknown];

/** One block of a record layout, in drawing order, with its stable name (absent from older servers). Sections are
 * named by title; their fields are in the model's layout. A table that is not main is a TableSection. */
export type LayoutBlock = { name?: string } & (
  | { kind: 'section'; label: string; main?: boolean }
  | { kind: 'table'; name: string; main?: boolean; collapsible?: boolean; collapsed?: boolean | 'empty' }
  | { kind: 'related'; model: string; link: string; label: string; filters: LayoutCondition[]; fields: string[]; limit: number; order: string[] }
  | { kind: 'html'; html: string }
  | { kind: 'custom'; name: string; label: string; custom: string; main?: boolean; collapsible?: boolean; collapsed?: boolean | 'empty' }
  | { kind: 'chart'; type: 'bar' | 'line' | 'stat'; model: string; link: string; x: string | null; y: string[]; label: string | null; filters: LayoutCondition[] });

/** The record layout: blocks marked main are the main zone, drawn open first (without one, the first section is),
 * and the rest are "more information". */
export interface RecordLayout { blocks: LayoutBlock[] }

/** A print design (evlet.PrintDesign) the role may print with; the PDF comes from the server. */
export interface PrintSchema { name: string; title: string; default: boolean }


export interface AppSchema { version: number; ui_version: number; models: ModelSchema[];
  /** Reports the role may run (evlet.Report), with their filters, columns and view settings. */ reports?: ReportSchema[];
  /** Present when the app has print designs; available is false without the server's print extra. */ printing?: { available: boolean };
  /** How the currency codes the site changed are shown (Controls, Currencies); other codes show as 'AED 25,200.00'. */
  currency_display?: Record<string, CurrencyDisplay>;
  /** Decimal places of every currency code that does not have 2 (ISO 4217 with the site's changes); others have 2. */
  currency_decimals?: Record<string, number>;
  /** Named sidebars (evlet.Workspace), with only what this role can open; docs/ui.md#workspaces. */ workspaces?: WorkspaceSchema[];
  /** The IANA zone the server dates today() in (Instance.timezone, UTC by default). Absent from older servers. */
  timezone?: string;
  /** App pages this role may open inside the desk (evlet.Page); docs/ui.md#app-pages. */
  pages?: { key: string; title: string; icon: string | null; url: string }[] }

/** A workspace: declared by an app, or the automatic one of an app that declares none. */
export interface WorkspaceSchema {
  key: string;
  label: string;
  icon: string | null;
  /** The app that declares it ("app" for an application built by hand); null for a workspace added in Controls. */
  app: string | null;
  /** custom: added on this site (Controls workspace overrides). */
  source: 'declared' | 'automatic' | 'custom';
  /** Home, directly under the switcher above every section (Workspace(home=...)): kind 'home' opens the start
   * page, any other kind its target. Absent from older servers. */
  home?: WorkspaceItem | null;
  groups: WorkspaceGroup[];
}

/** A parent of a workspace's sidebar; never empty. Its section is the bold title above it (NavSection), its colour one
 * of the tints (null: a stable one from its key). A link (`link`) is a parent that opens its one item. The colour,
 * section and link are absent from older servers. */
export interface WorkspaceGroup { key: string; label: string; icon: string | null; color?: string | null;
  section?: { key: string; label: string } | null; link?: boolean; items: WorkspaceItem[] }

/** One sidebar entry. The key is stable: model:<name>[:<label or view>], report:<name>, api:<endpoint> or url:<label>. */
export type WorkspaceItem = { /** Replaces the kind's icon (Shortcut(icon=...)). */ icon?: string | null } & (
  | { key: string; kind: 'model'; label: string; model: string; view: 'list' | 'board';
      /** Conditions in the list address form (?f=), or null for the whole list. */ filters: unknown[] | null;
      /** A badge filter is declared and this role may count by it (GET /api/_nav/badges). */ badge?: boolean }
  | { key: string; kind: 'report'; label: string; report: string }
  | { key: string; kind: 'api'; label: string; api: string }
  | { key: string; kind: 'url'; label: string; url: string; /** Opens in a new tab, with the open-externally icon. */ new_tab?: boolean }
  | { key: string; kind: 'home'; label: string });

/** A report column: its type, and for a link column the model its values open. */
export interface ReportColumn { name: string; type: 'text' | 'integer' | 'decimal' | 'currency' | 'date' | 'boolean' | 'link'; label: string | null;
  link: string | null; total: boolean; unit: string | null;
  /** The unit is worked out per run from the filters (Ref or callable): the page's `units` names it. */
  unit_from_filters?: boolean;
  /** Drill down: each cell opens this report, its filters from the row's columns (or this report's filters). */
  report?: string; filters?: Record<string, string>;
  /** 'model.field' the column reads: hidden from people who cannot read that field; a Select there gives the cell its labels. */
  source?: string | null }

/** A report (GET /api/_reports or the schema's reports): its filters are the fields of a transient form. */
export interface ReportSchema {
  name: string;
  label: string;
  /** Shown on the report's Explorer card when the server sends one (none does yet). */
  description?: string;
  fields: Array<FieldSchema & { calculated?: boolean }>;
  autorun: boolean;
  columns: ReportColumn[];
  /** The sidebar heading it is listed under; empty lists it under Reports alone. */
  group: string;
  /** The model whose list offers it. */
  model: string | null;
  /** What its `model` is: "ledger" for a ledger model (never named in `model`), "model" otherwise, null without one. */
  source_kind?: 'ledger' | 'model' | null;
  sortable: string[];
  export: boolean;
  chart: { type: 'bar' | 'line'; x: string; y: string[]; label: string | null } | null;
  /** A column whose rows are kept together, with a heading and a subtotal for each group. */
  group_by?: string | null;
  /** Print designs the role may print it with (Print Design). */
  prints?: Array<{ name: string; title: string; default: boolean }>;
}

/** Look up models and fields by name. */
export class SchemaIndex {
  private readonly models = new Map<string, ModelSchema>();
  private readonly fields = new Map<string, Map<string, FieldSchema>>();

  constructor(readonly schema: AppSchema) {
    for (const model of schema.models) {
      this.models.set(model.name, model);
      this.fields.set(model.name, new Map(model.fields.map(field => [field.name, field])));
    }
  }

  model(name: string): ModelSchema {
    const model = this.models.get(name);
    if (!model) throw new Error(`Unknown model ${name}`);
    return model;
  }

  /** Whether this role's schema has the model: /api/schema leaves out models the role cannot read. */
  has(name: string): boolean { return this.models.has(name); }

  field(model: string, name: string): FieldSchema | undefined { return this.fields.get(model)?.get(name); }

  /** The model of a child table, for example order + lines -> order_lines. */
  childModel(model: string, table: string): ModelSchema {
    const child = this.model(model).children?.find(item => item.name === table);
    if (!child) throw new Error(`${model} has no table ${table}`);
    return this.model(child.model);
  }
}

/** Whether the value of this field is calculated (compute=), so it is never edited. */
export const isCalculated = (field: FieldSchema) => field.compute !== null && field.compute !== undefined;

/** A write a person may be offered on a model's screens. */
export type Verb = 'create' | 'update' | 'delete';

/** Whether screens offer this write on the model: never for Meta.api = "read", and only when the server's
 * permissions for the signed-in person grant it. The server always sends permissions, so absent means no.
 * Display only: the backend checks every write again. */
export const can = (model: Pick<ModelSchema, 'api' | 'permissions'> | null | undefined, verb: Verb): boolean =>
  Boolean(model && model.api !== 'read' && model.permissions?.[verb] === true);
