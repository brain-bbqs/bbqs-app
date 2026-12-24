#!/usr/bin/env python3
"""The full export and the rebuild on a fixture, offline: DB rows -> graph -> rows is exact, and the
measures go RED when the graph loses a cell.

    python kg/test_full_export.py        # needs only kg/requirements.txt
"""
import copy
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import full_export as fx  # noqa: E402
import rebuild as rb  # noqa: E402

U = lambda n: f"00000000-0000-4000-8000-{n:012d}"  # noqa: E731
COLS = {
    "resources": [("id", "uuid"), ("resource_type", "resource_type"), ("name", "text"), ("metadata", "jsonb"),
                  ("created_at", "timestamp with time zone")],
    "investigators": [("id", "uuid"), ("resource_id", "uuid"), ("name", "text"), ("email", "text"),
                      ("skills", "text[]"), ("tags", "text[]"), ("reminder_count", "integer"),
                      ("created_at", "timestamp with time zone")],
    "organizations": [("id", "uuid"), ("resource_id", "uuid"), ("name", "text"), ("url", "text")],
    "investigator_organizations": [("id", "uuid"), ("investigator_id", "uuid"), ("organization_id", "uuid"),
                                   ("relation", "text")],
    "categories": [("id", "uuid"), ("key", "text"), ("label", "text")],
    "crosswalk": [("legacy", "text"), ("category_key", "text"), ("score", "numeric"), ("ok", "boolean")],
}
DOC = {"tables": {
    "resources": {"graph": "class", "class": "Entity", "node": "{id}", "columns": {
        "id": {"slot": "@id", "vis": "public"}, "resource_type": {"slot": "resource_type", "vis": "public"},
        "name": {"slot": "name", "vis": "public"}, "metadata": {"slot": "metadata", "vis": "public"},
        "created_at": {"slot": "created_at", "vis": "public"}}},
    "investigators": {"graph": "attributes", "class": "Investigator", "of": "resources", "node": "investigators/{id}", "columns": {
        "id": {"slot": "@id", "vis": "public"}, "resource_id": {"slot": "@of", "vis": "public", "ref": "resources.id"},
        "name": {"slot": "name", "vis": "public", "at": "record"}, "email": {"slot": "email", "vis": "members"},
        "skills": {"slot": "skills", "vis": "public"}, "tags": {"slot": "tags", "vis": "public"},
        "reminder_count": {"slot": "reminder_count", "vis": "curators"},
        "created_at": {"slot": "created_at", "vis": "public", "at": "record"}}},
    "organizations": {"graph": "attributes", "class": "ResearchOrganization", "of": "resources", "node": "organizations/{id}", "columns": {
        "id": {"slot": "@id", "vis": "public"}, "resource_id": {"slot": "@of", "vis": "public", "ref": "resources.id"},
        "name": {"slot": "name", "vis": "public", "at": "record"}, "url": {"slot": "url", "vis": "public", "at": "record"}}},
    "investigator_organizations": {"graph": "link", "node": "investigator_organizations/{id}",
        "link": {"from": "organization_id", "slot": "members", "to": "investigator_id", "when": "relation=member"}, "columns": {
            "id": {"slot": "@id", "vis": "public"},
            "investigator_id": {"slot": "@to", "vis": "public", "ref": "investigators.id"},
            "organization_id": {"slot": "@from", "vis": "public", "ref": "organizations.id"},
            "relation": {"slot": "relation", "vis": "public"}}},
    "categories": {"graph": "class", "class": "DeviceCategory", "node": "categories/{id}", "columns": {
        "id": {"slot": "@id", "vis": "public"}, "key": {"slot": "category_key", "vis": "public"},
        "label": {"slot": "label", "vis": "public"}}},
    "crosswalk": {"graph": "class", "class": "Crosswalk", "node": "crosswalk/{legacy}", "columns": {
        "legacy": {"slot": "legacy_key", "vis": "public"},
        "category_key": {"slot": "category", "vis": "public", "ref": "categories.key"},
        "score": {"slot": "score", "vis": "public"}, "ok": {"slot": "ok", "vis": "public"}}},
}, "views": {}}
ROWS = {
    "resources": [
        {"id": U(1), "resource_type": "investigator", "name": "Ada Lovelace", "metadata": {"b": [1, Decimal("1.10")], "a": None},
         "created_at": "2026-01-02T03:04:05.6789+00:00"},
        {"id": U(2), "resource_type": "organization", "name": "MIT", "metadata": {}, "created_at": "2026-01-01T00:00:00+00:00"},
        {"id": U(3), "resource_type": "project", "name": "legacy type", "metadata": None, "created_at": "2026-01-01T00:00:00+00:00"},
    ],
    "investigators": [
        {"id": U(11), "resource_id": U(1), "name": "A. Lovelace", "email": "ada@example.org", "skills": ["z", "a", "m"],
         "tags": [], "reminder_count": 0, "created_at": "2026-02-02T00:00:00+00:00"},
        {"id": U(12), "resource_id": None, "name": "No Spine", "email": "", "skills": ["only"], "tags": None,
         "reminder_count": 3, "created_at": "2026-02-03T00:00:00+00:00"},
    ],
    "organizations": [{"id": U(21), "resource_id": U(2), "name": "MIT", "url": "https://mit.edu"}],
    "investigator_organizations": [
        {"id": U(31), "investigator_id": U(11), "organization_id": U(21), "relation": "member"},
        {"id": U(32), "investigator_id": U(12), "organization_id": U(21), "relation": "visitor"},
    ],
    "categories": [{"id": U(41), "key": "eeg", "label": "EEG \"quoted\"\nnew line"}],
    "crosswalk": [{"legacy": "EEG / scalp, v2", "category_key": "eeg", "score": Decimal("0.50"), "ok": False}],
}
CAT = {
    "relations": [{"name": "resources", "pk": ["id"]}, {"name": "investigators", "pk": ["id"]},
                  {"name": "organizations", "pk": ["id"]}, {"name": "investigator_organizations", "pk": ["id"]},
                  {"name": "categories", "pk": ["id"]}, {"name": "crosswalk", "pk": ["legacy"]}],
    "columns": [{"rel": t, "col": c, "type": ty, "pos": i + 1, "notnull": c == "id"}
                for t, cols in COLS.items() for i, (c, ty) in enumerate(cols)],
    "fks": [{"rel": "public.investigators", "cols": ["resource_id"], "ref": "resources", "ref_cols": ["id"]},
            {"rel": "public.organizations", "cols": ["resource_id"], "ref": "resources", "ref_cols": ["id"]},
            {"rel": "public.investigator_organizations", "cols": ["investigator_id"], "ref": "investigators", "ref_cols": ["id"]},
            {"rel": "public.investigator_organizations", "cols": ["organization_id"], "ref": "organizations", "ref_cols": ["id"]},
            {"rel": "public.crosswalk", "cols": ["category_key"], "ref": "categories", "ref_cols": ["key"]}],
}


class FullExport(unittest.TestCase):
    def setUp(self):
        self.m = fx.Manifest(doc=copy.deepcopy(DOC))
        self.dir = tempfile.TemporaryDirectory()
        self.out = Path(self.dir.name) / "fixture.nt"
        self.stats = fx.export(self.out, self.m, copy.deepcopy(ROWS), fx.column_types(CAT))

    def tearDown(self):
        self.dir.cleanup()

    def graph(self, drop=None):
        lines = self.out.read_text(encoding="utf-8").splitlines()
        if drop:
            lines = [x for x in lines if drop not in x]
        path = Path(self.dir.name) / "variant.nt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return fx.read_nt(path)

    def measured(self, g):
        return fx.measure(g, self.m, copy.deepcopy(ROWS), CAT)

    def rebuilt(self, g):
        rows, problems = rb.rebuild(g, self.m, CAT)
        return rb.diff(rows, ROWS, self.m, CAT, list(self.m.in_graph)), problems

    def test_it_parses_as_n_triples_and_marks_itself_full(self):
        from rdflib import Graph, Literal, URIRef
        g = Graph().parse(str(self.out), format="nt")
        self.assertIn((URIRef(fx.MARKER), URIRef(fx.BBQS + "export_access"), Literal("full")), g)
        self.assertEqual(self.stats["dangling"], [])

    def test_every_cell_is_carried(self):
        rep = self.measured(self.graph())
        self.assertEqual((rep["carried"], rep["pct"]), (rep["cells"], 100.0), rep)

    def test_the_graph_rebuilds_every_row_exactly(self):
        d, problems = self.rebuilt(self.graph())
        self.assertEqual({t: p for t, p in problems.items() if p}, {})
        for t, x in d.items():
            self.assertEqual((x["identical"], x["missing"], x["extra"]), (len(ROWS[t]), 0, 0), (t, x))

    def test_the_edge_is_written_only_when_the_row_says_so(self):
        text = self.out.read_text(encoding="utf-8")
        self.assertEqual(text.count(f"<{fx.BBQS}members>"), 1)

    def test_red_losing_array_order(self):
        g = self.graph(drop=f"<{fx.BBQS}array_order>")
        self.assertLess(self.measured(g)["carried"], self.measured(self.graph())["cells"])
        d, _ = self.rebuilt(g)
        self.assertIn("skills", d["investigators"]["columns_differ"])
        self.assertIn("tags", d["investigators"]["columns_differ"])

    def test_red_losing_a_column(self):
        g = self.graph(drop=f"<{fx.BBQS}email>")
        rep = self.measured(g)
        self.assertEqual(rep["tables"]["investigators"]["columns"]["email"]["carried"], 0)
        self.assertEqual(self.rebuilt(g)[0]["investigators"]["columns_differ"].get("email"), 2)

    def test_red_losing_the_link_to_the_spine(self):
        d, _ = self.rebuilt(self.graph(drop=f"<{fx.BBQS}record_of>"))
        self.assertLess(d["investigators"]["identical"], 2)

    def test_red_losing_a_foreign_key_target(self):
        g = self.graph(drop=f"<{fx.BBQS}category_key>")
        d = rb.diff(rb.rebuild(g, self.m, CAT)[0], ROWS, self.m, CAT, ["crosswalk", "categories"])
        self.assertEqual(d["crosswalk"]["columns_differ"].get("category_key"), 1)

    def test_the_sql_copy_names_every_table_and_loads_through_jsonb(self):
        rows, _ = rb.rebuild(self.graph(), self.m, CAT)
        tables = list(self.m.in_graph)
        sql = rb.schema_sql(self.m, CAT, {"resource_type": ["investigator", "organization", "project"]}, tables) + rb.data_sql(rows)
        for t in tables:
            self.assertIn(f'create table public."{t}"', sql)
            self.assertIn(f'jsonb_populate_recordset(null::public."{t}"', sql)
        self.assertIn("create type public.resource_type as enum ('investigator', 'organization', 'project');", sql)
        self.assertIn("set session_replication_role = replica;", sql)


if __name__ == "__main__":
    unittest.main()
