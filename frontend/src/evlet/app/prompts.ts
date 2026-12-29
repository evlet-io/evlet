// Prompts (evlet.Prompt, docs/guides/prompts.md): a modal on the record engine, a RecordStore over the prompt's
// schema. The server is asked only to check (when the browser cannot calculate) and to submit, by ticket.

import { html } from '../dom';
import { ApiError, ConflictError, ValidationError, type FieldErrors } from '../api';
import { RecordStore, type Row } from '../model/record';
import { SchemaIndex, type FieldSchema, type ModelSchema } from '../model/schema';
import { autofocusForm, initialFocusField } from '../ui/autofocus';
import { ChildTable } from '../ui/childtable';
import { fieldFor } from '../ui/fields';
import { fieldsGrid } from '../ui/reveal';
import { DialogFooter, openModal, toast } from '../ui/layers';
import { commitTyped } from '../ui/shortcuts';
import { formFields, type ScreenModel } from './meta';
import type { AppContext } from './context';

/** A prompt as an action, a submit or an endpoint answers it: its ticket, title, schema and starting values. */
export interface PromptSurface {
  ticket: string;
  name: string;
  title: string;
  primary: string;
  source: { model: string; id: string; title: string } | null;
  /** The prompt and its Table rows, as models of the schema. */
  models: ModelSchema[];
  values: Record<string, any>;
  errors: FieldErrors;
  states: Record<string, string>;
}

/** What an action or a prompt's submit() returns. */
export interface Outcome {
  message?: string;
  open?: { model: string; id: string };
  /** A new record to review, saved only on Create. `values` are the writable fields; `calculated` the whole record. */
  new?: { model: string; values: Record<string, unknown>; calculated?: Record<string, unknown> };
  data?: unknown;
  /** The next prompt (a wizard). */
  prompt?: PromptSurface;
}

let context: AppContext | null = null;

/** Called once by the app, so a workspace shortcut can open an endpoint's prompt. */
export function usePrompts(ctx: AppContext) { context = ctx; }

// Values an outcome hands to the new-record screen of its model, taken once.
const prefills = new Map<string, { values: Record<string, unknown>; from: string; ready: boolean }>();

/** The values an outcome left for a new record of `model`, if any (taken once). */
export function takePrefill(model: string) {
  const found = prefills.get(model);
  prefills.delete(model);
  return found ?? null;
}

/** Follow an outcome: say its message, open its record or new record, or show the next prompt. Whether it did anything. */
export async function follow(ctx: AppContext, outcome: Outcome | null | undefined, from = ''): Promise<boolean> {
  if (!outcome) return false;
  if (outcome.message) toast(outcome.message, { icon: 'check' });
  if (outcome.new) {
    prefills.set(outcome.new.model, { values: outcome.new.calculated ?? outcome.new.values ?? {}, from, ready: Boolean(outcome.new.calculated) });
    await ctx.router.go('create', { model: outcome.new.model });
  } else if (outcome.open) await ctx.router.go('record', { model: outcome.open.model, id: String(outcome.open.id) });
  if (outcome.prompt) await openPrompt(ctx, outcome.prompt);
  return Boolean(outcome.message || outcome.new || outcome.open || outcome.prompt);
}

/** Call an @api endpoint and follow what it returns: a workspace shortcut that opens a prompt. */
export async function openService(name: string) {
  if (!context) throw new Error('openService needs the running app');
  try { await follow(context, await context.api.service<Outcome>(name)); }
  catch (error) { toast(error instanceof ApiError ? error.message : 'This could not be opened', { tone: 'error' }); }
}

/** The values a submit sends: what people can fill in, and each row under its key. */
function payload(row: Row): Record<string, unknown> {
  const values: Record<string, unknown> = {};
  for (const [name, field] of row.fields) if (!field.calculated && !field.meta.read_only && !field.fetched) values[name] = field.value.peek();
  if (row.tables.size) values.children = Object.fromEntries([...row.tables].map(([name, table]) =>
    [name, table.rows.peek().map(line => ({ _key: line.key, ...payload(line) }))]));
  return values;
}

/** Show a prompt. Resolves with its submit's outcome (after following it), or null when it was closed. */
export async function openPrompt(ctx: AppContext, surface: PromptSurface): Promise<Outcome | null> {
  let outcome: Outcome | null = null;
  const sent = await sheet(ctx, { models: surface.models, name: surface.name, values: surface.values, errors: surface.errors,
    title: surface.source?.title ? `${surface.title} · ${surface.source.title}` : surface.title, primary: surface.primary,
    changed: surface.source ? 'The record changed after this opened. Close it and open it again.' : null,
    check: values => ctx.api.prompt<{ values: Record<string, any> }>(surface.ticket, 'check', values),
    send: async values => { outcome = await ctx.api.prompt<Outcome>(surface.ticket, 'submit', values); } });
  if (!sent) return null;
  if (!(await follow(ctx, outcome, surface.title))) toast(`${surface.title} done`, { icon: 'check' });
  return outcome;
}

/** A small form in the same modal (a move's asks, an action's arguments). `run` answers null, a message or field errors. */
export function openForm(ctx: AppContext, options: { title: string; primary?: string; fields: FieldSchema[];
  run: (values: Record<string, unknown>) => Promise<string | Record<string, string> | null> }): Promise<boolean> {
  const name = '_form';
  const fields = options.fields.map(meta => ({ ...meta, hidden: false }));
  const model = { name, label: options.title, plural: options.title, title_field: 'id', list_fields: [], search_fields: [], fields,
    children: [], actions: [], permissions: { create: true, update: true, delete: false } } as unknown as ModelSchema;
  return sheet(ctx, { models: [model], name, title: options.title, primary: options.primary ?? options.title, narrow: true,
    values: Object.fromEntries(fields.filter(meta => meta.default !== undefined).map(meta => [meta.name, meta.default])),
    send: async values => {
      const problem = await options.run(Object.fromEntries(Object.entries(values).filter(([key, value]) =>
        key !== 'children' && value !== null && value !== undefined && value !== '')));
      if (typeof problem === 'string') throw new ApiError(problem, 0, 'response');
      if (problem) throw new ValidationError('Validation failed', 422, 'validation', problem);
    } });
}

interface SheetOptions {
  models: ModelSchema[]; name: string; title: string; primary: string; values: Record<string, any>; errors?: FieldErrors;
  narrow?: boolean; changed?: string | null;
  /** Asks the server what it works out: derive(), query= and fetch= values. */
  check?: (values: Record<string, unknown>) => Promise<{ values: Record<string, any> }>;
  /** Sends the values; rejects with an ApiError (a ValidationError for field errors) when refused. */
  send: (values: Record<string, unknown>) => Promise<void>;
}

/** Ask an app page's yes-or-no question (page.confirm); resolves true for OK. */
export function confirmText(text: string): Promise<boolean> {
  return new Promise(resolve => {
    let answered = false;
    const answer = (value: boolean, done: () => void) => { answered = true; resolve(value); done(); };
    openModal({ title: text, icon: 'info', narrow: true, body: () => null,
      footer: done => DialogFooter({ cancel: () => answer(false, done), submit: { label: 'OK', variant: 'primary', onClick: () => answer(true, done) } }),
      onClose: () => { if (!answered) resolve(false); } });
  });
}

/** The modal on the record engine. Resolves true once sent, false when closed. */
async function sheet(ctx: AppContext, options: SheetOptions): Promise<boolean> {
  const index = new SchemaIndex({ ...ctx.schema.schema, models: [...ctx.schema.schema.models, ...options.models] });
  const store = new RecordStore({ api: ctx.api, schema: index, model: options.name, user: ctx.user,
    evaluate: record => options.check ? options.check(payload(record.root)) : Promise.resolve({ values: {} }) });
  await store.create(options.values);
  const model = index.model(options.name) as ScreenModel;
  const fields = formFields(model);
  if (options.errors && Object.keys(options.errors).length) store.showErrors(options.errors);

  const body = () => [
    fields.length ? html`<div class="ev-cmp-grid">${fieldsGrid(fields.map(meta => fieldFor({ field: store.field(meta.name), links: ctx.links })))}</div>` : null,
    ...(model.children ?? []).map(child => html`<div class="prompt-table">${ChildTable({ table: store.table(child.name), title: child.label, icon: 'rows-3', links: ctx.links })}</div>`),
  ];

  return new Promise(resolve => {
    let settled = false, busy = false;
    const finish = (sent: boolean) => { if (!settled) { settled = true; store.dispose(); resolve(sent); } };
    const submit = async (close: () => void) => {
      if (busy || !commitTyped()) return;
      busy = true;
      store.formError.set(null);
      try {
        await store.idle();
        await options.send(payload(store.root));
        // Settled before closing: closing alone means the form was set aside.
        finish(true);
        close();
      } catch (error) {
        if (error instanceof ValidationError) store.showErrors(error.fields);
        else if (error instanceof ConflictError) store.formError.set(options.changed ?? error.message);
        else store.formError.set(error instanceof ApiError ? error.message : 'This could not be submitted');
      } finally { busy = false; }
    };
    let closeSheet = () => {};
    const confirmClose = () => {
      if (!store.editVersion.peek()) return true;
      openModal({ title: 'Discard what you filled in?', icon: 'info', tint: 'amber', narrow: true, body: () => html`<p>Nothing is saved.</p>`,
        footer: close => DialogFooter({ cancel: close, submit: { label: 'Discard', variant: 'danger', onClick: () => { close(); closeSheet(); } } }) });
      return false;
    };
    closeSheet = openModal({ title: options.title, icon: 'file-text', tint: 'blue', className: 'prompt', narrow: options.narrow, confirmClose,
      onClose: () => finish(false), onSubmit: () => void submit(closeSheet),
      body: () => [body(), html`<p class="ev-error full" role="alert" hidden=${() => !store.formError.get()}>${() => store.formError.get() ?? ''}</p>`],
      footer: close => DialogFooter({ note: options.narrow ? '' : 'Nothing is saved until you submit this.', cancel: () => { if (confirmClose()) close(); },
        submit: { label: options.primary, onClick: () => void submit(close) } }) });
    // The first field that can be filled in, takes the focus.
    const opened = [...document.querySelectorAll<HTMLElement>('.modal.prompt')].pop();
    if (opened) autofocusForm(opened, () => initialFocusField(fields.map(meta => store.field(meta.name))));
  });
}
