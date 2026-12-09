// The consent page once showed Supabase's bare "authorization not found" for a request that had
// already succeeded; the person read it as a failed connection.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { explainConsentError } from "../../src/lib/oauthConsentError.ts";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const page = readFileSync(`${ROOT}src/pages/OAuthConsent.tsx`, "utf8");

test("expired, used and already-decided requests all read as no longer active", () => {
  for (const e of [
    { code: "oauth_authorization_not_found", status: 404, message: "authorization not found" },
    { status: 400, message: "authorization request cannot be processed" },
    { status: 400, message: "authorization request is no longer pending" },
  ]) {
    const p = explainConsentError(e);
    assert.match(p.title, /no longer active/, e.message);
    assert.match(p.body, /connect to BBQS again/);
  }
});

test("other failures keep the generic title", () => {
  assert.doesNotMatch(explainConsentError(new Error("network down")).title, /no longer active/);
});

test("the page routes both the details fetch and approve/deny through the explainer", () => {
  assert.ok((page.match(/explainConsentError\(/g) || []).length >= 2,
    "OAuthConsent.tsx must explain errors from getAuthorizationDetails and from decide()");
  assert.doesNotMatch(page, /toast\.error\(e instanceof Error/,
    "approve/deny failures must show the explained card, not a raw toast");
});
