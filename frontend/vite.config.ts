/// <reference types="vitest" />
import { defineConfig } from 'vite';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import react from '@vitejs/plugin-react';

export default defineConfig({
  base: './',
  plugins: [react(), {
    name: 'media-intel-pwa',
    apply: 'build',
    generateBundle(_, bundle) {
      const worker = readFileSync('src/sw.js', 'utf8');
      const files = ['icon-192.png', 'icon-512.png', 'apple-touch-icon.png', 'offline.html', 'offline.css'];
      const version = createHash('sha256').update(worker);
      for (const file of files) version.update(readFileSync('public/' + file));
      files.push(...Object.keys(bundle).filter(f => /^assets\/.*\.(js|css)$/.test(f)));
      const names = JSON.stringify(files);
      const hash = version.update(names).digest('hex').slice(0, 16);
      this.emitFile({ type: 'asset', fileName: 'sw.js',
        source: `const BUILD_VERSION = "${hash}", STATIC_FILES = ${names};\n` + worker });
    },
  }],
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
  preview: { proxy: { '/api': 'http://127.0.0.1:8000' } },
  test: { globals: true, environment: 'node' },
});
