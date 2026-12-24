// Guard: the gaps the 2026-12-24 access review found around BBQS-MCP stay closed.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");
const MCP = read("supabase/functions/bbqs-mcp/index.ts");
const CONSENT = read("src/pages/OAuthConsent.tsx");
const { readPath } = await import("../../supabase/functions/_shared/read-path.ts");
const { identifyOAuthClient } = await import("../../src/lib/oauthClient.ts");

const setOf = (name) => {
  const body = MCP.match(new RegExp(`const ${name} = new Set\\(\\[([\\s\\S]*?)\\]\\)`))[1];
  return [...body.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]);
};

test("kg_query reads one table and cannot climb out of /rest/v1/", () => {
  assert.equal(readPath("/grants?select=id&limit=5"), "grants?select=id&limit=5");
  assert.equal(readPath("investigators_public"), "investigators_public");
  assert.equal(readPath("projects?website=eq.https://a.org/../b"), "projects?website=eq.https://a.org/../b");
  for (const p of [
    "../../functions/v1/nih-grants?action=refresh", "%2e%2e/%2e%2e/functions/v1/x", "..%2f..%2fauth/v1/admin",
    "grants/../../../functions/v1/x", "rpc/onboard_member", "RPC/x", "/rpc/x?a=1", ".", "..", "", "https://evil.com/",
    "grants\\..\\..", "grants#x", undefined,
  ]) assert.throws(() => readPath(p), /reads one table/, String(p));
  assert.match(MCP, /T\("kg_query"[\s\S]{0,700}?restC\(readPath\(a\.path\)\)/);
});

test("every tool is in exactly one tier, and an unlisted one needs a curator", () => {
  const tiers = ["PUBLIC_TOOLS", "MEMBER_TOOLS", "CURATOR_TOOLS"].flatMap(setOf);
  const tools = [...MCP.matchAll(/^\s*T\("([a-z_]+)"/gm)].map((m) => m[1]);
  assert.ok(tools.length >= 35);
  assert.deepEqual([...tools].sort(), [...tiers].sort());
  assert.match(MCP, /PUBLIC_TOOLS\.has\(n\) \? "public" : MEMBER_TOOLS\.has\(n\) \? "member" : "curator"/);
  assert.match(MCP, /const t = tierOf\(name\);\n\s*if \(t === "curator"\) return "curator";/);
});

test("ask_bbqs checks length and rate before it spends anything", () => {
  assert.match(MCP, /T\("ask_bbqs"[\s\S]{0,500}?checkAsk\(a\.question, caller\?\.id \?\? meta\.ip\);\n\s*const \{ answer, sources \} = await askKG/);
  assert.match(MCP, /question\.length > ASK_MAX_CHARS/);
  assert.match(MCP, /ASK_PER_CALLER\)\.allowed \|\| !checkRateLimit\("ask_bbqs", ASK_TOTAL\)\.allowed/);
});

test("an app is identified by where the approval goes, never by the name it chose", () => {
  for (const u of ["https://claude.ai/api/mcp/auth_callback", "https://claude.com/x", "claude://claude.ai/mcp-auth-callback/sdk"])
    assert.deepEqual([identifyOAuthClient(u).known, identifyOAuthClient(u).name], [true, "Claude"], u);
  for (const u of ["http://localhost:3118/callback", "http://127.0.0.1:9/cb", "http://[::1]:9/cb"])
    assert.equal(identifyOAuthClient(u).known, true, u);
  for (const u of [
    "https://claude.ai.evil.com/cb", "https://claude.ai@evil.com/cb", "https://evil.com/claude.ai", "http://claude.ai/cb",
    "https://claude.ai:8443/cb", "http://localhost.evil.com/", "https://localhost/", "cursor://x/y", "not a url", "",
  ]) assert.equal(identifyOAuthClient(u).known, false, u);
  assert.match(CONSENT, /disabled=\{busy \|\| \(!app\.known && !trusted\)\}/);
  assert.match(CONSENT, /\{!app\.known && \(\s*<div role="alert"/);
  assert.doesNotMatch(CONSENT, /Claude can now act|Return to Claude/);
});
