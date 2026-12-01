// Money: decimal places per currency (stored at 6, shown and typed at the currency's places), the site's currency
// display (text prefix or suffix, image symbol, right-to-left text), the Controls Currencies page that edits both,
// and the finite engine rounding Currency targets to their currency.
import { afterEach, describe, expect, it } from 'vitest';
import { createClient } from '../api';
import { mount } from '../dom';
import { CalcError, FiniteDocument } from '../model/finite';
import { currencyDecimals, currencyDecimalsTable, formatMoney, moneyWire, setCurrencyDecimals, setCurrencyDisplays, setRegion } from '../model/format';
import { currencyInput, RecordStore } from '../model/record';
import { SchemaIndex, type AppSchema, type FieldSchema } from '../model/schema';
import { displayValue, FieldControl, localField, moneyMeta } from '../ui/fields';
import { valueText } from '../app/record-compact';
import { KINDS } from '../ui/kinds';
import { moneyChild } from '../ui/money';
import { displayOf } from '../app/meta';
import { Controls, controlsRouter } from '../controls/app';
import { ControlsClient } from '../controls/client';
import { readSymbol, sniffImage } from '../controls/currencies';
import { server, type Sent } from './server';
import { byText, click, stopAll, text, typeInto, until } from './screens-helpers';

const running: Array<() => void> = [];
afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); setCurrencyDisplays({}); setCurrencyDecimals(null); setRegion({}); });

// As /api/schema sends it: ISO codes that do not have 2, with this site's changes (XCL is a client's own code).
const SITE = { BHD: 3, JPY: 0, KWD: 3, OMR: 3, XCL: 5 };
// A 1 x 1 PNG.
const PIXEL = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';

describe('decimals per currency in the formatter', () => {
  it('uses ISO 4217 before the schema arrives, and 2 for codes it does not list or no code', () => {
    expect(currencyDecimals('KWD')).toBe(3);
    expect(currencyDecimals('JPY')).toBe(0);
    expect(currencyDecimals('CLF')).toBe(4);
    expect(currencyDecimals('AED')).toBe(2);
    expect(currencyDecimals('XCL')).toBe(2);
    expect(currencyDecimals(null)).toBe(2);
  });

  it('formats KWD at 3, JPY at 0 and a 5-decimal code at 5, whatever the field scale', () => {
    setCurrencyDecimals(SITE);
    expect(formatMoney('1234.5', { currency: 'KWD' })).toBe('KWD 1,234.500');
    expect(formatMoney('98000.00', { currency: 'JPY' })).toBe('JPY 98,000');
    expect(formatMoney('0.12345', { currency: 'XCL' })).toBe('XCL 0.12345');
    expect(formatMoney('25200')).toBe('AED 25,200.00');
    expect(moneyChild('1.5', 'KWD')).toBe('KWD 1.500');
    // The schema scale of a Currency field is the storage scale (6): it never sets the places shown.
    const kwd: FieldSchema = { name: 'total', type: 'currency', label: 'Total', required: false, read_only: false, scale: 6, currency: 'KWD' };
    expect(KINDS.currency.format('12.5', kwd)).toBe('KWD 12.500');
    expect(KINDS.currency.format('12.5', { ...kwd, currency: undefined })).toBe('AED 12.50');
    expect(displayOf({ ...kwd, currency: 'JPY' }, '100.00')).toBe('JPY 100');
    // The site's table drops codes the admin set back to 2 and replaces ISO.
    expect(currencyDecimals('CLF')).toBe(2);
    expect(currencyDecimalsTable()).toEqual(SITE);
  });

  it('ignores entries that are not well formed', () => {
    setCurrencyDecimals({ kwd: 3, KWD: 7, JPY: 1.5, OMR: 3 } as any);
    expect(currencyDecimals('KWD')).toBe(2);
    expect(currencyDecimals('JPY')).toBe(2);
    expect(currencyDecimals('OMR')).toBe(3);
  });

  it('sends money as the API does: at least 2 places, more only when the amount has them', () => {
    expect(moneyWire('12.5')).toBe('12.50');
    expect(moneyWire('1.2340')).toBe('1.234');
    expect(moneyWire('0.12345')).toBe('0.12345');
    expect(moneyWire('100')).toBe('100.00');
  });
});

describe('typing money', () => {
  const meta = (currency?: string): FieldSchema => ({ name: 'rate', type: 'currency', label: 'Rate', required: false, read_only: false, scale: 6, currency });
  const fails = (currency: string | undefined, typed: string) => { try { KINDS.currency.parse!(typed, meta(currency)); return null; } catch (error) { return (error as Error).message; } };

  it('accepts exactly the currency’s places and refuses more, naming the currency', () => {
    setCurrencyDecimals(SITE);
    expect(KINDS.currency.parse!('1.234', meta('KWD'))).toBe('1.234');
    expect(KINDS.currency.parse!('1.5', meta('KWD'))).toBe('1.50');
    expect(KINDS.currency.parse!('12.500', meta('AED'))).toBe('12.50');
    expect(fails('KWD', '1.2345')).toBe('Use at most 3 decimal places for KWD');
    expect(KINDS.currency.parse!('98,000', meta('JPY'))).toBe('98000.00');
    expect(fails('JPY', '98000.5')).toBe('Use a whole amount for JPY');
    expect(KINDS.currency.parse!('0.12345', meta('XCL'))).toBe('0.12345');
    expect(fails('XCL', '0.123456')).toBe('Use at most 5 decimal places for XCL');
    expect(fails(undefined, '1.005')).toBe('Use at most 2 decimal places');
  });

  it('shows the field’s error in the form and keeps the value', () => {
    setCurrencyDecimals(SITE);
    const field = localField(meta('KWD'), '10.00');
    const host = document.createElement('div');
    running.push(mount(host, () => [displayValue(field), FieldControl(field).element]));
    const input = host.querySelector('input') as HTMLInputElement;
    expect(input.value).toBe('10.000');
    expect(text(host.querySelector('.tx.num'))).toBe('KWD 10.000');
    typeInto(input, '2.5005');
    expect(field.error.peek()).toBe('Use at most 3 decimal places for KWD');
    expect(field.value.peek()).toBe('10.00');
    typeInto(input, '2.5');
    expect(field.error.peek()).toBeNull();
    expect(field.value.peek()).toBe('2.50');
    expect(input.value).toBe('2.500');
  });

  /** A new deal whose amount takes its currency from the deal's currency field. */
  async function dealStore(values: Record<string, string>) {
    setCurrencyDecimals(SITE);
    const field = (name: string, extra: Partial<FieldSchema> = {}): FieldSchema => ({ name, type: 'text', label: name, required: false, read_only: false, ...extra });
    const schema = { models: [{ name: 'deal', label: 'Deal', plural: 'Deals', title_field: 'currency', list_fields: ['currency'],
      fields: [field('currency'), field('amount', { type: 'currency', scale: 6, currency_source: { field: 'currency' } })] }] } as unknown as AppSchema;
    const store = new RecordStore({ api: createClient({ fetch: server([]).fetch }), schema, model: 'deal', today: () => '2026-11-10' });
    running.push(() => store.dispose());
    await store.create(values);
    return store;
  }

  it('follows a currency that comes from the record', async () => {
    const store = await dealStore({ currency: 'KWD' });
    const amount = store.field('amount');
    const host = document.createElement('div');
    running.push(mount(host, () => FieldControl(amount).element));
    const input = host.querySelector('input.num') as HTMLInputElement;
    typeInto(input, '1.2345');
    expect(amount.error.peek()).toBe('Use at most 3 decimal places for KWD');
    typeInto(input, '1.234');
    expect(amount.value.peek()).toBe('1.234');
    store.field('currency').set('JPY');
    typeInto(input, '12.5');
    expect(amount.error.peek()).toBe('Use a whole amount for JPY');
    typeInto(input, '1250');
    expect(amount.value.peek()).toBe('1250.00');
    expect(input.value).toBe('1,250');
  });

  it('shows a record currency’s places in one-line summaries (side panel subtitle, more information rows)', async () => {
    const store = await dealStore({ currency: 'KWD', amount: '1.5' });
    const amount = store.field('amount');
    expect(valueText(amount, null)).toBe('KWD 1.500');
    expect(moneyMeta(amount, null)().currency).toBe('KWD');
    store.field('currency').set('JPY');
    expect(valueText(amount, null)).toBe('JPY 2');
  });
});

describe('formatting money with the site display', () => {
  it('keeps today’s output until a code is changed', () => {
    setCurrencyDisplays({});
    expect(formatMoney('25200')).toBe('AED 25,200.00');
    expect(formatMoney('99', { currency: 'USD', scale: 0 })).toBe('USD 99');
  });

  it('puts a text symbol before or after the amount, with or without a space', () => {
    setCurrencyDisplays({ USD: { symbol: '$', image: null, position: 'prefix', space: false }, EUR: { symbol: '€', image: null, position: 'suffix', space: true } });
    expect(formatMoney('1234.5', { currency: 'USD' })).toBe('$1,234.50');
    expect(formatMoney('-75', { currency: 'USD' })).toBe('$-75.00');
    expect(formatMoney('1234.5', { currency: 'EUR' })).toBe('1,234.50 €');
    // Separators and decimals still follow the person's region.
    setRegion({ number: '1.234,56' });
    expect(formatMoney('1234.5', { currency: 'EUR' })).toBe('1.234,50 €');
    expect(formatMoney('1234.5')).toBe('AED 1.234,50');
  });

  it('isolates a right-to-left symbol so it stays on its side of the digits', () => {
    setCurrencyDisplays({ AED: { symbol: 'د.إ', image: null, position: 'suffix', space: true } });
    expect(formatMoney('1234.5')).toBe('1,234.50 ⁨د.إ⁩');
    setCurrencyDisplays({ AED: { symbol: 'د.إ', image: null, position: 'prefix', space: true } });
    expect(formatMoney('1234.5')).toBe('⁨د.إ⁩ 1,234.50');
    const node = moneyChild('1234.5', 'AED');
    expect(node).toBe('⁨د.إ⁩ 1,234.50');
  });

  it('shows an image symbol as an image with its code as alt text, and as the code where only text fits', () => {
    setCurrencyDisplays({ AED: { symbol: 'AED', image: PIXEL, position: 'suffix', space: true, tint: true } });
    expect(formatMoney('1234.5')).toBe('1,234.50 AED');
    const span = moneyChild('1234.5', 'AED') as HTMLElement;
    expect(span.className).toBe('money');
    const image = span.querySelector('img')!;
    expect(image.alt).toBe('AED');
    expect(image.getAttribute('src')).toBe(PIXEL);
    expect(image.classList.contains('tint')).toBe(true);
    expect(image.style.getPropertyValue('--money-mask')).toContain(PIXEL);
    // The image follows the number, after a no-break space; the number is unchanged.
    expect(span.firstChild!.textContent).toBe('1,234.50');
    expect(span.lastChild).toBe(image);
    expect(moneyChild('', 'AED')).toBe('');
  });

  it('ignores entries that are not well formed, SVG included', () => {
    setCurrencyDisplays({ aed: { symbol: 'x' }, USD: { symbol: '$', image: 'data:image/svg+xml;base64,PHN2Zz4=', position: 'prefix', space: false } } as any);
    expect(formatMoney('1', { currency: 'USD' })).toBe('$1.00');
    expect(moneyChild('1', 'USD')).toBe('$1.00');
    expect(formatMoney('1')).toBe('AED 1.00');
  });
});

describe('Currency fields', () => {
  const meta = { name: 'total', type: 'currency', label: 'Total', scale: 2, currency: 'AED' };

  it('show the image at rest and in the input adornment on its side', () => {
    setCurrencyDisplays({ AED: { symbol: 'AED', image: PIXEL, position: 'suffix', space: true } });
    const field = localField(meta, '5616.35');
    const host = document.createElement('div');
    running.push(mount(host, () => [displayValue(field), FieldControl(field).element]));
    const rest = host.querySelector('.tx.num')!;
    expect(text(rest)).toBe('5,616.35');
    expect(rest.querySelector('img')?.alt).toBe('AED');
    const boxes = [...host.querySelectorAll('.in-affix > .in-box')];
    expect(boxes).toHaveLength(1);
    expect(host.querySelector('.in-affix')!.lastElementChild).toBe(boxes[0]);
    expect(boxes[0].querySelector('img')?.alt).toBe('AED');
    expect((host.querySelector('.in-affix input') as HTMLInputElement).value).toBe('5,616.35');
  });

  it('show a text prefix in the input as before', () => {
    setCurrencyDisplays({ AED: { symbol: 'د.إ', image: null, position: 'prefix', space: true } });
    const field = localField(meta, '10');
    const host = document.createElement('div');
    running.push(mount(host, () => [displayValue(field), FieldControl(field).element]));
    expect(text(host.querySelector('.tx.num'))).toBe('⁨د.إ⁩ 10.00');
    expect(host.querySelector('.in-affix')!.firstElementChild!.className).toBe('in-box');
    expect(text(host.querySelector('.in-box'))).toBe('⁨د.إ⁩');
  });
});

describe('the image a site uploads', () => {
  const bytes = (data: string) => Uint8Array.from(atob(data.split(',')[1]), char => char.charCodeAt(0));

  it('is read by its bytes, not its name or type', async () => {
    expect(sniffImage(bytes(PIXEL))).toBe('image/png');
    expect(sniffImage(new TextEncoder().encode('RIFF\x00\x00\x00\x00WEBPVP8L'))).toBe('image/webp');
    expect(sniffImage(new TextEncoder().encode('<svg xmlns="http://www.w3.org/2000/svg"></svg>'))).toBeNull();
    expect(await readSymbol(new Blob([bytes(PIXEL)], { type: 'application/octet-stream' }))).toEqual({ uri: PIXEL });
    expect(await readSymbol(new Blob(['<svg></svg>'], { type: 'image/png' }))).toEqual({ error: 'Use a PNG or WebP image. SVG and other formats are not accepted.' });
    expect(await readSymbol(new Blob([new Uint8Array(33 * 1024)]))).toEqual({ error: 'The image is 33.0 KB. Use one of at most 32 KB.' });
  });
});

describe('Controls, Currencies', () => {
  const state = (role: string) => ({
    instance: { name: 'Acme', host: 'localhost', evlet: '', version: 1 }, me: { id: 1, username: 'owner', role }, apps: [],
    roles: [], models: [], scopes: { '': 'All records' }, settings: {}, controls: { allow_ips: [], require_two_step: false }, attention: [], overrides: 0,
    users: { active: 1, total: 1 }, jobs: { failed: 0 }, audit: [], two_step: false, links: false, client: '127.0.0.1', remove_fields: null, instance_fields: true,
  });
  const item = (value: unknown) => ({ kind: 'setting', key: 'display.currencies', file: {}, value, changed_by: null, changed_at: null });
  const saved = () => ({ status: 200, body: { version: 2, saved: 1 }, etag: null });
  const REFUSED = '12 stored KWD amounts have more than 2 decimal places (the first is Invoice #0000000000001 total). Keep the decimals, or round those amounts first with evlet.round_stored_money, an explicit step that changes them.';

  async function open(role = 'admin', value: unknown = null, reply: (sent: Sent) => unknown = saved) {
    window.history.replaceState(null, '', '/controls/currencies');
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => ({ status: 200, body: { user: { id: 1, username: 'owner', role }, csrf: 'token' }, etag: null })],
      ['GET', /\/api\/_controls\/state$/, () => ({ status: 200, body: state(role), etag: null })],
      ['GET', /\/api\/_controls\/overrides$/, () => ({ status: 200, body: { version: 1, problems: [], items: [item(value)] }, etag: null })],
      ['POST', /\/api\/_controls\/overrides$/, reply],
    ] as any);
    const router = controlsRouter();
    const stop = router.start();
    const host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
    running.push(() => { dispose(); stop(); host.remove(); });
    await until(() => expect(host.querySelector('.ctl-cur-code, [data-code]')).not.toBeNull());
    return { host, sent: stub.sent };
  }
  const posted = async (sent: Sent[]) => {
    await until(() => expect(sent.some(item => item.method === 'POST')).toBe(true));
    return sent.find(item => item.method === 'POST')!.body;
  };
  async function add(host: HTMLElement, code: string) {
    typeInto(host.querySelector('.ctl-cur-code') as HTMLInputElement, code.toLowerCase());
    click(byText(host, 'button', 'Add currency'));
    await until(() => expect(host.querySelector(`[data-code="${code}"]`)).not.toBeNull());
  }
  const places = (host: HTMLElement, code: string, value?: number) => {
    const select = host.querySelector(`#ctl-cur-dec-${code}`) as HTMLSelectElement;
    if (value !== undefined) { select.value = String(value); select.dispatchEvent(new Event('change', { bubbles: true })); }
    return select.value;
  };
  const preview = (host: HTMLElement, code: string) => text(host.querySelector(`[data-code="${code}"] .ctl-cur-preview`));

  it('adds codes with a symbol, a side and decimals (ISO by default), previews the draft and saves it', async () => {
    const { host, sent } = await open();
    await add(host, 'KWD');
    expect(places(host, 'KWD')).toBe('3');
    expect(preview(host, 'KWD')).toBe('KWD 1,234.500·KWD -75.000');
    await add(host, 'XCL');
    expect(places(host, 'XCL')).toBe('2');
    places(host, 'XCL', 5);
    await until(() => expect(preview(host, 'XCL')).toBe('XCL 1,234.50000·XCL -75.00000'));
    expect(text(host.querySelector('[data-code="XCL"]'))).toContain('XCL has 2 by default.');
    await add(host, 'USD');
    const symbol = host.querySelector('#ctl-cur-sym-USD') as HTMLInputElement;
    symbol.value = '$';
    symbol.dispatchEvent(new Event('change', { bubbles: true }));
    click(byText(host, '[data-code="USD"] button', 'After the amount'));
    await until(() => expect(preview(host, 'USD')).toBe('1,234.50 $·-75.00 $'));
    click(byText(host, '.ctl-changebar button', 'Save changes'));
    expect(await posted(sent)).toEqual({ changes: [{ kind: 'setting', key: 'display.currencies', value: {
      KWD: { symbol: 'KWD', image: null, position: 'prefix', space: true, tint: false, decimals: 3 },
      XCL: { symbol: 'XCL', image: null, position: 'prefix', space: true, tint: false, decimals: 5 },
      USD: { symbol: '$', image: null, position: 'suffix', space: true, tint: false, decimals: 2 } } }] });
  });

  it('shows the image in the preview and resets a code to the default', async () => {
    const { host } = await open('admin', { AED: { symbol: 'AED', image: PIXEL, position: 'prefix', space: true, tint: true } });
    await until(() => expect(host.querySelector('[data-code="AED"] .ctl-cur-preview img')).not.toBeNull());
    expect((host.querySelector('[data-code="AED"] .ctl-cur-preview img') as HTMLImageElement).alt).toBe('AED');
    click(byText(host, '[data-code="AED"] button', 'Reset to default'));
    await until(() => expect(host.querySelector('[data-code="AED"]')).toBeNull());
    expect(text(host.querySelector('.ctl-changebar'))).toContain('1 unsaved change');
  });

  it('shows the server reason when lowering decimals is refused, and keeps the draft', async () => {
    const kwd = { KWD: { symbol: 'KWD', image: null, position: 'prefix', space: true, tint: false, decimals: 3 } };
    const { host, sent } = await open('admin', kwd, () => ({ status: 409, body: { error: REFUSED }, etag: null }));
    places(host, 'KWD', 2);
    click(byText(host, '.ctl-changebar button', 'Save changes'));
    expect((await posted(sent)).changes[0].value.KWD.decimals).toBe(2);
    await until(() => expect(text(host)).toContain(REFUSED));
    expect(places(host, 'KWD')).toBe('2');
  });

  it('is read only for roles that open Controls but are not admin', async () => {
    const { host } = await open('ops', { USD: { symbol: '$', image: null, position: 'prefix', space: false, tint: false } });
    expect(text(host)).toContain('Only an admin can change how currencies are shown.');
    expect((host.querySelector('#ctl-cur-sym-USD') as HTMLInputElement).disabled).toBe(true);
    expect(host.querySelector('.ctl-cur-code')).toBeNull();
  });
});

// ---------- the calculation engine ----------

const LIMITS = { collection_rows: 1000, decimal_text: 128, document_rows: 5000, evaluation_steps: 1000000, expression_depth: 32,
  expression_nodes: 128, graph_edges: 250000, graph_nodes: 50000, table_depth: 8 };
const source = (kind: string, type: string, scale: number | null = null) => ({ computed: false, default: null, kind, maximum: null, minimum: null, required: false, scale, stored: true, type });

/** A plan with one calculated Currency field, total = amount, rounding to `currency` (a plan entry's currency source). */
function moneyPlan(currency: any, extraReads: any[][] = [], initial = false) {
  const plan: any = {
    compiler_version: 'evlet-finite-1', expression_version: 1, language: 'finite-v1', numeric_profile: 'finite40-hu18-v1', plan_version: 1,
    limits: LIMITS, root_resource: 'deal', model_schema_hash: 'sha256:test',
    fields: [{ expression: { $expr: 'ref', scope: 'self', field: 'amount' }, field: 'total', path: [],
      reads: [['self', null, 'amount'], ...extraReads], result_type: 'decimal', rounding: 'half_up', scale: 6, stored: true,
      target: initial ? 'total:initial' : 'total', target_type: 'currency', ...(initial ? { kind: 'initial' } : {}), currency }],
    tables: { $root: { model: 'deal', path: [], tables: [], fields: {
      amount: source('decimal', 'decimal', 6), currency: source('text', 'text'), customer: source('link', 'link'),
      total: { ...source('currency', 'decimal', 6), computed: !initial } } } },
  };
  return plan;
}
const DECIMALS = { decimals: { KWD: 3, JPY: 0, XCL: 5 }, settings: { 'billing.currency': 'KWD' } };

describe('finite engine: Currency targets round to their currency', () => {
  it('rounds to a fixed code, not the storage scale', () => {
    const doc = new FiniteDocument(moneyPlan({ code: 'KWD' }), { amount: '1.23456' }, undefined, DECIMALS);
    expect(doc.snapshot().total).toBe('1.235');
    const jpy = new FiniteDocument(moneyPlan({ code: 'JPY' }), { amount: '99.5' }, undefined, DECIMALS);
    expect(jpy.snapshot().total).toBe('100.00');
    // Without a currency input every code has 2.
    expect(new FiniteDocument(moneyPlan({ code: 'KWD' }), { amount: '1.23456' }).snapshot().total).toBe('1.23');
  });

  it('rounds to the code in a field of the row, and rounds again when that field changes', () => {
    const plan = moneyPlan({ expression: { $expr: 'ref', scope: 'self', field: 'currency' }, reads: [['self', null, 'currency']] }, [['self', null, 'currency']]);
    const doc = new FiniteDocument(plan, { amount: '1.234567', currency: 'XCL' }, undefined, DECIMALS);
    expect(doc.snapshot().total).toBe('1.23457');
    doc.set(doc.root.handle, 'currency', 'JPY');
    expect(doc.snapshot().total).toBe('1.00');
    doc.set(doc.root.handle, 'currency', null);
    expect(doc.snapshot().total).toBe('1.23');
    doc.set(doc.root.handle, 'currency', 'ZZZ');
    expect(doc.snapshot().total).toBe('1.23');
  });

  it('rounds to the code of an app setting, a host input', () => {
    const doc = new FiniteDocument(moneyPlan({ setting: 'billing.currency' }), { amount: '2.0005' }, undefined, DECIMALS);
    expect(doc.snapshot().total).toBe('2.001');
    const unknown = new FiniteDocument(moneyPlan({ setting: 'billing.other' }), { amount: '2.0005' }, undefined, DECIMALS);
    expect(unknown.snapshot().total).toBe('2.00');
  });

  it('waits for a linked record’s currency, then rounds to it', () => {
    const hop = { $expr: 'hop', field: 'customer', steps: [['customer', 'currency', 'text']] };
    const reads = [['self', null, 'customer'], ['lookup', 'customer', 'currency']];
    const doc = new FiniteDocument(moneyPlan({ expression: hop, reads }, reads), { amount: '5.55555', customer: '0000000000007' }, undefined, DECIMALS);
    const snap = doc.snapshot();
    expect(snap.total).toBeNull();
    expect(snap._states.total.state).toBe('pending');
    expect([...doc.misses.values()].some(misses => misses.size > 0)).toBe(true);
    doc.setLookups('customer', '0000000000007', { currency: 'KWD' });
    expect(doc.snapshot().total).toBe('5.556');
  });

  it('writes an initial at the currency’s places, with at least 2', () => {
    const doc = new FiniteDocument(moneyPlan({ code: 'JPY' }, [], true), { amount: '1234.4' }, undefined, DECIMALS);
    expect(doc.snapshot().total).toBe('1234.00');
    const kwd = new FiniteDocument(moneyPlan({ code: 'KWD' }, [], true), { amount: '1.2' }, undefined, DECIMALS);
    expect(kwd.snapshot().total).toBe('1.20');
  });

  it('refuses a malformed currency source like Python', () => {
    const refused = (currency: any, extra: any = {}) => {
      const plan = moneyPlan(currency);
      Object.assign(plan.fields[0], extra);
      try { new FiniteDocument(plan, {}); return null; } catch (error) { return (error as CalcError).message; }
    };
    expect(refused({ code: 'kwd' })).toContain('Invalid currency source');
    expect(refused({ code: 'KWD', setting: 'a.b' })).toContain('Invalid currency source');
    expect(refused({ setting: 'billing' })).toContain('Invalid currency source');
    expect(refused({ expression: { $expr: 'literal', type: 'text', value: 'KWD' }, reads: [] })).toContain('Invalid currency source');
    // Its reads must be the entry's reads too.
    expect(refused({ expression: { $expr: 'ref', scope: 'self', field: 'currency' }, reads: [['self', null, 'currency']] })).toContain('Invalid currency source');
    expect(refused({ code: 'KWD' }, { target_type: 'decimal' })).toContain('Invalid currency source');
    expect(refused({ code: 'KWD' })).toBeNull();
  });

  it('gets the host input from the schema: the site’s places and each setting’s code', () => {
    setCurrencyDecimals(SITE);
    const plan = moneyPlan({ setting: 'billing.currency' });
    const index = new SchemaIndex({ models: [{ name: 'deal', label: 'Deal', plural: 'Deals', title_field: 'currency', list_fields: [],
      fields: [{ name: 'total', type: 'currency', label: 'Total', required: false, read_only: false, scale: 6, currency: 'OMR' }] }] } as unknown as AppSchema);
    const input = currencyInput(plan, index);
    expect(input).toEqual({ decimals: SITE, settings: { 'billing.currency': 'OMR' } });
    expect(new FiniteDocument(plan, { amount: '1.00049' }, undefined, input).snapshot().total).toBe('1.00');
  });
});
