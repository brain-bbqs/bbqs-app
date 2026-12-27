// Guard: the rule that decides whether a change is tracked by an issue (scripts/tracking/).
//
// WHY. Every non-trivial change must trace to an issue so the project board, and the progress page
// built from it, see all the work. The rule must not be fooled in either direction: a KG invariant
// mentioned as "#7" is not an issue reference, and a 400 KB regenerated Inspector page is not 400 KB
// of work.
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { referencesIssue, markedTrivial, size, isTiny, issueRefs, nextStatus, pushRange } from "../../scripts/tracking/tracking.mjs";

const HERE = "brain-bbqs/bbqs-app";

test("a keyword plus an issue number is a reference", () => {
  for (const msg of ["Refs #421", "Closes #12", "fixes #3", "Part of #386", "Tracks brain-bbqs/bbqs-app#386",
                     "see https://github.com/brain-bbqs/bbqs-app/issues/440", "Fixes brain-bbqs/bbqs-agent#9"]) {
    assert.equal(referencesIssue(msg), true, msg);
  }
});

test("a bare #N (a KG invariant, a PR mention) is not a reference", () => {
  for (const msg of ["#7 8->6", "invariants #1/#3/#6/#10/#20 in SHACL", "restore #19 guard", "", null]) {
    assert.equal(referencesIssue(msg), false, String(msg));
  }
});

test("[trivial] marks a change trivial", () => {
  assert.equal(markedTrivial("docs: fix typo [trivial]"), true);
  assert.equal(markedTrivial("docs: fix typo"), false);
});

test("size leaves out generated files, so a rebuild is tiny and real work is not", () => {
  const rebuild = "9000\t9000\tkg/browser/index.html\n4000\t4000\tkg/export/quality.json";
  assert.equal(isTiny(size(rebuild)), true);
  const work = "120\t4\tkg/quality.py\n30\t0\tkg/README.md";
  assert.deepEqual(size(work), { lines: 154, files: 2 });
  assert.equal(isTiny(size(work)), false);
  assert.equal(isTiny(size("3\t1\tREADME.md")), true);
});

// The board half: which issues a change moves on the project board. Stricter than the `tracked`
// check, because a wrong match moves someone else's issue: "see #5" and "guard for #19" name no work.
test("issueRefs finds every issue a change names, and whether it closes it", () => {
  const refs = text => issueRefs(text, HERE).map(r => `${r.repo}#${r.number}${r.closes ? " closes" : ""}`);
  assert.deepEqual(refs("feat: x\n\nRefs #421"), ["brain-bbqs/bbqs-app#421"]);
  assert.deepEqual(refs("Closes #12, #13 and #14"), ["brain-bbqs/bbqs-app#12 closes", "brain-bbqs/bbqs-app#13 closes", "brain-bbqs/bbqs-app#14 closes"]);
  assert.deepEqual(refs("Fixes brain-bbqs/bbqs-agent#9"), ["brain-bbqs/bbqs-agent#9 closes"]);
  assert.deepEqual(refs("Part of #386; tracked by https://github.com/brain-bbqs/bbqs-app/issues/440"),
                   ["brain-bbqs/bbqs-app#386", "brain-bbqs/bbqs-app#440"]);
  assert.deepEqual(refs("Refs #421\nCloses #421"), ["brain-bbqs/bbqs-app#421 closes"]);
});

test("issueRefs ignores what isn't a work reference", () => {
  for (const msg of ["#7 8->6", "restore #19 guard", "see #5", "the guard for #19", "Merge pull request #472 from x/y", "", null]) {
    assert.deepEqual(issueRefs(msg, HERE), [], String(msg));
  }
});

test("nextStatus only moves an issue forward, never back out of Done", () => {
  for (const s of [null, undefined, "", "Todo", "Backlog"]) assert.equal(nextStatus(s), "In progress", String(s));
  for (const s of ["In progress", "Done"]) assert.equal(nextStatus(s), null, s);
});

// The push half: which commits a push brought in. A force-push leaves BEFORE pointing at a commit no
// branch holds, so the checkout never fetched it; BEFORE..AFTER would crash the `untracked-pushes` job.
test("pushRange counts from BEFORE only when the checkout holds it", () => {
  const heads = ["origin/dev", "origin/main", "origin/kg/reexport"];
  assert.deepEqual(pushRange("a1", "b2", heads, () => true), ["a1..b2"]);
  assert.deepEqual(pushRange("0".repeat(40), "b2", heads, () => true), ["b2", "--not", "origin/dev", "origin/main"]);
  assert.deepEqual(pushRange("a1", "b2", heads, () => false), ["b2", "--not", "origin/dev", "origin/main"]);
});

test("a force-push that drops the old tip (the weekly kg/reexport) does not crash push mode", () => {
  const CHECK = fileURLToPath(new URL("../../scripts/tracking/check-tracked.mjs", import.meta.url));
  const dir = mkdtempSync(join(tmpdir(), "tracked-force-"));
  const g = (cwd, ...a) => execFileSync("git", ["-c", "user.name=bot", "-c", "user.email=bot@example.org",
    "-c", "init.defaultBranch=dev", "-c", "commit.gpgsign=false", ...a], { cwd, encoding: "utf8", stdio: "pipe" }).trim();
  try {
    const origin = join(dir, "origin.git"), work = join(dir, "work"), ci = join(dir, "ci");
    g(dir, "init", "-q", "--bare", origin);
    g(dir, "clone", "-q", origin, work);
    const commit = (file, msg) => { writeFileSync(join(work, file), `${msg}\n`); g(work, "add", file); g(work, "commit", "-q", "-m", msg); };
    commit("a.txt", "start Refs #1");
    g(work, "push", "-q", "origin", "HEAD:dev");
    g(work, "switch", "-q", "-C", "kg/reexport");
    commit("export.ttl", "kg: re-export (week 1) Refs #583");
    g(work, "push", "-q", "origin", "kg/reexport");
    const before = g(work, "rev-parse", "HEAD");
    g(work, "switch", "-q", "dev");
    commit("b.txt", "dev moves on Refs #2");
    g(work, "push", "-q", "origin", "dev");
    g(work, "switch", "-q", "-C", "kg/reexport");          // rebuilt from dev, as the workflow does
    commit("export.ttl", "kg: re-export (week 2) Refs #583");
    g(work, "push", "-q", "--force", "origin", "kg/reexport");
    const after = g(work, "rev-parse", "HEAD");
    g(dir, "clone", "-q", "--no-local", origin, ci);         // heads only, like actions/checkout fetch-depth 0
    assert.equal(spawnSync("git", ["cat-file", "-e", `${before}^{commit}`], { cwd: ci }).status === 0, false,
      "fixture: the old tip should be unreachable in a fresh clone");
    const r = spawnSync(process.execPath, [CHECK, "push"], { cwd: ci, encoding: "utf8",
      env: { ...process.env, BEFORE: before, AFTER: after, BRANCH: "kg/reexport", DRY_RUN: "1", GITHUB_TOKEN: "" } });
    assert.equal(r.status, 0, `check-tracked push crashed on a force-push:\n${r.stdout}${r.stderr}`);
    assert.match(r.stdout, /every non-trivial commit is tracked/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
