// Guard: signing out of the website ends only this browser's session.
//
// WHY. supabase.auth.signOut() defaults to scope "global", which ends every session the account
// has, and an MCP client's OAuth connection is one of them. On 2026-12-09 a sign-out on
// brain-bbqs.org (to test as another account) silently disconnected every Claude connection to
// bbqs-mcp; the next tool call asked to authenticate again.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, dirname, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const files = (dir) =>
  readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? files(p) : /\.(tsx?|jsx?)$/.test(p) ? [p] : [];
  });

test("every auth.signOut call in the site is scoped to this browser", () => {
  const calls = files(join(ROOT, "src")).flatMap((p) =>
    [...readFileSync(p, "utf8").matchAll(/auth\.signOut\(([^)]*)\)/g)].map((m) => ({
      where: relative(ROOT, p).replace(/\\/g, "/"),
      args: m[1],
    })),
  );
  assert.ok(calls.length > 0, "no auth.signOut call found; the pattern changed");
  const global = calls.filter((c) => !/scope:\s*["']local["']/.test(c.args)).map((c) => c.where);
  assert.deepEqual(global, [], `a global sign-out also disconnects the account's MCP clients: ${global.join(", ")}`);
});
