// Guard: bbqs-mcp never asks a client for a scope the authorization server does not issue.
//
// WHY. On 2026-12-10 the Claude chat connector could not reconnect. A curator tool called while
// signed out answered 401 with WWW-Authenticate scope="curator"; current MCP clients put the
// challenged scope into the authorize request, and Supabase Auth refused it ("unsupported scope:
// curator") before storing any request, so claude.ai showed "Couldn't connect". Curator rights come
// from the account's role, never from a token scope, so the scope only ever broke the flow.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const src = readFileSync(join(ROOT, "supabase", "functions", "bbqs-mcp", "index.ts"), "utf8");

// scopes_supported of https://vpexxhfpvghlejljwpvt.supabase.co/.well-known/oauth-authorization-server/auth/v1
const AS_SCOPES = new Set(["openid", "profile", "email", "phone", "offline_access"]);

test("every scope a challenge names is one the authorization server issues", () => {
  const calls = [...src.matchAll(/challenge\(\{([^}]*)\}\)/g)].map((m) => m[1]);
  assert.ok(src.includes("function challenge("), "challenge() is gone; update this guard");
  const scopes = calls.flatMap((body) => [...body.matchAll(/scope:\s*"([^"]*)"/g)].flatMap((m) => m[1].split(/\s+/)));
  const bad = scopes.filter((s) => s && !AS_SCOPES.has(s));
  assert.deepEqual(bad, [], `challenged scopes Supabase Auth rejects: ${bad.join(", ")}`);
});

test("the protected-resource metadata advertises only scopes the authorization server issues", () => {
  const m = src.match(/scopes_supported:\s*\[([^\]]*)\]/);
  assert.ok(m, "scopes_supported not found in the protected-resource metadata");
  const bad = [...m[1].matchAll(/"([^"]+)"/g)].map((x) => x[1]).filter((s) => !AS_SCOPES.has(s));
  assert.deepEqual(bad, [], `advertised scopes Supabase Auth rejects: ${bad.join(", ")}`);
});
