// @ts-check
import { defineConfig, fontProviders } from 'astro/config';
import react from '@astrojs/react';

export default defineConfig({
  site: 'https://tilewatch.notdedyet.com',
  trailingSlash: 'ignore',
  integrations: [react()],
  // Same three families as notdedyet (ndy@ec045fe astro.config.mjs).
  fonts: [
    {
      provider: fontProviders.fontsource(),
      name: 'Funnel Display',
      cssVariable: '--font-funnel-display',
      weights: [400, 600, 800],
      styles: ['normal'],
      subsets: ['latin'],
      fallbacks: ['system-ui', 'sans-serif'],
    },
    {
      provider: fontProviders.fontsource(),
      name: 'Funnel Sans',
      cssVariable: '--font-funnel-sans',
      weights: [400, 500, 600],
      styles: ['normal', 'italic'],
      subsets: ['latin'],
      fallbacks: ['system-ui', 'sans-serif'],
    },
    {
      provider: fontProviders.fontsource(),
      name: 'Martian Mono',
      cssVariable: '--font-martian-mono',
      weights: [400, 500],
      styles: ['normal'],
      subsets: ['latin'],
      fallbacks: ['ui-monospace', 'monospace'],
    },
  ],
});
