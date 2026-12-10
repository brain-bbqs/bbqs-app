// Guard: bbqs-mcp's challenges always name scopes the authorization server issues.
//
// WHY. On 2026-12-10 the Claude chat connector could not reconnect. A curator tool called while
// signed out answered 401 with WWW-Authenticate scope="curator". claude.ai put it in the authorize
// request (scope=curator+offline_access), and Supabase Auth refused it before storing any request,
// so claude.ai showed "Couldn't connect". Dropping the scope was not enough: claude.ai kept sending
// the scope it had saved, so every challenge must name valid scopes to replace it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const src = readFileSync(join(ROOT, "supabase", "functions", "bbqs-mcp", "index.ts"), "utf8").replace(/\r\n/g, "\n");

// scopes_supported of https://vpexxhfpvghlejljwpvt.supabase.co/.well-known/oauth-authorization-server/auth/v1
const AS_SCOPES = new Set(["openid", "profile", "email", "phone", "offline_access"]);

const scopesConst = src.match(/const SCOPES\s*=\s*\[([^\]]*)\]/);

test("SCOPES lists only scopes the authorization server issues", () => {
  assert.ok(scopesConst, "bbqs-mcp must define const SCOPES = [...]");
  const scopes = [...scopesConst[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]);
  assert.ok(scopes.length > 0);
  const bad = scopes.filter((s) => !AS_SCOPES.has(s));
  assert.deepEqual(bad, [], `scopes Supabase Auth rejects: ${bad.join(", ")}`);
});

test("every challenge names SCOPES, so a scope a client saved earlier is replaced", () => {
  const fn = src.slice(src.indexOf("function challenge("), src.indexOf("\n}\n", src.indexOf("function challenge(")));
  assert.match(fn, /scope="\$\{SCOPES\.join\(" "\)\}"/, "challenge() must always include scope=\"<SCOPES>\"");
  const literal = [...src.matchAll(/challenge\(\{([^}]*)\}\)/g)].filter((m) => /scope:/.test(m[1])).map((m) => m[0]);
  assert.deepEqual(literal, [], `a call site overrides the scope: ${literal.join("; ")}`);
});

test("the protected-resource metadata advertises SCOPES", () => {
  assert.match(src, /scopes_supported:\s*SCOPES/, "scopes_supported must be SCOPES");
});
