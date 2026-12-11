// Guard: a request that carries a key in both `Authorization` and `apikey` carries the same key.
//
// WHY. On 2026-12-10 a PI's "Resend invite" failed twice with 401 "Conflicting API keys": pi-team
// called send-welcome-email with the sb_secret_ service key as the bearer and the anon key as
// apikey, and the gateway refuses two different keys. Nothing reached the function.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, dirname, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const FUNCS = join(ROOT, "supabase", "functions");
const tsFiles = (dir) =>
  readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? tsFiles(p) : p.endsWith(".ts") ? [p] : [];
  });

test("a service-key bearer is sent with the same key as apikey", () => {
  const bad = [];
  for (const p of tsFiles(FUNCS)) {
    const src = readFileSync(p, "utf8");
    for (const m of src.matchAll(/headers["']?\s*:\s*\{((?:[^{}]|\$\{[^}]*\})*)\}/g)) {
      const obj = m[1];
      const bearer = obj.match(/Authorization["']?\s*:\s*`Bearer \$\{([\w.]+)\}`/);
      const apikey = obj.match(/apikey["']?\s*:\s*([\w.]+)/);
      // A user JWT with the anon apikey is the normal pairing; only a service key must match itself.
      if (bearer && apikey && /service|secret/i.test(bearer[1]) && bearer[1] !== apikey[1]) {
        bad.push(`${relative(ROOT, p).replace(/\\/g, "/")}: Bearer ${bearer[1]} with apikey ${apikey[1]}`);
      }
    }
  }
  assert.deepEqual(bad, [], `the gateway answers 401 "Conflicting API keys": ${bad.join("; ")}`);
});
