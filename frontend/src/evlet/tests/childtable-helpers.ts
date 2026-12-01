// Helpers for the ChildTable tests (HALF A): the recorded order with sections.
import { RecordStore } from '../model/record';
import type { AppSchema } from '../model/schema';
import { backend, id, schema } from './ui-helpers';
import { copy, responses } from './server';

type Line = Record<string, unknown>;
interface Sectioned { sums?: string[] | null; page?: boolean; detailOf?: (lines: Line[]) => Line[] }

/**
 * The recorded order with sections: Hardware over its first two lines, Services over the rest, summing amount (or
 * `sums`). It keeps five lines, all in the detail, so tables draw fast; `page` keeps all 120 instead, with a third
 * section (Spares) on the second page before its first line, as the lines route pages them. `asked` lists the page reads.
 */
export async function sectionedOrder(options: Sectioned = {}) {
  const sectioned = structuredClone(schema) as AppSchema;
  const child = sectioned.models.find(model => model.name === 'order')!.children![0];
  child.sections = true;
  if (options.sums !== null) child.section_sums = options.sums ?? ['amount'];
  const detail = copy(responses.detail);
  let lines: Line[] = detail.body.children.lines;
  if (!options.page) {
    lines = lines.slice(0, 5);
    detail.body.children_pages.lines = { limit: 100, partial: false, total: lines.length };
  }
  lines.splice(2, 0, { id: 's2', section: 'Services' });
  lines.splice(0, 0, { id: 's1', section: 'Hardware' });
  detail.body.children.lines = options.detailOf ? options.detailOf(lines) : lines;
  const page = copy(responses.lines_page);
  if (options.page) (page.body.items as Line[]).unshift({ id: 's3', section: 'Spares' });
  const asked: string[] = [];
  const { api } = backend([['GET', /\/api\/order\/0000000000001$/, detail],
    ['GET', /\/api\/order\/0000000000001\/lines\/lines\?/, (sent: { url: string }) => { asked.push(sent.url); return page; }]]);
  const store = new RecordStore({ api, schema: sectioned, model: 'order', today: () => '2026-11-01' });
  await store.open(id(1));
  return Object.assign(store, { asked });
}
