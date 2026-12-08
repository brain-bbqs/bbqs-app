// Guard: the Content-Security-Policy lets AG Grid load its icon font.
//
// WHY. AG Grid's theme stylesheets ship their icons (sort arrows, menu, filter) as a font embedded
// in a data: URI. The CSP added on 2026-04-13 allowed fonts only from 'self' and Google Fonts, so
// the browser blocked that font and every sort icon on every grid rendered as an empty square for
// eight months. The console said so on every page load; nothing checked it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));

function* sources(dir) {
  for (const name of readdirSync(dir)) {
    const p = `${dir}/${name}`;
    if (statSync(p).isDirectory()) yield* sources(p);
    else if (/\.(tsx?|css)$/.test(name)) yield p;
  }
}

test("font-src allows data: while a grid uses an AG Grid theme", () => {
  const users = [...sources(ROOT + "src")].filter((p) =>
    /ag-grid-community\/styles\/ag-theme-|\bag-theme-[a-z]/.test(readFileSync(p, "utf8")));
  if (!users.length) return;
  const html = readFileSync(ROOT + "index.html", "utf8");
  const csp = html.match(/http-equiv="Content-Security-Policy"\s+content="([^"]*)"/)?.[1];
  if (!csp) return;
  const fontSrc = csp.split(";").map((d) => d.trim()).find((d) => d.startsWith("font-src"));
  assert.ok(!fontSrc || /(^|\s)data:(\s|$)/.test(fontSrc),
    `index.html CSP "${fontSrc}" blocks AG Grid's data: icon font, so sort and menu icons render ` +
    `as squares on ${users.length} grid file(s). Add data: to font-src.`);
});
