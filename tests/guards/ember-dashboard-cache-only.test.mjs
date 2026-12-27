// Guard: the EMBER dashboard page reads only the built summary file, never EMBER itself; the build
// reads EMBER's public API only as an anonymous, read-only stopgap; and nothing carries a credential.
//
// WHY (2026-12-17). The first version of /ember called api-dandi.emberarchive.org from the browser,
// which sees only open datasets, so embargoed work (the Kemere sheep data, 000477/000525) was simply
// missing. Reading embargoed sets needs a key, and a key in a static page is published to everyone.
// The fix is ember-cache/dashboard-summaries: a daily cache that already reduces embargoed records to
// their ASH status, read at build time into data/ember-summaries.json. The tempting regression is to
// "just call the API" again, or to add an Authorization header to see more. Either fails here.
// (2026-12-17, later: the cache still reads the sandbox, so the build reads production's open datasets
// anonymously until it switches. That is allowed in the build, never in the page, and never with a key.)
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), "utf8");
const FILES = ["src/pages/EmberDashboard.tsx", "scripts/ember/build-ember-summaries.mjs", "src/config/ember.json"];

test("the page never calls the EMBER API; only the build's anonymous stopgap may", () => {
  assert.doesNotMatch(read("src/pages/EmberDashboard.tsx"), /api-dandi\.|\/api\/dandisets|emberarchive\.org\/api/i, "the page calls the EMBER API; read data/ember-summaries.json instead");
  // The build reads production's public API only while the cache is still on the sandbox, and only with GET.
  const build = read("scripts/ember/build-ember-summaries.mjs");
  assert.doesNotMatch(build, /method:\s*["'](POST|PUT|PATCH|DELETE)/i, "the build writes to EMBER");
  assert.match(build, /config\.instance === "production" && from === "sandbox"/, "the stopgap must run only while the cache holds sandbox records");
});

test("no credential in the dashboard, its build or its config", () => {
  for (const f of FILES) {
    assert.doesNotMatch(read(f), /authorization|\btoken\s+[0-9a-f]{20,}|\b[0-9a-f]{40}\b|DANDI_API_KEY|EMBER_API_KEY/i, `${f} carries a credential`);
  }
});

test("the built summary is not committed", () => {
  assert.match(read(".gitignore"), /^public\/data\/ember-summaries\.json$/m);
});

test("switching to production is one value in src/config/ember.json", () => {
  const cfg = JSON.parse(read("src/config/ember.json"));
  assert.ok(cfg.instances[cfg.instance], `instance "${cfg.instance}" is not defined`);
  assert.deepEqual(Object.keys(cfg.instances).sort(), ["production", "sandbox"]);
  assert.match(read("src/pages/EmberDashboard.tsx"), /emberConfig\.instances\[INSTANCE\]/);
});
