"""Read-only SQL against the linked Supabase project, through the logged-in Supabase CLI.

Every statement runs inside BEGIN READ ONLY ... ROLLBACK, so Postgres itself refuses a write. No key
or password is read or needed: the CLI's own login is the credential.

SUPABASE_WORKDIR names the linked checkout (a worktree has no supabase/.temp); default: the repo root.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent


def workdir() -> str:
    if os.environ.get("SUPABASE_WORKDIR"):
        return os.environ["SUPABASE_WORKDIR"]
    root = HERE.parent
    if not (root / "supabase" / ".temp" / "project-ref").exists():   # a git worktree: use the main checkout
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                cwd=root, capture_output=True, text=True).stdout.strip()
        if common:
            root = Path(common).parent
    return str(root)


def query(sql: str, role: str | None = None, claims: dict | None = None) -> list[dict]:
    """Rows of one SELECT. role='anon'/'authenticated' runs it as that role (claims: request.jwt.claims)."""
    exe = shutil.which("supabase")
    if not exe:
        raise SystemExit("The Supabase CLI is not on PATH.")
    pre = ""
    if claims is not None:
        pre += f"select set_config('request.jwt.claims', '{json.dumps(claims)}', true);\n"
    if role:
        pre += f"set local role {role};\n"
    body = f"begin read only;\n{pre}{sql.strip().rstrip(';')};\nrollback;\n"
    with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8") as f:
        f.write(body)
        path = f.name
    try:
        for attempt in range(4):              # the Management API drops a call now and then, with no message
            out = subprocess.run([exe, "db", "query", "--linked", "--output-format", "json", "--workdir", workdir(),
                                  "-f", path], capture_output=True, text=True, encoding="utf-8", timeout=600)
            start = out.stdout.find("{")
            if not out.returncode and start >= 0:
                break
            time.sleep(5 * (attempt + 1))
    finally:
        os.unlink(path)
    if out.returncode or start < 0:
        raise RuntimeError(f"supabase db query failed ({out.returncode}): {(out.stderr or out.stdout)[-800:]}")
    doc = json.loads(out.stdout[start:])
    if "rows" not in doc:
        raise RuntimeError(f"supabase db query: {str(doc)[:800]}")
    return doc["rows"]


def parse_row(text: str) -> dict:
    return json.loads(text, parse_float=Decimal)


def table_rows_text(table: str, order_by: list[str], page: int = 2000) -> list[str]:
    """Every row of public.<table> as Postgres's own to_jsonb text: exact, since the CLI re-encodes
    jsonb numbers (1.10 -> 1.1) but leaves a text column alone."""
    order = ", ".join(f'"{c}"' for c in order_by) or "1"
    rows, offset = [], 0
    while True:
        got = query(f'select to_jsonb(t)::text as j from public."{table}" t order by {order} '
                    f"limit {page} offset {offset}")
        rows += [r["j"] for r in got]
        if len(got) < page:
            return rows
        offset += page
