#!/usr/bin/env python3
"""The repository's guards and test suites, for the Graph Inspector's Guards tab (kg/quality.py).

A guard is a test that holds a rule nobody can be trusted to keep by hand: one vocabulary spelled
out in seven places, a column anon may never read, a header every edge function must allow.
tests/guards holds them; `npm run test:guards` runs them, and CI does on every push (guards.yml,
verify.yml). The KG has its own suites (kg.yml), and the triage classifier its own (verify.yml).

Two halves, kept apart on purpose:

- catalog() says what each one is, read from the guard itself every time. A tests/guards file
  opens with "// Guard: <what it guards>" and says why it exists in the comment under that line
  (tests/guards/guard-headers.test.mjs holds every guard to that); the KG's suites say so in
  their docstrings. Nothing here is typed twice, so the tab cannot drift from the code.
- record() runs every suite and keeps each check's outcome in kg/export/guards.json, with the
  sha256 of each file, the commit and the runner. The tab pairs the two by path and sha256: a
  guard edited since the run reads "changed since the run", never "passed".

    python kg/guards.py                  # run every suite, write kg/export/guards.json
    python kg/guards.py --only guards    # only these suites (see SUITES), merged into the record
    python kg/guards.py --list           # print the catalog, run nothing

Run it from a clean checkout, with the KG's virtualenv (the Python suites need its packages, the
KG gate its gen-owl): the record says which commit it ran at, and whether anything was uncommitted.
A record is a measurement, not a verdict on later commits: CI runs every guard on every push.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import io
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import textwrap
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
REPO_URL = "https://github.com/brain-bbqs/bbqs-app"
DEFAULT_JSON = HERE / "export" / "guards.json"
WORKFLOWS = REPO / ".github" / "workflows"
KIND = "bbqs-guard-run"

# Every suite the tab lists, in its order. `run` is the command CI uses (shown on the page); `ci` is
# what a workflow's text holds where it runs the suite, so the tab can say which workflows do.
SUITES = [
    {"id": "guards", "name": "Guards", "lang": "node", "glob": "tests/guards/*.test.mjs",
     "run": "npm run test:guards", "ci": [r"npm run test:guards\b", r"node --test \"?tests/guards/"]},
    {"id": "triage", "name": "Triage classifier", "lang": "node", "glob": "tests/triage/*.test.mjs",
     "run": "npm run test:triage", "ci": [r"npm run test:triage\b", r"node --test \"?tests/triage/"]},
    {"id": "kg-gate", "name": "KG gate", "lang": "gate", "path": "kg/ci_check.py", "args": ["--check-generated"],
     "run": "python kg/ci_check.py --check-generated", "ci": [r"python3? kg/ci_check\.py --check-generated"]},
    {"id": "kg-exporter", "name": "KG exporter", "lang": "python", "path": "kg/test_exporter.py",
     "run": "python kg/test_exporter.py", "ci": [r"python3? kg/test_exporter\.py"]},
    {"id": "kg-anon-columns", "name": "Anon columns in the exporter", "lang": "python", "path": "kg/test_anon_columns.py",
     "run": "python kg/test_anon_columns.py", "ci": [r"python3? kg/test_anon_columns\.py"]},
    {"id": "kg-mcp-server", "name": "MCP server and Inspector", "lang": "python", "path": "kg/test_mcp_server.py",
     "run": "python kg/test_mcp_server.py", "ci": [r"python3? kg/test_mcp_server\.py"]},
    {"id": "kg-internal", "name": "Internal records", "lang": "python", "path": "kg/test_internal.py",
     "run": "python kg/test_internal.py", "ci": [r"python3? kg/test_internal\.py"]},
]
SUITE_IDS = [s["id"] for s in SUITES]

# What each guard protects, for the tab's filters. A guard not listed here is filed under "other"
# until someone files it: nothing fails for that, the tab only says so.
AREAS = {
    "access": "Who may read, write or run what",
    "database": "Database and migrations",
    "provenance": "Provenance",
    "vocabulary": "One vocabulary everywhere",
    "identity": "Identity keys and duplicates",
    "kg": "Knowledge graph",
    "members": "Members, onboarding and groups",
    "site": "The site",
    "process": "CI, specs and the guards themselves",
    "other": "Not filed under an area yet",
}
AREA_OF = {
    "anon-private-columns": "access", "cors-header-parity": "access", "edge-function-auth": "access",
    "function-execute-grants": "access", "inspector-internal-data": "access", "service-role-check": "access",
    "view-write-privileges": "access",
    "held-migrations": "database", "optional-columns": "database", "sandbox-schema-grants": "database",
    "view-columns-append-only": "database",
    "provenance-coverage": "provenance", "provenance-records-inserts": "provenance",
    "provenance-scope-is-gradable": "provenance", "source-class-vocabulary": "provenance",
    "kg-role-vocabulary-parity": "vocabulary", "onboard-role-parity": "vocabulary",
    "questionnaire-keys-parity": "vocabulary", "role-ui-vocabulary": "vocabulary",
    "role-vocabulary-parity": "vocabulary", "working-group-vocabulary": "vocabulary",
    "identity-normalization": "identity", "kg-identity-keys": "identity", "write-paths-get-or-create": "identity",
    "ember-sync-resource-gate": "kg", "kg-exporter-classes": "kg", "kg-not-yaml": "kg",
    "kg-resource-links-parity": "kg", "kg-resource-type-parity": "kg",
    "onboarding-steps-reconciled": "members", "slack-lookup-aliases": "members", "wg-group-routing": "members",
    "profile-is-reachable-and-single-sourced": "site", "sfn-2026-parse": "site",
    "ci-installs-from-lockfile": "process", "guard-headers": "process", "no-control-chars": "process",
    "spec-gate-signoff": "process", "typecheck-is-real": "process", "work-tracking": "process",
}

# The layer a path belongs to: the first prefix that matches.
LAYERS = [
    ("supabase/functions/", "edge functions"), ("supabase/", "database"), ("src/", "site"),
    ("public/", "site"), ("e2e/", "tests"), ("tests/", "tests"), ("kg/", "knowledge graph"),
    (".github/", "CI"), ("scripts/", "scripts"), (".specify/", "specs"), ("docs/", "docs"),
]
ROOT_FILES = {"package.json": "build", "package-lock.json": "build", "tsconfig.json": "build",
              "tsconfig.app.json": "build", "tsconfig.node.json": "build", "vite.config.ts": "build",
              "eslint.config.js": "build", "index.html": "site", "CLAUDE.md": "docs", "README.md": "docs",
              "CNAME": "site"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path: Path) -> str:
    return path.resolve().relative_to(REPO).as_posix()


def shown(path: Path) -> str:
    """A path as the command line prints it: from the repository when it is inside it."""
    try:
        return rel(path)
    except ValueError:
        return str(path)


def layer_of(path: str) -> str:
    if path == "./":
        return "the whole repository"
    if path in ROOT_FILES:
        return ROOT_FILES[path]
    probe = path if path.endswith("/") else path + ("/" if (REPO / path).is_dir() else "")
    return next((layer for prefix, layer in LAYERS if probe.startswith(prefix)), "other")


# ---- what a guard says about itself ----------------------------------------------------------------

def comment_header(src: str) -> list[str]:
    """The comment lines a file opens with, up to its first line of code, without their slashes:
    the lines tests/guards/guard-headers.test.mjs reads, read the same way."""
    lines = []
    for line in src.replace("\r\n", "\n").split("\n"):
        if not re.match(r"^\s*//", line):
            break
        lines.append(re.sub(r"^\s*// ?", "", line))
    return lines


def split_header(lines: list[str]) -> tuple[str, list[str]]:
    """The first paragraph (what the file guards; it may wrap) and the lines under it (why)."""
    gap = next((i for i, line in enumerate(lines) if not line.strip()), len(lines))
    return " ".join(line.strip() for line in lines[:gap]), lines[gap + 1:]


_BULLET = re.compile(r"^(\s*)(?:[*\-•]|\d{1,2}[.)])\s+(\S.*)$")
_LABEL = re.compile(r"^([A-Z][A-Z0-9 ,'’/&-]{1,48}(?: \([^)]{1,60}\))?)\.\s+(?=\S)")


def blocks(lines: list[str]) -> list[dict]:
    """A comment's lines as paragraphs, lists and preformatted lines, for the page to render.

    A blank line ends a block. A line that starts with "*", "-" or "1." is a list item, and lines
    indented deeper than its marker continue it. Any other line indented by two spaces or more is
    preformatted (a table of files, a SQL statement), kept as written. A paragraph that opens with
    a capitalized label ("WHY (2026-11-17).") carries it as its label."""
    out, cur = [], None

    def close():
        nonlocal cur
        if not cur:
            return
        if cur[0] == "p":
            text = " ".join(cur[1])
            m = _LABEL.match(text)
            out.append({"p": text[m.end():], "label": m.group(1)} if m else {"p": text})
        elif cur[0] == "ul":
            out.append({"ul": [" ".join(item) for item in cur[1]]})
        else:
            out.append({"pre": textwrap.dedent("\n".join(cur[1])).rstrip()})
        cur = None

    for line in lines:
        if not line.strip():
            close()
            continue
        indent = len(line) - len(line.lstrip(" "))
        bullet = _BULLET.match(line)
        if bullet:
            if not cur or cur[0] != "ul":
                close()
                cur = ["ul", [], indent]
            cur[1].append([bullet.group(2).strip()])
        elif cur and cur[0] == "ul" and indent > cur[2]:
            cur[1][-1].append(line.strip())
        elif indent >= 2:
            if not cur or cur[0] != "pre":
                close()
                cur = ["pre", []]
            cur[1].append(line)
        else:
            if not cur or cur[0] != "p":
                close()
                cur = ["p", []]
            cur[1].append(line.strip())
    close()
    return out


def refs(text: str) -> list[int]:
    """The issues and pull requests a text cites (#283, issue #283, PR #191)."""
    return sorted({int(n) for n in re.findall(r"(?<![\w&/#])#(\d{2,5})\b", text)})


def dates(text: str) -> list[str]:
    return sorted(set(re.findall(r"\b(20\d\d-[01]\d-[0-3]\d)\b", text)))


# ---- what a guard reads ----------------------------------------------------------------------------

_LIT = r"""(?:"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`[^`$\\\n]*`)"""
_LITS = rf"((?:\s*,\s*{_LIT})+)"
_IDENT = r"([A-Za-z_$][\w$]*)"
_SELF_DIR = r"dirname\(\s*fileURLToPath\(\s*import\.meta\.url\s*\)\s*\)"


def _lits(group: str) -> list[str]:
    return [m.group(0)[1:-1] for m in re.finditer(_LIT, group)]


def _resolve(expr: str, consts: dict[str, str], here: str) -> str | None:
    """The repository path an expression names, when it is one of the forms the guards use to name
    one: join(ROOT, "a", "b"), join(dirname(fileURLToPath(import.meta.url)), "..", "x"),
    new URL("../../x", import.meta.url), new URL("x/", root). None for anything else."""
    m = re.search(rf"\bjoin\(\s*{_SELF_DIR}{_LITS}\s*\)", expr)
    if m:
        return posixpath.normpath(posixpath.join(here, *_lits(m.group(1))))
    if re.fullmatch(rf"\s*{_SELF_DIR}\s*", expr):
        return here
    m = re.search(rf"\bnew URL\(\s*({_LIT})\s*,\s*import\.meta\.url\s*\)", expr)
    if m:
        return posixpath.normpath(posixpath.join(here, m.group(1)[1:-1]))
    m = re.search(rf"\bnew URL\(\s*({_LIT})\s*,\s*{_IDENT}\s*\)", expr)
    if m and m.group(2) in consts:
        return posixpath.normpath(posixpath.join(consts[m.group(2)], m.group(1)[1:-1]))
    m = re.search(rf"\b(?:join|resolve)\(\s*{_IDENT}{_LITS}\s*\)", expr)
    if m and m.group(1) in consts:
        return posixpath.normpath(posixpath.join(consts[m.group(1)], *_lits(m.group(2))))
    return None


def reads(src: str, path: str) -> list[str]:
    """The repository files and folders a guard reads, from how it names them. A folder ends in "/".
    Only paths that exist are kept, so a fixture's made-up path is not listed."""
    here = posixpath.dirname(path)
    consts: dict[str, str] = {}
    decls = [(m.group(1), m.group(2)) for m in re.finditer(rf"\bconst\s+{_IDENT}\s*=\s*([^;\n]+)", src)]
    for _ in range(4):                                   # a constant may be built from another one
        for name, expr in decls:
            p = _resolve(expr, consts, here)
            if p is not None:
                consts[name] = "" if p == "." else p
    found = set(consts.values())
    for m in re.finditer(rf"\b(?:join|resolve)\(\s*(?:{_SELF_DIR}|{_IDENT}){_LITS}\s*\)|\bnew URL\(\s*{_LIT}\s*,\s*[^)]+\)", src):
        p = _resolve(m.group(0), consts, here)
        if p is not None:
            found.add(p)
    for name, value in consts.items():                   # the whole repository, walked: walk(ROOT)
        if value == "" and re.search(rf"\b(?!join\b|resolve\b|relative\b|URL\b)[A-Za-z_$][\w$]*\(\s*{re.escape(name)}\s*[,)]", src):
            found.add("./")
    for m in re.finditer(_LIT, src):                     # a path written out whole: "src/data/x.ts"
        lit = m.group(0)[1:-1]
        if not (lit in ROOT_FILES or ("/" in lit and not lit.startswith("/") and " " not in lit)):
            continue
        if lit.startswith("../"):                        # an import: relative to the guard's folder
            lit = posixpath.normpath(posixpath.join(here, lit))
        base = re.split(r"[*?{\[]", lit)[0]
        if base != lit:                                  # a glob: the folder it searches
            base = base if base.endswith("/") else posixpath.dirname(base)
        if base:
            found.add(posixpath.normpath(base[2:] if base.startswith("./") else base))
    out = {"./"} if "./" in found else set()
    for p in found:
        if not p or p in (".", "./") or p.startswith("..") or p == path:
            continue
        full = REPO / p
        if full.is_file():
            out.add(p)
        elif full.is_dir():
            out.add(p.rstrip("/") + "/")
    own = here + "/"                                     # the guard's own folder, when only a fixture in it is read
    if own in out and any(p != own and p.startswith(own) for p in out):
        out.discard(own)
    return sorted(out)


# ---- the catalog -----------------------------------------------------------------------------------

def node_file(path: Path, suite: str) -> dict:
    src = path.read_text(encoding="utf-8")
    p = rel(path)
    header = comment_header(src)
    head, why = split_header(header)
    name = path.name.removesuffix(".test.mjs")
    said = head.startswith("Guard: ")
    text = "\n".join(header)
    entry = {
        "path": p, "name": name, "sha256": sha256(path),
        "summary": head[len("Guard: "):] if said else head,
        "says_what_it_guards": said,
        "why": blocks(why),
        "refs": refs(text), "dates": dates(text),
        "reads": [{"path": r, "layer": layer_of(r)} for r in reads(src, p)],
    }
    entry["layers"] = sorted({r["layer"] for r in entry["reads"]})
    if suite == "guards":
        entry["area"] = AREA_OF.get(name, "other")
    return entry


def _first_paragraph(doc: str | None) -> str:
    doc = (doc or "").strip()
    return " ".join(doc.split("\n\n", 1)[0].split()) if doc else ""


def python_file(path: Path) -> dict:
    """A Python suite as its docstrings describe it: the module's, each test class's, each test's."""
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    doc = ast.get_docstring(tree) or ""
    head, _, rest = doc.strip().partition("\n\n")
    groups = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        tests = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test")]
        if not tests:
            continue
        groups.append({"name": node.name, "doc": _first_paragraph(ast.get_docstring(node)),
                       "checks": [{"name": t.name, "doc": _first_paragraph(ast.get_docstring(t))} for t in tests]})
    return {"path": rel(path), "name": path.stem, "sha256": sha256(path),
            "summary": " ".join(head.split()), "why": blocks(rest.split("\n")) if rest else [],
            "refs": refs(doc), "dates": dates(doc), "groups": groups}


def ci_runs() -> dict[str, list[dict]]:
    """Which workflows run each suite: a workflow whose steps hold the suite's command."""
    found: dict[str, list[dict]] = {s["id"]: [] for s in SUITES}
    for wf in sorted(WORKFLOWS.glob("*.y*ml")):
        text = wf.read_text(encoding="utf-8")
        live = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith("#"))
        m = re.search(r"^name:\s*(.+?)\s*$", text, re.M)
        name = m.group(1).strip().strip("\"'") if m else wf.stem
        for s in SUITES:
            if any(re.search(pattern, live) for pattern in s["ci"]):
                found[s["id"]].append({"file": rel(wf), "name": name})
    return found


def catalog() -> dict:
    """Every suite and every file in it, read from the files as they are now. Nothing is run."""
    ci = ci_runs()
    suites = []
    for s in SUITES:
        if s["lang"] == "node":
            files = [node_file(p, s["id"]) for p in sorted(REPO.glob(s["glob"]))]
        else:
            path = REPO / s["path"]
            if not path.is_file():
                continue
            if s["lang"] == "python":
                files = [python_file(path)]
            else:
                doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
                head, _, rest = doc.strip().partition("\n\n")
                files = [{"path": rel(path), "name": path.stem, "sha256": sha256(path),
                          "summary": " ".join(head.split()), "why": blocks(rest.split("\n")) if rest else [],
                          "refs": refs(doc), "dates": dates(doc)}]
        suites.append({"id": s["id"], "name": s["name"], "lang": s["lang"], "run": s["run"],
                       "ci": ci[s["id"]], "files": files})
    return {"suites": suites, "areas": AREAS}


# ---- running them ----------------------------------------------------------------------------------

_HOME = re.compile(r"(?:/Users|/home|[A-Za-z]:\\Users)[/\\][^/\\\s'\"]+")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def clean_text(text: str | None, limit: int = 2000) -> str | None:
    """A message as the record keeps it: paths relative to the repository, no home folder and no
    e-mail address (the record is committed and the tab is public), and not too long."""
    if text is None:
        return None
    text = text.replace(str(REPO) + os.sep, "").replace(str(REPO), ".")
    text = _HOME.sub("~", text)
    text = _EMAIL.sub("[e-mail]", text)
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + " …"


_TEST = re.compile(r"^( *)(not ok|ok) \d+(?: - ((?:\\.|[^\\#])*?))?\s*(?:# (SKIP|TODO)\b\s*(.*?))?\s*$", re.I)
_COUNT = re.compile(r"^# (tests|suites|pass|fail|cancelled|skipped|todo|duration_ms) ([\d.]+)$")


def _yaml_value(lines: list[str], i: int, indent: int) -> tuple[str | None, int]:
    """The value of a key in the YAML block node --test prints under a test, and the next line."""
    m = re.match(r"^ *[A-Za-z_]+:\s?(.*)$", lines[i])
    raw = m.group(1).strip() if m else ""
    if raw in ("|-", "|", ">-", ">", "|+"):
        body, j = [], i + 1
        while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip(" ")) > indent):
            body.append(lines[j][indent + 2:])
            j += 1
        return "\n".join(body).rstrip(), j
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1].replace("''", "'"), i + 1
    if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        try:
            return json.loads(raw), i + 1
        except ValueError:
            return raw[1:-1], i + 1
    return (None if raw in ("~", "null", "") else raw), i + 1


def parse_tap(out: str) -> dict:
    """node --test's TAP output as one row per test, parents before their children.

    Node prints a test's subtests (four spaces deeper) before the test's own line, and the YAML
    block under a line says whether it is a suite and why it failed. A file that fails before any
    test runs shows as one failing test named after the file, its error in the "#" lines above it."""
    lines = out.replace("\r\n", "\n").split("\n")
    pending: dict[int, list[dict]] = {}
    counts: dict[str, int] = {}
    notes: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        c = _COUNT.match(line)
        if c:
            if c.group(1) != "duration_ms":
                counts[c.group(1)] = int(float(c.group(2)))
            i += 1
            continue
        t = _TEST.match(line)
        if not t:
            if line.startswith("# ") and not line.startswith("# Subtest:"):
                notes.append(line[2:].replace("\\#", "#"))
            i += 1
            continue
        indent = len(t.group(1))
        depth = indent // 4
        directive = (t.group(4) or "").upper()
        status = "skip" if directive == "SKIP" else "todo" if directive == "TODO" else "pass" if t.group(2) == "ok" else "fail"
        node = {"name": re.sub(r"\\(.)", r"\1", (t.group(3) or "").strip()), "status": status, "depth": depth,
                "children": pending.pop(depth + 1, [])}
        if directive and t.group(5):
            node["reason"] = t.group(5).strip()
        i += 1
        pad = " " * (indent + 2)
        if i < len(lines) and lines[i] == pad + "---":
            i += 1
            while i < len(lines) and lines[i] != pad + "...":
                key = re.match(r"^ *([A-Za-z_]+):", lines[i])
                if key and len(lines[i]) - len(lines[i].lstrip(" ")) == indent + 2:
                    value, i = _yaml_value(lines, i, indent + 2)
                    if key.group(1) == "type" and value == "suite":
                        node["suite"] = True
                    elif key.group(1) == "error" and status == "fail":
                        node["error"] = value
                    elif key.group(1) == "exitCode" and value not in (None, "0"):
                        node["exit_code"] = value
                else:
                    i += 1
            i += 1
        pending.setdefault(depth, []).append(node)
    rows: list[dict] = []

    def flatten(nodes):
        for n in nodes:
            kids = n.pop("children")
            rows.append(n)
            flatten(kids)

    flatten(pending.get(0, []))
    load_error = None
    if len(rows) == 1 and rows[0]["status"] == "fail" and "exit_code" in rows[0] and notes:
        load_error = "\n".join(notes)                # the file itself failed: its error is in the notes
        rows[0]["error"] = load_error
    for r in rows:
        r.pop("exit_code", None)
        if "error" in r:
            r["error"] = clean_text(r["error"])
    if not counts:
        tests = [r for r in rows if not r.get("suite")]
        counts = {"tests": len(tests), "pass": sum(r["status"] == "pass" for r in tests),
                  "fail": sum(r["status"] == "fail" for r in tests),
                  "skipped": sum(r["status"] == "skip" for r in tests), "todo": sum(r["status"] == "todo" for r in tests)}
    return {"tests": rows, "counts": counts, **({"load_error": clean_text(load_error)} if load_error else {})}


def _env() -> dict:
    """The environment a suite runs in: this Python's own scripts (gen-owl, gen-shacl) first on PATH."""
    env = dict(os.environ)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def run_node(path: Path, node: str = "node") -> dict:
    proc = subprocess.run([node, "--test", "--test-reporter=tap", rel(path)], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=900, env=_env())
    got = parse_tap(proc.stdout)
    if proc.returncode and not got["tests"]:
        got["load_error"] = clean_text(proc.stderr or proc.stdout or f"exit code {proc.returncode}")
    return {"path": rel(path), "sha256": sha256(path), "exit_code": proc.returncode, **got}


def run_gate(path: Path, args: list[str]) -> dict:
    """The KG gate prints one "ok  <check>" line per check that passed, and under "KG gate FAILED:"
    one "  - <what failed>" line per failure; "--" lines are reported, not gated."""
    proc = subprocess.run([sys.executable, rel(path), *args], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=1800, env=_env())
    tests, failing = [], False
    for line in proc.stdout.split("\n"):
        if line.startswith("KG gate FAILED"):
            failing = True
        elif line.startswith("ok  "):
            tests.append({"name": clean_text(line[4:].strip(), 400), "status": "pass", "depth": 0})
        elif failing and re.match(r"^\s+- ", line):
            tests.append({"name": clean_text(line.strip()[2:], 400), "status": "fail", "depth": 0})
    out = {"path": rel(path), "sha256": sha256(path), "exit_code": proc.returncode, "tests": tests,
           "counts": {"tests": len(tests), "pass": sum(t["status"] == "pass" for t in tests),
                      "fail": sum(t["status"] == "fail" for t in tests)}}
    if proc.returncode and not any(t["status"] == "fail" for t in tests):
        out["load_error"] = clean_text((proc.stderr or proc.stdout)[-2000:])
    return out


def run_python(path: Path) -> dict:
    """A Python suite, run by this script in a process of its own (see _suite_main)."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "result.json"
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--suite", str(path), "--out", str(out)],
                              cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=3600, env=_env())
        try:
            got = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            got = {"tests": [], "counts": {"tests": 0, "pass": 0, "fail": 0},
                   "load_error": clean_text((proc.stderr or proc.stdout or "no result")[-2000:])}
    return {"path": rel(path), "sha256": sha256(path), "exit_code": proc.returncode, **got}


class _Recorder:
    """Builds a unittest.TestResult that keeps one row per test, in the order they ran. A failing
    subTest fails its test; a setUpClass or setUpModule error is a failing row of its own."""

    @staticmethod
    def make():
        import unittest

        class Recorder(unittest.TestResult):
            def __init__(self):
                super().__init__()
                self.rows: dict[str, dict] = {}
                self.sub: dict[str, list[str]] = {}

            def _put(self, test, status, err=None, reason=None):
                tid = test.id()
                if hasattr(test, "_testMethodName"):
                    cls, name = type(test).__name__, test._testMethodName
                    doc = _first_paragraph(getattr(test, "_testMethodDoc", None))
                else:                                    # an error outside any one test (setUpClass)
                    desc = str(test)
                    m = re.match(r"^(\w+) \((?:[\w.]+\.)?(\w+)\)$", desc)
                    cls, name, doc = (m.group(2), m.group(1), "") if m else ("", desc, "")
                row = {"class": cls, "name": name, "status": status, "depth": 0}
                if doc:
                    row["doc"] = doc
                if err:
                    row["error"] = clean_text(err, 3000)
                if reason:
                    row["reason"] = str(reason)
                self.rows[tid] = row

            def addSuccess(self, test):
                super().addSuccess(test)
                self._put(test, "pass")

            def addFailure(self, test, err):
                super().addFailure(test, err)
                self._put(test, "fail", self._exc_info_to_string(err, test))

            def addError(self, test, err):
                super().addError(test, err)
                self._put(test, "fail", self._exc_info_to_string(err, test))

            def addSkip(self, test, reason):
                super().addSkip(test, reason)
                self._put(test, "skip", reason=reason)

            def addExpectedFailure(self, test, err):
                super().addExpectedFailure(test, err)
                self._put(test, "pass", reason="expected to fail, and did")

            def addUnexpectedSuccess(self, test):
                super().addUnexpectedSuccess(test)
                self._put(test, "fail", "expected to fail, but passed")

            def addSubTest(self, test, subtest, err):
                super().addSubTest(test, subtest, err)
                if err is not None:
                    self.sub.setdefault(test.id(), []).append(
                        f"{subtest._subDescription()}: {self._exc_info_to_string(err, test)}")

            def stopTest(self, test):
                super().stopTest(test)
                failed = self.sub.get(test.id())
                if failed and (test.id() not in self.rows or self.rows[test.id()]["status"] == "pass"):
                    self._put(test, "fail", "\n".join(failed))

        return Recorder()


def _suite_main(path: Path, out: Path) -> int:
    """Run one Python suite in this process and write its rows to `out` (run_python's child)."""
    import unittest
    sys.path.insert(0, str(path.parent))
    os.chdir(REPO)
    sink = io.StringIO()
    try:
        spec = importlib.util.spec_from_file_location(path.stem, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[path.stem] = module
        with redirect_stdout(sink), redirect_stderr(sink):
            spec.loader.exec_module(module)
    except BaseException:                                # SystemExit and KeyboardInterrupt too
        out.write_text(json.dumps({"tests": [], "counts": {"tests": 0, "pass": 0, "fail": 0},
                                   "load_error": clean_text(traceback.format_exc()[-3000:])}), encoding="utf-8")
        return 1
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    result = _Recorder.make()
    with redirect_stdout(sink), redirect_stderr(sink):
        suite.run(result)
    rows = list(result.rows.values())
    counts = {"tests": len(rows), "pass": sum(r["status"] == "pass" for r in rows),
              "fail": sum(r["status"] == "fail" for r in rows), "skipped": sum(r["status"] == "skip" for r in rows)}
    out.write_text(json.dumps({"tests": rows, "counts": counts}, ensure_ascii=False), encoding="utf-8")
    return 0 if counts["fail"] == 0 else 1


def git_state() -> tuple[str, bool, list[str]]:
    """The commit, whether the checkout is clean, and what is not (the record itself never counts)."""
    try:
        sha = subprocess.run(["git", "rev-parse", "--short=8", "HEAD"], cwd=REPO, capture_output=True, text=True,
                             check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", ".", f":!{rel(DEFAULT_JSON)}"], cwd=REPO,
                               capture_output=True, text=True).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        return "unknown", False, []
    dirty = [line[3:] for line in dirty if line.strip()]          # " M path": the path starts at column 3
    return sha, not dirty, dirty[:20]


def node_version(node: str = "node") -> str | None:
    try:
        return subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def record(only: list[str] | None = None, previous: dict | None = None, workers: int | None = None) -> dict:
    """Run the suites (all of them, or `only` those) and return the record, the suites not run this
    time kept from `previous` as they were."""
    sha, clean, dirty = git_state()
    stamp = {"recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "commit": sha,
             "clean": clean, **({"uncommitted": dirty} if dirty else {}),
             "runner": {"node": node_version(), "python": sys.version.split()[0], "platform": sys.platform}}
    chosen = [s for s in SUITES if not only or s["id"] in only]
    jobs = []
    for s in chosen:
        if s["lang"] == "node":
            jobs += [(s["id"], lambda p=p: run_node(p)) for p in sorted(REPO.glob(s["glob"]))]
    workers = workers or max(2, min(8, (os.cpu_count() or 2) - 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [(sid, pool.submit(job)) for sid, job in jobs]
        # the Python suites one after another, beside the Node files: two of them must not share a run
        slow = []
        for s in chosen:
            if s["lang"] != "node" and (REPO / s["path"]).is_file():
                slow.append((s["id"], run_gate(REPO / s["path"], s.get("args", [])) if s["lang"] == "gate"
                             else run_python(REPO / s["path"])))
        done = [(sid, f.result()) for sid, f in futures] + slow
    suites = dict((previous or {}).get("suites") or {})
    for s in chosen:
        files = [result for sid, result in done if sid == s["id"]]
        suites[s["id"]] = {"run": s["run"], **stamp, "files": sorted(files, key=lambda f: f["path"])}
    return {"kind": KIND, "version": 1, **stamp, "suites": {sid: suites[sid] for sid in SUITE_IDS if sid in suites}}


# ---- the catalog and the record together: what the tab shows --------------------------------------

def _state(file: dict, run: dict | None) -> str:
    if run is None:
        return "unrecorded"
    if run.get("sha256") != file["sha256"]:
        return "changed"
    counts = run.get("counts") or {}
    if counts.get("fail") or run.get("exit_code") or run.get("load_error"):
        return "fail"
    return "pass"


def pair(cat: dict, rec: dict | None) -> dict:
    """Each file in the catalog with what the record says about it, by path and sha256. A file the
    record has not seen is "unrecorded"; one edited since the run is "changed" (its old outcome is
    kept, marked so); one the record has but the repository no longer has is listed as removed."""
    rec_suites = (rec or {}).get("suites") if isinstance(rec, dict) and rec.get("kind") == KIND else None
    rec_suites = rec_suites if isinstance(rec_suites, dict) else {}
    zero = {"files": 0, "passing": 0, "failing": 0, "changed": 0, "unrecorded": 0, "checks": 0, "pass": 0, "fail": 0, "skipped": 0}
    totals, guard_totals, out = dict(zero), dict(zero), []
    for s in cat["suites"]:
        rs = rec_suites.get(s["id"]) if isinstance(rec_suites.get(s["id"]), dict) else {}
        by_path = {f.get("path"): f for f in rs.get("files") or [] if isinstance(f, dict)}
        files = []
        for f in s["files"]:
            run = by_path.get(f["path"])
            state = _state(f, run)
            entry = {**f, "state": state}
            if run is not None:
                entry["counts"] = run.get("counts") or {}
                entry["checks"] = run.get("tests") or []
                if run.get("load_error"):
                    entry["load_error"] = run["load_error"]
            if "groups" in f:                            # a Python suite: its docstrings beside its results
                docs = {(g["name"], c["name"]): c["doc"] for g in f["groups"] for c in g["checks"]}
                for c in entry.get("checks") or []:
                    if not c.get("doc") and docs.get((c.get("class"), c.get("name"))):
                        c["doc"] = docs[(c.get("class"), c.get("name"))]
            files.append(entry)
            # A file edited since the run is counted as changed, and its old checks are not counted.
            for t in ((totals, guard_totals) if s["id"] == "guards" else (totals,)):
                t["files"] += 1
                t[{"pass": "passing", "fail": "failing"}.get(state, state)] += 1
                if state in ("pass", "fail"):
                    counts = entry.get("counts") or {}
                    for key, field in (("checks", "tests"), ("pass", "pass"), ("fail", "fail"), ("skipped", "skipped")):
                        t[key] += int(counts.get(field) or 0)
        stamp = {k: rs[k] for k in ("recorded_at", "commit", "clean", "runner") if k in rs}
        out.append({**{k: s[k] for k in ("id", "name", "lang", "run", "ci")}, "recorded": stamp or None,
                    "files": files, "removed": sorted(p for p in by_path if p and p not in {f["path"] for f in s["files"]}),
                    "states": {k: sum(1 for f in files if f["state"] == k) for k in ("pass", "fail", "changed", "unrecorded")}})
    main_run = rec_suites.get("guards") if isinstance(rec_suites.get("guards"), dict) else rec if isinstance(rec, dict) else {}
    recorded = {k: main_run[k] for k in ("recorded_at", "commit", "clean", "runner", "uncommitted") if k in main_run} or None
    return {"suites": out, "areas": cat["areas"], "recorded": recorded, "totals": totals, "guards": guard_totals,
            "repo": REPO_URL}


# ---- the command line --------------------------------------------------------------------------------

def _print_catalog(cat: dict) -> None:
    for s in cat["suites"]:
        print(f"{s['name']} ({s['run']}; CI: {', '.join(w['file'] for w in s['ci']) or 'none'})")
        for f in s["files"]:
            print(f"  {f['name']:<44} {f.get('area', ''):<11} {f['summary'][:100]}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", type=Path, default=DEFAULT_JSON, help="where to write the record (default: kg/export/guards.json)")
    ap.add_argument("--only", nargs="+", choices=SUITE_IDS, help="run only these suites; the others are kept from the record")
    ap.add_argument("--list", action="store_true", help="print the catalog and run nothing")
    ap.add_argument("--suite", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--out", type=Path, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.suite:
        return _suite_main(args.suite.resolve(), args.out)
    cat = catalog()
    if args.list:
        _print_catalog(cat)
        return 0
    previous = None
    if args.only:
        try:
            previous = json.loads(args.json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = None
    rec = record(args.only, previous)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    view = pair(cat, rec)
    failing = 0
    for s in view["suites"]:
        st = s["states"]
        print(f"{s['name']:<32} {len(s['files']):>3} file(s): {st['pass']} pass, {st['fail']} fail"
              + (f", {st['unrecorded']} not run" if st["unrecorded"] else ""))
        for f in s["files"]:
            if f["state"] == "fail":
                failing += 1
                bad = [c for c in f.get("checks") or [] if c.get("status") == "fail"]
                print(f"    FAIL {f['path']}" + (f": {f['load_error'][:200]}" if f.get("load_error") else ""))
                for c in bad[:10]:
                    print(f"         - {c.get('class', '') + '.' if c.get('class') else ''}{c['name']}")
    print(f"\nwrote {shown(args.json)} at {rec['commit']}{'' if rec['clean'] else ' (with uncommitted changes)'}")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
