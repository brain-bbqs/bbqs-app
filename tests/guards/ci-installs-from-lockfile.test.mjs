// Guard: CI installs exactly what package-lock.json pins.
//
// WHY. The repo had no package-lock.json, only Lovable's bun.lock, which npm ignores. Every workflow
// ran `npm install`, so CI resolved whatever versions were current that day (not what was pinned),
// and with no npm lockfile setup-node could not cache, so Verify spent 38 of its 74 seconds
// downloading. bun.lock had also gone stale: package.json changed after its last update.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const WF = ".github/workflows/";

test("package-lock.json is the only lockfile", () => {
  assert.ok(existsSync(ROOT + "package-lock.json"), "package-lock.json is missing");
  for (const f of ["bun.lock", "bun.lockb", "yarn.lock", "pnpm-lock.yaml"]) {
    assert.ok(!existsSync(ROOT + f), `${f} is back: a second lockfile drifts from package-lock.json`);
  }
});

test("workflows install with npm ci, never npm install", () => {
  const offenders = readdirSync(ROOT + WF).filter((f) => /\.ya?ml$/.test(f)).flatMap((f) =>
    readFileSync(ROOT + WF + f, "utf8").split(/\r?\n/)
      .map((line, i) => ({ f, i: i + 1, line }))
      .filter(({ line }) => /^\s*(-\s+)?run:\s*npm (install|i)\b/.test(line)));
  assert.deepEqual(offenders.map(({ f, i, line }) => `${f}:${i}: ${line.trim()}`), [],
    "use `npm ci` so CI installs what package-lock.json pins (and setup-node `cache: npm` can work)");
});
