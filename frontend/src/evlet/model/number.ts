// Exact decimal numbers for display and comparison: value = coef * 10^-scale. No floats, no arithmetic on
// records; totals come from the server.

const MAX_DIGITS = 64, NUMBER = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/;

/** Normalized: no trailing zeros, no negative zero. */
export class Num {
  constructor(readonly coef: bigint, readonly scale: number) {}
}

function normalize(coef: bigint, scale: number): Num {
  if (coef === 0n) return new Num(0n, 0);
  while (scale > 0 && coef % 10n === 0n) { coef /= 10n; scale--; }
  return new Num(coef, scale);
}

/** A number from the API: decimal text or a whole JSON number. Throws for anything else. */
export function parse(value: unknown): Num {
  if (typeof value === 'number' && Number.isSafeInteger(value)) return normalize(BigInt(value), 0);
  if (typeof value === 'string' && value.length <= MAX_DIGITS * 2 && NUMBER.test(value)) {
    const [whole, fraction = ''] = value.replace('-', '').split('.'), coef = BigInt(whole + fraction);
    return normalize(value.startsWith('-') ? -coef : coef, fraction.length);
  }
  throw new TypeError('Use an exact decimal string or a safe integer');
}

/** Decimal text with at least `scale` places. */
export function text(value: Num, scale = 0): string {
  const places = Math.max(scale, value.scale), coef = value.coef * 10n ** BigInt(places - value.scale);
  const digits = (coef < 0n ? -coef : coef).toString().padStart(places + 1, '0');
  return (coef < 0n ? '-' : '') + (places ? `${digits.slice(0, -places)}.${digits.slice(-places)}` : digits);
}

/** The exact sum. */
export const sum = (values: Num[]): Num => {
  const scale = Math.max(0, ...values.map(value => value.scale));
  return normalize(values.reduce((total, value) => total + value.coef * 10n ** BigInt(scale - value.scale), 0n), scale);
};

export const compare = (a: Num, b: Num): -1 | 0 | 1 => {
  const scale = Math.max(a.scale, b.scale);
  const x = a.coef * 10n ** BigInt(scale - a.scale), y = b.coef * 10n ** BigInt(scale - b.scale);
  return x === y ? 0 : x < y ? -1 : 1;
};

/** Rounded to `scale` places, exact ties away from zero (HALF_UP), as a Currency or Decimal field stores it. */
export function quantize(value: Num, scale: number): Num {
  if (value.scale <= scale) return value;
  const unit = 10n ** BigInt(value.scale - scale), size = value.coef < 0n ? -value.coef : value.coef;
  const rounded = size / unit + (2n * (size % unit) >= unit ? 1n : 0n);
  return normalize(value.coef < 0n ? -rounded : rounded, scale);
}
