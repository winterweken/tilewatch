// Generates src/styles/tokens.css from src/styles/tokens.json (exported from the notdedyet design system).
// Run: npm run tokens  (dev and build run it for you)
import { readFile, writeFile } from 'node:fs/promises';

const SRC = new URL('../src/styles/tokens.json', import.meta.url);
const OUT = new URL('../src/styles/tokens.css', import.meta.url);

const t = JSON.parse(await readFile(SRC, 'utf8'));
const themes = t.color.themes.map((th) => th.id); // ['cloud', 'night']
const [first, ...rest] = themes;

const valueFor = (tok, theme) => {
  const v = tok.value;
  const raw = typeof v === 'string' ? v : (v[theme] ?? v[first]);
  const alias = /^\{(.+)\}$/.exec(raw);
  return alias ? `var(--${alias[1]})` : raw;
};
const decls = (list, theme, onlyChanged = false) =>
  list
    .filter((tok) => !onlyChanged || (typeof tok.value === 'object' && tok.value[theme] !== undefined && tok.value[theme] !== tok.value[first]))
    .map((tok) => `  --${tok.name}: ${valueFor(tok, theme)};`)
    .join('\n');

const themed = [...t.color.tokens, ...(t.shadow?.tokens ?? [])];
const flat = ['spacing', 'radius', 'blur']
  .flatMap((k) => t[k]?.tokens ?? [])
  .map((tok) => `  --${tok.name}: ${tok.value};`)
  .join('\n');
const fonts = Object.entries(t.type.families)
  .map(([k, v]) => `  --font-${k}: ${v};`)
  .join('\n');

const pxToRem = (value) => {
  if (typeof value !== 'string' || !value.endsWith('px')) return value;
  const n = Number.parseFloat(value);
  return Number.isFinite(n) ? `${Number((n / 16).toFixed(4))}rem` : value;
};

const typeClasses = t.type.groups
  .flatMap((g) =>
    g.styles.map((s) => {
      const fam = s.family ?? g.family;
      const props = [
        `font-family: var(--font-${fam})`,
        `font-size: ${pxToRem(s.fontSize)}`,
        s.lineHeight !== undefined && `line-height: ${s.lineHeight}`,
        s.fontWeight !== undefined && `font-weight: ${s.fontWeight}`,
        s.letterSpacing && `letter-spacing: ${s.letterSpacing}`,
      ].filter(Boolean);
      return `  .type-${s.name} { ${props.join('; ')}; }`;
    }),
  )
  .join('\n');

const nightBlocks = rest
  .map(
    (th) =>
      `  [data-theme="${th}"] {\n${decls(themed, th, true).replace(/^/gm, '  ')}\n    color-scheme: dark;\n  }\n\n  @media (prefers-color-scheme: dark) {\n    :root:not([data-theme="${first}"]) {\n${decls(themed, th, true).replace(/^/gm, '    ')}\n    }\n  }`,
  )
  .join('\n\n');

const css = `/* notdedyet — generated from tokens.json by scripts/build-tokens.mjs. Do not edit by hand. */
@layer tokens, components, pages;

@layer tokens {
  :root {
${decls(themed, first).replace(/^/gm, '  ')}
    color-scheme: light dark;
    accent-color: var(--link);
  }

  [data-theme="${first}"] {
    color-scheme: light;
  }

${nightBlocks}

  :root {
${flat.replace(/^/gm, '  ')}
${fonts.replace(/^/gm, '  ')}
  }

${typeClasses}
}
`;

await writeFile(OUT, css);
console.log(`tokens.css: ${themed.length} themed tokens, ${themes.length} themes`);
