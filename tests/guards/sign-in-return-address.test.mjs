// Guard: globus-auth sends the login token only to our own sites.
//
// WHY. The callback took the return address from the unsigned `state` value and sent the one-time
// login token there unchecked, so a crafted Globus link could sign an attacker in as whoever
// clicked it. The check ran only when a sign-in started, matched by prefix, and accepted any
// *.lovable.app or *.workers.dev site.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const SRC = readFileSync(ROOT + "supabase/functions/globus-auth/index.ts", "utf8").replace(/\r\n/g, "\n");
const { isAllowedReturn } = await import("../../supabase/functions/_shared/sign-in-return.ts");

test("our own sites and local development are allowed", () => {
  for (const u of [
    "https://brain-bbqs.org/auth", "https://www.brain-bbqs.org/auth", "https://brain-bbqs.github.io/auth",
    "https://agent.brain-bbqs.org/auth", "https://bbqs-app.lovable.app/auth", "http://localhost:8080/auth",
  ]) assert.equal(isAllowedReturn(u), true, u);
});

test("look-alikes, shared hosts and non-addresses are refused", () => {
  for (const u of [
    "https://example.com", "https://brain-bbqs.org.evil.com/auth", "https://brain-bbqs.org@evil.com/auth",
    "https://evil.com/https://brain-bbqs.org", "http://brain-bbqs.org/auth", "https://brain-bbqs.org:8443/auth",
    "http://localhost:1@evil.com/", "http://localhost.evil.com/", "https://evil.workers.dev/",
    "https://evil.lovable.app/auth", "javascript:alert(1)", "//evil.com", "", null, undefined, {}, ["https://brain-bbqs.org"],
  ]) assert.equal(isAllowedReturn(u), false, String(u));
});

test("every address taken from state or the request is checked before it is used", () => {
  const before = (use, check) => {
    const at = SRC.indexOf(use);
    assert.ok(at > 0, `not found: ${use}`);
    const c = SRC.lastIndexOf(check, at);
    assert.ok(c > 0 && at - c < 12000, `${use} is reached without ${check}`);
    assert.match(SRC.slice(c), /^[^\n]*\{\n\s*return new Response\(/);
  };
  before("new URL(stateData.redirect_uri)", "if (!isAllowedReturn(stateData.redirect_uri))");
  before("const errorRedirectAndNotify", "if (!isAllowedReturn(frontendRedirect))");
  before("new URL(frontendRedirect)", "if (!isAllowedReturn(frontendRedirect))");
  before("btoa(JSON.stringify({ redirect_uri }))", "if (!isAllowedReturn(redirect_uri))");
  assert.doesNotMatch(SRC, /workers|startsWith\(o\)/);
});
