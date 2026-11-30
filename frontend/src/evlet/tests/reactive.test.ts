// The reactive core: cells, derives, effects, batching, scopes and cleanup.
import { describe as group, expect, it, vi } from 'vitest';
import { batch, cell, derive, describe, effect, getOwner, onCleanup, runWithOwner, scope, setErrorHandler, untrack } from '../reactive';

/** Run fn with a temporary global error handler that collects what it reports. */
function reported(fn: () => void): string[] {
  const errors: string[] = [];
  const restore = setErrorHandler((error, source) => errors.push(`${source}: ${(error as Error).message}`));
  try { fn(); } finally { setErrorHandler(restore); }
  return errors;
}

group('cells and derives', () => {
  it('derives are lazy and cached until an input changes', () => {
    const a = cell(1);
    const run = vi.fn(() => a.get() * 2);
    const doubled = derive(run);
    expect(run).not.toHaveBeenCalled();
    expect([doubled.get(), doubled.get()]).toEqual([2, 2]);
    expect(run).toHaveBeenCalledTimes(1);
    a.set(5);
    expect(run).toHaveBeenCalledTimes(1);
    expect(doubled.get()).toBe(10);
    expect(run).toHaveBeenCalledTimes(2);
  });

  it('a diamond recomputes each node once and effects never see a mixed state', () => {
    const a = cell(1);
    const b = derive(() => a.get() * 2), c = derive(() => a.get() + 10);
    const dRuns = vi.fn(() => b.get() + c.get());
    const d = derive(dRuns);
    const seen: number[][] = [];
    effect(() => { seen.push([b.get(), c.get(), d.get()]); });
    a.set(2);
    a.set(3);
    expect(seen).toEqual([[2, 11, 13], [4, 12, 16], [6, 13, 19]]);
    expect(dRuns).toHaveBeenCalledTimes(3);
  });

  it('a change that leaves a derive value equal stops propagation', () => {
    const a = cell(3);
    const parity = derive(() => a.get() % 2);
    const downstream = vi.fn(() => parity.get() === 1 ? 'odd' : 'even');
    const label = derive(downstream);
    const log = vi.fn();
    effect(() => log(label.get()));
    a.set(5);
    a.set(7);
    expect(downstream).toHaveBeenCalledTimes(1);
    expect(log).toHaveBeenCalledTimes(1);
    a.set(8);
    expect(log).toHaveBeenLastCalledWith('even');
  });

  it('an equal write is a no-op; equals:false always notifies; a custom comparer decides equality', () => {
    const plain = cell('x'), always = cell({ n: 1 }, { equals: false });
    const money = cell('1.50', { equals: (a, b) => Number(a) === Number(b) });
    const runs = vi.fn();
    effect(() => { plain.get(); always.get(); money.get(); runs(); });
    plain.set('x');
    money.set('1.5');
    expect(runs).toHaveBeenCalledTimes(1);
    expect(money.peek()).toBe('1.50');
    always.set(always.peek());
    expect(runs).toHaveBeenCalledTimes(2);
  });

  it('tracks only the branch taken', () => {
    const useA = cell(true), a = cell('a'), b = cell('b');
    const runs = vi.fn(() => useA.get() ? a.get() : b.get());
    const pick = derive(runs);
    effect(() => { pick.get(); });
    b.set('B');
    expect(runs).toHaveBeenCalledTimes(1);
    useA.set(false);
    expect(pick.get()).toBe('B');
    a.set('A');
    expect(runs).toHaveBeenCalledTimes(2);
    expect(describe(pick).sources).toEqual([useA.name, b.name]);
  });

  it('untrack and peek read without subscribing', () => {
    const a = cell(1), b = cell(1);
    const runs = vi.fn();
    effect(() => { a.get(); untrack(() => b.get()); b.peek(); runs(); });
    b.set(2);
    expect(runs).toHaveBeenCalledTimes(1);
    a.set(2);
    expect(runs).toHaveBeenCalledTimes(2);
  });

  it('a derive that throws rethrows to its readers and recovers', () => {
    const a = cell(0);
    const checked = derive(() => { if (a.get() < 0) throw new Error('negative'); return a.get(); });
    expect(checked.get()).toBe(0);
    a.set(-1);
    expect(() => checked.get()).toThrow('negative');
    a.set(4);
    expect(checked.get()).toBe(4);
  });

  it('a derive reading itself reports a cycle', () => {
    const self: { get(): number } = derive(() => self.get() + 1, { name: 'loop' });
    expect(() => self.get()).toThrow('loop reads itself');
  });

  it('refuses writes while a derive computes', () => {
    const a = cell(1, { name: 'a' });
    const bad = derive(() => { a.set(2); return 1; }, { name: 'bad' });
    expect(() => bad.get()).toThrow('Cannot write a while computing bad');
  });

  it('describe names nodes, their sources and observers', () => {
    const net = cell('10.00', { name: 'record.lines[3].net' });
    const total = derive(() => net.get(), { name: 'record.total' });
    effect(() => { total.get(); }, { name: 'render total' });
    expect(describe(total)).toEqual({ name: 'record.total', kind: 'derive', value: '10.00', sources: ['record.lines[3].net'], observers: ['render total'] });
    expect(describe(net).observers).toEqual(['record.total']);
  });
});

group('effects and batching', () => {
  it('batch runs each effect once with the final values; nested batches flush at the outer end', () => {
    const first = cell('Ana'), last = cell('Diaz');
    const seen: string[] = [];
    effect(() => { seen.push(`${first.get()} ${last.get()}`); });
    const result = batch(() => {
      first.set('Omar');
      batch(() => last.set('Saleh'));
      expect(seen).toEqual(['Ana Diaz']);
      return 'done';
    });
    expect(result).toBe('done');
    expect(seen).toEqual(['Ana Diaz', 'Omar Saleh']);
  });

  it('an effect may write cells; dependants run in the same flush', () => {
    const source = cell(1), mirror = cell(0);
    const seen: number[] = [];
    effect(() => mirror.set(source.get() * 10));
    effect(() => { seen.push(mirror.get()); });
    source.set(2);
    expect(seen).toEqual([10, 20]);
  });

  it('an effect that writes what it read re-runs until it settles', () => {
    const counter = cell(0);
    const runs = vi.fn();
    effect(() => { runs(); const value = counter.get(); if (value < 3) counter.set(value + 1); });
    expect(counter.peek()).toBe(3);
    expect(runs).toHaveBeenCalledTimes(4);
  });

  it('a runaway effect hits the loop guard, reported to its scope onError', () => {
    const counter = cell(0);
    const caught: string[] = [];
    scope(() => { effect(() => counter.set(counter.get() + 1), { name: 'runaway' }); }, { onError: error => caught.push((error as Error).message) })();
    expect(caught).toHaveLength(1);
    expect(caught[0]).toMatch(/did not settle.*runaway|runaway.*did not settle/s);
  });

  it('without a scope handler the loop guard reports globally, and the graph keeps working', () => {
    const ping = cell(0), pong = cell(0);
    let stops: Array<() => void> = [];
    const errors = reported(() => { stops = [effect(() => pong.set(ping.get() + 1)), effect(() => ping.set(pong.get() + 1))]; });
    stops.forEach(stop => stop());
    expect(errors[0]).toContain('did not settle');
    const later = cell(0), seen: number[] = [];
    effect(() => { seen.push(later.get()); });
    later.set(1);
    expect(seen).toEqual([0, 1]);
  });

  it('one throwing effect does not stop the others; the error is reported with its name', () => {
    const a = cell(1);
    const seen: number[] = [];
    const errors = reported(() => {
      effect(() => { if (a.get() === 2) throw new Error('boom'); }, { name: 'fragile' });
      effect(() => { seen.push(a.get()); });
      a.set(2);
      a.set(3);
    });
    expect(seen).toEqual([1, 2, 3]);
    expect(errors).toEqual(['fragile: boom']);
  });

  it('a scope onError catches its effects errors before the global handler', () => {
    const a = cell(0);
    const caught: string[] = [];
    const errors = reported(() => {
      scope(() => { effect(() => { if (a.get()) throw new Error('inside'); }); }, { onError: error => caught.push((error as Error).message) });
      a.set(1);
    });
    expect(caught).toEqual(['inside']);
    expect(errors).toEqual([]);
  });

  it('an effect returning a function uses it as cleanup before each re-run', () => {
    const a = cell(1);
    const log: string[] = [];
    effect(() => { const value = a.get(); log.push(`run ${value}`); return () => log.push(`clean ${value}`); });
    a.set(2);
    expect(log).toEqual(['run 1', 'clean 1', 'run 2']);
  });

  it('child effects are disposed when the parent re-runs, and the parent runs first', () => {
    const shared = cell(1);
    const log: string[] = [];
    effect(() => {
      const value = shared.get();
      log.push(`parent ${value}`);
      effect(() => { log.push(`child of ${value} sees ${shared.get()}`); });
    });
    log.length = 0;
    shared.set(2);
    shared.set(3);
    expect(log).toEqual(['parent 2', 'child of 2 sees 2', 'parent 3', 'child of 3 sees 3']);
  });
});

group('scopes and cleanup', () => {
  it('disposing a scope stops its effects and derives', () => {
    const a = cell(1);
    const runs = vi.fn();
    const dispose = scope(() => {
      const total = derive(() => a.get() + 1);
      effect(() => { total.get(); runs(); });
    });
    a.set(2);
    dispose();
    a.set(3);
    expect(runs).toHaveBeenCalledTimes(2);
    expect(describe(a).observers).toEqual([]);
  });

  it('runs cleanups newest first, children before the owner, once', () => {
    const log: string[] = [];
    const dispose = scope(() => {
      onCleanup(() => log.push('outer first'));
      scope(() => { onCleanup(() => log.push('child')); });
      effect(() => { onCleanup(() => log.push('effect')); });
      onCleanup(() => log.push('outer last'));
    });
    dispose();
    dispose();
    expect(log).toEqual(['effect', 'child', 'outer last', 'outer first']);
  });

  it('effect onCleanup runs before each re-run and on disposal', () => {
    const a = cell(1);
    const log: string[] = [];
    const dispose = scope(() => { effect(() => { const v = a.get(); onCleanup(() => log.push(`cleanup ${v}`)); }); });
    a.set(2);
    dispose();
    expect(log).toEqual(['cleanup 1', 'cleanup 2']);
  });

  it('a throwing cleanup is reported and the remaining cleanups still run', () => {
    const log: string[] = [];
    const errors = reported(() => scope(() => {
      onCleanup(() => log.push('second'));
      onCleanup(() => { throw new Error('bad cleanup'); });
    })());
    expect(errors).toHaveLength(1);
    expect(log).toEqual(['second']);
  });

  it('a scope that throws while starting is disposed', () => {
    const log: string[] = [];
    expect(() => scope(() => { onCleanup(() => log.push('cleaned')); throw new Error('start failed'); })).toThrow('start failed');
    expect(log).toEqual(['cleaned']);
  });

  it('runWithOwner attaches work done after an await to the original scope', async () => {
    const a = cell(1);
    const runs = vi.fn();
    let owner: unknown;
    const dispose = scope(() => { owner = getOwner(); });
    await Promise.resolve();
    runWithOwner(owner, () => effect(() => { a.get(); runs(); }));
    dispose();
    a.set(2);
    expect(runs).toHaveBeenCalledTimes(1);
  });

  it('a child scope disposed early is released from its parent', () => {
    let child!: () => void;
    const log: string[] = [];
    const dispose = scope(() => { child = scope(() => onCleanup(() => log.push('child'))); });
    child();
    dispose();
    expect(log).toEqual(['child']);
  });

  it('onCleanup registered after its scope was disposed runs at once', () => {
    const a = cell(0);
    let cleaned = false;
    const dispose = scope(() => { effect(() => { if (a.get() === 1) { dispose(); onCleanup(() => { cleaned = true; }); } }); });
    a.set(1);
    expect(cleaned).toBe(true);
  });

  it('an effect that disposes its own scope and then creates an effect leaves nothing running', () => {
    const a = cell(0);
    let inner = 0;
    const dispose = scope(() => {
      effect(() => { if (a.get() === 1) { dispose(); effect(() => { a.get(); inner++; }); } });
    });
    a.set(1);
    a.set(2);
    expect(inner).toBe(0);
    expect(describe(a).observers).toEqual([]);
  });

  it('a derive disposed with its owner is not recomputed or re-subscribed by another reader', () => {
    const a = cell(1);
    let inner: { get(): number } | null = null, runs = 0, created = 0;
    const stop = scope(() => {
      effect(() => { a.get(); const n = ++created; inner = derive(() => { runs++; return a.get(); }, { name: 'inner' + n }); }, { name: 'parent' });
      effect(() => { inner!.get(); });
    });
    for (let value = 2; value < 6; value++) a.set(value);
    expect(describe(a).observers.sort()).toEqual(['inner5', 'parent']);
    expect(runs).toBeLessThanOrEqual(8);
    stop();
    expect(describe(a).observers).toEqual([]);
  });
});

group('unowned derives and scale', () => {
  it('derives outside any scope do not stay subscribed once nothing reads them', () => {
    const a = cell(0);
    for (let index = 0; index < 1000; index++) derive(() => a.get()).get();
    expect(describe(a).observers).toHaveLength(0);
  });

  it('an unowned derive used by an effect unsubscribes when the effect is disposed, and still computes', () => {
    const a = cell(0);
    const shared = derive(() => a.get() + 1);
    const seen: number[] = [];
    const stop = effect(() => { seen.push(shared.get()); });
    a.set(1);
    stop();
    expect(seen).toEqual([1, 2]);
    expect(describe(a).observers).toEqual([]);
    a.set(5);
    expect(shared.get()).toBe(6);
  });

  it('many scopes created and disposed leave no observers', () => {
    const a = cell(0);
    const shared = derive(() => a.get() + 1);
    for (let index = 0; index < 10_000; index++) scope(() => { effect(() => { shared.get(); a.get(); }); derive(() => a.get()).get(); })();
    expect(describe(a).observers).toEqual([]);
    expect(describe(shared).observers).toEqual([]);
  });

  it('updates 10,000 cells in one batch with one effect run', () => {
    const cells = Array.from({ length: 10000 }, (_, index) => cell(index));
    const total = derive(() => cells.reduce((sum, item) => sum + item.get(), 0));
    const runs = vi.fn();
    effect(() => { total.get(); runs(); });
    batch(() => cells.forEach(item => item.set(item.peek() + 1)));
    expect(total.get()).toBe(10000 * 9999 / 2 + 10000);
    expect(runs).toHaveBeenCalledTimes(2);
  });

  it('a 200-step chain recomputes each step once per change', () => {
    const root = cell(0);
    let previous: { get(): number } = root;
    const counts: number[] = [];
    for (let index = 0; index < 200; index++) {
      const source = previous, at = index;
      counts.push(0);
      previous = derive(() => { counts[at]++; return source.get() + 1; });
    }
    expect(previous.get()).toBe(200);
    root.set(1);
    expect(previous.get()).toBe(201);
    expect(counts.every(count => count === 2)).toBe(true);
  });
});
