// Guard: the sandbox's copy of the production schema keeps the table grants, and the clone checks
// that anon can read through PostgREST before it reports success.
//
// The Sandbox QA workflow (sandbox-qa.yml) clones the production schema into the sandbox with
// .github/scripts/clone-prod-schema-to-sandbox.sh. A pg_dump with --no-privileges or --no-acl
// drops the grants, and with them the anon and authenticated roles' access through PostgREST: the
// sandbox then looks empty to the app, and every check run against it tests nothing.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

// Normalize CRLF → LF: the script is stored LF in git (CI checks it out LF), but Windows working
// trees get CRLF via core.autocrlf, which would put a \r between a line-continuation `\` and the
// newline and break the `\\\n` match below. The invariant is about pg_dump flags, not line endings.
const cloneScript = readFileSync(
  new URL("../../.github/scripts/clone-prod-schema-to-sandbox.sh", import.meta.url),
  "utf8",
).replace(/\r\n/g, "\n");

test("sandbox schema clone preserves production table grants", () => {
  const schemaDump = cloneScript.match(
    /pg_dump "\$PROD_URL" \\\n([\s\S]*?)--file "\$DUMP_DIR\/prod-schema\.sql"/,
  );

  assert.ok(schemaDump, "could not locate the production schema pg_dump command");
  assert.doesNotMatch(
    schemaDump[0],
    /--no-privileges|--no-acl/,
    "stripping ACLs removes anon/authenticated PostgREST access in the sandbox",
  );
  assert.match(
    cloneScript,
    /has_table_privilege\('anon',\s*'public\.grants',\s*'SELECT'\)/,
    "clone must verify anonymous PostgREST access before reporting success",
  );
});