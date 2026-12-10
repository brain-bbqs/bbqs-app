// Guard: a function another function calls with the service key must not have the gateway verify a JWT.
//
// WHY. On 2026-12-10 a PI's "Send invite" failed every time. pi-team calls send-welcome-email with
// the injected SUPABASE_SERVICE_ROLE_KEY, which on this project is an sb_secret_ key, not a JWT, and
// send-welcome-email was deployed with verify_jwt on, so the gateway refused the call before the
// function's own check ran. sync-member-groups, called the same way in the same request, worked: it
// has verify_jwt off. Every welcome email before then had been sent with a curator's JWT.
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

const calledWithServiceKey = new Map();
for (const p of tsFiles(FUNCS)) {
  const src = readFileSync(p, "utf8");
  if (!/SUPABASE_SERVICE_ROLE_KEY/.test(src)) continue;
  const caller = relative(FUNCS, p).replace(/\\/g, "/");
  const names = [
    ...[...src.matchAll(/functions\/v1\/([a-z0-9-]+)/g)].map((m) => m[1]),
    ...[...src.matchAll(/asService\(\s*["']([a-z0-9-]+)["']/g)].map((m) => m[1]),
  ];
  for (const n of names.filter((n) => !caller.startsWith(`${n}/`)))
    calledWithServiceKey.set(n, [...(calledWithServiceKey.get(n) ?? []), caller]);
}

const config = readFileSync(join(ROOT, "supabase", "config.toml"), "utf8").replace(/\r\n/g, "\n");
const verifyJwtOff = new Set(
  [...config.matchAll(/^\[functions\.([a-z0-9-]+)\]\n(?:[^\[\n].*\n)*?verify_jwt\s*=\s*false/gm)].map((m) => m[1]),
);

test("the guard sees pi-team's service-key calls", () => {
  assert.ok(calledWithServiceKey.has("send-welcome-email"), "pi-team's asService(...) calls are no longer detected");
  assert.ok(calledWithServiceKey.has("sync-member-groups"));
});

test("every function called with the service key has verify_jwt = false in config.toml", () => {
  const gated = [...calledWithServiceKey]
    .filter(([fn]) => !verifyJwtOff.has(fn))
    .map(([fn, callers]) => `${fn} (called by ${[...new Set(callers)].join(", ")})`);
  assert.deepEqual(gated, [], `the gateway refuses an sb_secret_ key for: ${gated.join("; ")}`);
});

test("send-welcome-email marks the step with the caller's key, not the anon key, when that key is sb_", () => {
  const src = readFileSync(join(FUNCS, "send-welcome-email", "index.ts"), "utf8");
  const mark = src.slice(src.indexOf("mark_welcome_email_sent"));
  assert.match(mark.slice(0, 900), /startsWith\(\s*["']sb_["']\s*\)/, "an sb_secret_ bearer needs the same key as apikey");
});
