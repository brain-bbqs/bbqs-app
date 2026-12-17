// Guard: the weekly KG re-export workflow reads with the public key only, never builds a page with
// the internal records or raises the baseline, writes nothing but the kg/reexport branch and its PR,
// keeps its token away from every step that does not need it, and measures before it exports.
//
// WHY (#583). .github/workflows/kg-reexport.yml runs unattended every week with a token that can
// push and open PRs. What it commits is the export, its round-trip and quality JSON, and the
// committed Inspector page, and the page embeds every fact it is given: one non-empty SUPABASE_KEY
// would commit what only a stronger key can read, and one meeting-records flag would commit the
// working-group notes. The baseline (kg/quality_baseline.json) is how the `kg` gate catches data
// drift, so a bot that raised it would silence the very signal the PR exists to carry. The token
// can push anywhere the bot may, so the only ref it writes is the fixed kg/reexport, and only the
// push step and the PR's API calls hold it: not pip, not the kg/*.py steps, not .git/config. And the
// Sync figure has to measure the export dev already had: measured after the overwrite, a fresh
// export is trivially in sync and the PR would always report nothing behind.
//
// The first version matched one regex per rule and missed a job-level `permissions:`, a
// `git -c ... push`, and `gh api` writes to refs or merges. So the workflow is parsed (a strict YAML
// subset: anything outside it fails the guard rather than slipping past), every run block is read
// line by line, and the last test replays each of those mutations and requires that a check fails.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
// KG_REEXPORT_WORKFLOW lets the RED proof point this guard at a broken copy.
const FILE = process.env.KG_REEXPORT_WORKFLOW || ROOT + ".github/workflows/kg-reexport.yml";
const SRC = readFileSync(FILE, "utf8").replace(/\r\n/g, "\n");

const TOKEN = "${{ secrets.KG_REEXPORT_TOKEN }}";
const PUSH = 'git push --force "https://x-access-token:${T}@github.com/${GITHUB_REPOSITORY}.git" kg/reexport';
const SWITCH = 'git switch -C "$BRANCH" "$DEV_SHA"';
// Every GitHub API call the workflow may make: find its PR, comment on it, edit or close it, open
// it, label it. Nothing that writes a ref, merges, or touches contents, branches or settings.
const API = new Set([
  'GET "repos/$GITHUB_REPOSITORY/pulls?head=$owner:$BRANCH&state=open"',
  'POST "repos/$GITHUB_REPOSITORY/issues/$PR/comments"',
  'PATCH "repos/$GITHUB_REPOSITORY/pulls/$PR"',
  'POST "repos/$GITHUB_REPOSITORY/pulls"',
  'POST "repos/$GITHUB_REPOSITORY/issues/$PR/labels"',
]);
const ACTIONS = new Set(["actions/checkout@v4", "actions/setup-python@v5"]);

// ---- a strict YAML subset: block mappings and sequences, plain and quoted scalars, | and > ----
function parseYaml(text) {
  const lines = text.split("\n");
  let i = 0;
  const fail = (why) => { throw new Error(`YAML line ${i + 1}: ${why} (outside the subset this guard reads)`); };
  const blank = (l) => /^\s*(#.*)?$/.test(l);
  const indent = (l) => l.match(/^ */)[0].length;
  const next = () => { while (i < lines.length && blank(lines[i])) i++; return i < lines.length ? lines[i] : null; };
  lines.forEach((l, k) => { if (/^ *\t/.test(l)) { i = k; fail("tab indentation"); } });
  if (lines.some((l) => /^(---|\.\.\.)\s*$/.test(l))) fail("multiple documents");

  function scalar(raw) {
    const s = raw.trim();
    if (s.startsWith('"')) {
      const m = s.match(/^"((?:[^"\\]|\\.)*)"\s*(#.*)?$/);
      if (!m) fail(`bad double-quoted scalar ${s}`);
      return JSON.parse(`"${m[1]}"`);
    }
    if (s.startsWith("'")) {
      const m = s.match(/^'((?:[^']|'')*)'\s*(#.*)?$/);
      if (!m) fail(`bad single-quoted scalar ${s}`);
      return m[1].replace(/''/g, "'");
    }
    const v = s.replace(/(^|\s)#.*$/, "").trim();
    if (/^[[{&*!|>%@`]/.test(v) || v.startsWith("<<")) fail(`unsupported value ${v}`);
    if (/:(\s|$)/.test(v)) fail(`": " inside a plain value ${v}`);
    return v;
  }
  function block(parent) {
    const out = [];
    let cut = null;
    // Only an empty line continues a block at any indent; a comment line at the key's indent ends it.
    const empty = (l) => /^\s*$/.test(l);
    while (i < lines.length && (empty(lines[i]) || indent(lines[i]) > parent)) {
      if (!empty(lines[i]) && cut === null) cut = indent(lines[i]);
      out.push(lines[i]);
      i++;
    }
    while (out.length && /^\s*$/.test(out[out.length - 1])) out.pop();
    return out.map((l) => l.slice(Math.min(cut ?? 0, indent(l)))).join("\n");
  }
  function value(rest, keyIndent) {
    const v = rest.replace(/(^|\s)#.*$/, "").trim();
    if (/^[|>][-+]?$/.test(v)) return block(keyIndent);
    if (v !== "") return scalar(rest);
    const l = next();
    if (l === null) return null;
    const n = indent(l);
    if (n > keyIndent) return node(n);
    if (n === keyIndent && /^ *-(\s|$)/.test(l)) return sequence(n);
    return null;
  }
  function node(n) {
    const l = next();
    return /^ *-(\s|$)/.test(l) ? sequence(n) : mapping(n);
  }
  function mapping(n) {
    const out = {};
    for (let l = next(); l !== null && indent(l) === n && !/^ *-(\s|$)/.test(l); l = next()) {
      const m = l.slice(n).match(/^([A-Za-z0-9_][A-Za-z0-9_.\/-]*|"[^"]*"):(\s+(.*))?$/);
      if (!m) fail(`not a "key: value" line: ${l.trim()}`);
      const key = m[1].replace(/^"|"$/g, "");
      if (Object.hasOwn(out, key)) fail(`duplicate key ${key}`);
      i++;
      out[key] = value(m[3] ?? "", n);
    }
    const l = next();
    if (l !== null && indent(l) > n) fail("unexpected indentation");
    return out;
  }
  function sequence(n) {
    const out = [];
    for (let l = next(); l !== null && indent(l) === n && /^ *-(\s|$)/.test(l); l = next()) {
      const rest = l.slice(n + 1);
      if (rest.trim() === "" || /^\s*#/.test(rest)) { i++; out.push(value("", n)); continue; }
      const col = n + 1 + rest.match(/^ */)[0].length;
      if (/^\s*([A-Za-z0-9_][A-Za-z0-9_.\/-]*|"[^"]*"):(\s|$)/.test(rest)) {
        lines[i] = " ".repeat(col) + rest.trimStart();       // "- key: v" opens a mapping at that column
        out.push(mapping(col));
      } else { i++; out.push(scalar(rest)); }
    }
    return out;
  }
  const doc = node(0);
  if (next() !== null) fail("trailing content");
  return doc;
}

// ---- the parts the checks read ----
const wf = (src) => parseYaml(src);
const jobsOf = (w) => Object.entries(w.jobs || {});
const stepsOf = (w) => jobsOf(w).flatMap(([job, j]) => (j.steps || []).map((s, k) => ({ job, k, ...s })));
const label = (s) => `${s.job} step ${s.k + 1} (${s.name || s.uses || "unnamed"})`;
// A run block as logical lines: continuations joined, blank and comment lines dropped.
const lines = (run) => String(run || "").replace(/\\\n\s*/g, " ").split("\n").map((l) => l.trim()).filter((l) => l && !l.startsWith("#"));
const runLines = (w) => stepsOf(w).flatMap((s) => lines(s.run).map((line) => ({ step: s, line })));
const holdsToken = (s) => Object.values(s.env || {}).some((v) => String(v).includes("secrets."));

function walk(node, path, cb) {
  cb(node, path);
  if (node && typeof node === "object") for (const [k, v] of Object.entries(node)) walk(v, [...path, k], cb);
}

// Shell words of one `gh api` call: quotes kept as written, up to the first pipe, redirect or `)`.
function words(s) {
  const out = [];
  const re = /\s*("(?:[^"\\]|\\.)*"|'[^']*'|\|\||&&|[|;)>]|[^\s|;)>"']+(?:"(?:[^"\\]|\\.)*"[^\s|;)>"']*)*)/y;
  for (let m; (m = re.exec(s)) && !/^(\|\||&&|[|;)>])$/.test(m[1]);) out.push(m[1]);
  return out;
}
function apiCall(rest) {
  const w = words(rest);
  const takesArg = new Set(["-X", "--method", "-f", "-F", "--field", "--raw-field", "--jq", "-q", "-H", "--header",
    "--input", "-t", "--template", "--hostname", "--cache", "-p", "--preview"]);
  let method = null, path = null, fields = false;
  for (let k = 0; k < w.length; k++) {
    const a = w[k];
    if (a === "-X" || a === "--method") method = w[++k];
    else if (/^--method=/.test(a)) method = a.slice(9);
    else if (/^-X./.test(a)) method = a.slice(2);
    else if (takesArg.has(a)) { if (/^(-f|-F|--field|--raw-field|--input)$/.test(a)) fields = true; k++; }
    else if (a.startsWith("-")) { if (/^(-f|-F|--field|--raw-field|--input)=?/.test(a)) fields = true; }
    else if (path === null) path = a;
  }
  return `${(method || (fields ? "POST" : "GET")).toUpperCase()} ${path}`;
}

// ---- the checks; each throws (assert) on a violation ----
const CHECKS = {
  publicKey(src) {
    const code = src.split("\n").filter((l) => !/^\s*#/.test(l)).join("\n");
    const sets = [...code.matchAll(/\bSUPABASE_KEY\b\s*[:=]\s*([^\n]*)/g)].map((m) => m[1].replace(/\s+#.*$/, "").trim());
    assert.ok(sets.length >= 1, "the job must pin SUPABASE_KEY to \"\" (publish.yml does): an inherited key would be used");
    for (const v of sets) assert.match(v, /^(""|'')$/, `SUPABASE_KEY is set to ${v}: public-key reads only`);
    assert.doesNotMatch(code, /secrets\.SUPABASE|SERVICE_ROLE/i, "the workflow reaches for a stronger Supabase key");
  },

  internalAndBaseline(src) {
    // The whole file, comments included, as inspector-internal-data does: a flag in a comment is one edit from running.
    assert.doesNotMatch(src, /--internal\b/, "kg-reexport.yml passes the meeting-records flag to kg/quality.py");
    assert.doesNotMatch(src, /--update-baseline\b/, "kg-reexport.yml raises kg/quality_baseline.json; that stays a human change");
    const code = src.split("\n").filter((l) => !/^\s*#/.test(l)).join("\n");
    assert.doesNotMatch(code, /quality_baseline\.json/, "kg-reexport.yml touches kg/quality_baseline.json");
  },

  permissions(src) {
    const w = wf(src);
    assert.deepEqual(w.permissions, { contents: "read" },
      "GITHUB_TOKEN gets contents: read only; every write goes through KG_REEXPORT_TOKEN");
    for (const [job, j] of jobsOf(w)) {
      // A job-level block replaces the top-level one for that job, write-all included.
      assert.equal(j.permissions, undefined, `job ${job} sets its own permissions: ${JSON.stringify(j.permissions)}`);
      assert.equal(j.uses, undefined, `job ${job} calls a reusable workflow, which this guard cannot read`);
      assert.equal(j.secrets, undefined, `job ${job} passes secrets on`);
    }
  },

  pushesOnlyKgReexport(src) {
    const w = wf(src);
    for (const [job, j] of jobsOf(w)) {
      if (j.env && "BRANCH" in j.env) assert.equal(j.env.BRANCH, "kg/reexport", `job ${job}: BRANCH must be kg/reexport`);
    }
    const all = runLines(w);
    // Every line that so much as says "push" (git push, git -c x push, git -C . push, an alias, a
    // push.* setting) must be the one pinned push: one ref, kg/reexport, by name.
    const pushes = all.filter(({ line }) => /\bpush\b/i.test(line));
    assert.equal(pushes.length, 1, `expected exactly one push, found: ${pushes.map((p) => p.line).join(" | ") || "none"}`);
    for (const { step, line } of pushes) assert.equal(line, PUSH, `unexpected push in ${label(step)}: ${line}`);
    for (const { step, line } of all) {
      assert.doesNotMatch(line, /\b(send-pack|receive-pack|update-ref|http-push)\b|\bgit\s+(\S+\s+)*remote\b/,
        `${label(step)} reaches a ref another way: ${line}`);
      if (/\bgit\b.*\bconfig\b/.test(line)) {
        assert.match(line, /^git config user\.(name|email) "[^"]+"$/, `${label(step)} changes git config beyond the committer: ${line}`);
      }
      if (/\bgit\b.*\b(switch|checkout)\b/.test(line)) assert.equal(line, SWITCH, `${label(step)} switches branches another way: ${line}`);
    }
    assert.equal(all.filter(({ line }) => line === SWITCH).length, 1, `the bot branch is built once, by ${SWITCH}`);
  },

  apiCalls(src) {
    for (const { step, line } of runLines(wf(src))) {
      assert.doesNotMatch(line, /\b(curl|wget)\b|api\.github\.com|\bhub\b/, `${label(step)} reaches the API outside gh api: ${line}`);
      for (const m of line.matchAll(/(?<![\w-])gh\s+(\S+)/g)) {
        assert.equal(m[1], "api", `${label(step)} runs gh ${m[1]}: only gh api calls on the allow-list may run`);
      }
      // Every call on the line, each parsed up to its own separator: a second call chained with &&,
      // ||, ; or | is checked too.
      for (const m of line.matchAll(/(?<![\w-])gh\s+api\b/g)) {
        const call = apiCall(line.slice(m.index + m[0].length));
        assert.ok(API.has(call), `${label(step)} makes an API call off the allow-list: ${call}`);
      }
    }
  },

  tokenReach(src) {
    const w = wf(src);
    const steps = stepsOf(w);
    walk(w, [], (v, path) => {
      if (typeof v !== "string" || !/\bsecrets\b/.test(v)) return;
      const [top, job, steps_, k, env] = path;
      const ok = top === "jobs" && steps_ === "steps" && env === "env" && path.length === 6;
      assert.ok(ok, `a secret is read at ${path.join(".")}: secrets go only in a step's env`);
      assert.equal(v, TOKEN, `${path.join(".")} reads ${v}`);
      assert.equal(w.jobs[job].steps[k].uses, undefined, `${path.join(".")} hands the token to an action`);
    });
    for (const s of steps) {
      if (s.uses) assert.ok(ACTIONS.has(s.uses), `${label(s)} uses ${s.uses}: only ${[...ACTIONS].join(", ")}`);
      if (holdsToken(s)) {
        assert.doesNotMatch(String(s.run), /\b(python3?|pip3?|node|npm|npx|make|bash|sh|source)\b|(^|\s)\.\//m,
          `${label(s)} holds the token and runs code from the checkout`);
      }
    }
    const co = steps.filter((s) => /^actions\/checkout@/.test(s.uses || ""));
    assert.equal(co.length, 1, "one checkout");
    const withs = co[0].with || {};
    assert.equal(withs.ref, "dev", "the checkout is dev");
    assert.equal(withs["persist-credentials"], "false",
      "persist-credentials: false, or the checkout leaves a credential in .git/config for pip and every kg/*.py step");
    assert.equal(withs.token, undefined, "the checkout reads with GITHUB_TOKEN; the bot token goes only to the push");
    const push = steps.filter((s) => lines(s.run).includes(PUSH));
    assert.equal(push.length, 1, "one push step");
    assert.deepEqual(lines(push[0].run), [PUSH], "the push step runs the push and nothing else");
    assert.deepEqual(push[0].env, { T: TOKEN }, "the push step gets the token as T");
  },

  namesDevTip(src) {
    const w = wf(src);
    const steps = stepsOf(w);
    const co = steps.findIndex((s) => /^actions\/checkout@/.test(s.uses || ""));
    const pin = steps.findIndex((s) => lines(s.run).includes('DEV_SHA="$(git rev-parse HEAD)"'));
    assert.ok(pin > co && co >= 0, "right after the checkout, a step must record dev's tip as DEV_SHA");
    const pinned = lines(steps[pin].run);
    assert.ok(pinned.some((l) => l.includes('"$DEV_SHA" = "$(git rev-parse refs/remotes/origin/dev)"')),
      "DEV_SHA must be checked against origin/dev, so the job really is on dev's tip");
    assert.ok(pinned.includes('echo "DEV_SHA=$DEV_SHA" >> "$GITHUB_ENV"'), "DEV_SHA must reach the later steps");
    // quality.py stamps GITHUB_SHA when it is set, and on a schedule that is main's commit.
    const q = runLines(w).filter(({ line }) => /\bkg\/quality\.py\b/.test(line));
    assert.ok(q.length >= 1, "kg/quality.py is not run");
    for (const { line } of q) assert.match(line, /^GITHUB_SHA="\$DEV_SHA" python kg\/quality\.py /, `quality.py is not stamped with dev's tip: ${line}`);
    const sw = steps.findIndex((s) => lines(s.run).includes(SWITCH));
    assert.ok(sw > pin, `the bot branch is rebuilt on dev's tip (${SWITCH}) after DEV_SHA is pinned`);
  },

  measuresFirst(src) {
    const code = src.split("\n").filter((l) => !/^\s*#/.test(l)).join("\n");
    const measure = code.search(/kg\/sync\.py kg\/export\/bbqs\.ttl\b/);
    const exp = code.search(/kg\/export\.py\b/);
    assert.ok(measure >= 0, "kg/sync.py must measure the committed kg/export/bbqs.ttl");
    assert.ok(exp >= 0, "kg/export.py is not run");
    assert.ok(measure < exp, "kg/sync.py runs after kg/export.py: it would measure the new export, trivially in sync");
  },
};

test("it never sets a non-empty SUPABASE_KEY", () => CHECKS.publicKey(SRC));
test("it never builds a page with the internal records or raises the baseline", () => CHECKS.internalAndBaseline(SRC));
test("its own token cannot write: contents: read, and no job widens it", () => CHECKS.permissions(SRC));
test("it pushes only the fixed kg/reexport branch", () => CHECKS.pushesOnlyKgReexport(SRC));
test("its API calls only find, comment on, open, edit and label its PR", () => CHECKS.apiCalls(SRC));
test("the bot token reaches only the push and the API steps", () => CHECKS.tokenReach(SRC));
test("the bot branch and the report's stamp name dev's tip, not GITHUB_SHA", () => CHECKS.namesDevTip(SRC));
test("it measures the committed export before the export overwrites it", () => CHECKS.measuresFirst(SRC));

// Each of these once passed (the first five) or would pass a looser reading. Every one must now fail
// a check. `at` is a line of the workflow the mutation edits; `to` replaces it ($& is the line).
const MUTATIONS = [
  ["job-level permissions", "    runs-on: ubuntu-latest", "$&\n    permissions:\n      contents: write\n      pull-requests: write"],
  ["job-level write-all", "    timeout-minutes: 20", "$&\n    permissions: write-all"],
  ["git -c ... push to dev", PUSH, "$&\n          git -c push.default=current push --force origin HEAD:dev", "substring"],
  ["gh api writes a ref", "          git commit -F \"$RUNNER_TEMP/msg.txt\"",
    "$&\n          gh api -X PATCH \"repos/$GITHUB_REPOSITORY/git/refs/heads/dev\" -f sha=x -F force=true"],
  ["gh api merges the PR", "          title=\"kg: re-export from the database ($day)\"", "$&\n          gh api -X PUT \"repos/$GITHUB_REPOSITORY/pulls/$PR/merge\""],
  ["gh api writes a ref, POST implied by -f", "          title=\"kg: re-export from the database ($day)\"",
    "$&\n          gh api \"repos/$GITHUB_REPOSITORY/git/refs\" -f ref=refs/heads/dev -f sha=x"],
  ["gh api writes contents", "          title=\"kg: re-export from the database ($day)\"",
    "$&\n          gh api -X PUT \"repos/$GITHUB_REPOSITORY/contents/kg/x\" -f message=x -f content=eA== -f branch=dev"],
  ["a second refspec", PUSH, `${PUSH} HEAD:dev`, "substring"],
  ["a renamed refspec", PUSH, PUSH.replace(/kg\/reexport$/, "kg/reexport:dev"), "substring"],
  ["git -C . push", PUSH, PUSH.replace(/^git push/, "git -C . push"), "substring"],
  ["push via origin and a persisted credential", PUSH, "git push --force origin kg/reexport", "substring"],
  // The first call on each line is on the allow-list, so only the second, chained one is off it.
  ["a second gh api call chained with &&", "          gh api -X PATCH \"repos/$GITHUB_REPOSITORY/pulls/$PR\" -f state=closed > /dev/null",
    "          gh api -X PATCH \"repos/$GITHUB_REPOSITORY/pulls/$PR\" -f state=closed && gh api -X PUT \"repos/$GITHUB_REPOSITORY/pulls/$PR/merge\""],
  ["a second gh api call chained with ;", "          gh api -X PATCH \"repos/$GITHUB_REPOSITORY/pulls/$PR\" -f state=closed > /dev/null",
    "          gh api -X PATCH \"repos/$GITHUB_REPOSITORY/pulls/$PR\" -f state=closed; gh api -X PATCH \"repos/$GITHUB_REPOSITORY/git/refs/heads/dev\" -f sha=x"],
  ["a second gh api call after a pipe", "          gh api -X PATCH \"repos/$GITHUB_REPOSITORY/pulls/$PR\" -f state=closed > /dev/null",
    "          gh api -X PATCH \"repos/$GITHUB_REPOSITORY/pulls/$PR\" -f state=closed | gh api -X PUT \"repos/$GITHUB_REPOSITORY/contents/kg/x\" -f message=x -f content=eA=="],
  ["a gh subcommand", "          title=\"kg: re-export from the database ($day)\"", "$&\n          gh pr merge \"$PR\" --squash"],
  ["gh auth setup-git", "          title=\"kg: re-export from the database ($day)\"", "$&\n          gh auth setup-git"],
  ["curl to the API", "          title=\"kg: re-export from the database ($day)\"",
    "$&\n          curl -X POST -H \"Authorization: token $GH_TOKEN\" https://api.github.com/repos/x/y/merges"],
  ["an insteadOf rewrite", "          git config user.name \"bbqs-kg-bot\"", "$&\n          git config url.\"https://x@github.com/\".insteadOf https://github.com/"],
  ["checkout keeps its credential", "          persist-credentials: false", null],
  ["checkout gets the bot token", "          fetch-depth: 0", `$&\n          token: ${TOKEN}`],
  ["pip holds the token", "      - name: Install", `$&\n        env:\n          T: ${TOKEN}`],
  ["the token at job level", "      BRANCH: kg/reexport", `$&\n      GH_TOKEN: ${TOKEN}`],
  ["an action gets the token", "      - uses: actions/setup-python@v5", `      - uses: some-org/create-pull-request@v6\n        with:\n          token: ${TOKEN}\n$&`],
  ["a flow mapping", "    runs-on: ubuntu-latest", "$&\n    permissions: { contents: write }"],
  ["a duplicate permissions key", "permissions:", "$&\n  contents: read\npermissions:"],
  ["quality.py stamped with GITHUB_SHA", "GITHUB_SHA=\"$DEV_SHA\" python kg/quality.py", "python kg/quality.py", "substring"],
  ["the branch rebuilt on whatever HEAD is", SWITCH, 'git switch -C "$BRANCH"', "substring"],
  ["no check that HEAD is dev's tip", "refs/remotes/origin/dev", "refs/remotes/origin/main", "substring"],
];

test("every write path that once slipped past this guard now fails a check", () => {
  for (const [why, at, to, mode] of MUTATIONS) {
    let mutated;
    if (mode === "substring") {
      assert.equal(SRC.split(at).length, 2, `mutation "${why}": "${at}" must occur once in the workflow`);
      mutated = SRC.replace(at, () => to.replace("$&", () => at));
    } else {
      const rows = SRC.split("\n");
      const k = rows.indexOf(at);
      assert.ok(k >= 0 && rows.indexOf(at, k + 1) < 0, `mutation "${why}": the line "${at}" must occur once in the workflow`);
      if (to === null) rows.splice(k, 1); else rows[k] = to.replace("$&", () => at);
      mutated = rows.join("\n");
    }
    const caught = Object.entries(CHECKS).filter(([, check]) => { try { check(mutated); return false; } catch { return true; } });
    assert.ok(caught.length > 0, `mutation "${why}" passes every check`);
    if (process.env.KG_REEXPORT_SHOW) console.log(`${why}: caught by ${caught.map(([n]) => n).join(", ")}`);
  }
});
