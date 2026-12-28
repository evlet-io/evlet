import { resolve } from 'node:path'
import { defineConfig } from 'vite'
// The client of hand-written pages, dist/assets/evlet-client.js: one file with no imports, at an address that
// stays the same. Built after the app (npm run build), into the same folder.
export default defineConfig({
  publicDir: false,
  build: { target: 'es2022', sourcemap: false, emptyOutDir: false, outDir: 'dist/assets',
    lib: { entry: resolve(import.meta.dirname, 'src/evlet/page-client.ts'), formats: ['es'], fileName: () => 'evlet-client.js' } },
})
