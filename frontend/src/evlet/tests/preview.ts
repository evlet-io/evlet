// What POST /api/_draft/order answers for the recorded order, worked out from the store's rows, so a store test can
// add and edit lines without a recording for each step. A real answer is recorded as `draft` in api-fixture.json.
import { Num, parse, quantize, sum, text } from '../model/number';
import type { RecordStore, Row } from '../model/record';

const PRICE = '250.00'; // The recorded product's.
const money = (value: Num) => text(quantize(value, 2), 2);

function lineOf(row: Row) {
  const rate = row.field('rate'), given = rate.value.peek();
  const value = row.isNew && row.field('product').value.peek() && !rate.touched && (rate.fetched || given === null) ? PRICE : given;
  const [qty, price] = [row.field('qty').value.peek(), value].map(item => parse(item ?? '0'));
  return { _key: row.id ?? row.key, rate: value, amount: money(new Num(qty.coef * price.coef, qty.scale + price.scale)) };
}

/** A RecordStore's `evaluate` over the recorded order: each amount, a new line's rate from its product, the total and the count. */
export async function previewOrder(store: RecordStore) {
  const lines = store.table('lines').rows.peek().map(lineOf);
  return { values: { total: money(sum(lines.map(line => parse(line.amount)))), line_count: lines.length, children: { lines } } };
}
