# Copied from notdedyet (ndy@ec045fe)

The design system is the blog's own ("Point Cloud"). These files were copied, not linked, on 2026-11-28:

| File here | From `~/code/ndy` | Changed |
|---|---|---|
| `scripts/build-tokens.mjs` | same path | no |
| `src/styles/tokens.json` | same path | no |
| `src/styles/components.css`, `global.css` | same paths | no |
| `src/components/BaseHead.astro` | same path | title, no og image or sitemap, imports `tilewatch.css` |
| `src/components/NavBar.astro` | same path | Tilewatch links, no Ask/⌘K |
| `src/components/Footer.astro` | same path | rewritten: unofficial notice, City licence credit |
| `src/components/Lockup.astro` | same path | "notdedyet / tilewatch" |
| `ThemeToggle`, `GlassPane`, `SlabMark`, `Tag`, `Button` | same paths | no |
| `public/favicon.svg` | same path | no |

To pick up a later design change, copy `tokens.json` (and any changed component) again and run `npm run tokens`.
