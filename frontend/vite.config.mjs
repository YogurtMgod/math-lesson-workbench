import path from 'node:path';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
const home = process.env.BEIKE_HOME || fileURLToPath(new URL('../工作台数据/', import.meta.url));
const localDeps = fileURLToPath(new URL('./node_modules/', import.meta.url));
const deps = process.env.BEIKE_NODE_MODULES || (existsSync(path.join(localDeps, 'vite/bin/vite.js')) ? localDeps : path.join(home, 'runtime/node_modules'));
export default {
  root: path.dirname(fileURLToPath(import.meta.url)),
  cacheDir: path.join(home, 'runtime/vite-cache'),
  esbuild: { jsx: 'automatic' },
  resolve: { alias: [
    ...['react-dom', 'react', 'katex', 'lucide-react'].map(name => ({ find: name, replacement: path.join(deps, name) }))
  ] },
  build: { outDir: process.env.BEIKE_BUILD || path.join(home, 'build'), emptyOutDir: false, chunkSizeWarningLimit: 850 },
};
