import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const src = join(process.cwd(), 'src');
const read = path => readFileSync(join(src, path), 'utf8');
const imports = source => [...source.matchAll(/^import\s+(?:[^'"]*?from\s+)?'([^']+)';/gm)].map(match => match[1]);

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
});
