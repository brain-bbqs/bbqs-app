// Guard: the issue handler works from dev, and a failed run says so on the issue.
//
// WHY. On 2026-12-21 three site requests failed on a revoked token and nothing was posted, so it looked
// as if Claude had ignored them. The re-run that proved the new token then redid #608 as #610: it had
// checked out main, where #608 had not landed.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const yml = readFileSync(ROOT + ".github/workflows/claude-issue-handler.yml", "utf8").replace(/\r\n/g, "\n");
const step = (name) => yml.split(/\n {6}- name: /).find((s) => s.startsWith(name));

test("the handler checks out dev", () => {
  const checkout = step("Checkout repo");
  assert.ok(checkout, "no 'Checkout repo' step");
  assert.match(checkout, /^ {10}ref: dev$/m, "an issue event checks out main unless ref says otherwise");
});

const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
async function runFailure(existing) {
  const s = step("Say that the run failed");
  assert.ok(s, "no step reports a failed run");
  assert.match(s, /^ {8}if: failure\(\)/m, "the step must run only when the job failed");
  const lines = s.split("\n");
  const at = lines.findIndex((l) => /^\s+script: \|\s*$/.test(l));
  const script = lines.slice(at + 1).filter((l) => !l || l.startsWith(" ".repeat(12))).map((l) => l.slice(12)).join("\n");
  const calls = [];
  const github = {
    paginate: async () => existing,
    rest: { issues: {
      listComments: () => {},
      createComment: async (c) => calls.push({ kind: "create", ...c }),
      updateComment: async (c) => calls.push({ kind: "update", ...c }),
    } },
  };
  const context = { repo: { owner: "o", repo: "r" }, serverUrl: "https://github.com", runId: 7, payload: { issue: { number: 5 } } };
  await new AsyncFunction("github", "context", script)(github, context);
  assert.equal(calls.length, 1);
  return calls[0];
}

test("a failed run comments once, with its log, and later failures update that comment", async () => {
  const first = await runFailure([{ id: 1, user: { type: "User" }, body: "<!-- claude-run-failed --> quoted by a person" }]);
  assert.equal(first.kind, "create");
  assert.equal(first.issue_number, 5);
  assert.match(first.body, /https:\/\/github\.com\/o\/r\/actions\/runs\/7/);
  assert.doesNotMatch(first.body, /(^|[^`])@claude/, "a bare @claude would notify that account");
  const again = await runFailure([{ id: 9, user: { type: "Bot" }, body: first.body }]);
  assert.deepEqual([again.kind, again.comment_id], ["update", 9]);
});
