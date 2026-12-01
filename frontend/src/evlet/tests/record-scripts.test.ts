// Model scripts and prompts: scripts that run on the record page, prompt dialogs and their scripts.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { recorded, screen, start, stopAll, until, type Route, byText, click, lastToast, press, requests, text } from './screens-helpers';
import { copy, type Recorded, type Sent } from './server';
import { evlet, setScriptImporter } from '../model/script';
import { choose } from './ui-helpers';
import { showTip, tipText } from '../ui/tooltip';
import { flush } from './app-helpers';

// A model script on the record page (Meta.script): loaded only for a model that declares one, then its custom
// block, field look and on_open run over the recorded Site responses (layout_* in screens-fixture.json).
describe('model scripts', () => {
  afterEach(() => { vi.restoreAllMocks(); stopAll(); });

  const site = screen.layout_site_detail.body.id as string;
  const URL_ = '/assets/scripts/0123456789abcdef/site.js';
  const opened: unknown[] = [];

  class Site extends evlet.Model {
    opened() { opened.push([this.model, this.is_new]); }
    region_look() { return { tone: 'danger' }; }
    map(el: HTMLElement) { el.textContent = `map of ${this.field('region').value}`; }
  }

  function schema(scripted: boolean): Recorded {
    const body = copy(screen.layout_schema.body);
    const model = body.models.find((item: { name: string }) => item.name === 'site');
    if (scripted) {
      model.script = { url: URL_, on_open: 'opened' };
      model.fields.find((item: { name: string }) => item.name === 'region').script = { look: 'region_look' };
      model.record_layout.blocks.unshift({ kind: 'custom', name: 'Map', label: 'Map', custom: 'map', main: true });
    }
    return { ...screen.layout_schema, body };
  }
  const routes = (scripted: boolean): Route[] => [
    ['GET', /\/api\/auth\/session$/, recorded.session],
    ['GET', /\/api\/schema$/, schema(scripted)],
    ['GET', /\/api\/job\/aggregate\?/, (sent: Sent) => new URL(sent.url, 'http://127.0.0.1').searchParams.get('group_by') ? screen.layout_by_status : screen.layout_totals],
    ['GET', /\/api\/job\?/, screen.layout_open_jobs],
    ['GET', new RegExp(`/api/site/${site}$`), screen.layout_site_detail],
  ];

  it('is never requested for a model without one', async () => {
    const load = vi.fn(async () => ({ default: Site }));
    setScriptImporter(load);
    const { host } = start(routes(false), `/app/site/${site}`);
    await until(() => expect(host.querySelector('.ev-cmp-main [data-field="region"]')).not.toBeNull());
    expect(load).not.toHaveBeenCalled();
    expect(host.querySelector('.ev-script')).toBeNull();
  });

  it('loads once, runs on_open, draws its custom block in a shadow root and sets the field look', async () => {
    opened.length = 0;
    const load = vi.fn(async () => ({ default: Site }));
    setScriptImporter(load);
    const { host } = start(routes(true), `/app/site/${site}`);
    await until(() => expect(host.querySelector('[data-block="Map"] .ev-script')?.shadowRoot?.textContent).toBe(`map of ${screen.layout_site_detail.body.region}`));
    expect(load).toHaveBeenCalledTimes(1);
    expect(load).toHaveBeenCalledWith(URL_);
    expect(opened).toEqual([['site', false]]);
    await until(() => expect(host.querySelector('[data-field="region"]')?.getAttribute('data-look')).toBe('danger'));
  });
});

// A model script in a prompt (Meta.script on an evlet.Prompt): the same hooks as on a record, over the prompt's
// RecordStore, on its fields and its Table rows (the grid and the row editor). Recorded responses from
// record_prompts (screens-fixture.json), with a script and hooks added to the prompt's open response.
describe('prompt scripts', () => {
  afterEach(() => { vi.restoreAllMocks(); stopAll(); });

  const URL_ = '/assets/scripts/0123456789abcdef/plan_visit.js';
  const log: unknown[][] = [];
  let instance: any = null;

  class PlanVisit extends evlet.Model {
    opened() {
      instance = this;
      log.push(['opened', this.model, this.id, this.is_new, this.state]);
      try { this.field('account').set('0000000000002'); } catch (error) { log.push(['refused', (error as Error).message]); }
      for (const name of ['call', 'move', 'save', 'reload'] as const) {
        (this[name] as (...args: unknown[]) => Promise<unknown>)('x').then(() => log.push([name, 'resolved']), error => log.push([name, (error as Error).message]));
      }
    }
    kind_changed(field: any) { log.push(['kind', field.value]); }
    visit_tip() { return { title: 'Visit', lines: ['Pick a weekday'] }; }
    hours_look() { return { tone: 'danger' }; }
    place_input(el: HTMLElement, field: any, row: any) {
      const input = document.createElement('input');
      input.value = field.value ?? '';
      input.addEventListener('change', () => field.set(input.value));
      el.append(input);
      log.push(['control', row?.index ?? null]);
    }
  }

  function opened(scripted: boolean): Recorded {
    const body = copy(screen.prompt_open.body);
    const [prompt, stops] = body._outcome.prompt.models;
    if (scripted) {
      prompt.script = { url: URL_, on_open: 'opened' };
      prompt.fields.find((item: any) => item.name === 'visit_on').script = { tooltip: 'visit_tip' };
      prompt.fields.find((item: any) => item.name === 'kind').script = { on_change: 'kind_changed' };
      stops.fields.find((item: any) => item.name === 'place').script = { control: 'place_input' };
      stops.fields.find((item: any) => item.name === 'hours').script = { look: 'hours_look' };
    }
    return { ...screen.prompt_open, body };
  }
  const routes = (scripted: boolean): Route[] => [
    ['GET', /\/api\/auth\/session$/, screen.prompt_session],
    ['GET', /\/api\/schema$/, screen.prompt_schema],
    ['GET', /\/api\/account\/0000000000001$/, screen.prompt_record],
    ['POST', /\/api\/account\/0000000000001\/actions\/plan_visit$/, opened(scripted)],
  ];
  const sheet = () => document.querySelector<HTMLElement>('.modal.prompt');
  const field = (name: string) => sheet()!.querySelector<HTMLElement>(`[data-field="${name}"]`);

  async function open(scripted = true) {
    log.length = 0;
    instance = null;
    const load = vi.fn(async () => ({ default: PlanVisit }));
    setScriptImporter(load);
    const started = start(routes(scripted), '/app/account/0000000000001');
    await until(() => expect(byText(started.host, '.doc-head button', 'Plan a visit')).not.toBeNull());
    click(byText(started.host, '.doc-head button', 'Plan a visit'));
    await until(() => expect(sheet()).not.toBeNull());
    return { ...started, load };
  }

  it('runs on_open once after load(), as a new form with no saved record', async () => {
    const { load } = await open();
    await until(() => expect(log.filter(entry => entry[0] === 'reload')).toHaveLength(1));
    expect(load).toHaveBeenCalledTimes(1);
    expect(load).toHaveBeenCalledWith(URL_);
    expect(log.filter(entry => entry[0] === 'opened')).toEqual([['opened', '_prompt.plan_visit', null, true, null]]);
    // set() refuses a read-only field; call, move, save and reload reject: a prompt has no saved record.
    expect(log).toContainEqual(['refused', '_prompt.plan_visit.account cannot be set: it is read only']);
    for (const name of ['call', 'move', 'save', 'reload']) expect(log).toContainEqual([name, expect.stringContaining('A prompt has no saved record')]);
  });

  it('runs on_change and the tooltip on the prompt\'s fields', async () => {
    await open();
    await until(() => expect(instance).not.toBeNull());
    choose(field('kind')!.querySelector<HTMLElement>('button[aria-haspopup="listbox"]')!, 'install');
    await until(() => expect(log).toContainEqual(['kind', 'install']));
    const tip = field('visit_on')!.querySelector<HTMLElement>('.fld-tip')!;
    showTip(tip, '');
    tip.dispatchEvent(new FocusEvent('focus'));
    expect(tipText()).toBe('Visit\nPick a weekday');
  });

  it('draws a control and a look on a Table row, in the grid and in the row editor, and keys stay in the control', async () => {
    await open();
    await until(() => expect(instance).not.toBeNull());
    click(byText(sheet()!, '.prompt-table button', /Add row/));
    const cell = () => sheet()!.querySelector<HTMLElement>('td[data-col="place"] .ev-script');
    await until(() => expect(cell()?.shadowRoot?.querySelector('input')).not.toBeNull());
    expect(log).toContainEqual(['control', 0]);
    expect(sheet()!.querySelector('td[data-col="hours"]')!.getAttribute('data-look')).toBe('danger');
    // Adding the row starts its first cell, a drawn one, in its own control rather than the grid's editor.
    const input = cell()!.shadowRoot!.querySelector('input')!;
    expect(cell()!.shadowRoot!.activeElement).toBe(input);
    expect(sheet()!.querySelector('td.editing')).toBeNull();
    // Two characters typed into the control's input both belong to it: the grid neither starts its own edit nor eats one.
    for (const key of ['2', '5']) {
      const event = new KeyboardEvent('keydown', { key, bubbles: true, composed: true, cancelable: true });
      input.dispatchEvent(event);
      expect(event.defaultPrevented).toBe(false);
    }
    expect(sheet()!.querySelector('td.editing')).toBeNull();
    // Tab still moves on: the grid keeps it.
    const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, composed: true, cancelable: true });
    input.dispatchEvent(tab);
    expect(tab.defaultPrevented).toBe(true);
    input.value = '25';
    input.dispatchEvent(new Event('change'));
    // The row editor draws the same control, from the same script.
    click(sheet()!.querySelector<HTMLElement>('.g-exp'));
    await until(() => expect(sheet()!.querySelector('.ev-row-form [data-field="place"] .ev-script, .g-ed [data-field="place"] .ev-script')).not.toBeNull());
    expect(log.filter(entry => entry[0] === 'control').length).toBeGreaterThanOrEqual(2);
  });

  it('goes inert when the modal closes, and a prompt without a script loads none', async () => {
    await open();
    await until(() => expect(instance).not.toBeNull());
    expect(instance.field('visit_on').editable).toBe(true);
    click(byText(sheet()!, '.modal-f button', 'Cancel'));
    await until(() => expect(sheet()).toBeNull());
    expect(instance.field('visit_on').value).toBe(undefined);
    stopAll();
    const { load } = await open(false);
    expect(load).not.toHaveBeenCalled();
    expect(sheet()!.querySelector('.ev-script')).toBeNull();
  });
});

describe('prompts', () => {
  afterEach(() => stopAll());

  // Responses recorded from the real routes (record_prompts in scripts/generate_ui_framework_fixtures.py).
  // A test's own routes come first, so they can replace a recorded one.
  const routes = (extra: Route[] = []): Route[] => [
    ...extra,
    ['GET', /\/api\/auth\/session$/, screen.prompt_session],
    ['GET', /\/api\/schema$/, screen.prompt_schema],
    ['GET', /\/api\/account\/0000000000001$/, screen.prompt_record],
    ['POST', /\/api\/account\/0000000000001\/actions\/plan_visit$/, screen.prompt_open],
  ];
  const sheet = () => document.querySelector<HTMLElement>('.modal.prompt');
  const field = (name: string) => sheet()!.querySelector<HTMLElement>(`[data-field="${name}"]`);

  async function openVisit(extra: Route[] = []) {
    const started = start(routes(extra), '/app/account/0000000000001');
    await until(() => expect(byText(started.host, '.doc-head button', 'Plan a visit')).not.toBeNull());
    click(byText(started.host, '.doc-head button', 'Plan a visit'));
    await until(() => expect(sheet()).not.toBeNull());
    return started;
  }

  it('open from an action with their title, primary button and layout, and save nothing', async () => {
    const { sent } = await openVisit();
    expect(text(sheet()!.querySelector('.modal-h h2'))).toBe('Plan a visit · Corniche Foods');
    expect(byText(sheet()!, '.modal-f button', 'Plan visit')).not.toBeNull();
    expect(text(sheet()!.querySelector('.modal-f'))).toContain('Nothing is saved until you submit this.');
    // The source fills the account and keeps it read only; the rate applies only to installs.
    expect(field('account')!.querySelector('input:not([disabled]),button.in-link:not([disabled])')).toBeNull();
    expect(field('rate')!.hidden).toBe(true);
    expect(sheet()!.querySelector('.prompt-table')).not.toBeNull();
    expect(requests(sent, 'POST', /_prompts\//)).toHaveLength(0);
  });

  it('runs the rules in the browser, with no server check', async () => {
    const { sent } = await openVisit();
    choose(field('kind')!.querySelector<HTMLElement>('button[aria-haspopup="listbox"]')!, 'install');
    await until(() => expect(field('rate')!.hidden).toBe(false));
    expect(requests(sent, 'POST', /_prompts\/.*\/check$/)).toHaveLength(0);
  });

  it('shows server errors where they belong, then submits through its ticket and follows the outcome', async () => {
    let submits = 0;
    const { sent } = await openVisit([['POST', /\/api\/_prompts\/fixture-prompt-ticket\/submit$/,
      () => (++submits === 1 ? screen.prompt_submit_invalid : screen.prompt_submit)]]);
    // A required field the cursor is in is checked in place first; out of it, the server decides.
    (document.activeElement as HTMLElement | null)?.blur();
    click(byText(sheet()!, '.modal-f button', 'Plan visit'));
    await until(() => expect(text(field('visit_on')!.querySelector('.err'))).toBe('This field is required'));
    expect(submits).toBe(1);
    click(byText(sheet()!, '.modal-f button', 'Plan visit'));
    await until(() => expect(sheet()).toBeNull());
    expect(lastToast()).toBe('Visit planned for 2026-11-16');
    const sentSubmits = requests(sent, 'POST', /_prompts\/fixture-prompt-ticket\/submit$/);
    expect(sentSubmits).toHaveLength(2);
    // Only what people fill in is sent: not the read-only account, nor the calculated hours.
    expect(sentSubmits[1].body.values).not.toHaveProperty('account');
    expect(sentSubmits[1].body.values).not.toHaveProperty('hours');
    expect(sentSubmits[1].body.values.children).toEqual({ stops: [] });
  });

  it('offers no way to add a row to a table load() filled', async () => {
    // As the server answers when load() fills the stops: their rows, and max_rows at their count.
    const body = copy(screen.prompt_open.body);
    body._outcome.prompt.values.children = { stops: [{ _key: 'k1', place: 'Dock', hours: '1.0' }, { _key: 'k2', place: 'Yard', hours: '2.0' }] };
    body._outcome.prompt.models[0].children[0].max_rows = 2;
    await openVisit([['POST', /\/api\/account\/0000000000001\/actions\/plan_visit$/, { ...screen.prompt_open, body }]]);
    const rows = () => sheet()!.querySelectorAll('.prompt-table tbody tr[data-key]').length;
    await until(() => expect(rows()).toBe(2));
    expect(byText(sheet()!, '.prompt-table button', /Add row/)).toBeNull();
    // Enter on the last cell after typing does not add a row either.
    const last = [...sheet()!.querySelectorAll<HTMLElement>('.prompt-table td[data-col="hours"]')].pop()!;
    click(last);
    const input = last.querySelector('input');
    if (input) { input.value = '3'; input.dispatchEvent(new Event('input', { bubbles: true })); press(input, 'Enter'); }
    await flush();
    expect(rows()).toBe(2);
    // Nor does Duplicate on a selected row: a copy is a new row.
    click(sheet()!.querySelector<HTMLElement>('.prompt-table tbody tr[data-key] [role="checkbox"]'));
    await until(() => expect(byText(sheet()!, '.prompt-table button', 'Duplicate')).not.toBeNull());
    click(byText(sheet()!, '.prompt-table button', 'Duplicate'));
    expect(rows()).toBe(2);
  });
});
