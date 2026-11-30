// Formatting and reading numbers, money, dates and times (region and Gulf Standard Time), and how measure values read.
import { describe, expect, it } from 'vitest';
import { formatDate, formatDateTime, formatMoney, formatNumber, formatTrimmed, parseDate, plainNumber, setRegion, todayGst } from '../model/format';
import { kindOf, parseDateTime } from '../ui/kinds';
import { displayOf, measureText, type MeasureSchema, type ScreenModel } from '../app/meta';
import { SchemaIndex, type AppSchema } from '../model/schema';

describe('formatting', () => {
  it('shows an Integer with grouping=False, such as a year, without thousands separators', () => {
    const integer = kindOf('integer');
    expect(integer.format(2023, { name: 'year_made', type: 'integer', grouping: false } as never)).toBe('2023');
    expect(integer.format(2023, { name: 'count', type: 'integer' } as never)).toBe('2,023');
  });

  it('formats money exactly in AED', () => {
    expect(formatMoney('25200')).toBe('AED 25,200.00');
    expect(formatMoney('1234567.875')).toBe('AED 1,234,567.88');
    expect(formatMoney('-0.005')).toBe('AED -0.01');
    expect(formatMoney('12345678901234567890.10')).toBe('AED 12,345,678,901,234,567,890.10');
    expect(formatMoney('99', { currency: 'USD', scale: 0 })).toBe('USD 99');
    expect(formatMoney(null)).toBe('');
    expect(formatNumber('5.5', 3)).toBe('5.500');
    expect(formatNumber('not a number')).toBe('Invalid amount');
  });

  it('shows dates as DD-MM-YYYY and reads them back', () => {
    expect(formatDate('2026-11-01')).toBe('01-11-2026');
    expect(formatDate('2026-11-01T10:00:00Z')).toBe('01-11-2026');
    expect(formatDate(null)).toBe('');
    expect(parseDate('1-11-2026')).toBe('2026-11-01');
    // Years 1-99 stay as typed: Date.UTC would read them as 1900-1999.
    expect(formatDate('0050-01-01')).toBe('01-01-0050');
    expect(parseDate('01-01-0050')).toBe('0050-01-01');
    expect(formatDate('0026-02-29')).not.toBe('29-02-0026');
    expect(parseDate('01/11/2026')).toBe('2026-11-01');
    expect(parseDate('2026-11-01')).toBe('2026-11-01');
    expect(parseDate('31-02-2026')).toBeNull();
    expect(parseDate('soon')).toBeNull();
  });

  it('shows a Decimal(display_scale=) with at most that many places and no trailing zeros, never changing its value', () => {
    const counter = { name: 'credited_qty', type: 'decimal', label: 'Credited', required: false, read_only: false, scale: 6, display_scale: 6 };
    expect(formatTrimmed('0.000000', 6)).toBe('0');
    expect(formatTrimmed('1.500000', 6)).toBe('1.5');
    expect(formatTrimmed('1234.250000', 6)).toBe('1,234.25');
    expect(formatTrimmed('-0.000001', 2)).toBe('0');
    expect(formatTrimmed('2.345', 2)).toBe('2.35');
    expect(kindOf('decimal').format('0.000000', counter)).toBe('0');
    expect(kindOf('decimal').format('1.500000', counter)).toBe('1.5');
    expect(kindOf('decimal').format('1.123456', { ...counter, display_scale: 2 })).toBe('1.12');
    // The input shows every place the value holds, without the trailing zeros; what it parses is stored at scale 6.
    expect(kindOf('decimal').edit!('1.500000', counter)).toBe('1.5');
    expect(kindOf('decimal').parse!('1.5', counter)).toBe('1.500000');
    // Without display_scale the value shows at its scale, as before.
    expect(kindOf('decimal').format('0.000000', { ...counter, display_scale: undefined })).toBe('0.000000');
    try {
      setRegion({ number: '1.234,56' });
      expect(formatTrimmed('1234.500000', 6)).toBe('1.234,5');
      expect(formatTrimmed('1000', 6)).toBe('1.000');
    } finally { setRegion({}); }
  });

  it("follows the person's region for dates, numbers and the time zone", () => {
    try {
      setRegion({ date: 'd MMM yyyy', number: '1.234,56', zone: 'Asia/Kolkata' });
      expect(formatDate('2026-11-01')).toBe('1 Nov 2026');
      expect(parseDate('1 Nov 2026')).toBe('2026-11-01');
      expect(formatMoney('25200.5')).toBe('AED 25.200,50');
      expect(plainNumber('25.200,5')).toBe('25200.5');
      // The other decimal mark is refused, not dropped.
      expect(plainNumber('12.50')).toBeNull();
      expect(() => kindOf('decimal').parse!('12.50', { name: 'x', type: 'decimal', label: 'X', required: false, read_only: false, scale: 2 })).toThrow('Use , for decimals');
      expect(formatDateTime('2026-11-01T20:30:00Z')).toBe('2 Nov 2026 02:00');
      expect(kindOf('decimal').parse!('1.234,5', { name: 'x', type: 'decimal', label: 'X', required: false, read_only: false, scale: 2 })).toBe('1234.50');
      expect(parseDateTime('2 Nov 2026 02:00')).toBe('2026-11-01T20:30:00Z');
      setRegion({ date: 'MM/dd/yyyy', number: '1 234.56', zone: 'Europe/London' });
      expect(parseDate('11/02/2026')).toBe('2026-11-02');
      expect(formatNumber('1234567.5', 1)).toBe('1 234 567.5');
      expect(plainNumber('12,50')).toBeNull();
      setRegion({});
      expect(plainNumber('1,234.5')).toBe('1234.5');
      expect(plainNumber('12,50')).toBeNull();
      setRegion({ date: 'MM/dd/yyyy', number: '1 234.56', zone: 'Europe/London' });
      expect(formatDateTime('2026-07-01T12:00:00Z')).toBe('07/01/2026 13:00');
      expect(formatDateTime('2026-12-01T12:00:00Z')).toBe('12/01/2026 12:00');
      setRegion({ zone: 'Not/AZone' });
      expect(formatDateTime('2026-11-01T20:30:00Z')).toBe('02-11-2026 00:30');
    } finally { setRegion({}); }
  });

  it('takes exact decimal strings and safe integers only', () => {
    expect(formatMoney('1234.565')).toBe('AED 1,234.57');
    expect(formatMoney('-0.004')).toBe('AED 0.00');
    expect(formatMoney(12)).toBe('AED 12.00');
    expect(formatMoney('')).toBe('');
    for (const bad of [0.1 + 0.2, 1e21, 'abc', '1e3', ' 12 ']) expect(formatMoney(bad)).toBe('Invalid amount');
    expect(formatNumber('1,000')).toBe('Invalid amount');
  });

  it('shows only real dates, in GST when a time zone is given', () => {
    expect(formatDate('2026-13-45')).toBe('Invalid date');
    expect(formatDate('2026-02-30')).toBe('Invalid date');
    expect(formatDate('2026-10-31T22:30:00Z')).toBe('01-11-2026');
    expect(formatDate('2026-10-31T22:30:00')).toBe('31-10-2026');
  });

  it('shows timestamps in GST whatever the browser zone; a timestamp without a zone is already GST', () => {
    expect(formatDateTime('2026-10-31T20:05:00Z')).toBe('01-11-2026 00:05');
    expect(formatDateTime('2026-11-01T08:00:00.000000Z')).toBe('01-11-2026 12:00');
    expect(formatDateTime('2026-11-01T10:00:00+04:00')).toBe('01-11-2026 10:00');
    expect(formatDateTime('2026-11-01T10:00:00')).toBe('01-11-2026 10:00');
    expect(formatDateTime('2026-11-31T10:00:00')).toBe('Invalid date');
  });

  it('uses Gulf Standard Time for timestamps and today', () => {
    expect(formatDateTime('2026-11-01T20:30:00Z')).toBe('02-11-2026 00:30');
    expect(formatDateTime('nonsense')).toBe('Invalid date');
    expect(todayGst(new Date('2026-10-31T19:59:00Z'))).toBe('2026-10-31');
    expect(todayGst(new Date('2026-10-31T20:00:00Z'))).toBe('2026-11-01');
  });
});

const field = (name: string, type: string, extra: Record<string, unknown> = {}) => ({ name, type, label: name, required: false, ...extra });
const visit = { name: 'visit', label: 'Visit', fields: [field('amount', 'currency', { scale: 2, currency_source: { field: 'currency_code', link: 'customer', model: 'customer' } }),
  field('fee', 'currency', { scale: 2, currency: 'AED' }), field('customer', 'link')] };
const index = new SchemaIndex({ models: [visit], currency: 'AED' } as unknown as AppSchema);
const model = index.schema.models[0] as unknown as ScreenModel;
const measure = (fn: string, name: string | null): MeasureSchema => ({ name: 'm', function: fn, field: name, model: null, link: null, per_record: true, where: null } as unknown as MeasureSchema);

describe('measure values', () => {
  it('reads a count as a plain number, even a count of a money or link field', () => {
    expect(measureText(index, model, measure('count', null), 1200)).toBe('1,200');
    expect(measureText(index, model, measure('count_distinct', 'customer'), 3)).toBe('3');
  });

  it('totals money with a code from each record without a symbol, and keeps a fixed code', () => {
    expect(measureText(index, model, measure('sum', 'amount'), '4117.05')).toBe('4,117.05');
    expect(measureText(index, model, measure('sum', 'fee'), '10.5')).toContain('10.50');
    expect(measureText(index, model, measure('sum', 'fee'), '10.5')).not.toBe('10.50');
  });

  it('never shows money at the schema scale (the storage scale, 6) when it has no one code', () => {
    // As /api/schema sends a Currency since decimal places per currency: scale 6, the code from each record.
    const stored = { name: 'visit', label: 'Visit', fields: [field('amount', 'currency', { scale: 6, currency_source: { field: 'currency_code', link: 'customer', model: 'customer' } }),
      field('loose', 'currency', { scale: 6 })] };
    const wide = new SchemaIndex({ models: [stored], currency: 'AED' } as unknown as AppSchema);
    const visits = wide.schema.models[0] as unknown as ScreenModel;
    expect(measureText(wide, visits, measure('sum', 'amount'), '0.00')).toBe('0.00');
    expect(measureText(wide, visits, measure('sum', 'amount'), '1250.500')).toBe('1,250.500');
    expect(measureText(wide, visits, measure('sum', 'amount'), 7)).toBe('7.00');
    // With the route's currencies (docs/measures.md): its code first, then the plain amount at the sent places.
    expect(measureText(wide, visits, measure('sum', 'amount'), '0.00', { m: 'SAR' })).toMatch(/0\.00$/);
    expect(measureText(wide, visits, measure('sum', 'amount'), '0.00', { m: 'SAR' })).not.toMatch(/0\.000/);
    expect(measureText(wide, visits, measure('sum', 'amount'), '1.234', { m: 'KWD' })).toContain('KWD');
    expect(measureText(wide, visits, measure('sum', 'amount'), '0.00', {})).toBe('0.00');
    expect(measureText(wide, visits, measure('count', null), 4, { m: 'SAR' })).toBe('4');
    // A Currency with no code at all shows 2 places, not 6.
    expect(String(displayOf(stored.fields[1] as any, '0.00'))).toMatch(/(^|\s)0\.00$/);
  });
});

const contract = {
  name: 'contract', label: 'Contract', plural: 'Contracts',
  fields: [
    { name: 'fee', label: 'Fee', type: 'currency', scale: 2, currency_source: { field: 'currency_code' } },
    { name: 'list_price', label: 'List price', type: 'currency', scale: 2, currency: 'USD' },
  ],
} as unknown as ScreenModel;
const customer = { name: 'customer', label: 'Customer', plural: 'Customers', fields: [] } as unknown as ScreenModel;
const contractIndex = new SchemaIndex({ models: [contract, customer] } as unknown as AppSchema);
const routed = (name: string, fn: string, field: string | null) =>
  ({ name, function: fn, field, per_record: true, model: 'contract', link: 'customer' }) as MeasureSchema;

describe('measure values in the route currency', () => {
  it('shows a count without a currency', () => {
    expect(measureText(contractIndex, customer, routed('contracts', 'count', null), 3, { contracts: 'SAR' })).toBe('3');
  });

  it('shows a sum of a per-record currency in the code the route names', () => {
    const text = measureText(contractIndex, customer, routed('fees', 'sum', 'fee'), '150.00', { fees: 'SAR' });
    expect(text).toContain('150.00');
    expect(text).toMatch(/SAR|﷼|ر\.س/);
    expect(text).not.toContain('AED');
  });

  it('shows a plain amount when the rows are in more than one currency', () => {
    expect(measureText(contractIndex, customer, routed('fees', 'sum', 'fee'), '150.00', {})).toBe('150.00');
  });

  it('keeps a fixed currency as declared', () => {
    expect(measureText(contractIndex, customer, routed('listed', 'sum', 'list_price'), '9.50', {})).toContain('9.50');
    expect(measureText(contractIndex, customer, routed('listed', 'sum', 'list_price'), '9.50', {})).not.toBe('9.50');
  });
});
