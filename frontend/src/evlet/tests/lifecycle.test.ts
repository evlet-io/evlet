// A record's lifecycle: moves through the state manager (confirm, reopen with a remark), how each state reads
// (stateLook: cancelled, locked, draft) in lists, board cards and the record header, and the state bar's own classes.
import { afterEach, describe, expect, it } from 'vitest';
import f from './lifecycle-fixture.json';
import { byText, click, invoice, requests, start, stopAll, text, typeInto, until, type Route } from './screens-helpers';
import { copy, type Recorded } from './server';
import { stateLook, type ScreenModel } from '../app/meta';
import { stateBadgeLook } from '../app/record-page';
import { StateIcon, StateMark } from '../app/list-page';
import { BoardCard } from '../ui/list';
import { StatusBadge } from '../ui/doc';
import { localField, BaseField } from '../ui/fields';
import { html } from '../dom';
import { key, render } from './ui-helpers';

afterEach(stopAll);

const orderRoutes = (record: Recorded = f.draft): Route[] => [
  ['GET', /\/api\/auth\/session$/, f.session], ['GET', /\/api\/schema$/, f.schema],
  ['GET', /\/api\/order\/0000000000001$/, record], ['GET', /\/api\/order\/0000000000001\/activity/, f.history],
];
const banner = (host: Element) => text(host.querySelector('.inv-banner > div'));

describe('document lifecycle contract', () => {
  it('confirms by the primary rule with the current ETag, then offers the rules out of Confirmed', async () => {
    const { host, sent } = start([...orderRoutes(), ['POST', /\/api\/order\/0000000000001\/moves\/draft_to_confirmed$/, f.confirmed]], '/app/order/0000000000001');
    await until(() => expect(byText(host, '.doc-head button', 'Confirm')).not.toBeNull());
    expect(byText(host, '.doc-head button', 'Confirm')!.classList.contains('primary')).toBe(true);
    click(byText(host, '.doc-head button', 'Confirm'));
    await until(() => expect(banner(host)).toBe('Confirmed and locked. Only remarks can change.'));
    expect(requests(sent, 'POST', /\/moves\//)[0].headers['if-match']).toBe(f.draft.etag);
    expect(byText(host, '.doc-head button', 'Reopen')).not.toBeNull();
    expect(byText(host, '.doc-head button', 'Confirm')).toBeNull();
    expect(host.querySelector('.ev-more-row[data-section="Revisions"]')).toBeNull();
  });

  it('reopens with the remark the rule requires', async () => {
    const { host, sent } = start([...orderRoutes(f.confirmed), ['POST', /\/api\/order\/0000000000001\/moves\/confirmed_to_draft$/, f.reopened]], '/app/order/0000000000001');
    await until(() => expect(byText(host, '.doc-head button', 'Reopen')).not.toBeNull());
    click(byText(host, '.doc-head button', 'Reopen'));
    await until(() => expect(document.querySelector('.modal.prompt')).not.toBeNull());
    const dialog = document.querySelector('.modal')!;
    expect(text(dialog.querySelector('.fld label')).replace('*', '').trim()).toBe('Remark');
    click(byText(dialog, '.modal-f button', 'Reopen'));
    expect(text(dialog.querySelector('.err'))).toBe('Remark is required');
    expect(requests(sent, 'POST', /\/moves\//)).toHaveLength(0);
    typeInto(dialog.querySelector('textarea')!, 'Customer and lines changed');
    click(byText(dialog, '.modal-f button', 'Reopen'));
    await until(() => expect(banner(host)).toBe('Draft. Everything can change until it is confirmed.'));
    expect(requests(sent, 'POST', /\/moves\//)[0].body).toEqual({ remark: 'Customer and lines changed' });
  });
});

const step = (key: string, color: string | null = null, lock = false, final = false) => ({ key, label: key, color, lock, release: false, final });
const project = (cancelled: string | null = 'rose') => ({
  name: 'project', fields: [{ name: 'docstate', type: 'select', default: 'draft' }],
  state: { field: 'docstate', default: 'draft', rules: [], steps: [step('draft'), step('active'), step('done', 'green', true), step('cancelled', cancelled, true, true)] },
}) as unknown as ScreenModel;

describe('stateLook', () => {
  it('reads its steps: a final rose step is cancelled, another locked or final step is locked, the default is draft', () => {
    expect(['draft', 'active', 'done', 'cancelled', '', null].map(value => stateLook(project(), value))).toEqual(['draft', 'open', 'locked', 'cancelled', null, null]);
    // Without rose a final step is only locked: the schema can't tell a cancellation from a closed record.
    expect(stateLook(project(null), 'cancelled')).toBe('locked');
    expect(stateLook(project('green'), 'cancelled')).toBe('locked');
    // A rose step that is not final (a rule leaves it) is locked, not cancelled.
    const lost = { ...project(), state: { ...project().state!, steps: [step('draft'), step('lost', 'rose', true)] } } as ScreenModel;
    expect(stateLook(lost, 'lost')).toBe('locked');
    // The default step reads as draft, wherever it is.
    expect(stateLook({ ...project(), state: { ...project().state!, default: 'active' } } as ScreenModel, 'active')).toBe('draft');
    expect(stateLook({ ...project(), state: undefined } as unknown as ScreenModel, 'draft')).toBeNull();
  });

  it('draws a status badge as red text, a lock and grey text, or a dashed Draft pill', () => {
    const badge = (look: 'cancelled' | 'locked' | 'draft' | 'pill') => {
      const host = html`<div>${StatusBadge({ value: 'x', label: () => 'Label', tint: () => 'rose', look: () => look })}</div>` as HTMLElement;
      return host.firstElementChild as HTMLElement;
    };
    expect(badge('cancelled').className).toBe('ev-status ev-status-cancelled');
    expect(badge('cancelled').querySelector('svg')).not.toBeNull();
    expect(badge('locked').className).toBe('ev-status ev-status-locked');
    expect(badge('draft').className).toBe('ev-status ev-status-draft pill');
    expect(badge('pill').className).toBe('pill ev-status b-rose');
    expect(text(badge('locked'))).toBe('Label');
  });
});

const voided = String(invoice.invoice_void.body.id), draft = String(invoice.invoice_draft.body.id);
function schema(panel = false, recolor?: Record<string, string | null>): Recorded {
  const body = copy(invoice.schema).body;
  const model = body.models.find((item: { name: string }) => item.name === 'invoice');
  if (panel) model.open_in = 'panel';
  for (const [key, color] of Object.entries(recolor ?? {})) model.state.steps.find((item: { key: string }) => item.key === key).color = color;
  return { ...invoice.schema, body };
}
// The void invoice's activity: the void move, by sara, with its remark.
const activity: Recorded = { status: 200, etag: null, body: { items: [{ id: 9, kind: 'moved', actor: 2, at: '2026-11-09T08:00:00.000Z',
  data: { from: 'issued', to: 'void', move: 'Void' }, rule: 'void', remark: 'Customer cancelled the order' }], total: 1, limit: 50, offset: 0, users: { 2: 'sara' } } };
const routes = (panel = false, recolor?: Record<string, string | null>): Route[] => [
  ['GET', /\/api\/auth\/session$/, invoice.session],
  ['GET', /\/api\/schema$/, schema(panel, recolor)],
  ['GET', /\/api\/invoice\?/, invoice.invoices],
  ['GET', /\/api\/invoice\/measures/, invoice.invoice_measures],
  ['GET', /\/api\/invoice\/aggregate/, invoice.invoice_aggregate_by_status],
  ['GET', /\/api\/invoice\/\w+\/measures$/, invoice.invoice_record_measures],
  ['GET', /\/api\/invoice\/\w+\/related\//, invoice.invoice_related_payments],
  ['GET', /\/api\/invoice\/\w+\/activity/, activity],
  ['GET', /\/api\/invoice\/\w+\/attachments$/, invoice.invoice_attachments],
  ['GET', new RegExp(`/api/invoice/${voided}$`), invoice.invoice_void],
  ['GET', new RegExp(`/api/invoice/${draft}$`), invoice.invoice_draft],
  ['GET', new RegExp(`/api/customer/${invoice.invoice_customer.body.id}$`), invoice.invoice_customer],
];

describe('a cancelled record', () => {
  it('reads struck through with a ban icon in the list; a draft has a pencil, a locked row a lock, and every row keeps the icon room', async () => {
    const { host } = start(routes(), '/app/invoice');
    await until(() => expect(host.querySelector(`tr[data-key="${voided}"]`)).not.toBeNull());
    const row = (id: string) => host.querySelector(`tr[data-key="${id}"]`)!;
    const icon = (id: string) => row(id).querySelector('.ev-first > .ev-state-ic')!;
    expect(row(voided).classList.contains('ev-row-cancelled')).toBe(true);
    expect(row(voided).querySelector('.ev-first .ev-state-ic[aria-label="Cancelled"] svg')).not.toBeNull();
    expect(row(voided).querySelector('.ev-first .ev-first-v')).not.toBeNull();
    // The status badge stays the coloured pill in the list.
    expect(row(voided).querySelector('.ev-status')!.classList.contains('pill')).toBe(true);
    expect(row(draft).classList.contains('ev-row-cancelled')).toBe(false);
    expect(icon(draft).getAttribute('aria-label')).toBe('Draft');
    expect(icon(draft).querySelector('svg')).not.toBeNull();
    const issued = String(invoice.invoices.body.items.find((item: { docstate: string }) => item.docstate === 'issued').id);
    expect(icon(issued).getAttribute('aria-label')).toBe('Locked');
    expect(row(issued).classList.contains('ev-row-cancelled')).toBe(false);
    expect([...host.querySelectorAll('tr[data-key] .ev-first')].every(cell => cell.firstElementChild?.classList.contains('ev-state-ic'))).toBe(true);
  });

  it('puts the same icons on board cards, an open state without one', () => {
    expect(StateIcon('open').getAttribute('aria-hidden')).toBe('true');
    expect(StateIcon('open').querySelector('svg')).toBeNull();
    expect(StateIcon('locked').getAttribute('aria-label')).toBe('Locked');
    const card = BoardCard({ title: 'Deal', mark: () => StateIcon('draft') });
    expect(card.querySelector('.t > .ev-state-ic')!.getAttribute('aria-label')).toBe('Draft');
  });

  it('follows the step colours the schema sends, not the step names', async () => {
    const { host } = start(routes(false, { void: 'slate' }), '/app/invoice');
    await until(() => expect(host.querySelector(`tr[data-key="${voided}"] .ev-state-ic[aria-label="Locked"]`)).not.toBeNull());
    expect(host.querySelector(`tr[data-key="${voided}"]`)!.classList.contains('ev-row-cancelled')).toBe(false);
  });

  it('has its title struck through, red Cancelled text and a soft red strip with when, who and why', async () => {
    const { host } = start(routes(true), `/app/invoice?open=${voided}`);
    await until(() => expect(host.querySelector('.ev-panel .doc-head h1')).not.toBeNull());
    const head = host.querySelector('.ev-panel .doc-head')!;
    await until(() => expect(head.classList.contains('is-cancelled')).toBe(true));
    expect(head.querySelector('.doc-status .ev-status-cancelled')).not.toBeNull();
    // No second lock: the cancelled text says it already.
    expect(head.querySelector('.doc-lock')).toBeNull();
    const strip = () => host.querySelector('.ev-panel .inv-banner.b-rose');
    await until(() => expect(text(strip()!.querySelector(':scope > div'))).toMatch(/^Void on 09-11-2026 by sara\. Reason: Customer cancelled the order\./));
  });

  it('shows a draft as a dashed Draft pill in the header', async () => {
    const { host } = start(routes(true), `/app/invoice?open=${draft}`);
    await until(() => expect(host.querySelector('.ev-panel .doc-head .doc-status .ev-status-draft')).not.toBeNull());
    expect(host.querySelector('.ev-panel .doc-head')!.classList.contains('is-cancelled')).toBe(false);
  });
});

describe('locked steps keep their colour', () => {
  it('draws a coloured locked step as its pill with a lock, and a plain locked or cancelled step as before', () => {
    const look = stateBadgeLook(project()).look;
    // done is locked and green; cancelled is final and rose; a locked step without a colour stays grey.
    expect(look('done')).toBe('locked-pill');
    expect(look('cancelled')).toBe('cancelled');
    const plain = { ...project(), state: { ...project().state!, steps: [step('draft'), step('closed', null, true)] } } as ScreenModel;
    expect(stateBadgeLook(plain).look('closed')).toBe('locked');
    const host = html`<div>${StatusBadge({ value: 'done', label: () => 'Done', tint: () => 'green', look: () => 'locked-pill' })}</div>` as HTMLElement;
    const pill = host.firstElementChild as HTMLElement;
    expect(pill.className).toBe('pill ev-status ev-status-lockpill b-green');
    expect(pill.querySelector('svg')).not.toBeNull();
    expect(pill.querySelector('.d')).toBeNull();
    // A board card's mark: the small coloured pill for a coloured locked step, the icon otherwise.
    expect(StateMark(project(), 'done').className).toContain('b-green');
    expect(StateMark(project(), 'done').getAttribute('aria-label')).toBe('Locked: done');
    expect(StateMark(plain, 'closed').className).toBe('ev-state-ic');
    expect(StateMark(project(), 'cancelled').className).toBe('ev-state-ic');
  });
});

const node = (globalThis as any).process;
const fs = node.getBuiltinModule('node:fs');
const STYLES: string = fs.readFileSync(`${node.cwd()}/src/evlet/ui/styles.css`, 'utf8');
// Each rule as [selector, body].
const rules = [...STYLES.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(match => [match[1].trim(), match[2]] as const);

describe('state bar and time picker classes', () => {
  it('never styles the state bar as a column', () => {
    const bar = rules.filter(([selector]) => selector.split(',').some(part => /(^|\s)\.stepper(\s|$|[.:\[])/.test(part.trim())));
    expect(bar.length).toBeGreaterThan(0);
    for (const [selector, body] of bar) {
      expect(body, selector).not.toMatch(/flex-direction:\s*column/);
      expect(selector, selector).not.toMatch(/\.stepper(-v|-l)?\s+\.(icon-btn|flip)/);
    }
    expect(bar.some(([selector, body]) => selector === '.stepper' && /display:flex/.test(body))).toBe(true);
  });

  it('keeps the time picker on its own classes and its spinbutton working', () => {
    const field = localField({ name: 'meeting', type: 'time', label: 'Meeting' }, '14:00:00');
    const host = render(() => BaseField({ field }));
    host.querySelector<HTMLInputElement>('input')!.click();
    const pop = document.querySelector<HTMLElement>('.pop')!;
    expect(pop.querySelector('.stepper')).toBeNull();
    expect(pop.querySelectorAll('.time-stepper').length).toBe(2);
    const hours = pop.querySelector<HTMLElement>('.time-stepper-v[role="spinbutton"]')!;
    key(hours, 'ArrowUp');
    expect(field.value.peek()).toBe('15:00:00');
    expect(rules.some(([selector, body]) => selector === '.time-stepper' && /flex-direction:\s*column/.test(body))).toBe(true);
  });
});
