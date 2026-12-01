// The finite-v1 engine (model/finite.ts) against the Python-generated plans and scenarios (finite-fixtures.json),
// the record store replaying the same scenarios through its public API, and opt-in timings
// (FINITE_BENCH=1 FINITE_BENCH_OUT=bench.json npx vitest run src/evlet/tests/finite-engine.test.ts).
import { afterEach, describe, expect, it } from 'vitest';
import fixtures from './finite-fixtures.json';
import engineSource from '../model/finite.ts?raw';
import fixtureSource from './finite-fixtures.json?raw';
import { FiniteDocument, CalcError, parse, text, add, sub, mul, div, quantize, dayNumber, dayText } from '../model/finite';
import { createClient } from '../api';
import { legacyRecordId } from '../ids';
import { RecordStore, type Row } from '../model/record';
import { setCurrencyDecimals } from '../model/format';
import type { AppSchema, ModelSchema } from '../model/schema';

const plans = fixtures.plans as Record<string, any>;

function handle(document: FiniteDocument, label: string) { return label === '' ? document.root.handle : document.find(label); }

function apply(document: FiniteDocument, command: any[]) {
  const [kind, ...args] = command;
  if (kind === 'set') document.set(handle(document, args[0]), args[1], args[2]);
  else if (kind === 'add') document.addRow(handle(document, args[0]), args[1], args[2]);
  else if (kind === 'remove') document.removeRow(handle(document, args[0]));
  else if (kind === 'reorder') document.reorder(handle(document, args[0]), args[1], args[2].map((label: string) => handle(document, label)));
  else if (kind === 'today') document.setToday(args[0]);
  else if (kind === 'lookup') document.setLookups(args[0], args[1], args[2]);
  else if (kind === 'batch') document.batch(() => { for (const item of args[0]) apply(document, item); });
}

// A row's source values, to rebuild the document from scratch and compare with the incremental result.
function sources(row: any): any {
  const result: any = {...row.values, ...(row.id !== null ? {id: row.id} : {}), ...(row.parent ? {_key: row.key} : {})};
  if (Object.keys(row.children).length)
    result.children = Object.fromEntries(Object.entries(row.children).map(([table, items]: [string, any]) => [table, items.map(sources)]));
  return result;
}

// Rule states of every row that declares rules, by row label; a Table's rules under "table:" + its name.
function ruleMap(document: FiniteDocument) {
  const result: Record<string, any> = {};
  for (const [handle, row] of document.rows) {
    const tables = Object.entries(document.tableStates(handle)).map(([name, state]) => ['table:' + name, state] as const);
    const all: Record<string, unknown> = {...document.ruleStates(handle), ...Object.fromEntries(tables)};
    const states = Object.fromEntries(Object.keys(all).sort().map(key => [key, all[key]]));
    if (Object.keys(states).length) result[row.label.replace(/\.$/, '') || '$root'] = states;
  }
  return Object.fromEntries(Object.keys(result).sort().map(key => [key, result[key]]));
}

// A rebuilt session receives the same host inputs (currencies, today and lookups) as the original.
function rebuild(document: FiniteDocument, plan: any) {
  const fresh = new FiniteDocument(plan, sources(document.root), undefined, document.currencies);
  fresh.batch(commands => {
    if (document.today !== null) commands.setToday(document.today);
    for (const [model, records] of document.lookups) for (const [id, values] of records) commands.setLookups(model, id, {...values});
  });
  return fresh;
}

function strip(value: any): any {
  if (Array.isArray(value)) return value.map(strip);
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).filter(([key]) => key !== '_handle').map(([key, item]) => [key, strip(item)]));
  return value;
}

describe('finite-v1 browser evaluator against the Python plans', () => {
  it('agrees with Python on edge inputs and malformed documents', () => {
    // JSON.parse keeps "__proto__" as an own key, as a network response would; the module import does not.
    const inputs = JSON.parse(fixtureSource).invalid_inputs;
    for (const item of inputs.values) {
      const snap = new FiniteDocument(plans.states, {a: item.input}).snapshot();
      expect([snap._states?.sum_null ?? null, snap.whole, snap._states?.whole ?? null]).toEqual([item.sum_null, item.whole, item.whole_state]);
    }
    for (const item of inputs.documents) {
      let code: string | null = null;
      try { new FiniteDocument(plans.states, structuredClone(item.data)); } catch (exc) { code = (exc as CalcError).code; }
      expect(code).toBe(item.error);
    }
    const document = new FiniteDocument(plans.invoice, {children: {items: [{_key: 'a'}]}});
    expect(() => document.reorder(document.root.handle, 'items', ['h2,h3'] as any)).toThrow('DOCUMENT_STRUCTURE_ERROR');
    expect(() => document.set(document.root.handle, '__proto__', {inclusive: true})).toThrow('DOCUMENT_STRUCTURE_ERROR');
    expect(() => new FiniteDocument(plans.invoice, {children: {items: null}})).toThrow('DOCUMENT_STRUCTURE_ERROR');
  });

  it('imports nothing and does not use the DOM', () => {
    expect(engineSource).not.toMatch(/^\s*import\b/m);
    expect(engineSource).not.toMatch(/\b(window|globalThis)\.|\bdocument\.(createElement|body|querySelector)/);
  });

  it.each(fixtures.numeric as any[])('computes $op($a, $b) like Python', (item: any) => {
    const run = () => item.op.startsWith('round') ? text(quantize(parse(item.a), item.b, item.op === 'round_even' ? 'half_even' : 'half_up'))
      : text(({add, sub, mul, div} as any)[item.op](parse(item.a), parse(item.b)));
    if (item.error) expect(run).toThrow(item.error);
    else expect(run()).toBe(item.expected);
  });

  for (const scenario of fixtures.scenarios as any[]) {
    it(`replays ${scenario.name} with identical snapshots, states and changed results`, () => {
      const document = new FiniteDocument(plans[scenario.model], structuredClone(scenario.data), undefined, scenario.currencies ?? null);
      const [initial, ...steps] = scenario.steps;
      expect(strip(document.snapshot())).toEqual(initial.snapshot);
      expect(document.trace.changed).toEqual(initial.changed);
      expect(document.lookupRequests()).toEqual(initial.requests);
      if (initial.rules) expect(ruleMap(document)).toEqual(initial.rules);
      for (const step of steps) {
        if (step.error) {
          let code = '';
          try { apply(document, structuredClone(step.command)); } catch (exc) { code = (exc as CalcError).code; }
          expect(code).toBe(step.error);
        } else {
          apply(document, structuredClone(step.command));
          expect(document.trace.changed).toEqual(step.changed);
        }
        expect(strip(document.snapshot())).toEqual(step.snapshot);
        expect(document.lookupRequests()).toEqual(step.requests);
        if (step.rules) expect(ruleMap(document)).toEqual(step.rules);
        // A rebuilt session would treat unsaved edits as saved, which changes what saved locks keep.
        if (scenario.name !== 'saved-locks-and-resends') expect(strip(rebuild(document, plans[scenario.model]).snapshot())).toEqual(step.snapshot);
      }
    });
  }

  it('does not re-evaluate other rows when one row changes', () => {
    // The shared fixtures do not compare evaluation counts, so each engine guards this itself.
    const evaluated = (count: number) => {
      const items = Array.from({length: count}, (_, index) => ({_key: 'r' + index, qty: '2', rate: '150'}));
      const document = new FiniteDocument(plans.invoice, {inclusive: false, children: {items}});
      document.set(document.find('items.r0'), 'qty', '3');
      expect(document.trace.changed).not.toContain('items.r1.net');
      return document.trace.evaluated;
    };
    expect(evaluated(3)).toBe(evaluated(30));
  });

  it('publishes rule states once per batch and keeps a touched value over its initial', () => {
    const document = new FiniteDocument(plans.offer, {customer: 7});
    const root = document.root.handle, seen: any[] = [];
    const stop = document.observeRules(root, states => seen.push(states));
    document.batch(commands => { commands.set(root, 'stage', 'lost'); commands.set(root, 'price', '200'); });
    expect(seen).toHaveLength(1);
    expect(seen[0].reason).toEqual({applies: true, required: true, locked: false, visible: true});
    expect(seen[0].note.required).toBe(true);
    document.set(root, 'hours', 60);
    expect(seen).toHaveLength(1);
    document.batch(commands => { commands.set(root, 'customer', 8); commands.set(root, 'discount', '3'); });
    document.setLookups('customer', 8, {credit_days: 10, rate: '1.25'});
    expect([document.snapshot().discount, document.snapshot().terms]).toEqual(['3', '10']);
    stop();
    document.set(root, 'stage', 'won');
    expect(seen).toHaveLength(1);
    const broken = structuredClone(plans.offer);
    broken.fields[0].kind = 'compute';
    expect(() => new FiniteDocument(broken)).toThrow('UNSUPPORTED_EXPRESSION');
  });

  it('rejects unknown plans, operations and async batches', () => {
    const plan = plans.invoice;
    expect(() => new FiniteDocument({...plan, numeric_profile: 'decimal28-half-up-v1'})).toThrow('SCHEMA_VERSION_MISMATCH');
    expect(() => new FiniteDocument({...plan, limits: {...plan.limits, evaluation_steps: 5}})).toThrow('SCHEMA_VERSION_MISMATCH');
    expect(() => new FiniteDocument({...plan, model_schema_hash: undefined})).toThrow('SCHEMA_VERSION_MISMATCH');
    for (const invalid of fixtures.invalid_plans as any[]) {
      const broken = structuredClone(plan);
      broken.fields[broken.fields.length - 1].expression = invalid.expression;
      expect(() => new FiniteDocument(broken, {})).toThrow('UNSUPPORTED_EXPRESSION');
    }
    const document = new FiniteDocument(plan, {children: {items: []}});
    expect(() => document.batch(async () => undefined)).toThrow('ASYNC_BATCH_UNSUPPORTED');
    expect(document.revision).toBe(1);
  });

  it('keeps failed commands atomic, checks arity and bounds, and refuses async callbacks', () => {
    const plan = plans.invoice;
    const document = new FiniteDocument(plan, {inclusive: false, children: {items: [{_key: 'a', qty: '1', rate: '10'}, {_key: 'b', qty: '2', rate: '10'}]}});
    const before = JSON.stringify(document.snapshot()), rows = document.rows.size, a = document.find('items.a');
    document.batch(commands => {
      expect(() => commands.reorder(document.root.handle, 'items', [a])).toThrow(CalcError);
      expect(() => commands.reorder(document.root.handle, 'items', [a, a])).toThrow(CalcError);
      expect(() => commands.addRow(document.root.handle, 'items', {_key: 'b', qty: '5'})).toThrow(CalcError);
    });
    expect(JSON.stringify(document.snapshot())).toBe(before);
    expect(document.rows.size).toBe(rows);
    let late = false;
    expect(() => document.batch(async commands => { await null; late = true; commands.set(a, 'qty', '7'); })).toThrow('ASYNC_BATCH_UNSUPPORTED');
    expect(late).toBe(false);
    const literal = (type: string, value: unknown) => ({$expr: 'literal', type, value});
    for (const expression of [{$expr: 'add', args: []}, {$expr: 'add', args: [literal('integer', 1), literal('integer', 1)]},
      {$expr: 'round', args: [literal('decimal', '1'), literal('decimal', '1')]}, {$expr: 'aggregate', kind: 'sum', table: 'items', field: 'net'},
      literal('decimal', 'NaN')]) {
      const broken = structuredClone(plan);
      broken.fields[0].expression = expression;
      expect(() => new FiniteDocument(broken, {})).toThrow(CalcError);
    }
    const bounded = structuredClone(plan);
    bounded.tables.$root.fields.grand_total.minimum = '1000';
    const small = new FiniteDocument(bounded, {inclusive: false, children: {items: [{qty: '1', rate: '10'}]}});
    expect(small.snapshot()._states.grand_total.code).toBe('COMPUTE_RANGE_ERROR');
  });

  it('enforces each table\'s max_rows from the plan and rejects invalid row limits', () => {
    const plan = plans.capped;
    expect(plan.tables['lines[*]'].max_rows).toBe(2);
    expect(plan.limits.collection_rows).toBe(1000);
    expect(plan.limits.document_rows).toBe(5000);
    expect(() => new FiniteDocument(plan, {children: {lines: [{}, {}, {}]}})).toThrow('CALCULATION_LIMIT_EXCEEDED');
    const document = new FiniteDocument(plan, {children: {lines: [{_key: 'a'}, {_key: 'b'}]}});
    expect(() => document.addRow(document.root.handle, 'lines', {})).toThrow('CALCULATION_LIMIT_EXCEEDED');
    for (const value of [1001, -1, 1.5, '2']) {
      const broken = structuredClone(plan);
      broken.tables['lines[*]'].max_rows = value;
      expect(() => new FiniteDocument(broken, {})).toThrow('SCHEMA_VERSION_MISMATCH');
    }
    const inverted = structuredClone(plan);
    inverted.tables['lines[*]'].min_rows = 3;
    expect(() => new FiniteDocument(inverted, {})).toThrow('SCHEMA_VERSION_MISMATCH');
    const wide = structuredClone(plan);
    wide.tables['lines[*]'].max_rows = 1000;
    expect(new FiniteDocument(wide, {children: {lines: Array.from({length: 1000}, () => ({qty: '1'}))}}).snapshot().total).toBe('1000.0000');
  });

  it('changes nothing for a refused command and keeps what ran before a failing callback', () => {
    const document = new FiniteDocument(plans.invoice, {inclusive: false, children: {items: []}});
    const root = document.root.handle;
    document.batch(commands => {
      commands.addRow(root, 'items', {qty: '2', rate: '10'});
      expect(() => commands.set('nope', 'qty', '1')).toThrow(CalcError);
      expect(() => commands.batch(inner => { inner.set(root, 'inclusive', true); throw new Error('stop'); })).toThrow('stop');
    });
    // The refused set changed nothing; the nested batch's set ran before its error, so it is kept.
    expect(document.snapshot().grand_total).toBe('20.00');
    expect(document.snapshot().inclusive).toBe(true);
    const bounded = structuredClone(plans.invoice);
    bounded.tables.$root.fields.grand_total.maximum = '1E+3';
    expect(() => new FiniteDocument(bounded, {})).toThrow(CalcError);
  });

  it('leaves no half-built rows when a new row is refused', () => {
    const document = new FiniteDocument(plans.project, {children: {phases: [{_key: 'A', children: {tasks: [{_key: 'a1', hours: '2'}]}}]}});
    const root = document.root.handle, rows = document.rows.size, nodes = document.deps.size;
    expect(() => document.addRow(root, 'phases', {_key: 'C', children: {tasks: [{hours: '1'}, {hours: '2', nope: '1'}]}})).toThrow('DOCUMENT_STRUCTURE_ERROR');
    expect(() => document.addRow(root, 'phases', {_key: 'A', children: {tasks: [{hours: '1'}]}})).toThrow('DOCUMENT_STRUCTURE_ERROR');
    expect([document.rows.size, document.deps.size, document.revision]).toEqual([rows, nodes, 1]);
    document.addRow(root, 'phases', {_key: 'C', children: {tasks: [{hours: '1'}]}});
    expect(document.rows.size).toBe(rows + 2);
  });

  it('refuses every command after a batch fails to settle', () => {
    const items = Array.from({length: 5}, () => ({qty: '1'}));
    const document = new FiniteDocument(plans.invoice, {children: {items}}, 400);
    const root = document.root.handle;
    expect(() => document.batch(commands => { for (let index = 0; index < 20; index++) commands.addRow(root, 'items', {qty: '1'}); }))
      .toThrow('CALCULATION_LIMIT_EXCEEDED');
    expect(document.broken).toBe(true);
    expect(() => document.set(root, 'inclusive', true)).toThrow('DOCUMENT_STRUCTURE_ERROR');
  });

  it('publishes one revision per batch and blocks observer mutation', () => {
    const document = new FiniteDocument(plans.invoice, {inclusive: true, children: {items: [{_key: 'a', qty: '1', rate: '105'}]}});
    const seen: Array<[number, string]> = [];
    document.observe(document.root.handle, 'grand_total', result => seen.push([document.revision, String((result as any).value && text((result as any).value))]));
    document.batch(commands => {
      commands.set(commands.root.handle, 'inclusive', false);
      commands.batch(inner => inner.set(inner.find('items.a'), 'qty', '2'));
    });
    expect(seen).toEqual([[2, '220.5']]);
    const stop = document.observe(document.root.handle, 'net_total', () => document.set(document.root.handle, 'inclusive', true));
    expect(() => document.set(document.find('items.a'), 'qty', '3')).toThrow('REACTIVE_REENTRANCY');
    stop(); stop();
    expect(document.snapshot().inclusive).toBe(false);
    document.dispose();
    expect(() => document.set('h1', 'inclusive', true)).toThrow('DOCUMENT_STRUCTURE_ERROR');
  });

  it('supplies today and Link lookups through the host API and recomputes only their dependents', () => {
    const document = new FiniteDocument(plans.sale, {customer: 7, issued: '2026-10-28', amount: '100.05'});
    expect(document.lookupRequests()).toEqual([['customer', '0000000000007', ['credit_days', 'rate', 'region', 'since', 'vip']]]);
    document.setLookups('customer', 7, {credit_days: 30, rate: '2.50', vip: true, region: null, since: '2026-10-01'});
    expect(document.lookupRequests()).toEqual([]);
    const snap = document.snapshot();
    expect([snap.due, snap.discount, snap.net, snap.loyal]).toEqual(['2026-11-27', '2.50', '97.55', '27']);
    expect(snap._states.grace_due.state).toBe('pending');
    document.setLookups('customer', 7, {rate: '5'});
    expect(document.trace.changed).toEqual(['discount', 'net']);
    expect(document.snapshot().discount).toBe('5.00');
    // Rejected lookups leave the session unchanged; one supplied before a failing callback is kept.
    expect(() => document.setLookups('customer', 7, {secret: 1})).toThrow('DOCUMENT_STRUCTURE_ERROR');
    expect(() => document.setLookups('customer', -1, {rate: '1'})).toThrow('DOCUMENT_STRUCTURE_ERROR');
    expect(document.snapshot().discount).toBe('5.00');
    expect(() => document.batch(commands => { commands.setLookups('customer', 7, {rate: '9'}); throw new Error('stop'); })).toThrow('stop');
    expect(document.snapshot().discount).toBe('9.00');
    const schedule = new FiniteDocument(plans.schedule, {start: '2024-02-28'});
    expect(schedule.snapshot()._states.age.causes).toEqual(['@today']);
    schedule.setToday('2024-03-01');
    expect(schedule.snapshot().age).toBe('2');
  });

  it('validates rounding in plans and matches Python ordinals for dates', () => {
    const broken = structuredClone(plans.rounding);
    broken.fields[0].rounding = 'down';
    expect(() => new FiniteDocument(broken, {})).toThrow('UNSUPPORTED_EXPRESSION');
    expect([dayNumber('0001-01-01'), dayNumber('1970-01-01'), dayNumber('2024-02-29'), dayNumber('9999-12-31')]).toEqual([1, 719163, 738945, 3652059]);
    for (let day = 1; day <= 3652059; day += 997) expect(dayNumber(dayText(day))).toBe(day);
    for (const bad of ['0000-01-01', '2023-02-29', '2024-13-01', '2024-1-01', '20240101', ' 2024-01-01'])
      expect(() => dayNumber(bad)).toThrow('COMPUTE_TYPE_ERROR');
    expect(() => dayText(3652060)).toThrow('COMPUTE_RANGE_ERROR');
    expect(text(quantize(parse('0.125'), 2, 'half_even'))).toBe('0.12');
    expect(text(quantize(parse('-0.135'), 2, 'half_even'))).toBe('-0.14');
  });
});

// A schema for a plan alone: one model per table, with calculated fields marked. A Currency field whose code is
// an app setting gets the code the scenario's host input names, as /api/schema sends it.
function schemaFor(plan: any, currencies: any = null): AppSchema {
  const entries = Object.values<any>(plan.tables);
  const models: ModelSchema[] = entries.map(entry => ({
    name: entry.model, label: entry.model, plural: entry.model, title_field: 'id', list_fields: [],
    fields: Object.entries<any>(entry.fields).map(([name, meta]) => ({
      name, type: meta.kind, label: name, required: meta.required, read_only: meta.computed, compute: meta.computed ? {} : null, default_kind: 'none',
      ...settingCode(plan, entry, name, currencies),
    })),
    children: entry.tables.map((table: string) => ({
      name: table, label: table, link: 'evlet_owner',
      model: entries.find(item => item.path.join('/') === [...entry.path, table].join('/')).model,
    })),
  }));
  models[entries.findIndex(entry => entry.path.length === 0)].calculation = {
    language: plan.language, numeric_profile: plan.numeric_profile, model_schema_hash: plan.model_schema_hash, capabilities: {}, plan,
  };
  return { version: 1, ui_version: 1, models };
}

function settingCode(plan: any, entry: any, name: string, currencies: any) {
  const planned = plan.fields.find((field: any) => field.field === name && field.path.join('/') === entry.path.join('/') && field.currency?.setting);
  const code = planned && currencies?.settings?.[planned.currency.setting];
  return code ? { currency: code } : {};
}

// The scenarios name records by their legacy integer ids; the browser reads them by text id.
const textId = (id: number | string) => typeof id === 'number' ? legacyRecordId(String(id))! : id;

// Lookups wait until the scenario supplies them, like a slow server.
function lookupServer() {
  const waiting = new Map<string, (values: Record<string, unknown>) => void>();
  const supplied = new Map<string, Record<string, unknown>>();
  const fetch = async (input: RequestInfo | URL) => {
    const [, model, id] = /\/api\/(\w+)\/([0-9a-z]{13})$/.exec(String(input))!;
    const key = `${model}:${id}`;
    const values = supplied.get(key) ?? await new Promise<Record<string, unknown>>(resolve => waiting.set(key, resolve));
    return new Response(JSON.stringify({ id, ...values }), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  return {
    fetch: fetch as typeof globalThis.fetch,
    supplied: (model: string, id: number) => supplied.has(`${model}:${textId(id)}`),
    supply(model: string, id: number, values: Record<string, unknown>) {
      const key = `${model}:${textId(id)}`;
      supplied.set(key, values);
      waiting.get(key)?.(values);
      waiting.delete(key);
    },
  };
}

function rowAt(root: Row, label: string): Row {
  let row = root;
  const parts = label ? label.split('.') : [];
  for (let index = 0; index < parts.length; index += 2) row = row.table(parts[index]).rows.peek().find(item => item.key === parts[index + 1])!;
  return row;
}

// The engine's internal pending marker reads as an empty value in the store.
const cellText = (value: unknown) => value === null || value === undefined || typeof value === 'object' ? null : String(value);

// Every value in the recorded snapshot equals the store's cell; rows match by key and order.
function expectSnapshot(row: Row, snapshot: any, at = '') {
  for (const [name, value] of Object.entries<any>(snapshot)) {
    if (name === 'children' || name === '_key' || name === 'id' || name === '_states') continue;
    expect(cellText(row.field(name).value.peek()), `${at}${name}`).toBe(cellText(value));
  }
  for (const [table, rows] of Object.entries<any[]>(snapshot.children ?? {})) {
    const mine = row.table(table).rows.peek();
    expect(mine.map(item => item.key), `${at}${table}`).toEqual(rows.map(item => item._key ?? String(item.id)));
    rows.forEach((item, index) => expectSnapshot(mine[index], item, `${at}${table}.${mine[index].key}.`));
  }
}

function expectRules(root: Row, rules: Record<string, any>) {
  for (const [label, fields] of Object.entries<any>(rules)) {
    const row = rowAt(root, label === '$root' ? '' : label);
    for (const [name, state] of Object.entries(fields)) expect(row.field(name).rules.peek(), `${label}.${name}`).toEqual(state);
  }
}

const settle = () => new Promise(resolve => setTimeout(resolve, 0));
const REPLAYED = ['invoice-toggle', 'cost-round-trip', 'states', 'rounding-modes', 'datetime', 'hops', 'loaded-offer',
  'invoice-random-1', 'invoice-random-2', 'invoice-random-3', 'money-places'];

describe('record store against the shared finite-v1 scenarios', () => {
  afterEach(() => setCurrencyDecimals(null));
  for (const scenario of (fixtures as any).scenarios.filter((item: any) => REPLAYED.includes(item.name))) {
    it(`replays ${scenario.name}`, async () => {
      const plan = plans[scenario.model], model = plan.tables.$root.model;
      const data = structuredClone(scenario.data);
      const backend = lookupServer();
      // A saved document's detail is the scenario data; every other read is a lookup.
      const fetch = (async (input: RequestInfo | URL) => data.id && String(input) === `/api/${model}/${textId(data.id)}`
        ? new Response(JSON.stringify(data), { status: 200 }) : backend.fetch(input)) as typeof globalThis.fetch;
      // The site's places per code, as /api/schema currency_decimals gives them to the app.
      setCurrencyDecimals(scenario.currencies?.decimals ?? null);
      const store = new RecordStore({ api: createClient({ fetch }), schema: schemaFor(plan, scenario.currencies), model });
      if (data.id) await store.open(textId(data.id)); else await store.create(data);
      const [initial, ...steps] = scenario.steps;
      await replay(store, backend, initial, steps);
    });
  }
});

async function replay(store: RecordStore, backend: ReturnType<typeof lookupServer>, initial: any, steps: any[]) {
  expectSnapshot(store.root, initial.snapshot);
  if (initial.rules) expectRules(store.root, initial.rules);
  expect(store.engine!.lookupRequests()).toEqual(initial.requests);
  for (const step of steps) {
    const [kind, ...args] = step.command;
    if (kind === 'lookup') {
      // The store reads each linked record once over HTTP. A second or invalid push for the
      // same record is a host-side engine check, past what the store does: stop there.
      if (step.error || backend.supplied(args[0], args[1])) return store.dispose();
      backend.supply(args[0], args[1], args[2]);
    } else {
      const command = () => {
        if (kind === 'set') rowAt(store.root, args[0]).field(args[1]).set(args[2]);
        else if (kind === 'add') rowAt(store.root, args[0]).table(args[1]).add(args[2]);
        else if (kind === 'remove') {
          const row = rowAt(store.root, args[0]);
          row.parent!.table(row.path.at(-1)!).remove(row);
        } else throw new Error(`Unsupported command ${kind}`);
      };
      // The store refuses some writes before the engine sees them (a calculated field).
      if (step.error) expect(command).toThrow(); else command();
    }
    await settle();
    expectSnapshot(store.root, step.snapshot);
    if (step.rules) expectRules(store.root, step.rules);
    expect(store.engine!.lookupRequests()).toEqual(step.requests);
  }
  store.dispose();
}

const process: any = (globalThis as any).process;
const enabled = process?.env?.FINITE_BENCH === '1';

function measure(label: string, plan: any, data: any, edit: (document: FiniteDocument, index: number) => void, repeats = 50) {
  let start = performance.now();
  const document = new FiniteDocument(plan, data);
  const cold = performance.now() - start, timings: number[] = [];
  for (let index = 0; index < repeats; index++) { start = performance.now(); edit(document, index); timings.push(performance.now() - start); }
  timings.sort((a, b) => a - b);
  return {case: label, rows: document.rows.size - 1, nodes: document.deps.size, cold_ms: +cold.toFixed(2),
    p50_ms: +timings[Math.floor(timings.length / 2)].toFixed(3), p95_ms: +timings[Math.ceil(timings.length * 0.95) - 1].toFixed(3),
    evaluated_last: document.trace.evaluated, steps_last: document.trace.steps};
}

it.skipIf(!enabled)('reports engine timings', () => {
  const invoice = {inclusive: true, children: {items: Array.from({length: 100}, (_, i) => ({_key: 'r' + i, qty: String(i % 7 + 1), rate: '12.35'}))}};
  const project = {children: {phases: Array.from({length: 10}, (_, p) => ({_key: 'p' + p, children: {tasks: Array.from({length: 99}, (_, t) => ({_key: 't' + t, hours: String(t % 5 + 1)}))}}))}};
  const results = [
    measure('invoice-100 row edit', plans.invoice, invoice, (d, i) => d.set(d.find('items.r' + (i % 100)), 'qty', String(i % 9 + 1))),
    measure('invoice-100 parent toggle', plans.invoice, invoice, (d, i) => d.set(d.root.handle, 'inclusive', i % 2 === 0)),
    measure('project-1000 task edit', plans.project, project, (d, i) => d.set(d.find(`phases.p${i % 10}.tasks.t${i % 99}`), 'hours', String(i % 9 + 1))),
    measure('project-1000 rate fan-out', plans.project, project, (d, i) => d.set(d.root.handle, 'hourly_rate', String(100 + i)), 20),
  ];
  const output = JSON.stringify({node: process.version, results}, null, 1);
  const target = process.env.FINITE_BENCH_OUT;
  if (target) return import('node:fs' as string).then((fs: any) => fs.writeFileSync(target, output));
  console.log(output);
});
