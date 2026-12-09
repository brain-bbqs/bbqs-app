// Guard: the progress report counts only work closed as completed.
//
// WHY. The /progress page and the weekly digest called any closed milestone "Done", and took work
// bars from GitHub's subIssuesSummary, which counts "not planned" and duplicate closures as
// complete. Closing issues without doing them therefore moved the numbers. build-progress.mjs now
// reads each issue's stateReason; this keeps the shortcut from coming back.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const SRC = readFileSync(fileURLToPath(new URL("../../scripts/progress/build-progress.mjs", import.meta.url)), "utf8");

test("progress is counted from close reasons, not GitHub's sub-issue summary", () => {
  assert.doesNotMatch(SRC, /subIssuesSummary/, "subIssuesSummary counts not-planned and duplicate closures as done");
  assert.match(SRC, /stateReason === "COMPLETED"/, "done must mean closed as completed");
  assert.doesNotMatch(SRC, /if \(c\.state === "CLOSED"\) return "Done"/, "a closed milestone is not done unless completed");
});
