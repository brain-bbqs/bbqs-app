// Guard: list tables show every row; none paginates.
//
// WHY. The site's tables grow with their rows and the page scrolls (domLayout="autoHeight").
// Four tables were exceptions until 2026-12-08: Feature Suggestions (25 a page), the state privacy
// map (10 a page, inside a fixed 600px box), and on Devices the catalog and the device-project
// map (25 a page past 25 rows). Removed on request so every table reads the same way.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));

function* sources(dir) {
  for (const name of readdirSync(dir)) {
    const p = `${dir}/${name}`;
    if (statSync(p).isDirectory()) yield* sources(p);
    else if (name.endsWith(".tsx")) yield p;
  }
}

test("no AG Grid table paginates", () => {
  const offenders = [];
  for (const p of sources(ROOT + "src")) {
    const text = readFileSync(p, "utf8");
    if (!text.includes("AgGridReact")) continue;
    text.split(/\r?\n/).forEach((line, i) => {
      if (/^\s*pagination(PageSize|PageSizeSelector)?\b(=|\s*$)/.test(line)) {
        offenders.push(`${p.slice(ROOT.length)}:${i + 1}: ${line.trim()}`);
      }
    });
  }
  assert.deepEqual(offenders, [], "tables show every row: use domLayout=\"autoHeight\" instead of pagination");
});
