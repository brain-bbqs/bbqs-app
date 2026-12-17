#!/usr/bin/env python3
"""Tests for the Sync measure (kg/sync.py): how far an export is from the database as it is now.

    python kg/test_sync.py                 # needs only kg/requirements.txt; nothing leaves the machine
    python kg/test_sync.py --regenerate    # write the fixtures kg/sync.py gives again, then exit

Each test exports one of kg/test_exporter.py's fixtures (invented rows) to a file, the graph, and
measures that file against the same rows or changed ones, the database "now", served by
test_exporter's stand-in for PostgREST. What is checked is the record kg/sync.py writes: which cells
are behind and which the exporter never carries, which statements, questions and tables a fresh
export would change, the fingerprints the page reads again later, that a cell's value is kept only
when a graph carries it, and that the public key is the one sent.

tests/guards/fixtures/kg-sync-vectors.json holds what kg/sync.py gives for each of its values, and
the guard tests/guards/kg-sync-fingerprint holds the page to the same file. Nobody edits its hashes
by hand: after a change to the fingerprint rules, --regenerate writes the file again (the same
values, each one's enc, print and empty computed again), and the page's block is made to match.
tests/guards/fixtures/kg-sync-live.json is the same for the page's live check (tests/guards/kg-sync-live):
the `live` part of a record of a small invented database, with that database's rows.
"""
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml
from click.testing import CliRunner

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bbqs_kg  # noqa: E402
import quality  # noqa: E402
import roundtrip  # noqa: E402
import sync  # noqa: E402
from bbqs_kg import BID  # noqa: E402
from test_exporter import (AUTH_UID, BENCHMARK, CALL, CALL_ID, DATASET, DATASET_SPECIES_TABLES, DS_MOUSE,  # noqa: E402
                           DS_TWO, FUNDER_TABLES, GRANT_ID, JOB_BARE, JOB_ROW_ORG, JOB_SPINE_ORG, JOB_TEXT, LINK_RESOURCES, LINK_TABLES,
                           MODEL, OLU, OLU_ID, ORG_A, ORG_A_ID, ORG_B, ORG_B_ID, PAT, PAT_ID, PREPRINT, PROJECT, PUBLISHED, RESOURCES,
                           SECRET_EMAIL, SECRET_NAME, SPECIES_TAXON_ID_TABLES, TX_FISH, TX_MOUSE, FakePostgrest,
                           export, uid)

VECTORS = HERE.parent / "tests" / "guards" / "fixtures" / "kg-sync-vectors.json"
LIVE = HERE.parent / "tests" / "guards" / "fixtures" / "kg-sync-live.json"


class Counted(FakePostgrest):
    """The stand-in, answering Prefer: count=exact as PostgREST does (Content-Range: 0-0/<total>).
    `counts`: table -> the total to report instead of the true one. `sent`: each request's headers."""

    def __init__(self, tables, counts=None, **rest):
        super().__init__(tables, **rest)
        self.counts, self.sent = counts or {}, []

    def __call__(self, request, timeout=None):
        self.sent.append(dict(request.header_items()))
        reply = super().__call__(request, timeout)
        if request.get_header("Prefer") == "count=exact":
            table = self.asked[-1]
            reply.headers = {"Content-Range": f"0-0/{self.counts.get(table, len(self.tables.get(table, [])))}"}
        return reply


def exported(tables, folder) -> Path:
    """The graph: `tables` exported to a file in `folder`."""
    path = Path(folder) / "bbqs.ttl"
    export(tables=tables)[1].serialize(destination=str(path), format="turtle")
    return path


def measured(then, now=None, **stand_in):
    """Export `then` (the graph) and measure it against `now` (the database as it is now; `then`
    again when not given). Returns the record and the stand-in that served the measure."""
    fake = Counted(then if now is None else now, **stand_in)
    with tempfile.TemporaryDirectory() as folder:
        graph = exported(then, folder)
        with mock.patch("urllib.request.urlopen", fake):
            return sync.Sync(graph).report(), fake


def table(record, name) -> dict:
    return next(t for t in record["tables"] if t["table"] == name)


def one_job(**values):
    """LINK_TABLES with the public_jobs row of one job ("Data engineer") changed after the export."""
    return {**LINK_TABLES, "public_jobs": [dict(r, **values) if r["resource_id"] == JOB_ROW_ORG else r
                                           for r in LINK_TABLES["public_jobs"]]}


class TheSameRows(unittest.TestCase):
    """An export measured against the rows it was made from."""

    @classmethod
    def setUpClass(cls):
        cls.record, _ = measured(LINK_TABLES)

    def test_nothing_is_behind_and_a_fresh_export_would_change_nothing(self):
        r = self.record
        self.assertEqual(r["cells"]["stale"], 0)
        self.assertEqual((r["statements"]["graph_only"], r["statements"]["database_only"]), (0, 0))
        self.assertEqual(r["questions"]["rows"], [])
        self.assertEqual(r["pct"], r["pct_after_export"])

    def test_withholding_a_link_table_changes_exactly_its_slots(self):
        # Two of its rows are written: one trained_on link and one evaluates link.
        self.assertEqual(table(self.record, "resource_links")["feeds"],
                         {"slots": ["evaluates", "trained_on"], "classes": []})

    def test_nothing_private_is_in_the_record(self):
        # public_jobs hands over its contact fields and the poster's auth user id (test_exporter's
        # job_row): counted and fingerprinted, never copied.
        text = json.dumps(self.record, ensure_ascii=False)
        for secret in (SECRET_EMAIL, SECRET_NAME, AUTH_UID):
            self.assertNotIn(secret, text)

    def test_live_holds_only_tables_that_had_rows_and_no_timestamp(self):
        live = self.record["live"]["tables"]
        self.assertIn("resources", live)
        self.assertNotIn("grants", live)          # no rows: a table the public key reads as empty may be private
        self.assertEqual(live["public_jobs"]["created"], "created_at")     # read, to date a row added since
        for name, t in live.items():
            self.assertEqual({"created_at", "updated_at"} & set(t["cols"]), set(), name)

    def test_live_holds_a_table_with_no_id_as_a_sorted_list_of_whole_rows(self):
        links = self.record["live"]["tables"]["resource_links"]
        self.assertIsNone(links["key"])
        self.assertEqual(links["rows"], sorted(links["rows"]))
        self.assertEqual(len(links["rows"]), len(LINK_TABLES["resource_links"]))

    def test_live_asks_for_pages_within_bounds(self):
        for name, t in self.record["live"]["tables"].items():
            self.assertTrue(25 <= t["page"] <= min(1000, t["count"] + 100), (name, t["page"], t["count"]))


class OneValueChanged(unittest.TestCase):
    """After the export, the database changed one job's kind (engineer -> faculty)."""

    @classmethod
    def setUpClass(cls):
        cls.record, _ = measured(LINK_TABLES, one_job(job_type="faculty"))

    def test_that_cell_is_behind_with_what_the_graph_and_the_database_hold(self):
        found = [(r["table"], r["column"], r["graph"], r["database"], r["new_row"]) for r in self.record["stale"]["rows"]]
        self.assertEqual(found, [("public_jobs", "job_type", ["engineer"], "faculty", False)])

    def test_the_statements_differ_on_that_slot_of_that_node(self):
        self.assertEqual(self.record["changes"]["rows"],
                         [{"node": str(BID[JOB_ROW_ORG]), "class": "Job", "label": "Data engineer", "state": "changed",
                           "slots": [{"slot": "job_type", "kind": "entity", "graph": ["engineer"], "database": ["faculty"],
                                      "source": [{"table": "public_jobs", "column": "job_type", "key": "id",
                                                  "row": "10000000" + JOB_ROW_ORG[8:]}]}]}])

    def test_the_graph_carries_less_than_a_fresh_export_would(self):
        self.assertLess(self.record["pct"], self.record["pct_after_export"])

    def test_a_question_that_reads_it_is_listed_with_the_rows_that_change(self):
        cq36 = next(q for q in self.record["questions"]["rows"] if q["id"] == "CQ36")      # jobs of each kind
        self.assertEqual((cq36["removed"], cq36["removed_rows"], cq36["added"], cq36["added_rows"]),
                         (1, [["engineer", "2"]], 2, [["engineer", "1"], ["faculty", "1"]]))

    def test_a_question_that_does_not_read_it_is_not_listed(self):
        # CQ18 names each job's organization: the same jobs, not their kind.
        self.assertNotIn("CQ18", [q["id"] for q in self.record["questions"]["rows"]])


class ARowAddedOrDeleted(unittest.TestCase):
    """A row the database has and the graph does not, and the other way round."""

    def test_an_added_row_is_a_new_node_whose_cells_are_behind(self):
        org, org_row = uid(201), uid(202)
        now = {**LINK_TABLES,
               "resources": LINK_TABLES["resources"] + [{"id": org, "resource_type": "organization", "name": "C COLLEGE"}],
               "organizations": LINK_TABLES["organizations"] + [{"id": org_row, "resource_id": org,
                                                                 "url": "https://c.example.org"}]}
        record, _ = measured(LINK_TABLES, now)
        node = str(BID[org])
        self.assertEqual(sorted((r["node"], r["table"], r["column"], r["new_row"]) for r in record["stale"]["rows"]),
                         [(node, "organizations", "url", True), (node, "resources", "name", True),
                          (node, "resources", "resource_type", True)])
        self.assertEqual(record["nodes"]["new"], 1)
        self.assertEqual([(r["node"], r["state"]) for r in record["changes"]["rows"]], [(node, "new")])

    def test_a_deleted_row_is_a_node_gone_and_no_cell_is_behind(self):
        now = {**LINK_TABLES, "resources": [r for r in LINK_TABLES["resources"] if r["id"] != JOB_BARE]}
        record, _ = measured(LINK_TABLES, now)
        self.assertEqual(record["nodes"]["gone"], 1)
        self.assertEqual([(r["node"], r["state"]) for r in record["changes"]["rows"]], [(str(BID[JOB_BARE]), "gone")])
        self.assertEqual(record["stale"]["rows"], [])


def slot_of(record, node, slot) -> dict:
    """The entry for one slot of one node in the record's `changes`."""
    row = next(r for r in record["changes"]["rows"] if r["node"] == str(node))
    return next(s for s in row["slots"] if s["slot"] == slot)


class WhereADifferenceComesFrom(unittest.TestCase):
    """Each slot that differs is an entity difference or an edge, with the database cells or link-table
    rows behind it, named by table, column and key: what a curator asks the database to check it."""

    def test_links_added_and_removed_in_resource_links_name_the_row_by_its_two_ends(self):
        links = [r for r in LINK_TABLES["resource_links"] if r["subject_id"] != MODEL]
        record, _ = measured(LINK_TABLES, {**LINK_TABLES, "resource_links": links + [
            {"subject_id": BENCHMARK, "predicate": "evaluates", "object_id": MODEL}]})
        ends = ["subject_id", "object_id"]
        self.assertEqual(slot_of(record, BID[MODEL], "trained_on"),
                         {"slot": "trained_on", "kind": "edge", "graph": [{"id": str(BID[DATASET]), "label": "Pose dataset"}],
                          "database": [], "source": [{"table": "resource_links", "columns": ends, "to": str(BID[DATASET]),
                                                      "row": {"subject_id": MODEL, "predicate": "trained_on", "object_id": DATASET}}]})
        self.assertEqual(slot_of(record, BID[BENCHMARK], "evaluates")["source"],
                         [{"table": "resource_links", "columns": ends, "to": str(BID[MODEL]),
                           "row": {"subject_id": BENCHMARK, "predicate": "evaluates", "object_id": MODEL}}])

    def test_a_poster_link_counts_as_a_link_and_names_its_row_by_the_two_spine_ids(self):
        # public_job_posters (#575): a link table whose slot is fixed (posted_by), not named by a column.
        record = measured(LINK_TABLES)[0]
        line = table(record, "public_job_posters")
        self.assertEqual((line["links"], line["in_sync"], line["feeds"]),
                         (4, 1, {"slots": ["posted_by"], "classes": []}))
        self.assertNotIn("columns", line)
        record, _ = measured(LINK_TABLES, {**LINK_TABLES, "public_job_posters": [
            {"job_resource_id": JOB_ROW_ORG, "poster_resource_id": PAT}]})
        ends = ["job_resource_id", "poster_resource_id"]
        self.assertEqual(slot_of(record, BID[JOB_SPINE_ORG], "posted_by"),
                         {"slot": "posted_by", "kind": "edge", "graph": [{"id": str(BID[PAT]), "label": "Pat Poster"}],
                          "database": [], "source": [{"table": "public_job_posters", "columns": ends, "to": str(BID[PAT]),
                                                      "row": {"job_resource_id": JOB_SPINE_ORG, "poster_resource_id": PAT}}]})
        self.assertEqual(slot_of(record, BID[JOB_ROW_ORG], "posted_by")["source"],
                         [{"table": "public_job_posters", "columns": ends, "to": str(BID[PAT]),
                           "row": {"job_resource_id": JOB_ROW_ORG, "poster_resource_id": PAT}}])

    def test_links_added_and_removed_in_a_join_table_name_the_row_by_its_two_ids(self):
        def joined(*pairs):
            return {**LINK_TABLES, "investigator_organizations": [
                {"id": uid(310 + i), "investigator_id": inv, "organization_id": org} for i, (inv, org) in enumerate(pairs)]}

        record, _ = measured(joined((PAT_ID, ORG_A_ID), (OLU_ID, ORG_B_ID)), joined((PAT_ID, ORG_B_ID), (OLU_ID, ORG_B_ID)))
        cols = ["organization_id", "investigator_id"]
        gone, added = slot_of(record, BID[ORG_A], "members"), slot_of(record, BID[ORG_B], "members")
        self.assertEqual((gone["kind"], gone["database"]), ("edge", []))
        self.assertEqual(gone["source"], [{"table": "investigator_organizations", "columns": cols, "to": str(BID[PAT]),
                                           "row": {"organization_id": ORG_A_ID, "investigator_id": PAT_ID}}])
        self.assertEqual(added["source"], [{"table": "investigator_organizations", "columns": cols, "to": str(BID[PAT]),
                                            "row": {"organization_id": ORG_B_ID, "investigator_id": PAT_ID}}])

    def test_a_new_role_names_the_row_that_mints_it_and_the_cell_its_link_comes_from(self):
        role = uid(301)
        record, _ = measured(LINK_TABLES, {**LINK_TABLES, "grant_investigators": [
            {"id": role, "investigator_id": PAT_ID, "grant_id": None, "role": "pi", "role_source": "curator"}]})
        node = BID["role/" + role]
        self.assertEqual(slot_of(record, node, "rdf:type")["source"],
                         [{"table": "grant_investigators", "column": "id", "key": "id", "row": role}])
        self.assertEqual(slot_of(record, node, "project_role")["source"],
                         [{"table": "grant_investigators", "column": "role", "key": "id", "row": role}])
        held = slot_of(record, node, "held_by")
        self.assertEqual((held["kind"], held["source"]), ("edge", [
            {"table": "grant_investigators", "column": "investigator_id", "key": "id", "row": role, "to": str(BID[PAT])}]))

    def test_a_new_record_names_its_spine_row_and_a_gone_one_names_nothing(self):
        org = uid(201)
        record, _ = measured(LINK_TABLES, {**LINK_TABLES, "resources": [
            r for r in LINK_TABLES["resources"] if r["id"] != JOB_BARE] + [
            {"id": org, "resource_type": "organization", "name": "C COLLEGE"}]})
        self.assertEqual(slot_of(record, BID[org], "rdf:type"),
                         {"slot": "rdf:type", "kind": "entity", "graph": [], "database": ["ResearchOrganization"],
                          "source": [{"table": "resources", "column": "resource_type", "key": "id", "row": org}]})
        gone = next(r for r in record["changes"]["rows"] if r["node"] == str(BID[JOB_BARE]))
        self.assertEqual((gone["state"], [s["source"] for s in gone["slots"]]), ("gone", [[]] * len(gone["slots"])))

    def test_a_column_of_the_own_row_is_a_source_only_of_the_slots_its_cells_carry(self):
        # The call's resources.organization_id names the organization it is part_of_org, not its funder.
        then = {**FUNDER_TABLES, "funding_opportunity_orgs": [r for r in FUNDER_TABLES["funding_opportunity_orgs"]
                if not (r["funding_opportunity_id"] == CALL_ID and r["organization_id"] == ORG_A_ID)]}
        record, _ = measured(then, FUNDER_TABLES)
        self.assertEqual([s.get("table") for s in slot_of(record, BID[CALL], "funding_org")["source"]],
                         ["funding_opportunity_orgs"])

    def test_an_added_link_no_row_holds_names_no_row(self):
        # Set one is funded through its own award_numbers; grant_dandisets holds only Set two.
        ds, ds2, ds_id, ds2_id = uid(401), uid(402), uid(411), uid(412)

        def tables(award):
            sets = [{"id": ds, "resource_type": "dataset", "name": "Set one"},
                    {"id": ds2, "resource_type": "dataset", "name": "Set two"}]
            return {**FUNDER_TABLES, "resources": FUNDER_TABLES["resources"] + sets,
                    "dandisets": [{"id": ds_id, "resource_id": ds, "dandiset_id": "000001", "name": "Set one",
                                   "award_numbers": award},
                                  {"id": ds2_id, "resource_id": ds2, "dandiset_id": "000002", "name": "Set two",
                                   "award_numbers": []}],
                    "grant_dandisets": [{"id": uid(421), "grant_id": GRANT_ID, "dandiset_id": ds2_id}]}

        record, _ = measured(tables([]), tables(["R01XX000001"]))
        self.assertNotIn("grant_dandisets",
                         [s.get("table") for s in slot_of(record, BID[PROJECT], "funded_datasets")["source"]])


class AColumnTheExporterNeverWrites(unittest.TestCase):
    """public_jobs.description: the job's spine row has the description, so this column is never written."""

    def test_it_is_not_carried_does_not_count_as_behind_and_is_never_copied(self):
        was = LINK_TABLES["public_jobs"][0]["description"]
        record, _ = measured(LINK_TABLES, one_job(description="Rewritten after the export"))
        column, n = table(record, "public_jobs")["columns"]["description"], len(LINK_TABLES["public_jobs"])
        self.assertEqual((column["cells"], column["not_exported"], column["stale"]), (n, n, 0))
        self.assertEqual(record["cells"]["stale"], 0)
        text = json.dumps(record, ensure_ascii=False)
        for value in (was, "Rewritten after the export"):
            self.assertNotIn(value, text)


def one_dataset(species):
    """DATASET_SPECIES_TABLES with the species of its dataset of two species changed after the export."""
    return {**DATASET_SPECIES_TABLES, "dandisets": [dict(r, species=species) if r["id"] == uid(122) else r
                                                    for r in DATASET_SPECIES_TABLES["dandisets"]]}


class AValueTheDatabaseRemoved(unittest.TestCase):
    """The database still fills the cell, with less: the graph holds every value it has, and one more."""

    def test_the_cell_is_behind_while_the_graph_keeps_the_value_removed(self):
        record, _ = measured(DATASET_SPECIES_TABLES, one_dataset(["House mouse"]))
        found = [(r["table"], r["column"], r["database"], r["graph"]) for r in record["stale"]["rows"]]
        self.assertEqual(found, [("dandisets", "species", '["House mouse"]', ["Fruit Fly", "House Mouse"])])
        self.assertEqual(table(record, "dandisets")["columns"]["species"]["stale"], 1)
        self.assertLess(record["pct"], record["pct_after_export"])


class ACellTheDatabaseEmptied(unittest.TestCase):
    """The database emptied a cell the graph still holds values for."""

    @classmethod
    def setUpClass(cls):
        cls.before, _ = measured(DATASET_SPECIES_TABLES)
        cls.record, _ = measured(DATASET_SPECIES_TABLES, one_dataset(None))

    def test_it_is_one_cell_behind_with_the_database_side_empty(self):
        found = [(r["table"], r["column"], r["database"], r["graph"]) for r in self.record["stale"]["rows"]]
        self.assertEqual(found, [("dandisets", "species", "", ["Fruit Fly", "House Mouse"])])
        self.assertEqual(self.record["cells"]["stale"], 1)

    def test_it_stays_in_the_total_and_a_fresh_export_carries_it(self):
        self.assertEqual(self.record["cells"]["total"], self.before["cells"]["total"])
        self.assertEqual(self.record["pct_after_export"], self.before["pct_after_export"])
        self.assertLess(self.record["pct"], self.record["pct_after_export"])


def one_taxon(resource_id, value):
    """SPECIES_TAXON_ID_TABLES with one species' ncbi_taxon_id changed after the export."""
    return {**SPECIES_TAXON_ID_TABLES, "species": [dict(r, ncbi_taxon_id=value) if r["resource_id"] == resource_id else r
                                                   for r in SPECIES_TAXON_ID_TABLES["species"]]}


class AnNcbiTaxonId(unittest.TestCase):
    """species.ncbi_taxon_id (#593): the graph carries a "NCBITaxon:<id>" cell by the OBO IRI it writes,
    so the cell is in sync as exported and behind once the database changes it."""

    def test_as_exported_each_written_id_is_carried_and_none_is_behind(self):
        record, _ = measured(SPECIES_TAXON_ID_TABLES)
        column = table(record, "species")["columns"]["ncbi_taxon_id"]
        malformed = len(SPECIES_TAXON_ID_TABLES["species"]) - 3        # written as nothing: never carried
        self.assertEqual((column["in_sync"], column["stale"], column["not_exported"]), (2, 0, malformed))
        self.assertEqual(record["cells"]["stale"], 0)

    def test_an_id_changed_after_the_export_is_behind(self):
        record, _ = measured(SPECIES_TAXON_ID_TABLES, one_taxon(TX_MOUSE, "NCBITaxon:10116"))
        found = [(r["node"], r["table"], r["column"], r["database"]) for r in record["stale"]["rows"]]
        self.assertEqual(found, [(str(BID[TX_MOUSE]), "species", "ncbi_taxon_id", "NCBITaxon:10116")])
        self.assertLess(record["pct"], record["pct_after_export"])

    def test_an_id_the_database_filled_after_the_export_is_behind(self):
        then = one_taxon(TX_FISH, None)
        record, _ = measured(then, SPECIES_TAXON_ID_TABLES)
        found = [(r["node"], r["column"], r["database"]) for r in record["stale"]["rows"]]
        self.assertEqual(found, [(str(BID[TX_FISH]), "ncbi_taxon_id", "NCBITaxon:7955")])


class GroupConcat(unittest.TestCase):
    """A GROUP_CONCAT cell lists its parts in the order the store gave them, which two loads of one
    graph do not share. sync.settled() puts them in order, so a question does not read as changed."""

    def test_its_parts_in_another_order_are_the_same_answer(self):
        q = {"sparql": 'SELECT ?name (GROUP_CONCAT(DISTINCT ?grant; separator=", ") AS ?projects) WHERE {}',
             "columns": ["name", "projects"], "rows": [["A", "R01, R34"]]}
        self.assertEqual(sync.settled(q), sync.settled({**q, "rows": [["A", "R34, R01"]]}))
        self.assertNotEqual(sync.settled(q), sync.settled({**q, "rows": [["A", "R01, U01"]]}))

    def test_every_question_writes_it_in_the_form_settled_reads(self):
        # Written another way, its parts are left as they came, and the question reads as changed on every run.
        questions = yaml.safe_load(quality.KGQuality.DEFAULT_CQS.read_text(encoding="utf-8"))["questions"]
        if quality.KGQuality.DEFAULT_CQS_PROPOSED.exists():
            questions += yaml.safe_load(quality.KGQuality.DEFAULT_CQS_PROPOSED.read_text(encoding="utf-8"))["questions"]
        for q in questions:
            written = len(re.findall("GROUP_CONCAT", q["sparql"], re.I))
            self.assertEqual(len(sync.CONCAT.findall(q["sparql"])), written, q["id"])


class Fingerprints(unittest.TestCase):
    """What the page's live check compares the rows it reads with."""

    def test_every_vector_is_what_the_fixture_says(self):
        wrong = [v["enc"] for v in json.loads(VECTORS.read_text(encoding="ascii"))
                 if (sync.enc(v["value"]), sync.fingerprint(v["value"]), sync.empty(v["value"]))
                 != (v["enc"], v["print"], v["empty"])]
        self.assertEqual(wrong, [], "kg/sync.py no longer gives these what the fixture says: --regenerate, "
                                    "then make the page match")

    def test_a_hidden_row_has_no_status(self):
        hidden = next(r["id"] for r in DATASET_SPECIES_TABLES["dandisets"] if r.get("hidden"))
        row = measured(DATASET_SPECIES_TABLES)[0]["live"]["tables"]["dandisets"]["rows"][hidden]
        self.assertEqual(set(row.split("|")[1]), {"-"})

    def test_only_what_the_graph_carries_is_fingerprinted(self):
        # A fingerprint of a value the graph never holds keeps that value: a flag falls to two guesses,
        # a six-digit id to a million. So no column with no cell in sync or behind, and of a hidden
        # row nothing but the flag.
        record, _ = measured(LIVE_TABLES)
        for name, t in record["live"]["tables"].items():
            columns = table(record, name).get("columns")
            if columns is None:
                continue
            for c, kind in zip(t["cols"], t["kinds"]):
                if kind == "f" and c != t["hide"]:
                    self.assertGreater(columns[c]["in_sync"] + columns[c]["stale"], 0, (name, c))
        self.assertNotIn("description", record["live"]["tables"]["public_jobs"]["cols"])
        ds = record["live"]["tables"]["dandisets"]
        hidden = next(r["id"] for r in LIVE_TABLES["dandisets"] if r.get("hidden"))
        prints = ds["rows"][hidden].split("|")[0]
        self.assertEqual([prints[8 * i:8 * i + 8] for i, c in enumerate(ds["cols"]) if c != "hidden"],
                         ["--------"] * (len(ds["cols"]) - 1))


def bookkept() -> dict:
    """LIVE_TABLES with bookkeeping a database keeps beside the facts (roundtrip.NOT_FACTS): a
    resource's metadata blob, when each dataset was last synced, and the flag of each dataset shown."""
    return {**LIVE_TABLES,
            "resources": [dict(r, metadata={"source_table": "dandisets", "source": "dandi"}) if i == 0 else r
                          for i, r in enumerate(LIVE_TABLES["resources"])],
            "dandisets": [r if r.get("hidden") else dict(r, hidden=False, last_synced_at="2026-11-30T00:00:00+00:00")
                          for r in LIVE_TABLES["dandisets"]]}


class BookkeepingIsNotAFact(unittest.TestCase):
    """A column the database keeps for its own bookkeeping (roundtrip.NOT_FACTS) is no fact about the
    entity: no cell of it is counted, and the live check neither counts nor fingerprints it as one."""

    @classmethod
    def setUpClass(cls):
        cls.plain, _ = measured(LIVE_TABLES)
        cls.record, _ = measured(bookkept())

    def test_its_cells_are_not_counted(self):
        self.assertNotIn("metadata", table(self.record, "resources")["columns"])
        for c in ("hidden", "last_synced_at"):
            self.assertNotIn(c, table(self.record, "dandisets")["columns"])
        self.assertEqual(self.record["cells"], self.plain["cells"])
        self.assertEqual(self.record["pct"], self.plain["pct"])

    def test_the_live_check_does_not_count_or_fingerprint_it(self):
        ds = self.record["live"]["tables"]["dandisets"]
        self.assertNotIn("last_synced_at", ds["cols"])
        self.assertEqual(ds["kinds"][ds["cols"].index("hidden")], "k")      # still read, as the hide flag
        self.assertNotIn("metadata", self.record["live"]["tables"]["resources"]["cols"])

    def test_every_entry_names_a_column_of_a_measured_table_and_none_is_structural(self):
        types = (HERE.parent / "src" / "integrations" / "supabase" / "types.ts").read_text(encoding="utf-8")

        def columns(name):                      # the table's columns as types.ts and the exporter's reads know them
            block = re.search(r"\n      " + name + r": \{\n        Row: \{\n(.*?)\n        \}", types, re.S)
            known = set(re.findall(r"^\s+(\w+):", block.group(1), re.M)) if block else set()
            return known | set(bbqs_kg.PUBLIC_COLUMNS.get(name, "").split(","))

        for name, column in roundtrip.NOT_FACTS:
            self.assertIn(name, roundtrip.TABLES, (name, column))
            self.assertNotIn(name, roundtrip.LINKS, (name, column))
            self.assertIn(column, columns(name), (name, column))
            self.assertNotIn(column, roundtrip.STRUCTURAL, (name, column))
            self.assertTrue(roundtrip.NOT_FACTS[(name, column)].strip(), (name, column))


DRAFT_API = "https://api.dandi.invalid/api/dandisets/000901/versions/draft/"
VERSION_API = "https://api.dandi.invalid/api/dandisets/000902/versions/0.261015.2324/"
VERSION_NEUROSIFT = "https://neurosift.invalid/dandiset/000902?dandisetVersion=0.261015.2324&staging=ember"


def blobbed(tables) -> dict:
    """`tables` (LIVE_TABLES or one made from it) with cells only part of which, or only some of which,
    are facts (roundtrip.FACT_PART): a resource's metadata blob of bookkeeping keys alone (two), two that also
    copy a column the graph carries (each paper's pmid), and one that holds a fact found nowhere else (a
    job's place); a dataset's API URL for the draft, and its API and Neurosift URLs for a published version."""
    blobs = {PAT: {"source_table": "investigators", "source_id": uid(301)},
             PUBLISHED: {"source_table": "publications", "source_id": uid(302), "pmid": "200001"},
             PREPRINT: {"source_table": "publications", "pmid": "200002"},
             DS_MOUSE: {"source": "ember", "dandiset_id": "000901"},       # a STRUCTURAL name: no fact either
             JOB_BARE: {"source_table": "jobs", "location": "A Town, ST"}}
    urls = {DS_MOUSE: {"api_url": DRAFT_API, "neurosift_url": None},
            DS_TWO: {"api_url": VERSION_API, "neurosift_url": VERSION_NEUROSIFT}}
    return {**tables,
            "resources": [dict(r, metadata=blobs[r["id"]]) if r["id"] in blobs else r for r in tables["resources"]],
            "dandisets": [dict(r, **urls[r["resource_id"]]) if r.get("resource_id") in urls else r
                          for r in tables["dandisets"]]}


class PartOfACellIsAFact(unittest.TestCase):
    """roundtrip.FACT_PART (#576): a metadata blob counts by its keys that are not bookkeeping, so a fact
    found only there stays in the measure and is not carried, while a copy of a carried column is carried;
    a dataset's URL counts only when it names a published version, which no other column holds."""

    @classmethod
    def setUpClass(cls):
        cls.record, _ = measured(blobbed(LIVE_TABLES))

    def test_a_blob_counts_once_per_row_with_a_fact_and_is_carried_only_when_its_facts_are(self):
        meta = table(self.record, "resources")["columns"]["metadata"]
        self.assertEqual({k: meta[k] for k in ("cells", "in_sync", "not_exported")},
                         {"cells": 3, "in_sync": 2, "not_exported": 1})     # the pmid copies; the job's place
        self.assertEqual(meta["slots"], ["pmid"])

    def test_a_published_version_s_urls_count_and_are_not_carried_and_the_draft_s_does_not(self):
        columns = table(self.record, "dandisets")["columns"]
        for c in ("api_url", "neurosift_url"):
            self.assertEqual({k: columns[c][k] for k in ("cells", "in_sync", "not_exported")},
                             {"cells": 1, "in_sync": 0, "not_exported": 1}, c)

    def test_the_live_check_leaves_out_the_no_fact_cells_too(self):
        # Read again unchanged, the page counts what the record does (tests/guards/kg-sync-live runs it).
        res = self.record["live"]["tables"]["resources"]
        self.assertIn("metadata", res["cols"])
        self.assertEqual(res["kinds"][res["cols"].index("metadata")], "f")
        self.assertEqual(self.record["live"]["tables"]["dandisets"]["unread"], 2)

    def test_a_blob_whose_last_fact_was_removed_counts_no_cell(self):
        # Since the export, the paper's blob kept only bookkeeping and its pmid was emptied: the pmid is
        # one cell behind, with nothing in it; the blob is no cell at all, not a second one behind.
        then = blobbed(LIVE_TABLES)
        now = {**then, "resources": [dict(r, metadata={"source_table": "publications"}) if r["id"] == PUBLISHED else r
                                     for r in then["resources"]],
               "publications": [dict(r, pmid=None) if r["resource_id"] == PUBLISHED else r for r in then["publications"]]}
        record, _ = measured(then, now)
        meta = table(record, "resources")["columns"]["metadata"]
        self.assertEqual({k: meta[k] for k in ("cells", "in_sync", "stale")}, {"cells": 2, "in_sync": 1, "stale": 0})
        pmid = table(record, "publications")["columns"]["pmid"]
        self.assertEqual({k: pmid[k] for k in ("cells", "stale")}, {"cells": 2, "stale": 1})

    def test_every_entry_names_a_fact_column_of_a_measured_table(self):
        for name, column in roundtrip.FACT_PART:
            self.assertIn(name, roundtrip.TABLES, (name, column))
            self.assertNotIn((name, column), roundtrip.NOT_FACTS)
            self.assertNotIn(column, roundtrip.STRUCTURAL)
            self.assertIn(column, bbqs_kg.PUBLIC_COLUMNS[name].split(","), (name, column))


class TheLiveFixture(unittest.TestCase):
    def test_sync_live_still_gives_the_fixture(self):
        self.assertEqual(LIVE.read_text(encoding="ascii"), live(),
                         "kg/sync.py no longer writes `live` as the fixture says: --regenerate, then make the page's "
                         "<sync-live> block read the new format")


class TheRecordOnThePage(unittest.TestCase):
    """quality.py --sync puts a record on the page only when it was measured on that export, and its
    fingerprints (`live`) only in the artifact fragment, the copy that can read the database again."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        cls.graph = exported(LINK_TABLES, cls.folder)
        with mock.patch("urllib.request.urlopen", Counted(LINK_TABLES)):
            cls.record = sync.Sync(cls.graph).report()
        cls.record_file = cls.folder / "sync.json"
        cls.record_file.write_text(json.dumps(cls.record), encoding="utf-8")

    def test_a_record_of_another_export_is_left_out(self):
        other = self.folder / "other.ttl"
        other.write_text(self.graph.read_text(encoding="utf-8") + "# the same graph in another file\n", encoding="utf-8")
        self.assertIsNone(quality.KGQuality(other, sync_file=self.record_file).sync())
        self.assertEqual(quality.KGQuality(self.graph, sync_file=self.record_file).sync(), self.record)

    def test_the_fingerprints_go_in_the_fragment_only(self):
        q, page, fragment = self.folder / "q.json", self.folder / "page.html", self.folder / "fragment.html"
        result = CliRunner().invoke(quality.main, [str(self.graph), "--sync", str(self.record_file), "--json", str(q),
                                                   "--html", str(page), "--fragment", str(fragment)])
        self.assertEqual(result.exit_code, 0, result.output)

        def carried(path):                         # the report a page holds: const REPORT = {...};
            text = path.read_text(encoding="utf-8")
            return json.JSONDecoder().raw_decode(text, text.index("const REPORT = ") + len("const REPORT = "))[0]

        public = {k: v for k, v in self.record.items() if k != "live"}
        self.assertEqual(json.loads(q.read_text(encoding="utf-8"))["sync"], public)
        self.assertEqual(carried(page)["sync"], public)
        self.assertEqual(carried(fragment)["sync"], self.record)


class TheRoundTrip(unittest.TestCase):
    """kg/sync.py judges cells with roundtrip.RoundTrip.checked(), and the round trip's table() is now
    built on it. On these rows table() still gives what it gave before checked() existed (dev's
    kg/roundtrip.py, run on the same fixture, 2026-12-15): a hidden row, a species carried through
    the forms the exporter resolves, a resource_type carried as rdf:type, a column it drops."""

    BEFORE = {
        "resources": {"table": "resources", "readable": True, "rows": 17, "noded": 17, "cells": 34, "carried": 34,
                      "pct": 100.0, "columns": {"name": {"cells": 17, "carried": 17, "pct": 100.0, "examples": []},
                                                "resource_type": {"cells": 17, "carried": 17, "pct": 100.0, "examples": []}}},
        "dandisets": {"table": "dandisets", "readable": True, "rows": 5, "hidden": 1, "noded": 4, "cells": 7, "carried": 6,
                      "pct": 85.7, "columns": {"name": {"cells": 4, "carried": 4, "pct": 100.0, "examples": []},
                                               "species": {"cells": 3, "carried": 2, "pct": 66.7,
                                                           "examples": ["['Unidentified']"]}}},
        "species": {"table": "species", "readable": True, "rows": 2, "noded": 2, "cells": 4, "carried": 2, "pct": 50.0,
                    "columns": {"common_name": {"cells": 2, "carried": 2, "pct": 100.0, "examples": []},
                                "name": {"cells": 2, "carried": 0, "pct": 0.0, "examples": ["Mouse", "Drosophila"]}}},
    }

    def test_table_gives_what_it_gave_before(self):
        with tempfile.TemporaryDirectory() as folder:
            graph = exported(DATASET_SPECIES_TABLES, folder)
            with mock.patch("urllib.request.urlopen", FakePostgrest(DATASET_SPECIES_TABLES)):
                trip = roundtrip.RoundTrip(graph)
                self.assertEqual({name: trip.table(name) for name in self.BEFORE}, self.BEFORE)


class TheRead(unittest.TestCase):
    """How the database is read."""

    def test_the_public_key_whatever_supabase_key_says(self):
        # The record is public, so it measures what the public key reads.
        with mock.patch.dict(os.environ, {"SUPABASE_KEY": "a-key-that-reads-more"}):
            _, fake = measured(LINK_TABLES)
        self.assertTrue(fake.sent)
        self.assertEqual([h for h in fake.sent if "a-key-that-reads-more" in str(h)], [])

    def test_a_table_the_database_has_more_rows_of_than_were_read_is_listed(self):
        record, _ = measured(LINK_TABLES, counts={"organizations": 9})
        self.assertEqual(record["truncated"], ["organizations"])


def vectors() -> str:
    """kg-sync-vectors.json as kg/sync.py gives it now. Each value stays as the file writes it: 1e400
    reads back as inf, which json would write as Infinity."""
    lines = []
    for line in VECTORS.read_text(encoding="ascii").splitlines()[1:-1]:
        value, end = json.JSONDecoder().raw_decode(line, len('  {"value": '))
        found = {"enc": sync.enc(value), "print": sync.fingerprint(value), "empty": sync.empty(value)}
        lines.append(line[:end] + ", " + json.dumps(found)[1:])
    return "[\n" + ",\n".join(lines) + "\n]\n"


# The database of kg-sync-live.json: the link fixture with the datasets and their species. Between
# them its tables have a key and a created_at column, fact and structural columns, empty cells, a list
# value, a hidden row (dandisets) and a table with no key (species_aliases). It is measured against
# itself with one job's kind emptied since: a cell behind with nothing in it. blobbed() adds cells that
# hold no fact in a fact column (a metadata blob of bookkeeping keys, a draft's URL).
LIVE_TABLES = {**LINK_TABLES, "resources": LINK_RESOURCES + DATASET_SPECIES_TABLES["resources"][len(RESOURCES):],
               **{k: DATASET_SPECIES_TABLES[k] for k in ("species", "species_aliases", "dandisets")}}
LIVE_NOW = {**LIVE_TABLES, "public_jobs": [dict(r, job_type=None) if r["resource_id"] == JOB_TEXT else r
                                           for r in LIVE_TABLES["public_jobs"]]}


def live() -> str:
    """kg-sync-live.json as kg/sync.py gives it now: four tables' `live` entries, their lines in the
    record's `tables` (what each column carries and feeds) and their rows as the page would read them.
    measured_at is fixed, after every created_at in the rows, so the file is stable."""
    then, now = blobbed(LIVE_TABLES), blobbed(LIVE_NOW)
    record, _ = measured(then, now)
    tables = {name: record["live"]["tables"][name] for name in ("public_jobs", "dandisets", "species_aliases", "resources")}
    rows = {name: [{c: r.get(c) for c in t["path"].partition("select=")[2].split(",")} for r in now[name]]
            for name, t in tables.items()}
    return json.dumps({"measured_at": "2026-12-01T00:00:00+00:00", "tables": tables,
                       "lines": {name: table(record, name) for name in tables}, "rows": rows}, indent=1) + "\n"


# Each fixture that is what kg/sync.py gives, and what writes it: --regenerate writes them all.
GENERATED = {VECTORS: vectors, LIVE: live}

if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        for path, text in GENERATED.items():
            path.write_bytes(text().encode("ascii"))
            print(f"wrote {path.relative_to(HERE.parent)}")
        sys.exit(0)
    unittest.main(verbosity=1)
