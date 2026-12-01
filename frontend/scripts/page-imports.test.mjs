import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join, normalize } from 'node:path';
import { describe, expect, it } from 'vitest';

const src = join(process.cwd(), 'src');
const read = path => readFileSync(join(src, path), 'utf8');
const imports = source => [...source.matchAll(/^import\s+(?:[^'"]*?from\s+)?'([^']+)';/gm)].map(match => match[1]);
// The modules a page loads in its first files: its static imports, followed; type imports are erased.
function reached(file, seen = new Set()) {
  if (seen.has(file)) return seen;
  seen.add(file);
  for (const [, path] of read(file).matchAll(/^import\s+(?!type\s)(?:[^'"]*?from\s+)?'(\.[^']+)';/gm))
    if (!path.endsWith('.css')) reached(normalize(join(dirname(file), path)) + '.ts', seen);
  return seen;
}

describe('what each page loads', () => {
  it('the project portal imports the components it uses, not the whole library', () => {
    // '../evlet/ui' (ui/index.ts) re-exports every component; its fields, tables and rich text editor would load on
    // the portal page with their styles.
    for (const file of readdirSync(join(src, 'project')).filter(name => name.endsWith('.ts') && !name.endsWith('.test.ts')))
      expect(imports(read(`project/${file}`)), file).not.toContain('../evlet/ui');
  });

  it('the desk applies the library, rich text and screen styles in that order', () => {
    const styles = imports(read('evlet/app/main.ts')).filter(path => path.endsWith('.css'));
    expect(styles).toEqual(['../ui/styles.css', '../richtext/richtext.css', './screens.css']);
  });

  it('the desk loads Docs, Eva, Reports, Settings and the workspace editor on first use', () => {
    const first = reached('evlet/app/main.ts');
    expect(first.has('evlet/app/list-page.ts')).toBe(true);
    for (const lazy of ['app/docs', 'eva/chat', 'eva/tasks', 'app/report-page', 'app/settings', 'app/workspace-editor'])
      expect(first.has(`evlet/${lazy}.ts`), lazy).toBe(false);
  });
});
