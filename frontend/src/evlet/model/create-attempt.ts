// Create receipt keys. The server keeps a receipt 24 hours; the local window is shorter and starts before
// the first send. A retry with changed values keeps the key: the server creates at most one record per key and
// answers 409 for other values, so `original` keeps the first body to replay the record it created.
import { ApiError } from '../api';

export const CREATE_RETRY_MS = 23 * 60 * 60 * 1000;
export interface CreateAttempt {
  key: string;
  body: string;
  /** The body first sent under this key, once a retry sent other values; absent while they match. */
  original?: string;
  startedAt: number;
  principal: number | null;
  endpoint: string;
}

/** JSON's wire values, sorted by object key; arrays (including rows) retain their order. */
export function canonicalCreate(body: Record<string, unknown>): string {
  const sorted = (value: any): any => Array.isArray(value) ? value.map(sorted)
    : value && typeof value === 'object' ? Object.fromEntries(Object.keys(value).sort().map(key => [key, sorted(value[key])])) : value;
  return JSON.stringify(sorted(JSON.parse(JSON.stringify(body))));
}

const refused = (message: string): never => { throw new ApiError(message, 0, 'response'); };

export function prepareCreate(body: Record<string, unknown>, previous: CreateAttempt | null,
  principal: number | null, endpoint: string, now = Date.now()): CreateAttempt {
  const text = canonicalCreate(body);
  if (previous !== null) {
    if (!previous || typeof previous.key !== 'string' || !/^[A-Za-z0-9._:-]{1,128}$/.test(previous.key) ||
      typeof previous.body !== 'string' || !(previous.original === undefined || typeof previous.original === 'string') || !Number.isFinite(previous.startedAt) || typeof previous.endpoint !== 'string' ||
      !(previous.principal === null || Number.isSafeInteger(previous.principal)))
      refused('This draft has an unreadable create receipt. Check the record list before starting a new record.');
    if (previous.principal !== principal || previous.endpoint !== endpoint)
      refused('This create belongs to another account or server. Return to that account and check its record list before continuing.');
    if (now < previous.startedAt || now - previous.startedAt >= CREATE_RETRY_MS)
      refused('The safe retry period for this create has ended. It may already exist. Check the record list before starting a new record.');
    return previous.body === text ? previous : { ...previous, body: text, original: previous.original ?? previous.body };
  }
  const random = new Uint8Array(16);
  crypto.getRandomValues(random);
  const key = [...random].map(value => value.toString(16).padStart(2, '0')).join('');
  return { key, body: text, startedAt: now, principal, endpoint };
}
