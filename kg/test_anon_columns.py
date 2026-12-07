#!/usr/bin/env python3
"""The exporter's anon reads after 20261117190000_hide_private_columns_from_anon.

    python kg/test_anon_columns.py        # needs only kg/requirements.txt

urllib.request.urlopen is replaced by a PostgREST in miniature that serves the objects the migration
hides column by column the way PostgREST serves them to anon once it is applied: select=* or a
private column is refused (401, 42501). The private columns are read from the migration's own list.
"""
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bbqs_kg import PUBLIC_COLUMNS, BBQSKnowledgeGraph  # noqa: E402

MIGRATION = HERE.parent / "supabase" / "migrations" / "20261117190000_hide_private_columns_from_anon.sql"


def private_from_anon() -> dict:
    sql = MIGRATION.read_text(encoding="utf8")
    block = sql[sql.index("INSERT INTO kg_private_from_anon"):]
    block = block[:block.index(";")]
    private = {}
    for obj, col in re.findall(r"\(\s*'([a-z_]+)',\s*'([a-z_]+)',\s*'", block):
        private.setdefault(obj, set()).add(col)
    return private


PRIVATE = private_from_anon()
ROW = {"id": "00000000-0000-4000-8000-000000000001", "resource_id": "00000000-0000-4000-8000-000000000002"}


class FakePostgrest:
    def __init__(self, missing_columns=None, rows=None):
        self.missing_columns = missing_columns or {}
        self.rows = [ROW] if rows is None else rows
        self.selects = {}

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlparse(request.full_url)
        table = url.path.rsplit("/", 1)[-1]
        select = urllib.parse.parse_qs(url.query).get("select", ["*"])[0]
        self.selects.setdefault(table, []).append(select)
        named = {c.strip() for c in select.split(",")}
        for column in self.missing_columns.get(table, ()):
            if column in named:
                raise self._error(request.full_url, 400, "42703",
                                  f"column {table}.{column} does not exist")
        if table in PRIVATE and ("*" in named or named & PRIVATE[table]):
            raise self._error(request.full_url, 401, "42501", f"permission denied for table {table}")
        return io.BytesIO(json.dumps(self.rows).encode())

    @staticmethod
    def _error(url, status, code, message):
        body = json.dumps({"code": code, "message": message, "details": None, "hint": None}).encode()
        return urllib.error.HTTPError(url, status, message, {"Content-Type": "application/json"}, io.BytesIO(body))


def fetch(table, fake=None):
    fake = fake or FakePostgrest()
    kg = BBQSKnowledgeGraph(url="https://stand-in.invalid", key="anon-key")
    err = io.StringIO()
    with mock.patch("urllib.request.urlopen", fake), contextlib.redirect_stderr(err):
        rows = kg.fetch(table)
    return rows, fake, err.getvalue()


class AnonColumns(unittest.TestCase):
    def test_the_migration_lists_what_it_hides(self):
        self.assertTrue({"user_id", "pending_role"} <= PRIVATE["investigators_public"])
        self.assertTrue({"last_edited_by", "questionnaire_submitted_by"} <= PRIVATE["projects"])
        self.assertTrue({"raw", "hidden_reason", "hidden_by"} <= PRIVATE["dandisets"])

    def test_the_lists_hold_no_private_column(self):
        for table, columns in PUBLIC_COLUMNS.items():
            self.assertIn(table, PRIVATE, f"{table} is not read column by column, so it needs no list")
            self.assertEqual(set(columns.split(",")) & PRIVATE[table], set(), table)

    def test_every_hidden_object_the_exporter_reads_is_read_by_name(self):
        for table in ("resources", "projects", "investigators_public", "dandisets"):
            rows, fake, said = fetch(table)
            self.assertEqual(rows, [ROW], f"{table}: {said}")
            for select in fake.selects[table]:
                named = {c.strip() for c in select.split(",")}
                self.assertNotIn("*", named, table)
                self.assertEqual(named & PRIVATE[table], set(), table)

    def test_a_column_the_database_lacks_costs_that_column_only(self):
        fake = FakePostgrest(missing_columns={"investigators_public": {"onboarded"}})
        rows, fake, said = fetch("investigators_public", fake)
        self.assertEqual(rows, [ROW])
        self.assertIn("column onboarded does not exist", said)
        self.assertNotIn("onboarded", fake.selects["investigators_public"][-1].split(","))

    def test_a_refusal_still_gives_no_rows(self):
        with mock.patch.dict("bbqs_kg.PUBLIC_COLUMNS", clear=True):
            rows, _, said = fetch("investigators_public")
        self.assertEqual(rows, [])
        self.assertIn("HTTP 401 42501", said)

    def test_a_full_export_is_refused_nothing(self):
        kg = BBQSKnowledgeGraph(url="https://stand-in.invalid", key="anon-key")
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, mock.patch("urllib.request.urlopen", FakePostgrest(rows=[])), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            kg.export(Path(folder) / "bbqs.ttl")
        self.assertNotIn("42501", err.getvalue())


if __name__ == "__main__":
    unittest.main()
