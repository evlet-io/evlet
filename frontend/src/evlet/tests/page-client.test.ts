// The public client of hand-written pages (/assets/evlet-client.js): config, live updates, previews and prompts.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { connect, promptOf, type Changes } from '../page-client';
import { server, type Recorded, type Sent } from './server';

const reply = (body: unknown, status = 200): Recorded => ({ status, body, etag: null });
const page = (extra: object = {}) => reply({ items: [], cursor: 'c1', reset: false, more: false, ...extra });
const change = (model: string, id: string, deleted = false) => ({ model, id, deleted });
const cursorOf = (sent: Sent) => new URL(sent.url, 'http://x').searchParams.get('cursor');

class Stream {
  static CLOSED = 2;
  static all: Stream[] = [];
  readyState = 1;
  listeners: Record<string, (event: unknown) => void> = {};
  constructor(readonly url: string) { Stream.all.push(this); }
  addEventListener(name: string, listener: (event: unknown) => void) { this.listeners[name] = listener; }
  close() { this.readyState = 2; }
  send(body: object) { this.listeners.evlet({ data: JSON.stringify({ items: [], cursor: 'c2', reset: false, more: false, ...body }) }); }
  refuse() { this.readyState = 2; this.listeners.error({}); }
}

beforeEach(() => { Stream.all = []; vi.stubGlobal('EventSource', Stream); vi.useFakeTimers(); });
const settle = () => vi.advanceTimersByTimeAsync(0);

describe('connect', () => {
  it('reads the page config and sends requests where it says the API is', async () => {
    const block = Object.assign(document.createElement('script'), { id: 'evlet-config', type: 'application/json', textContent: JSON.stringify({ base: '/quotes', api: '/other' }) });
    document.body.append(block);
    const { fetch, sent } = server([['GET', /session$/, reply({ user: null })]]);
    const evlet = connect({ fetch });
    await evlet.session();
    expect(evlet.config.base).toBe('/quotes');
    expect(sent[0].url).toBe('/other/auth/session');
  });
});

describe('watch', () => {
  it('shares one stream, keeps to the asked records and closes with the last watch', async () => {
    const { fetch, sent } = server([['GET', /_events$/, page()]]);
    const evlet = connect({ fetch });
    const all: Changes[] = [], one: Changes[] = [];
    const stopAll = evlet.watch(changes => all.push(changes)), stopOne = evlet.watch(changes => one.push(changes), { model: 'quote', id: 'a' });
    await settle();
    expect(sent).toHaveLength(1);
    expect(Stream.all.map(stream => stream.url)).toEqual(['/api/_events/stream?cursor=c1']);
    Stream.all[0].send({ items: [change('quote', 'b'), { type: 'inbox.changed' }] });
    Stream.all[0].send({ items: [change('quote', 'a', true)] });
    Stream.all[0].send({});
    Stream.all[0].send({ reset: true });
    expect(all).toEqual([{ items: [change('quote', 'b')], reset: false }, { items: [change('quote', 'a', true)], reset: false }, { items: [], reset: true }]);
    expect(one).toEqual([{ items: [change('quote', 'a', true)], reset: false }, { items: [], reset: true }]);
    stopAll(); stopAll();
    expect(Stream.all[0].readyState).toBe(1);
    stopOne();
    expect(Stream.all[0].readyState).toBe(2);
  });

  it('polls from the last cursor when the stream is refused, and stops when the session ended', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    let polls = 0;
    const { fetch, sent } = server([['GET', /_events/, request => !cursorOf(request) ? page() : ++polls === 1 ? page({ items: [change('quote', 'a')], cursor: 'c3' }) : reply({ error: 'Sign in to continue' }, 401)]]);
    const seen: Changes[] = [];
    connect({ fetch }).watch(changes => seen.push(changes));
    await settle();
    Stream.all[0].send({});
    Stream.all[0].refuse();
    await settle();
    expect(cursorOf(sent[1])).toBe('c2');
    expect(seen).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(5000);
    expect(cursorOf(sent[2])).toBe('c3');
    await vi.advanceTimersByTimeAsync(60000);
    expect(sent).toHaveLength(3);
  });

  it('asks for a reload when it could only start later, and does nothing after it was stopped', async () => {
    let up = false;
    const { fetch, sent } = server([['GET', /_events$/, () => up ? page() : reply({ error: 'busy' }, 503)]]);
    const seen: Changes[] = [], evlet = connect({ fetch });
    const stop = evlet.watch(changes => seen.push(changes));
    await settle();
    up = true;
    await vi.advanceTimersByTimeAsync(5000);
    expect(seen).toEqual([{ items: [], reset: true }]);
    expect(Stream.all).toHaveLength(1);
    stop();
    evlet.watch(() => {})();
    await vi.advanceTimersByTimeAsync(60000);
    expect(sent).toHaveLength(3);
    expect(Stream.all).toHaveLength(1);
  });
});

describe('preview', () => {
  it('sends the last values once typing pauses and drops an answer a later one overtook', async () => {
    const answers: Array<(value: Recorded) => void> = [];
    const { fetch, sent } = server([['POST', /_draft\/quote$/, () => new Promise<Recorded>(resolve => answers.push(resolve))]]);
    const show = vi.fn(), preview = connect({ fetch }).preview('quote', show);
    preview({ qty: '1' }); preview({ qty: '12' }, 'a');
    await vi.advanceTimersByTimeAsync(200);
    expect(sent.map(request => request.body)).toEqual([{ id: 'a', values: { qty: '12' } }]);
    preview({ qty: '123' });
    await vi.advanceTimersByTimeAsync(200);
    answers[1](reply({ values: { total: 'new' } }));
    await settle();
    answers[0](reply({ values: { total: 'old' } }));
    await settle();
    expect(show.mock.calls).toEqual([[{ values: { total: 'new' } }]]);
    preview({ qty: '4' });
    preview.stop();
    await vi.advanceTimersByTimeAsync(1000);
    expect(sent).toHaveLength(2);
  });

  it('hands a failure to the page', async () => {
    const { fetch } = server([['POST', /_draft\/quote$/, reply({ error: 'Forbidden' }, 403)]]);
    const failed = vi.fn();
    connect({ fetch }).preview('quote', vi.fn(), { failed, delay: 0 })({});
    await settle();
    expect(failed.mock.calls[0][0]).toMatchObject({ status: 403 });
  });
});

it('finds the prompt an action, a service or a submit answered with', () => {
  const prompt = { ticket: 't' };
  expect(promptOf({ id: 'a', _outcome: { prompt } })).toBe(prompt);
  expect(promptOf({ prompt })).toBe(prompt);
  for (const answer of [null, {}, { message: 'Done' }, { _outcome: { message: 'Done' } }]) expect(promptOf(answer)).toBeNull();
});
