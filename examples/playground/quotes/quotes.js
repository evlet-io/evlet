// The Quotes page, in plain JavaScript over the Evlet client (docs/guides/custom-pages.md). It never adds up
// money or decides what is allowed: totals come from the server's preview, buttons from the record's _moves and
// _actions, and errors from the fields the server names.

import { connect, ConflictError, promptOf, ValidationError } from '/assets/evlet-client.js';

const evlet = connect();
const $ = selector => document.querySelector(selector);
const form = $('#quote'), dialog = $('#ask');

let user = null;
let quote = null, etag = null;   // the open quote as saved; null for a new one
let dirty = false, stale = false, busy = false;   // stale: somebody else saved it while it was being edited here

const el = (tag, props = {}, ...children) => { const node = Object.assign(document.createElement(tag), props); node.append(...children); return node; };
const money = value => value == null ? '' : 'AED ' + value.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
const day = value => value ? value.split('-').reverse().join('-') : 'Not set';
const notice = text => { $('#notice').textContent = text; };
const canWrite = () => user.role !== 'viewer';

// ---------- the form ----------

const newLine = () => ({ _key: Math.random().toString(36).slice(2), description: '', qty: '1', rate: '0.00' });

function lineRow(line) {
  const row = el('tr');
  row.dataset.key = line.id ?? line._key;
  for (const [name, label] of [['description', 'Description'], ['qty', 'Quantity'], ['rate', 'Rate']]) {
    const input = el('input', { name, value: line[name] ?? '' });
    input.setAttribute('aria-label', label);
    if (name !== 'description') input.inputMode = 'decimal';
    const error = el('p', { className: 'error' });
    error.dataset.error = `lines.${row.dataset.key}.${name}`;
    row.append(el('td', {}, input, error));
  }
  const amount = el('td', { textContent: money(line.amount) });
  amount.dataset.amount = '';
  const remove = el('button', { type: 'button', textContent: 'Remove', onclick: () => { row.remove(); edited(); } });
  row.append(amount, el('td', {}, remove));
  return row;
}

/** The form's values as the API takes them. A saved line goes by its id, a new one by a _key. */
function values() {
  const lines = [...$('#lines').children].map(row => ({
    [quote?.children.lines.some(line => line.id === row.dataset.key) ? 'id' : '_key']: row.dataset.key,
    ...Object.fromEntries([...row.querySelectorAll('input')].map(input => [input.name, input.value])),
  }));
  return { title: form.elements.title.value, customer: form.elements.customer.value || null,
    discount_percent: form.elements.discount_percent.value || '0', children: { lines } };
}

function showErrors(errors) {
  let rest = '';
  const places = new Map([...form.querySelectorAll('[data-error]')].map(node => [node.dataset.error, node]));
  for (const node of places.values()) node.textContent = '';
  for (const [path, message] of Object.entries(errors)) {
    const node = places.get(path);
    if (node) node.textContent = message; else rest = message;
  }
  notice(rest);
}

function showTotals(result) {
  for (const node of form.querySelectorAll('[data-total]')) node.textContent = money(result[node.dataset.total]);
  for (const line of result.children.lines) {
    const row = [...$('#lines').children].find(item => item.dataset.key === (line.id ?? line._key));
    if (row) row.querySelector('[data-amount]').textContent = money(line.amount);
  }
}

// What the server makes of the form, while somebody types. Required fields still empty are not errors yet.
const preview = evlet.preview('quote', ({ values: result, errors, states }) => {
  showTotals(result);
  showErrors(Object.fromEntries(Object.entries(errors).filter(([path]) => states[path] !== 'required-input')));
}, { failed: problem });

function edited() {
  dirty = true;
  buttons();
  preview(values(), quote?.id ?? null);
}

function show(record, revision) {
  preview.stop();
  [quote, etag, dirty, stale] = [record, revision, false, false];
  const shown = record ?? { title: '', customer: '', discount_percent: '0', net_total: '0.00', discount: '0.00', grand_total: '0.00', children: { lines: [newLine()] } };
  for (const name of ['title', 'customer', 'discount_percent']) form.elements[name].value = shown[name] ?? '';
  $('#lines').replaceChildren(...shown.children.lines.map(lineRow));
  $('#state').textContent = record ? record.docstate[0].toUpperCase() + record.docstate.slice(1) : 'New';
  $('#valid').textContent = day(shown.valid_until);
  showTotals(shown);
  showErrors({});
  buttons();
  markOpen();
  history.replaceState(null, '', record ? `#${record.id}` : location.pathname);
}

function buttons() {
  const open = canWrite() && !quote?._locked;
  for (const input of form.querySelectorAll('input, select, #add, #lines button')) input.disabled = !open || busy;
  for (const button of form.querySelectorAll('#add, #lines button')) button.hidden = !open;
  const save = el('button', { id: 'save', textContent: quote ? 'Save' : 'Create', className: 'primary', disabled: busy || !dirty, hidden: !open });
  // Moves and actions run on the saved quote, so they wait until the changes are saved.
  const run = (item, handler) => el('button', { type: 'button', textContent: item.label, disabled: busy || dirty, className: item.primary && !dirty ? 'primary' : '', onclick: () => handler(item) });
  $('#actions').replaceChildren(save, ...(quote?._moves ?? []).filter(item => item.allowed).map(item => run(item, move)),
    ...(quote?._actions ?? []).filter(item => item.allowed).map(item => run(item, action)));
}

// ---------- what the buttons do ----------

function problem(error) {
  if (error instanceof ValidationError) showErrors(Object.keys(error.fields).length ? error.fields : { _form: error.message });
  else if (error instanceof ConflictError) {
    stale = true;
    notice('Somebody else changed this quote. ');
    $('#notice').append(el('button', { type: 'button', textContent: 'Load their version', onclick: () => open(quote.id) }));
  } else notice(error.message);
}

/** Run one write at a time and show what the server answered with. */
async function write(send) {
  busy = true;
  buttons();
  try {
    const { data, etag: revision } = await send();
    show(data, revision);
    void loadList();
    return data;
  } catch (error) {
    problem(error);
  } finally {
    busy = false;
    buttons();
  }
}

form.addEventListener('submit', event => {
  event.preventDefault();
  if (busy || !dirty) return;
  preview.stop();
  void write(() => quote ? evlet.update('quote', quote.id, values(), etag) : evlet.create('quote', values()));
});

async function move(item) {
  const send = given => evlet.move('quote', quote.id, item.key, etag, given);
  if (!item.remark) return write(() => send());
  return ask({ title: item.label, label: 'Why?', button: item.label, field: 'remark', type: 'text', value: '' },
    async remark => { const { data, etag: revision } = await send({ remark }); show(data, revision); void loadList(); });
}

async function action(item) {
  const answer = await write(() => evlet.action('quote', quote.id, item.name, {}, etag));
  const prompt = promptOf(answer);
  if (!prompt) return;
  // Extend is the only action, and asks for one date. A page draws the prompts it knows.
  await ask({ title: prompt.title, label: 'Valid until', button: prompt.primary, field: 'valid_until', type: 'date', value: prompt.values.valid_until },
    async valid_until => { const { message } = await evlet.prompt(prompt.ticket, 'submit', { valid_until }); await open(quote.id); notice(message); });
}

/** One question in a dialog, which stays open with the server's message until its answer is accepted. */
function ask({ title, label, button, field, type, value }, submit) {
  const input = dialog.querySelector('input'), error = dialog.querySelector('.error'), ok = dialog.querySelector('[value=ok]');
  dialog.querySelector('h2').textContent = title;
  dialog.querySelector('label span').textContent = label;
  Object.assign(input, { type, value: value ?? '' });
  ok.textContent = button;
  error.textContent = '';
  dialog.querySelector('[value=cancel]').onclick = () => dialog.close();
  dialog.querySelector('form').onsubmit = async event => {
    event.preventDefault();
    ok.disabled = true;
    try { await submit(input.value); dialog.close(); }
    catch (failure) { error.textContent = failure.fields?.[field] ?? failure.message; }
    finally { ok.disabled = false; }
  };
  dialog.showModal();
}

// ---------- the list and live updates ----------

async function loadList() {
  const { items } = await evlet.list('quote', { limit: 50 });
  $('#list').replaceChildren(...items.map(item => {
    const button = el('button', { type: 'button', onclick: () => open(item.id) }, item.title, el('small', { textContent: `${item.docstate} · ${money(item.grand_total)}` }));
    button.dataset.id = item.id;
    return el('li', {}, button);
  }));
  markOpen();
  return items;
}

function markOpen() {
  for (const button of $('#list').querySelectorAll('button')) button.setAttribute('aria-current', String(button.dataset.id === quote?.id));
}

async function open(id) {
  try {
    const { data, etag: revision } = await evlet.get('quote', id);
    show(data, revision);
  } catch (error) { problem(error); }
}

/** Somebody saved a quote, here or elsewhere: refresh the list, and the open quote unless it is being edited. */
async function changed({ items, reset }) {
  void loadList();
  const current = quote && (reset || items.some(item => item.id === quote.id && !item.deleted));
  if (!current || busy || stale || dialog.open) return;
  const { data, etag: revision } = await evlet.get('quote', quote.id);
  if (revision === etag || data.id !== quote?.id || busy) return;
  if (dirty) problem(new ConflictError('', 409, 'conflict')); else show(data, revision);
}

$('#new').addEventListener('click', () => { show(null, null); form.elements.title.focus(); });
$('#add').addEventListener('click', () => { const row = lineRow(newLine()); $('#lines').append(row); row.querySelector('input').focus(); edited(); });
form.addEventListener('input', edited);

({ user } = await evlet.session());
if (!user) location.assign('/login?next=/quotes');
else {
  const customers = (await evlet.list('customer', { limit: 100, orderBy: 'customer_name' })).items;
  form.elements.customer.replaceChildren(el('option', { value: '', textContent: 'Choose a customer' }), ...customers.map(item => el('option', { value: item.id, textContent: item.title })));
  $('main').hidden = false;
  $('#new').hidden = !canWrite();
  const items = await loadList(), first = location.hash.slice(1) || items[0]?.id;
  if (first) await open(first); else show(null, null);
  evlet.watch(event => void changed(event).catch(problem), { model: 'quote' });
}
