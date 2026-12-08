#!/usr/bin/env python3
"""The repository's guards and test suites, for the Graph Inspector's Guards tab (kg/quality.py).

A guard is a test that holds a rule nobody can be trusted to keep by hand: one vocabulary spelled
out in seven places, a column anon may never read, a header every edge function must allow.
tests/guards holds them; `npm run test:guards` runs them, and so does CI on every pull request
(guards.yml). The KG has its own suites (kg.yml), and the triage classifier its own (verify.yml).
The tab reads which workflow runs what, and when, from the workflows themselves (ci_runs).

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
A record is a measurement, not a verdict on later commits: CI's run of a commit is the live result.
"""
from __future__ import annotations

import argparse
import ast
import faulthandler
import hashlib
import importlib.util
import io
import json
import os
import posixpath
import re
import signal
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
# How long one suite may run before the record says it hung (a guard that leaves a timer or a server
# open never exits): one Node file, the KG gate, one Python suite.
TIMEOUT = {"node": 300, "gate": 900, "python": 1800}

# Every suite the tab lists, in its order. `run` is the command CI uses (shown on the page); `ci` is
# what a workflow's text holds where it runs the suite, so the tab can say which workflows do. A
# Python suite whose classes another suite imports is run by whatever runs that one (see catalog).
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

# The layer a path belongs to: the first prefix that matches. supabase/config.toml is where each edge
# function's verify_jwt is set, which is what the guards read it for.
LAYERS = [
    ("supabase/functions/", "edge functions"), ("supabase/config.toml", "edge functions"), ("supabase/", "database"),
    ("src/", "site"), ("public/", "site"), ("e2e/", "tests"), ("tests/", "tests"), ("kg/", "knowledge graph"),
    (".github/", "CI"), ("scripts/", "scripts"), (".specify/", "specs"), ("docs/", "docs"),
]
ROOT_FILES = {"package.json": "build", "package-lock.json": "build", "tsconfig.json": "build",
              "tsconfig.app.json": "build", "tsconfig.node.json": "build", "vite.config.ts": "build",
              "eslint.config.js": "build", "index.html": "site", "CLAUDE.md": "docs", "README.md": "docs",
              "DATABASE_DESIGN.md": "docs", "SECURITY.md": "docs", "CNAME": "site"}


def sha256(path: Path) -> str:
    """A file by its content, however its lines end: a Windows checkout (git's autocrlf writes CRLF)
    and CI's LF checkout of one commit hash the same, so a record made on one pairs on the other."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def read_source(path: Path) -> str:
    """A file's text for the catalog. A byte that is not UTF-8 reads as U+FFFD and a leading BOM is
    dropped, so one badly saved file cannot take the tab down; guard-headers fails both on the PR."""
    return path.read_bytes().decode("utf-8", errors="replace").removeprefix("﻿")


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
    for line in src.replace("\r\n", "\n").removeprefix("﻿").split("\n"):
        if not re.match(r"^[ \t]*//", line):
            break
        lines.append(re.sub(r"^[ \t]*// ?", "", line))
    return lines


def split_header(lines: list[str]) -> tuple[str, list[str]]:
    """The first paragraph (what the file guards; it may wrap) and the lines under it (why)."""
    gap = next((i for i, line in enumerate(lines) if not line.strip()), len(lines))
    return " ".join(line.strip() for line in lines[:gap]), lines[gap + 1:]


_BULLET = re.compile(r"^( *)([*\-•]|(\d{1,2})[.)])\s+(\S.*)$")
_LABEL = re.compile(r"^([A-Z][A-Z0-9 ,'’/&-]{1,48}(?: \([^)]{1,60}\))?)\.\s+(?=\S)")


def blocks(lines: list[str]) -> list[dict]:
    """A comment's lines as paragraphs, lists and preformatted lines, for the page to render.

    A blank line ends a block. A line that starts with "*" or "-" is a list item, one that starts
    with "1." or "1)" an item of a numbered list ({"ol": [...], "start": n}), and lines indented
    deeper than its marker continue it; a list goes on past a blank line when the next line is an
    item of the same kind at the same indent. Any other line indented by two spaces or more is
    preformatted (a table of files, a SQL statement), kept as written. A paragraph that opens with
    a capitalized label ("WHY (2026-11-17).") carries it as its label."""
    out, cur = [], None
    gap = False                                          # a blank line after a list item: the list may go on

    def close():
        nonlocal cur
        if not cur:
            return
        if cur[0] == "p":
            text = " ".join(cur[1])
            m = _LABEL.match(text)
            out.append({"p": text[m.end():], "label": m.group(1)} if m else {"p": text})
        elif cur[0] in ("ul", "ol"):
            block = {cur[0]: [" ".join(item) for item in cur[1]]}
            if cur[0] == "ol" and cur[3] != 1:
                block["start"] = cur[3]
            out.append(block)
        else:
            out.append({"pre": textwrap.dedent("\n".join(cur[1])).rstrip()})
        cur = None

    for line in lines:
        if not line.strip():
            if cur and cur[0] in ("ul", "ol"):
                gap = True
            else:
                close()
            continue
        indent = len(line) - len(line.lstrip(" "))
        bullet = _BULLET.match(line)
        kind = ("ol" if bullet.group(3) else "ul") if bullet else None
        if gap and not (bullet and cur and cur[0] == kind and indent == cur[2]):
            close()                                      # the blank line ended the list after all
        gap = False
        if bullet:
            if not cur or cur[0] != kind:
                close()
                cur = [kind, [], indent, int(bullet.group(3) or 1)]
            cur[1].append([bullet.group(4).strip()])
        elif cur and cur[0] in ("ul", "ol") and indent > cur[2]:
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


# The calls that read or run a file (a path among their arguments is read), the ones that only name a
# path (join(ROOT, "kg") is resolved whole, above), and the ones a literal is passed through on its way.
READ_CALLS = frozenset({"readFileSync", "readdirSync", "existsSync", "statSync", "lstatSync", "readFile", "readdir",
                        "opendirSync", "createReadStream", "accessSync", "realpathSync", "globSync", "glob", "walk",
                        "spawnSync", "execFileSync", "execSync", "spawn", "execFile", "fork", "import", "require"})
NAMING_CALLS = frozenset({"join", "resolve", "URL", "fileURLToPath", "pathToFileURL", "dirname"})
PASS_THROUGH = frozenset({"Set", "Map", "Array", "from", "of", "freeze", "entries", "values", "keys", "concat", "push",
                          "unshift", "fromEntries", "assign", "flat", "sort", "String", "raw", "Object"})
FOLDER_CALLS = frozenset({"walk", "readdirSync", "readdir", "opendirSync", "globSync", "glob", "existsSync",
                          "statSync", "lstatSync"})
_READ_CALL = re.compile(r"\b(?:" + "|".join(sorted(READ_CALLS - {"import", "require", "walk"})) + r")\s*\(")
_NOT_A_CALL = frozenset({"if", "for", "while", "switch", "catch", "function", "return", "typeof", "await", "with",
                         "else", "do"})
_REGEX_AFTER = frozenset("(,=:[!&|?{};+-*%<>~^") | {""}
_REGEX_AFTER_WORD = frozenset({"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw",
                               "await", "yield"})


def _js_literals(src: str) -> list[tuple[str, list[str], bool]]:
    """Each plain string literal in a guard, with the calls it is an argument of, innermost first and
    no further out than the block it stands in, and whether it is an import's specifier. A small
    scanner, not a parser: comments, regular expressions and ${...} are skipped, which is all a
    guard needs for this."""
    out: list[tuple[str, list[str], bool]] = []
    stack: list[str | None] = []                         # a call's name, None for ( [ { that are not calls, "{" a block
    i, n, prev, word = 0, len(src), "", ""

    def calls() -> list[str]:
        got = []
        for s in reversed(stack):
            if s == "{":
                break
            if s:
                got.append(s)
        return got

    while i < n:
        c = src[i]
        if c in " \t\r\n":
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c in "'\"`":
            j, buf, plain = i + 1, [], True
            while j < n and src[j] != c and (c == "`" or src[j] != "\n"):
                if src[j] == "\\":
                    buf.append(src[j:j + 2])
                    j += 2
                elif c == "`" and src.startswith("${", j):
                    plain, depth, j = False, 1, j + 2
                    while j < n and depth:
                        depth += {"{": 1, "}": -1}.get(src[j], 0)
                        j += 1
                else:
                    buf.append(src[j])
                    j += 1
            if plain:
                out.append(("".join(buf), calls(), word in ("from", "import") or bool(stack and stack[-1] in ("import", "require"))))
            i, prev, word = j + 1, "lit", ""
        elif c == "/" and (prev in _REGEX_AFTER or word in _REGEX_AFTER_WORD):
            j, in_class = i + 1, False                   # a regular expression literal
            while j < n and src[j] != "\n" and (in_class or src[j] != "/"):
                if src[j] == "\\":
                    j += 1
                elif src[j] in "[]":
                    in_class = src[j] == "["
                j += 1
            j += 1
            while j < n and src[j].isalpha():
                j += 1
            i, prev, word = j, "lit", ""
        elif c == "(":
            k = i - 1
            while k >= 0 and src[k] in " \t\r\n":
                k -= 1
            e = k + 1
            while k >= 0 and (src[k].isalnum() or src[k] in "_$."):
                k -= 1
            name = src[k + 1:e]
            stack.append(None if not name or name in _NOT_A_CALL else name)
            i, prev, word = i + 1, "(", ""
        elif c == "{":
            # a function's body or a statement's block bounds a literal's calls; an object literal does not
            block = src[:i].rstrip().endswith("=>") or prev in (")", ";", "{", "}", "") or word in ("else", "do", "try", "finally")
            stack.append("{" if block else None)
            i, prev, word = i + 1, c, ""
        elif c == "[":
            stack.append(None)
            i, prev, word = i + 1, c, ""
        elif c in ")]}":
            if stack:
                stack.pop()
            i, prev, word = i + 1, c, ""
        elif c.isalnum() or c in "_$":
            j = i
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            i, prev, word = j, "word", src[i:j]
        else:
            i, prev, word = i + 1, c, ""
    return out


def local_readers(src: str) -> set[str]:
    """The functions a guard defines at its top level that read a file, directly or through another
    one: read(), walk(), src()."""
    lines = src.replace("\r\n", "\n").split("\n")
    bodies = {}
    for i, line in enumerate(lines):
        m = (re.match(r"^(?:export\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(", line)
             or re.match(r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?"
                         r"(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)", line))
        if m:
            j = i + 1                                    # its body: up to the next line of top-level code
            while j < len(lines) and not (lines[j][:1].strip() and lines[j][:1] not in "})]"):
                j += 1
            bodies[m.group(1)] = "\n".join(lines[i:j])
    found = {name for name, body in bodies.items() if _READ_CALL.search(body)}
    for _ in range(5):
        more = {name for name, body in bodies.items() if name not in found
                and any(re.search(rf"(?<![\w$.]){re.escape(r)}\s*\(", body) for r in found)}
        if not more:
            break
        found |= more
    return found


def reads(src: str, path: str) -> list[str]:
    """The repository files and folders a guard reads, from how it names them. A folder ends in "/".

    A path counts where the guard reads it: as an import, as an argument of a call that reads or
    runs a file (readFileSync, a walk, a read() of its own, spawnSync), or as data standing on its
    own (a list of files). A path handed to the code under test (classify([f("public/CNAME")])) is
    that code's input, not a file the guard reads. Only paths that exist are kept, so a fixture's
    made-up path is not listed."""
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
    mine = local_readers(src)
    readers = READ_CALLS | mine
    for name, value in consts.items():                   # the whole repository, walked: walk(ROOT)
        if value == "" and any(re.search(rf"(?<![\w$.]){re.escape(r)}\(\s*{re.escape(name)}\s*[,)]", src) for r in readers):
            found.add("./")
    for lit, calls, imported in _js_literals(src):
        calls = [c.split(".")[-1] for c in calls if not c.startswith("assert") and c.split(".")[-1] not in PASS_THROUGH]
        inner = calls[0] if calls else None
        if imported:
            pass
        elif lit in ROOT_FILES or ("/" in lit and not lit.startswith("/") and " " not in lit):
            if not (inner is None or inner in readers or inner in NAMING_CALLS):
                continue                                 # a path handed to the code under test
        elif not (inner in (FOLDER_CALLS | mine) and re.fullmatch(r"[\w.-]+", lit)):
            continue                                     # a bare name counts only as what a walk or a read() is given
        if not lit:
            continue
        if lit.startswith("../") or (imported and lit.startswith("./")):
            lit = posixpath.normpath(posixpath.join(here, lit))   # relative to the guard's folder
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
    src = read_source(path)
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
    src = read_source(path)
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


def triggers(text: str) -> dict[str, list[str]]:
    """What starts a workflow, read from its `on:` block: each event with the branches it is limited
    to ([] for any branch). Reads the forms GitHub takes: `on: push`, `on: [push, pull_request]`, and
    a block of events, each with an optional `branches:` list, inline or one item a line."""
    lines = text.replace("\r\n", "\n").split("\n")
    start = next((i for i, line in enumerate(lines) if re.match(r"^[\"']?on[\"']?\s*:", line)), None)
    if start is None:
        return {}
    inline = lines[start].split(":", 1)[1].split(" #")[0].strip()
    if inline:
        return {e.strip(): [] for e in inline.strip("[]").split(",") if e.strip()}
    events: dict[str, list[str]] = {}
    event, key, level = None, None, None
    for line in lines[start + 1:]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[:1].isspace():
            break                                        # the next top-level key
        indent = len(line) - len(line.lstrip())
        body = line.split(" #")[0].strip()
        level = indent if level is None else level
        m = re.match(r"^([\w-]+)\s*:\s*(.*)$", body)
        if indent == level and m:
            event, key = m.group(1), None
            events[event] = []
        elif event and m:
            key = m.group(1)
            if key == "branches" and m.group(2).startswith("["):
                events[event] = [b.strip().strip("\"'") for b in m.group(2).strip("[]").split(",") if b.strip()]
        elif event and key == "branches" and body.startswith("- "):
            events[event].append(body[2:].strip().strip("\"'"))
    return events


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def when(on: dict[str, list[str]]) -> str:
    """A workflow's triggers as a phrase: "on every pull request and on pushes to dev and main". A
    branch filter of "*" or "**" is any branch; starting it by hand is said only when nothing else
    starts it."""
    def to(branches):
        return [] if any(b in ("*", "**") for b in branches) else branches
    parts = []
    for event in ("pull_request", "pull_request_target"):
        if event in on:
            parts.append(f"on pull requests to {_and(to(on[event]))}" if to(on[event]) else "on every pull request")
            break
    if "push" in on:
        parts.append(f"on pushes to {_and(to(on['push']))}" if to(on["push"]) else "on every push")
    if "merge_group" in on:
        parts.append("in the merge queue")
    if "schedule" in on:
        parts.append("on a schedule")
    rest = sorted(set(on) - {"pull_request", "pull_request_target", "push", "merge_group", "schedule", "workflow_dispatch"})
    parts += [f"on {e.replace('_', ' ')}" for e in rest]
    if not parts and "workflow_dispatch" in on:
        parts.append("only when someone starts it by hand")
    return _and(parts) if parts else "never: it has no triggers"


def scope(text: str) -> list[str] | None:
    """The paths a workflow limits its work to, when a step of it greps the changed files for them
    (kg.yml: `grep -qE '^(kg/|\\.github/workflows/kg\\.yml$)'`). None when it does no such thing."""
    m = re.search(r"\$files\"?\s*\|\s*grep\s+-q?E\s+'\^\(([^']+)\)'", text)
    if not m:
        return None
    paths = [p.rstrip("$").replace("\\.", ".") for p in m.group(1).split("|")]
    return paths if all(re.fullmatch(r"[\w./-]+", p) for p in paths) else None


def ci_runs() -> dict[str, list[dict]]:
    """Which workflows run each suite, and when: a workflow whose steps hold the suite's command."""
    found: dict[str, list[dict]] = {s["id"]: [] for s in SUITES}
    for wf in sorted(WORKFLOWS.glob("*.y*ml")):
        text = read_source(wf)
        live = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith("#"))
        m = re.search(r"^name:\s*(.+?)\s*$", text, re.M)
        name = m.group(1).strip().strip("\"'") if m else wf.stem
        entry = {"file": rel(wf), "name": name, "when": when(triggers(text))}
        paths = scope(live)
        if paths:
            entry["scope"] = paths
        for s in SUITES:
            if any(re.search(pattern, live) for pattern in s["ci"]):
                found[s["id"]].append(entry)
    return found


def python_imports(path: Path) -> set[str]:
    """The modules a Python suite imports, by name."""
    tree = ast.parse(read_source(path))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
        elif isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
    return names


def catalog() -> dict:
    """Every suite and every file in it, read from the files as they are now. Nothing is run.

    A Python suite no workflow names, whose test classes another suite imports (test_exporter.py
    imports test_internal.py's, "so the KG workflow runs them without a step of its own"), is run by
    that suite's workflows: its `ci` lists them, with `via` the importing file."""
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
                doc = ast.get_docstring(ast.parse(read_source(path))) or ""
                head, _, rest = doc.strip().partition("\n\n")
                files = [{"path": rel(path), "name": path.stem, "sha256": sha256(path),
                          "summary": " ".join(head.split()), "why": blocks(rest.split("\n")) if rest else [],
                          "refs": refs(doc), "dates": dates(doc)}]
        suites.append({"id": s["id"], "name": s["name"], "lang": s["lang"], "run": s["run"],
                       "ci": ci[s["id"]], "files": files})
    python = {s["id"]: REPO / s["path"] for s in SUITES if s["lang"] == "python" and (REPO / s["path"]).is_file()}
    imports = {sid: python_imports(p) for sid, p in python.items()}
    for s in suites:
        if s["lang"] != "python" or s["ci"]:
            continue
        module = python[s["id"]].stem
        for other in suites:
            if other["id"] != s["id"] and other["ci"] and module in imports.get(other["id"], set()):
                via = rel(python[other["id"]])
                s["ci"] = [{**w, "via": via} for w in other["ci"]]
                break
    return {"suites": suites, "areas": AREAS}


# ---- running them ----------------------------------------------------------------------------------

# A home folder, its whole name (a Windows profile folder may hold a space: "Jane Doe"), written with
# / or \ or the \\ a quoted string doubles it to: /home/x, /Users/x, C:\Users\x, C:\\Users\\x.
_HOME = re.compile(r"(?:[A-Za-z]:)?(?:\\{1,2}|/)(?:Users|home)(?:\\{1,2}|/)[^/\\\n'\"<>|:*?]+")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def clean_text(text: str | None, limit: int = 2000) -> str | None:
    """A message as the record keeps it: paths relative to the repository, no home folder and no
    e-mail address (the record is committed and the tab is public), and not too long."""
    if text is None:
        return None
    root = str(REPO)
    for form in dict.fromkeys([root.replace("\\", "\\\\"), root, REPO.as_posix()]):   # a quoted Windows path doubles \
        for sep in ("\\\\", "\\", "/"):
            text = text.replace(form + sep, "")
        text = text.replace(form, ".")
    text = _HOME.sub("~", text)
    text = _EMAIL.sub("[e-mail]", text)
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + " …"


_JS_ESCAPE = re.compile(r"\\(x[0-9A-Fa-f]{2}|u\{[0-9A-Fa-f]{1,6}\}|u[0-9A-Fa-f]{4}|.)", re.S)
_JS_CHAR = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def js_string(body: str) -> str:
    """The text of a string as JavaScript wrote it (util.inspect, which node --test uses for a one-line
    value: 'C:\\\\Users\\\\x', 'it\\'s', `both "kinds" of 'quote'`), its escapes undone. A surrogate left
    unpaired by a \\u escape reads as U+FFFD."""
    def one(m):
        e = m.group(1)
        if e[0] == "x":
            return chr(int(e[1:], 16))
        if e.startswith("u{"):
            return chr(min(int(e[2:-1], 16), 0x10FFFF))
        if e[0] == "u" and len(e) == 5:
            return chr(int(e[1:], 16))
        return _JS_CHAR.get(e, e)
    text = _JS_ESCAPE.sub(one, body)
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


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
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"`":
        return js_string(raw[1:-1]), i + 1              # util.inspect's quoting, not YAML's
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
            node["reason"] = re.sub(r"\\(.)", r"\1", t.group(5).strip())   # escaped as a name is: \# and \\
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
    # Node adds a failing test named after the file (it alone has an exitCode) when the file itself
    # failed: it threw while loading, an error escaped after a test ended, or it set an exit code.
    # The reason is in the "#" lines, not in that test's error ("test failed").
    for r in rows:
        if r["status"] == "fail" and "exit_code" in r and notes:
            r["error"] = "\n".join(notes)
            if len(rows) == 1:
                load_error = r["error"]                  # it failed before any test ran
    for r in rows:
        r.pop("exit_code", None)
        if "error" in r:
            r["error"] = clean_text(r["error"])
    if not counts:
        tests = [r for r in rows if not r.get("suite")]
        counts = {"tests": len(tests), "pass": sum(r["status"] == "pass" for r in tests),
                  "fail": sum(r["status"] == "fail" for r in tests),
                  "skipped": sum(r["status"] == "skip" for r in tests), "todo": sum(r["status"] == "todo" for r in tests)}
    elif counts.get("cancelled"):
        # A test cancelled (a timeout, a hook that threw) is a "not ok" row: it counts as failing.
        counts["fail"] = counts.get("fail", 0) + counts["cancelled"]
    return {"tests": rows, "counts": counts, **({"load_error": clean_text(load_error)} if load_error else {})}


def _env() -> dict:
    """The environment a suite runs in: this Python's own scripts (gen-owl, gen-shacl) first on PATH."""
    env = dict(os.environ)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _run(cmd: list[str], limit: int) -> tuple[int | None, str, str]:
    """A command's exit code and output, run from the repository. On reaching `limit` seconds it is
    stopped with everything it started (node --test runs each file in a process of its own), and the
    exit code is None; the output so far is kept."""
    kw = {"cwd": REPO, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True, "encoding": "utf-8",
          "errors": "replace", "env": _env()}
    if os.name == "posix":
        kw["start_new_session"] = True                  # its own process group, so all of it can be stopped
    proc = subprocess.Popen(cmd, **kw)
    try:
        out, err = proc.communicate(timeout=limit)
        return proc.returncode, out, err
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        else:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        proc.kill()
        try:
            out, err = proc.communicate(timeout=30)     # what it printed before it was stopped
        except subprocess.TimeoutExpired:
            out, err = "", ""                           # something it started still holds its output open
        return None, out or "", err or ""


def _hung(limit: int) -> str:
    return (f"timed out after {limit} s and was stopped: a test hung, or left something running "
            "(a timer, a server, an open handle), so the process never ended")


def run_node(path: Path, node: str = "node") -> dict:
    code, out, err = _run([node, "--test", "--test-reporter=tap", rel(path)], TIMEOUT["node"])
    got = parse_tap(out)
    if code is None:
        got["load_error"] = _hung(TIMEOUT["node"])
    elif code and not got["tests"]:
        got["load_error"] = clean_text(err or out or f"exit code {code}")
    return {"path": rel(path), "sha256": sha256(path), "exit_code": code, **got}


def run_gate(path: Path, args: list[str]) -> dict:
    """The KG gate prints one "ok  <check>" line per check that passed, and under "KG gate FAILED:"
    one "  - <what failed>" line per failure, which may go on in lines indented deeper (a stale
    generated file lists the statements that differ); "--" lines are reported, not gated."""
    code, out, err = _run([sys.executable, rel(path), *args], TIMEOUT["gate"])
    tests, failing, cur = [], False, None
    for line in out.split("\n"):
        if line.startswith("KG gate FAILED"):
            failing, cur = True, None
        elif line.startswith("ok  "):
            tests.append({"name": clean_text(line[4:].strip(), 400), "status": "pass", "depth": 0})
            cur = None
        elif failing and line.startswith("  - "):
            cur = {"name": clean_text(line[4:].strip(), 400), "status": "fail", "depth": 0}
            tests.append(cur)
        elif failing and cur is not None and line.startswith("   ") and line.strip():
            cur.setdefault("lines", []).append(line.strip())
        else:
            cur = None
    for t in tests:
        if "lines" in t:
            t["error"] = clean_text("\n".join(t.pop("lines")), 3000)
    result = {"path": rel(path), "sha256": sha256(path), "exit_code": code, "tests": tests,
              "counts": {"tests": len(tests), "pass": sum(t["status"] == "pass" for t in tests),
                         "fail": sum(t["status"] == "fail" for t in tests)}}
    if code is None:
        result["load_error"] = _hung(TIMEOUT["gate"])
    elif code and not any(t["status"] == "fail" for t in tests):
        result["load_error"] = clean_text((err or out)[-2000:])
    return result


def run_python(path: Path) -> dict:
    """A Python suite, run by this script in a process of its own (see _suite_main)."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "result.json"
        code, stdout, stderr = _run([sys.executable, str(Path(__file__).resolve()), "--suite", str(path), "--out", str(out)],
                                    TIMEOUT["python"])
        try:
            got = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            got = {"tests": [], "counts": {"tests": 0, "pass": 0, "fail": 0},
                   "load_error": _hung(TIMEOUT["python"]) if code is None
                   else clean_text((stderr or stdout or "no result")[-3000:])}
    return {"path": rel(path), "sha256": sha256(path), "exit_code": code, **got}


class _Recorder:
    """Builds a unittest.TestResult that keeps one row per test, in the order they ran. A failing
    subTest fails its test; a setUpClass or setUpModule error is a failing row of its own."""

    @staticmethod
    def make():
        import unittest
        from unittest.case import _SubTest

        class Recorder(unittest.TestResult):
            def __init__(self):
                super().__init__()
                self.rows: dict[str, dict] = {}
                self.sub: dict[str, list[str]] = {}

            def _put(self, test, status, err=None, reason=None):
                if isinstance(test, _SubTest):          # a subTest is filed under its test
                    test = test.test_case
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
                if isinstance(test, _SubTest):          # a subTest skipped: say which one
                    reason = f"{test._subDescription()}: {reason}"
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
                if not failed:
                    return
                row = self.rows.get(test.id())
                if row and row["status"] == "fail":     # the test's own error, and its subTests' too
                    row["error"] = clean_text("\n".join([row.get("error") or "", *failed]).strip(), 3000)
                else:
                    self._put(test, "fail", "\n".join(failed))

        return Recorder()


def _own(suite, module: str):
    """The tests a module defines, not the ones it imports: test_exporter.py imports test_internal.py's
    classes so CI runs them, and the record keeps them once, under test_internal."""
    import unittest
    mine = unittest.TestSuite()
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            kept = _own(t, module)
            if kept.countTestCases():
                mine.addTest(kept)
        elif type(t).__module__ == module or type(t).__module__.startswith("unittest"):
            mine.addTest(t)                             # a test of its own, or the loader's error about one
    return mine


def _suite_main(path: Path, out: Path) -> int:
    """Run one Python suite in this process and write its rows to `out` (run_python's child). A suite
    that hangs dumps where it was and exits before run_python stops it, as the suites' own __main__
    does for CI (test_mcp_server.py)."""
    import unittest
    faulthandler.dump_traceback_later(TIMEOUT["python"] - 60, exit=True)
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
    suite = _own(unittest.defaultTestLoader.loadTestsFromModule(module), module.__name__)
    result = _Recorder.make()
    with redirect_stdout(sink), redirect_stderr(sink):
        suite.run(result)
    rows = list(result.rows.values())
    counts = {"tests": len(rows), "pass": sum(r["status"] == "pass" for r in rows),
              "fail": sum(r["status"] == "fail" for r in rows), "skipped": sum(r["status"] == "skip" for r in rows)}
    out.write_text(json.dumps({"tests": rows, "counts": counts}, ensure_ascii=False), encoding="utf-8")
    return 0 if counts["fail"] == 0 else 1


def git_state() -> tuple[str, bool, list[str], int]:
    """The commit, whether the checkout is clean, the tracked files that are not, and how many files
    are untracked (counted, never named: a local file's name is nobody else's business, and the
    record is committed). The record itself never counts."""
    try:
        sha = subprocess.run(["git", "rev-parse", "--short=8", "HEAD"], cwd=REPO, capture_output=True, text=True,
                             check=True).stdout.strip()
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all", "--", ".",
                                 f":!{rel(DEFAULT_JSON)}"], cwd=REPO, capture_output=True, text=True).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        return "unknown", False, [], 0
    tracked = [line[3:] for line in status if line.strip() and not line.startswith("??")]   # " M path": from column 3
    untracked = sum(1 for line in status if line.startswith("??"))
    return sha, not tracked and not untracked, tracked[:20], untracked


def node_version(node: str = "node") -> str | None:
    try:
        return subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def record(only: list[str] | None = None, previous: dict | None = None, workers: int | None = None) -> dict:
    """Run the suites (all of them, or `only` those) and return the record, the suites not run this
    time kept from `previous` as they were."""
    sha, clean, dirty, untracked = git_state()
    stamp = {"recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "commit": sha,
             "clean": clean, **({"uncommitted": dirty} if dirty else {}), **({"untracked": untracked} if untracked else {}),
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
        stamp = {k: rs[k] for k in ("recorded_at", "commit", "clean", "runner", "uncommitted", "untracked") if k in rs}
        out.append({**{k: s[k] for k in ("id", "name", "lang", "run", "ci")}, "recorded": stamp or None,
                    "files": files, "removed": sorted(p for p in by_path if p and p not in {f["path"] for f in s["files"]}),
                    "states": {k: sum(1 for f in files if f["state"] == k) for k in ("pass", "fail", "changed", "unrecorded")}})
    main_run = rec_suites.get("guards") if isinstance(rec_suites.get("guards"), dict) else rec if isinstance(rec, dict) else {}
    recorded = {k: main_run[k] for k in ("recorded_at", "commit", "clean", "runner", "uncommitted", "untracked")
                if k in main_run} or None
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
              + (f", {st['changed']} changed since the run" if st["changed"] else "")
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
