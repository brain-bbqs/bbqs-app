#!/usr/bin/env python3
"""Tests for the exporter (kg/bbqs_kg.py), run against a stand-in for Supabase's REST API.

    python kg/test_exporter.py        # needs only kg/requirements.txt (rdflib, PyYAML)

Nothing leaves the machine: urllib.request.urlopen is replaced by a PostgREST in miniature that
serves the rows each test gives it, and answers for a missing or refused table the way PostgREST
does. What is checked is the graph export() writes: jobs from the public_jobs view, who posted each
one from public_job_posters (a link to an Investigator node, #575), the link-don't-copy rule for a
job's institution, that nothing private is written whatever a view hands over, and that a view that
is missing or refused is skipped with a note instead of failing the export. The stand-in serves the objects anon reads column
by column (20261117190000) as PostgREST does: select=* or a private column is refused, so the
exporter must name public columns (PUBLIC_COLUMNS). The competency questions about jobs (CQ18,
CQ35, CQ36, CQ37) are then asked of that graph, so a question and the exporter cannot drift apart.
The curated links in resource_links (a published paper's revision_of its preprint among them) are
written only between two nodes and only for a predicate the schema has, an ORCID is written in
its one form whatever case its X has, and kg/roundtrip.py counts those links as links. A
publication's authors, citations, RCR and keywords are written in their slots' datatypes, and an
author_orcids cell counts as carried when every author's ORCID is linked from the paper and the name
is in its authors (#577); a number is carried only by its own slot.
A dandiset's license and access are written as stored, its file count and size as xsd:integer,
and a hidden dandiset writes nothing (#578). A funding call's due dates, tags, participating
organizations, budget and notes are written one literal per item, the budget as xsd:float (#580).
A species' order, family and genus are written as strings, and a null writes nothing (#581).
An announcement's body and link are written, a site path as it is, the link as xsd:anyURI (#582).
A species' NCBI taxon id is written as its OBO NCBITaxon IRI, and a malformed or missing id writes
nothing (#593). The provenance questions and shapes #12, #15, #18 and #19 read as internal build
only on an anon export, not as missing data, and the gate counts the same (#575).
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

import yaml
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bbqs_kg import BBQS, BID, PUBLIC_COLUMNS, BBQSKnowledgeGraph  # noqa: E402
from roundtrip import RoundTrip  # noqa: E402

# The columns anon may not read, as the migration that hides them lists them (its kg_private_from_anon
# rows). The export never asks for projects.metadata either.
HIDE_MIGRATIONS = [HERE.parent / "supabase" / "migrations" / "20261117190000_hide_private_columns_from_anon.sql"]


def private_from_anon() -> dict:
    """object -> the columns the migrations take from anon, read from their kg_private_from_anon rows."""
    private = {}
    for path in HIDE_MIGRATIONS:
        sql = path.read_text(encoding="utf8")
        block = sql[sql.index("INSERT INTO kg_private_from_anon"):]
        block = block[:block.index(";")]
        for obj, col in re.findall(r"\(\s*'([a-z_]+)',\s*'([a-z_]+)',\s*'", block):
            private.setdefault(obj, set()).add(col)
    return private


PRIVATE_FROM_ANON = private_from_anon()


def uid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


# Spine rows (resources.id) and the detail rows' own ids.
ORG_A, ORG_B = uid(1), uid(2)                       # organizations' spine rows
ORG_A_ID, ORG_B_ID, ORG_NOWHERE_ID = uid(11), uid(12), uid(13)   # organizations.id (the last has no row)
PAT, OLU = uid(21), uid(22)                         # investigators' spine rows
PAT_ID, OLU_ID = uid(31), uid(32)                   # investigators.id
JOB_SPINE_ORG = uid(41)    # its spine row names organization A; its jobs row names A too, in other words
JOB_ROW_ORG = uid(42)      # no organization on the spine row; the jobs row names organization B
JOB_TEXT = uid(43)         # no organization anywhere: the institution is kept as written
JOB_UNKNOWN_ORG = uid(44)  # the jobs row names an organization id no organizations row has
JOB_NO_NAME = uid(45)      # no organization, and an institution that is only spaces
JOB_BARE = uid(46)         # a job with a spine row and no public_jobs row
NOT_A_JOB = uid(51)        # a public_jobs row pointing at a spine row that is not a job
AUTH_UID = "a5a5a5a5-0000-4000-8000-0000000000aa"   # jobs.posted_by, an auth user id: never in the graph
SECRET_EMAIL, SECRET_NAME = "pat.poster@example.invalid", "Pat Poster (contact)"

RESOURCES = [
    {"id": ORG_A, "resource_type": "organization", "name": "UNIVERSITY OF A"},
    {"id": ORG_B, "resource_type": "organization", "name": "B INSTITUTE"},
    {"id": PAT, "resource_type": "investigator", "name": "Pat Poster"},
    {"id": OLU, "resource_type": "investigator", "name": "Olu Other"},
    {"id": JOB_SPINE_ORG, "resource_type": "job", "name": "Postdoc in vision", "organization_id": ORG_A_ID},
    {"id": JOB_ROW_ORG, "resource_type": "job", "name": "Data engineer"},
    {"id": JOB_TEXT, "resource_type": "job", "name": "Lab technician"},
    {"id": JOB_UNKNOWN_ORG, "resource_type": "job", "name": "Research scientist"},
    {"id": JOB_NO_NAME, "resource_type": "job", "name": "PhD student"},
    {"id": JOB_BARE, "resource_type": "job", "name": "Intern"},
    {"id": NOT_A_JOB, "resource_type": "announcement", "name": "Retreat"},
]
ORGANIZATIONS = [{"id": ORG_A_ID, "resource_id": ORG_A, "url": "https://a.example.org"},
                 {"id": ORG_B_ID, "resource_id": ORG_B}]
INVESTIGATORS_PUBLIC = [{"id": PAT_ID, "resource_id": PAT, "name": "Pat Poster"},
                        {"id": OLU_ID, "resource_id": OLU, "name": "Olu Other"}]


def job_row(resource_id, institution, organization_id=None, **more):
    """A public_jobs row, carrying the private columns a careless view might leak as well: the
    exporter must take only the columns it means to."""
    return {"id": "10000000" + resource_id[8:], "resource_id": resource_id, "title": "(the spine has the name)",
            "institution": institution, "organization_id": organization_id, "department": None, "location": None,
            "job_type": "postdoc", "description": "(the spine has the description)", "application_url": None,
            "expires_at": None, "is_active": True, "created_at": "2026-11-01T00:00:00+00:00",
            "updated_at": "2026-11-02T00:00:00+00:00",
            "contact_name": SECRET_NAME, "contact_email": SECRET_EMAIL, "posted_by": AUTH_UID, **more}


PUBLIC_JOBS = [
    job_row(JOB_SPINE_ORG, "Univ. of A", ORG_A_ID, department="Psychology", location="Boston, MA",
            application_url="https://jobs.a.example.org/123", expires_at="2026-12-31T23:59:59+00:00"),
    job_row(JOB_ROW_ORG, "B Inst.", ORG_B_ID, job_type="engineer", is_active=False),
    job_row(JOB_TEXT, "Lab of Nowhere", job_type="engineer", expires_at="next spring"),
    job_row(JOB_UNKNOWN_ORG, "Elsewhere University", ORG_NOWHERE_ID, job_type="research_scientist"),
    job_row(JOB_NO_NAME, "   ", job_type="phd", is_active=None),
    job_row(NOT_A_JOB, "Somewhere", ORG_A_ID, job_type="faculty"),
    job_row(uid(99), "Gone", ORG_A_ID, job_type="faculty"),          # a resource_id no resources row has
]
PUBLIC_JOB_POSTERS = [
    {"job_resource_id": JOB_SPINE_ORG, "poster_resource_id": PAT},
    {"job_resource_id": JOB_TEXT, "poster_resource_id": ORG_A},     # not a person: no link
    {"job_resource_id": NOT_A_JOB, "poster_resource_id": OLU},      # not a job: no link
    {"job_resource_id": uid(99), "poster_resource_id": PAT},        # no such node: no link
]
TABLES = {"resources": RESOURCES, "organizations": ORGANIZATIONS, "investigators_public": INVESTIGATORS_PUBLIC,
          "public_jobs": PUBLIC_JOBS, "public_job_posters": PUBLIC_JOB_POSTERS}

# resource_links: each row names two spine rows (resources.id) and a predicate.
MODEL, DATASET, PUBLISHED, PREPRINT, BENCHMARK, SOFTWARE, LEGACY_PROJECT = (uid(n) for n in range(61, 68))
DELETED = uid(97)                    # a resources row that is gone (resource_links cascades, but a stale read may not)
LINK_RESOURCES = RESOURCES + [
    {"id": MODEL, "resource_type": "ml_model", "name": "Pose model"},
    {"id": DATASET, "resource_type": "dataset", "name": "Pose dataset"},
    {"id": PUBLISHED, "resource_type": "publication", "name": "Mapping behavior across species"},
    {"id": PREPRINT, "resource_type": "publication", "name": "Mapping behavior across species"},
    {"id": BENCHMARK, "resource_type": "benchmark", "name": "Pose leaderboard"},
    {"id": SOFTWARE, "resource_type": "software", "name": "Pose tracker"},
    {"id": LEGACY_PROJECT, "resource_type": "project", "name": "A legacy project row (never a node)"},
]
RESOURCE_LINKS = [
    {"subject_id": PUBLISHED, "predicate": "revision_of", "object_id": PREPRINT},
    {"subject_id": MODEL, "predicate": "trained_on", "object_id": DATASET},
    {"subject_id": BENCHMARK, "predicate": "evaluates", "object_id": SOFTWARE},
    {"subject_id": BENCHMARK, "predicate": "uses_software", "object_id": SOFTWARE},     # not a resource_links predicate
    {"subject_id": BENCHMARK, "predicate": "evaluates", "object_id": DELETED},           # no node at that end
    {"subject_id": LEGACY_PROJECT, "predicate": "produced", "object_id": DATASET},       # a type the spine skips
]
LOWER_X = "0000-0002-1825-009x"      # an ORCID iD whose check character is X, written in lower case
LINK_TABLES = {**TABLES, "resources": LINK_RESOURCES, "resource_links": RESOURCE_LINKS,
               "investigators_public": [{**INVESTIGATORS_PUBLIC[0], "orcid": f"https://orcid.org/{LOWER_X}"},
                                        INVESTIGATORS_PUBLIC[1]],
               "publications": [{"id": uid(71), "resource_id": PUBLISHED, "title": "Mapping behavior across species",
                                 "author_orcids": [LOWER_X], "pmid": "200001"},
                                {"id": uid(72), "resource_id": PREPRINT, "title": "Mapping behavior across species",
                                 "journal": "bioRxiv", "pmid": "200002"}]}


# funding_opportunity_orgs and project_software_tools (20261103130000, 20261103140000): a call's
# funders and the software a project uses, each row a pair of detail-table ids.
CALL, CALL_NO_ISSUER, PROJECT, TOOL_USED, TOOL_MADE, TOOL_UNUSED = (uid(n) for n in range(81, 87))
CALL_ID, CALL_NO_ISSUER_ID, GRANT_ID, PROJECT_ID = uid(91), uid(92), uid(93), uid(94)
TOOL_USED_ID, TOOL_MADE_ID, TOOL_UNUSED_ID = uid(95), uid(96), uid(98)
FUNDER_TABLES = {
    "resources": RESOURCES + [
        {"id": CALL, "resource_type": "funding", "name": "A call organization A issues", "organization_id": ORG_A_ID},
        {"id": CALL_NO_ISSUER, "resource_type": "funding", "name": "A call with no issuer on its spine row"},
        {"id": PROJECT, "resource_type": "grant", "name": "A project"},
        {"id": TOOL_USED, "resource_type": "software", "name": "Tracker"},
        {"id": TOOL_MADE, "resource_type": "software", "name": "Sorter"},
        {"id": TOOL_UNUSED, "resource_type": "software", "name": "Plotter"},
    ],
    "organizations": ORGANIZATIONS,
    "investigators_public": INVESTIGATORS_PUBLIC,
    "funding_opportunities": [{"id": CALL_ID, "resource_id": CALL, "fon": "RFA-XX-27-001"},
                              {"id": CALL_NO_ISSUER_ID, "resource_id": CALL_NO_ISSUER, "fon": "RFA-XX-27-002"}],
    "funding_opportunity_orgs": [
        {"funding_opportunity_id": CALL_ID, "organization_id": ORG_A_ID},           # the issuer is a funder too
        {"funding_opportunity_id": CALL_ID, "organization_id": ORG_B_ID},
        {"funding_opportunity_id": CALL_NO_ISSUER_ID, "organization_id": ORG_B_ID},
        {"funding_opportunity_id": CALL_ID, "organization_id": ORG_NOWHERE_ID},     # no such organization
        {"funding_opportunity_id": uid(90), "organization_id": ORG_A_ID},           # no such call
    ],
    "grants": [{"id": GRANT_ID, "resource_id": PROJECT, "grant_number": "R01XX000001", "title": "A project"}],
    "projects": [{"id": PROJECT_ID, "grant_number": "R01XX000001"}],
    "software_tools": [{"id": TOOL_USED_ID, "resource_id": TOOL_USED}, {"id": TOOL_MADE_ID, "resource_id": TOOL_MADE},
                       {"id": TOOL_UNUSED_ID, "resource_id": TOOL_UNUSED}],
    "project_software_tools": [
        {"project_id": PROJECT_ID, "software_tool_id": TOOL_USED_ID, "relation": "uses"},
        {"project_id": PROJECT_ID, "software_tool_id": TOOL_MADE_ID, "relation": "develops"},  # no slot says develops
        {"project_id": PROJECT_ID, "software_tool_id": uid(89), "relation": "uses"},           # no such tool
        {"project_id": uid(88), "software_tool_id": TOOL_USED_ID, "relation": "uses"},         # no such project
    ],
}


# dandisets.species: the species a dataset's own DANDI record names, written the way DANDI writes it
# ("<scientific name> - <common name>"), which is no species row's name as a whole.
MOUSE, FLY, DS_MOUSE, DS_TWO, DS_UNKNOWN, DS_PLAIN = (uid(n) for n in range(101, 107))
DATASET_SPECIES_TABLES = {
    "resources": RESOURCES + [
        {"id": MOUSE, "resource_type": "species", "name": "House Mouse"},
        {"id": FLY, "resource_type": "species", "name": "Fruit Fly"},
        {"id": DS_MOUSE, "resource_type": "dataset", "name": "Open field videos"},
        {"id": DS_TWO, "resource_type": "dataset", "name": "Two species, one of them twice"},
        {"id": DS_UNKNOWN, "resource_type": "dataset", "name": "A species the record does not identify"},
        {"id": DS_PLAIN, "resource_type": "dataset", "name": "A record with no species"},
    ],
    "organizations": ORGANIZATIONS,
    "investigators_public": INVESTIGATORS_PUBLIC,
    "species": [{"id": uid(111), "resource_id": MOUSE, "name": "Mouse", "common_name": "House Mouse"},
                {"id": uid(112), "resource_id": FLY, "name": "Drosophila", "common_name": "Fruit Fly"}],
    "species_aliases": [{"alias": "mus musculus", "canonical": "Mus musculus", "kind": "taxon", "common_name": "house mouse"},
                        {"alias": "mouse", "canonical": "Mus musculus", "kind": "taxon", "common_name": "house mouse"}],
    "dandisets": [
        {"id": uid(121), "resource_id": DS_MOUSE, "dandiset_id": "000901", "name": "Open field videos",
         "species": ["Mus musculus - House mouse"]},
        {"id": uid(122), "resource_id": DS_TWO, "dandiset_id": "000902", "name": "Two species, one of them twice",
         "species": ["Drosophila melanogaster - Fruit fly", "House mouse", "Mus musculus - House mouse"]},
        {"id": uid(123), "resource_id": DS_UNKNOWN, "dandiset_id": "000903", "name": "A species the record does not identify",
         "species": ["Unidentified"]},
        {"id": uid(124), "resource_id": DS_PLAIN, "dandiset_id": "000904", "name": "A record with no species", "species": None},
        {"id": uid(125), "resource_id": None, "dandiset_id": "000905", "name": "A hidden upload (no node)",
         "species": ["Mus musculus - House mouse"], "hidden": True},
    ],
}


# publications (#577): the author string, the citation count, the RCR and the keywords, in the shapes the
# live rows have: citations an int (0 for most papers), rcr an int 0 or a float, keywords a list, and
# author_orcids a list of {name, orcid} objects.
PAPER, PAPER_CITED, PAPER_BARE = (uid(n) for n in range(131, 134))
ORCID_ONE, ORCID_TWO = "0000-0002-1825-0097", "0000-0001-5109-3700"
PUBLICATION_TABLES = {
    "resources": RESOURCES + [
        {"id": PAPER, "resource_type": "publication", "name": "A paper no one has cited yet"},
        {"id": PAPER_CITED, "resource_type": "publication", "name": "A cited paper"},
        {"id": PAPER_BARE, "resource_type": "publication", "name": "A paper with none of the four"},
    ],
    "organizations": ORGANIZATIONS,
    "investigators_public": INVESTIGATORS_PUBLIC,
    "publications": [
        {"id": uid(141), "resource_id": PAPER, "title": "A paper no one has cited yet",
         "authors": "First Author, Second Author, Outside Coauthor", "citations": 0, "rcr": 0,
         "keywords": ["behavior", "pose estimation"],
         "author_orcids": [{"name": "First Author", "orcid": ORCID_ONE},
                           {"name": "Second Author", "orcid": f"https://orcid.org/{ORCID_TWO}"}]},
        {"id": uid(142), "resource_id": PAPER_CITED, "title": "A cited paper",
         "authors": "First Author", "citations": 12, "rcr": 1.37, "keywords": [],
         "author_orcids": [{"name": "First Author", "orcid": ORCID_ONE},
                           {"name": "An Author With No ORCID", "orcid": None}]},     # nothing to link that one by
        {"id": uid(143), "resource_id": PAPER_BARE, "title": "A paper with none of the four",
         "authors": None, "citations": None, "rcr": None, "keywords": None, "author_orcids": []},
    ],
}


# dandisets (#578): the license, the access, the file count and the size, in the shapes the live rows
# have: license and access the CURIE strings the DANDI sync stores, file_count an int that can be 0,
# size_bytes an int above 2^31. A visible row with no resource_id (the case of two live EMBER
# dandisets) has no node, so its cells cannot be carried; a hidden row is counted as hidden.
DS_FULL, DS_EMPTY, DS_HIDDEN_RID = (uid(n) for n in range(151, 154))
BIG_SIZE = 13339308874722
DANDISET_FACT_TABLES = {
    "resources": RESOURCES + [
        {"id": DS_FULL, "resource_type": "dataset", "name": "A dandiset with all four"},
        {"id": DS_EMPTY, "resource_type": "dataset", "name": "A dandiset with none of the four"},
    ],
    "organizations": ORGANIZATIONS,
    "investigators_public": INVESTIGATORS_PUBLIC,
    "dandisets": [
        {"id": uid(161), "resource_id": DS_FULL, "dandiset_id": "000911", "name": "A dandiset with all four",
         "license": "spdx:CC-BY-4.0", "access": "dandi:OpenAccess", "file_count": 0, "size_bytes": BIG_SIZE,
         "hidden": False},
        {"id": uid(162), "resource_id": DS_EMPTY, "dandiset_id": "000912", "name": "A dandiset with none of the four",
         "license": None, "access": "", "file_count": None, "size_bytes": None, "hidden": False},
        {"id": uid(163), "resource_id": None, "dandiset_id": "000913", "name": "Visible, but no resources row",
         "license": "spdx:CC0-1.0", "access": "dandi:OpenAccess", "file_count": 4, "size_bytes": 1024,
         "hidden": False},
        {"id": uid(164), "resource_id": None, "dandiset_id": "000914", "name": "A hidden upload (no node)",
         "license": "spdx:CC0-1.0", "access": "dandi:OpenAccess", "file_count": 2, "size_bytes": 2048,
         "hidden": True},
        # Hidden, yet still pointing at a resource id: the migration removes a hidden row's resources
        # row, so this should not happen, and if it does the row must still write nothing.
        {"id": uid(165), "resource_id": DS_HIDDEN_RID, "dandiset_id": "000915", "name": "Hidden, resource id kept",
         "license": "spdx:CC0-1.0", "access": "dandi:OpenAccess", "file_count": 3, "size_bytes": 4096,
         "award_numbers": ["R34DA059510"], "hidden": True},
    ],
}


# funding_opportunities (#580): the due dates, relevance tags, participating organizations, budget and
# notes, in the shapes the live rows have: due_dates a list of {date, type} objects, the tags and the
# organizations lists of strings, budget_ceiling a JSON number (an int or a float), notes free text.
CALL_FULL, CALL_BARE = (uid(n) for n in range(171, 173))
DUE_DATES = [{"type": "standard", "date": "2027-02-05"}, {"date": "2027-06-05", "type": "AIDS"}]
CALL_FACT_TABLES = {
    "resources": RESOURCES + [
        {"id": CALL_FULL, "resource_type": "funding", "name": "A call with all six"},
        {"id": CALL_BARE, "resource_type": "funding", "name": "A call with none of the six"},
    ],
    "organizations": ORGANIZATIONS,
    "investigators_public": INVESTIGATORS_PUBLIC,
    "funding_opportunities": [
        {"id": uid(181), "resource_id": CALL_FULL, "fon": "RFA-XX-27-101", "due_dates": DUE_DATES,
         "relevance_tags": ["behavior", "neuroethics"], "participating_orgs": ["NINDS", "National Institute of Mental Health"],
         "budget_ceiling": 500000, "budget_floor": 125000.5,
         "notes": "Forecast replaced by the published notice; questions go to the program mailbox."},
        {"id": uid(182), "resource_id": CALL_BARE, "fon": "RFA-XX-27-102", "due_dates": [],
         "relevance_tags": None, "participating_orgs": [], "budget_ceiling": None, "budget_floor": None,
         "notes": ""},
    ],
}


# species (#581): the Linnaean order, family and genus, strings in the live rows. A row whose genus
# is null (or empty) writes no genus triple; the other two still go.
SP_FULL, SP_NO_GENUS = (uid(n) for n in range(191, 193))
SPECIES_TAXON_TABLES = {
    "resources": RESOURCES + [
        {"id": SP_FULL, "resource_type": "species", "name": "House Mouse"},
        {"id": SP_NO_GENUS, "resource_type": "species", "name": "Marmoset"},
    ],
    "organizations": ORGANIZATIONS,
    "investigators_public": INVESTIGATORS_PUBLIC,
    "species": [
        {"id": uid(201), "resource_id": SP_FULL, "name": "Mouse", "common_name": "House Mouse",
         "taxonomy_class": "Mammalia", "taxonomy_order": "Rodentia", "taxonomy_family": "Muridae",
         "taxonomy_genus": "Mus"},
        {"id": uid(202), "resource_id": SP_NO_GENUS, "name": "Marmoset", "common_name": "Common Marmoset",
         "taxonomy_class": "Mammalia", "taxonomy_order": "Primates", "taxonomy_family": "Callitrichidae",
         "taxonomy_genus": None},
    ],
}


# announcements (#582): the post's body and its link, read column by column (PUBLIC_COLUMNS). A link is
# an absolute URL or a site path ("/jobs"), written as it is either way; link_text and is_external_link
# are how the site renders the link (roundtrip.NOT_FACTS) and are not written.
ANN_ABS, ANN_REL, ANN_BARE = (uid(n) for n in range(211, 214))
ANN_BODY = "The spring meeting is open for registration; posters are due a month before."
ANNOUNCEMENT_TABLES = {
    "resources": RESOURCES + [
        {"id": ANN_ABS, "resource_type": "announcement", "name": "Spring meeting",
         "external_url": "https://meeting.example.org/spring"},
        {"id": ANN_REL, "resource_type": "announcement", "name": "Jobs board"},
        {"id": ANN_BARE, "resource_type": "announcement", "name": "A post with neither"},
    ],
    "organizations": ORGANIZATIONS,
    "investigators_public": INVESTIGATORS_PUBLIC,
    "announcements": [
        {"id": uid(221), "resource_id": ANN_ABS, "title": "Spring meeting", "content": ANN_BODY,
         "link": "https://meeting.example.org/spring", "link_text": "Register", "is_external_link": True},
        {"id": uid(222), "resource_id": ANN_REL, "title": "Jobs board", "content": "New positions are posted.",
         "link": "/jobs", "link_text": "See the jobs", "is_external_link": False},
        {"id": uid(223), "resource_id": ANN_BARE, "title": "A post with neither", "content": "", "link": None,
         "link_text": None, "is_external_link": False},
    ],
}


# species (#593): species.ncbi_taxon_id holds "NCBITaxon:<id>" (the migration's CHECK allows nothing
# else). It is written as the OBO IRI http://purl.obolibrary.org/obo/NCBITaxon_<id>. A value of any
# other form, a null, or a database with no such column (the migration not yet applied) writes nothing.
TX_MOUSE, TX_FISH, TX_NULL = (uid(n) for n in range(231, 234))
TX_BAD = [uid(n) for n in range(234, 241)]
TX_MALFORMED = ["NCBITaxon:09606", "NCBITaxon:0", "ncbitaxon:9606", "9606", "NCBITaxon:7955\n",
                " NCBITaxon:7955", "http://purl.obolibrary.org/obo/NCBITaxon_9606"]
SPECIES_TAXON_ID_TABLES = {
    "resources": RESOURCES + [
        {"id": TX_MOUSE, "resource_type": "species", "name": "House Mouse"},
        {"id": TX_FISH, "resource_type": "species", "name": "Zebrafish"},
        {"id": TX_NULL, "resource_type": "species", "name": "Cricket"},
    ] + [{"id": rid, "resource_type": "species", "name": f"Malformed {i}"} for i, rid in enumerate(TX_BAD)],
    "organizations": ORGANIZATIONS,
    "investigators_public": INVESTIGATORS_PUBLIC,
    "species": [
        {"id": uid(241), "resource_id": TX_MOUSE, "name": "Mouse", "common_name": "House Mouse",
         "ncbi_taxon_id": "NCBITaxon:10090"},
        {"id": uid(242), "resource_id": TX_FISH, "name": "Zebrafish", "common_name": "Zebrafish",
         "ncbi_taxon_id": "NCBITaxon:7955"},
        {"id": uid(243), "resource_id": TX_NULL, "name": "Cricket", "common_name": "Cricket", "ncbi_taxon_id": None},
    ] + [{"id": uid(251 + i), "resource_id": rid, "name": f"Malformed {i}", "common_name": f"Malformed {i}",
          "ncbi_taxon_id": bad} for i, (rid, bad) in enumerate(zip(TX_BAD, TX_MALFORMED))],
}
NCBI = "http://purl.obolibrary.org/obo/NCBITaxon_"


class FakePostgrest:
    """GET <url>/rest/v1/<table>?select=... -> the rows given for that table, [] for any other.
    A table in `missing` answers as PostgREST does for one that does not exist (`code` 42P01, or
    PGRST205 from a newer PostgREST), one in `refused` as for one anon may not read (401, 42501).
    An object in `private` is read column by column, as anon reads it once 20261117190000 is
    applied: select=*, or a select naming one of its private columns, is refused (401, 42501).
    A column in `absent` does not exist in this database: a select naming it is refused the way
    PostgREST refuses it (400, 42703, "column <table>.<column> does not exist"), first one first."""

    def __init__(self, tables, missing=(), refused=(), missing_code="42P01", private=None, absent=None):
        self.tables, self.missing, self.refused, self.missing_code = tables, set(missing), set(refused), missing_code
        self.private = PRIVATE_FROM_ANON if private is None else private
        self.absent = absent or {}
        self.asked = []
        self.selects = {}          # table -> the select= it was asked for

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlparse(request.full_url)
        table = url.path.rsplit("/", 1)[-1]
        select = urllib.parse.parse_qs(url.query).get("select", ["*"])[0]
        self.asked.append(table)
        self.selects.setdefault(table, []).append(select)
        if table in self.missing:
            raise self._error(request.full_url, 404, self.missing_code, f"relation \"public.{table}\" does not exist")
        if table in self.refused:
            raise self._error(request.full_url, 401, "42501", f"permission denied for view {table}")
        if table in self.absent:
            gone = [c.strip() for c in select.split(",") if c.strip() in self.absent[table]]
            if gone:
                raise self._error(request.full_url, 400, "42703", f"column {table}.{gone[0]} does not exist")
        if table in self.private:
            named = {c.strip() for c in select.split(",")}
            if "*" in named or named & self.private[table]:
                raise self._error(request.full_url, 401, "42501", f"permission denied for table {table}")
        return io.BytesIO(json.dumps(self.tables.get(table, [])).encode())

    @staticmethod
    def _error(url, status, code, message):
        body = json.dumps({"code": code, "message": message, "details": None, "hint": None}).encode()
        return urllib.error.HTTPError(url, status, message, {"Content-Type": "application/json"}, io.BytesIO(body))


def export(**rest):
    """Run export() against the stand-in. Returns (the exporter, its graph, what it printed)."""
    fake = FakePostgrest(rest.pop("tables", TABLES), **rest)
    kg = BBQSKnowledgeGraph(url="https://stand-in.invalid", key="anon-key")
    out, err = io.StringIO(), io.StringIO()
    with tempfile.TemporaryDirectory() as folder, mock.patch("urllib.request.urlopen", fake), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        written = kg.export(Path(folder) / "bbqs.ttl")
        assert written.exists() and written.stat().st_size > 0
    return kg, kg.graph, out.getvalue() + err.getvalue(), fake


def objects(graph, subject: str, slot: str) -> set:
    return set(graph.objects(BID[subject], BBQS[slot]))


class AColumnThisDatabaseLacks(unittest.TestCase):
    """A PUBLIC_COLUMNS entry the live database does not have (42703) costs that one column, not the
    whole object. On 2026-11-18 investigators_public answered 42703 to the column list, and the export
    lost every person's ORCID, roles, working groups, research areas and skills."""

    # one person with every fact the view carries, so losing the view would show
    TABLES = {**TABLES, "investigators_public": [{**INVESTIGATORS_PUBLIC[0], "orcid": "0000-0002-1825-0097",
                                                  "role": "Principal Investigator", "research_areas": ["vision"],
                                                  "skills": ["python"]}, *INVESTIGATORS_PUBLIC[1:]]}
    SLOTS = ("orcid", "consortium_role", "research_areas", "skills")

    @classmethod
    def setUpClass(cls):
        cls.full = export(tables=cls.TABLES)[1]

    def count(self, graph, slot):
        return len(list(graph.triples((None, BBQS[slot], None))))

    def test_the_object_is_still_exported_without_that_column(self):
        kg, g, said, fake = export(tables=self.TABLES, absent={"investigators_public": {"onboarded"}})
        self.assertNotIn("investigators_public", kg.unreadable)
        self.assertEqual(kg.missing_columns, {"investigators_public": ["onboarded"]})
        self.assertIn("column onboarded does not exist in this database", said)
        asked = [sel.split(",") for sel in fake.selects["investigators_public"]]
        # asked for once, refused once, and then neither in the retry nor in any later read of the view
        self.assertEqual(sum("onboarded" in sel for sel in asked), 1, asked)
        for slot in self.SLOTS:
            self.assertGreater(self.count(self.full, slot), 0, slot)
            self.assertEqual(self.count(g, slot), self.count(self.full, slot), slot)

    def test_several_missing_columns_are_dropped_one_by_one(self):
        kg, g, said, fake = export(tables=self.TABLES, absent={"investigators_public": {"onboarded", "scholar_id"}})
        self.assertEqual(sorted(kg.missing_columns["investigators_public"]), ["onboarded", "scholar_id"])
        self.assertNotIn("investigators_public", kg.unreadable)
        self.assertEqual(self.count(g, "orcid"), self.count(self.full, "orcid"))

    def test_any_other_refusal_still_gives_no_rows(self):
        kg, g, said, fake = export(tables=self.TABLES, refused={"investigators_public"})
        self.assertEqual(kg.unreadable.get("investigators_public"), "HTTP 401 42501")
        self.assertEqual(kg.missing_columns, {})


class JobDetails(unittest.TestCase):
    """public_jobs: what the board shows anyone goes onto the Job node."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export()

    def test_the_view_is_read(self):
        self.assertIn("public_jobs", self.fake.asked)
        self.assertNotIn("jobs", self.fake.asked)            # the table itself, contact fields and all: never

    def test_each_row_goes_onto_its_job_node_with_its_types(self):
        n = JOB_SPINE_ORG
        self.assertEqual(objects(self.g, n, "job_type"), {Literal("postdoc")})
        self.assertEqual(objects(self.g, n, "department"), {Literal("Psychology")})
        self.assertEqual(objects(self.g, n, "location"), {Literal("Boston, MA")})
        self.assertEqual(objects(self.g, n, "application_url"),
                         {Literal("https://jobs.a.example.org/123", datatype=XSD.anyURI)})
        self.assertEqual(objects(self.g, n, "expires_at"),
                         {Literal("2026-12-31T23:59:59+00:00", datatype=XSD.dateTime)})
        self.assertEqual(objects(self.g, n, "is_active"), {Literal(True)})
        self.assertEqual(objects(self.g, JOB_ROW_ORG, "is_active"), {Literal(False)})
        self.assertEqual(objects(self.g, JOB_UNKNOWN_ORG, "job_type"), {Literal("research_scientist")})

    def test_a_value_that_is_not_there_or_not_a_timestamp_is_not_written(self):
        self.assertEqual(objects(self.g, JOB_TEXT, "expires_at"), set())          # "next spring"
        self.assertEqual(objects(self.g, JOB_NO_NAME, "is_active"), set())        # null
        self.assertEqual(objects(self.g, JOB_ROW_ORG, "department"), set())
        self.assertIn("1 expires_at not a timestamp", self.said)

    def test_the_spine_keeps_the_name_and_description_and_they_are_not_copied(self):
        self.assertEqual(objects(self.g, JOB_SPINE_ORG, "name"), {Literal("Postdoc in vision")})
        for slot in ("title", "description", "description_text"):
            self.assertEqual({o for o in self.g.objects(None, BBQS[slot]) if "(the spine has" in str(o)}, set(), slot)

    def test_a_row_with_no_job_node_writes_nothing(self):
        self.assertEqual(set(self.g.predicate_objects(BID[uid(99)])), set())      # no node is made for it
        self.assertEqual(objects(self.g, NOT_A_JOB, "job_type"), set())          # an announcement stays one
        self.assertEqual(set(self.g.objects(BID[NOT_A_JOB], RDF.type)), {BBQS.Announcement})
        self.assertIn("2 with no Job node (skipped)", self.said)

    def test_a_job_with_no_row_keeps_what_the_spine_says(self):
        self.assertEqual({p for p, _ in self.g.predicate_objects(BID[JOB_BARE])}, {RDF.type, BBQS.name})


class TheInstitution(unittest.TestCase):
    """Link, don't copy (kg/README.md): the institution is the part_of_org link, and the text as
    written only when no organization node resolves for the job."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, _ = export()

    def test_an_organization_on_the_spine_row_is_the_link_and_the_text_is_not_kept(self):
        self.assertEqual(objects(self.g, JOB_SPINE_ORG, "part_of_org"), {BID[ORG_A]})
        self.assertEqual(objects(self.g, JOB_SPINE_ORG, "job_institution"), set())   # "Univ. of A" is not copied

    def test_an_organization_on_the_job_row_alone_is_the_link_too(self):
        self.assertEqual(objects(self.g, JOB_ROW_ORG, "part_of_org"), {BID[ORG_B]})
        self.assertEqual(objects(self.g, JOB_ROW_ORG, "job_institution"), set())

    def test_with_no_organization_to_link_the_institution_is_kept_as_written(self):
        self.assertEqual(objects(self.g, JOB_TEXT, "part_of_org"), set())
        self.assertEqual(objects(self.g, JOB_TEXT, "job_institution"), {Literal("Lab of Nowhere")})
        self.assertEqual(objects(self.g, JOB_UNKNOWN_ORG, "part_of_org"), set())   # an id no organization has
        self.assertEqual(objects(self.g, JOB_UNKNOWN_ORG, "job_institution"), {Literal("Elsewhere University")})
        self.assertIn("institution kept as text for 2 jobs", self.said)

    def test_an_institution_that_says_nothing_is_not_written(self):
        self.assertEqual(objects(self.g, JOB_NO_NAME, "job_institution"), set())

    def test_the_order_of_the_rows_does_not_matter(self):
        # Two rows on one job, the one with no organization first: the link still wins.
        rows = [job_row(JOB_TEXT, "Lab of Nowhere"), job_row(JOB_TEXT, "B Inst.", ORG_B_ID)]
        _, g, _, _ = export(tables={**TABLES, "public_jobs": rows})
        self.assertEqual(objects(g, JOB_TEXT, "part_of_org"), {BID[ORG_B]})
        self.assertEqual(objects(g, JOB_TEXT, "job_institution"), set())


class WhoPostedAJob(unittest.TestCase):
    """public_job_posters (20261117170000) pairs a job's spine row with its poster's investigator
    spine row, and nothing else. posted_by is written only from a Job node to an Investigator node:
    a row whose poster is no person, whose job is no job, or whose end is no node writes nothing. A
    view that is missing or refused is skipped with a note, and the rest of the export goes on (#575)."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export()

    def test_the_valid_row_is_a_link_from_the_job_to_its_poster(self):
        self.assertEqual(set(self.g.subject_objects(BBQS.posted_by)), {(BID[JOB_SPINE_ORG], BID[PAT])})
        self.assertIn("posted_by links (public_job_posters): 1, 3 skipped (an end that is not a node)", self.said)

    def test_the_bad_rows_write_nothing(self):
        for job in (JOB_TEXT, NOT_A_JOB, uid(99)):              # poster not a person; not a job; no such job
            self.assertEqual(objects(self.g, job, "posted_by"), set(), job)
        self.assertEqual(set(self.g.subjects(BBQS.posted_by, BID[ORG_A])), set())
        self.assertEqual(set(self.g.subjects(BBQS.posted_by, BID[OLU])), set())

    def test_only_the_two_columns_are_asked_for(self):
        self.assertEqual(self.fake.selects["public_job_posters"], ["job_resource_id,poster_resource_id"])

    def test_a_missing_or_refused_view_is_skipped_with_a_note(self):
        for kind, reason in (("missing", "HTTP 404 42P01"), ("refused", "HTTP 401 42501")):
            kg, g, said, _ = export(**{kind: {"public_job_posters"}})
            self.assertEqual(kg.unreadable["public_job_posters"], reason, kind)
            self.assertIn(f"public_job_posters not readable ({reason}): no posted_by in this export", said)
            self.assertIn("posted_by links (public_job_posters): 0", said)
            self.assertEqual(set(g.subject_objects(BBQS.posted_by)), set(), kind)
            self.assertEqual(len(set(g.subjects(RDF.type, BBQS.Job))), 6, kind)            # the rest is there
            self.assertEqual(objects(g, JOB_SPINE_ORG, "job_type"), {Literal("postdoc")}, kind)

    def test_the_round_trip_counts_the_poster_links_as_links(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bbqs.ttl"
            self.g.serialize(destination=str(path), format="turtle")
            env = {"SUPABASE_URL": "https://stand-in.invalid", "SUPABASE_KEY": "anon-key"}
            with mock.patch("urllib.request.urlopen", FakePostgrest(TABLES)), mock.patch.dict(os.environ, env), \
                    contextlib.redirect_stderr(io.StringIO()):
                table = RoundTrip(path).table("public_job_posters")
        self.assertEqual((table["rows"], table["links"], table["carried"]), (4, 4, 1))
        self.assertNotIn("cells", table)


class NothingPrivate(unittest.TestCase):
    """Whatever a view hands over, the contact fields and the auth user id never reach the graph."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, _ = export()

    def test_no_contact_slot_and_no_poster_but_the_link(self):
        for slot in ("contact_name", "contact_email"):
            self.assertEqual(set(self.g.subject_objects(BBQS[slot])), set(), slot)
        self.assertTrue(all(isinstance(o, URIRef) and str(o).startswith(str(BID))
                            for o in self.g.objects(None, BBQS.posted_by)))

    def test_no_private_value_anywhere(self):
        for term in {t for triple in self.g for t in triple}:
            for secret in (SECRET_EMAIL, SECRET_NAME, AUTH_UID):
                self.assertNotIn(secret, str(term))
        self.assertNotIn(SECRET_EMAIL, self.g.serialize(format="turtle"))


class OnlyTheColumnsAnonMayRead(unittest.TestCase):
    """20261117190000 takes auth user ids, e-mail addresses and review notes away from anon column by
    column, so PostgREST refuses anon select=* on those objects. The exporter names the public columns
    (PUBLIC_COLUMNS) instead, and never a private one."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export()

    def test_the_migration_lists_what_it_hides(self):
        self.assertTrue({"user_id", "pending_role"} <= PRIVATE_FROM_ANON["investigators_public"])
        self.assertTrue({"last_edited_by", "questionnaire_submitted_by"} <= PRIVATE_FROM_ANON["projects"])
        self.assertTrue({"raw", "hidden_reason", "hidden_by"} <= PRIVATE_FROM_ANON["dandisets"])

    def test_no_object_read_column_by_column_is_refused(self):
        self.assertEqual({t: why for t, why in self.kg.unreadable.items() if t in PRIVATE_FROM_ANON}, {})

    def test_each_is_asked_for_by_name_and_never_for_a_private_column(self):
        asked = {t: s for t, s in self.fake.selects.items() if t in PRIVATE_FROM_ANON}
        self.assertTrue({"resources", "projects", "investigators_public", "dandisets"} <= set(asked), asked)
        for table, selects in asked.items():
            for select in selects:
                named = {c.strip() for c in select.split(",")}
                self.assertNotIn("*", named, table)
                self.assertEqual(named & PRIVATE_FROM_ANON[table], set(), table)

    def test_the_public_column_lists_hold_no_private_column(self):
        for table, columns in PUBLIC_COLUMNS.items():
            self.assertIn(table, PRIVATE_FROM_ANON, f"{table} is not read column by column, so it needs no list")
            self.assertEqual(set(columns.split(",")) & PRIVATE_FROM_ANON[table], set(), table)

    def test_asking_for_everything_would_lose_them(self):
        # The exporter as it was, select=* everywhere: refused on each one, and the graph loses its spine.
        with mock.patch.dict("bbqs_kg.PUBLIC_COLUMNS", clear=True):
            kg, g, _, _ = export()
        for table in ("resources", "investigators_public"):
            self.assertEqual(kg.unreadable.get(table), "HTTP 401 42501", table)
        self.assertEqual(set(g.subjects(RDF.type, BBQS.Job)), set())


class AViewThatIsNotThere(unittest.TestCase):
    """A view whose migration is not applied, or that anon may not read, is skipped with a note."""

    def check_skipped(self, said, kg, table, reason):
        self.assertEqual(kg.unreadable[table], reason)
        self.assertIn(f"{table} not readable ({reason})", said)

    def test_public_jobs_missing(self):
        kg, g, said, _ = export(missing={"public_jobs"})
        self.check_skipped(said, kg, "public_jobs", "HTTP 404 42P01")
        self.assertEqual(set(g.subject_objects(BBQS.job_type)), set())
        self.assertEqual(set(g.subject_objects(BBQS.job_institution)), set())
        # what the spine says stays: every job, its name, and the organization on its spine row
        self.assertEqual(len(set(g.subjects(RDF.type, BBQS.Job))), 6)
        self.assertEqual(objects(g, JOB_SPINE_ORG, "part_of_org"), {BID[ORG_A]})

    def test_refused(self):
        kg, g, said, _ = export(refused={"public_jobs"})
        self.check_skipped(said, kg, "public_jobs", "HTTP 401 42501")
        self.assertEqual(set(g.subject_objects(BBQS.job_type)), set())


class ResourceLinks(unittest.TestCase):
    """resource_links (20261116150000): a curated link between two nodes, written for a predicate the
    table's CHECK allows (RESOURCE_LINK_SLOTS) and only between two nodes. revision_of waits for
    20261117181500, so a revision_of row is skipped like any other predicate the table does not allow."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export(tables=LINK_TABLES)

    def test_trained_on_and_evaluates_rows_become_links(self):
        self.assertIn("resource_links", self.fake.asked)
        self.assertEqual(set(self.g.subject_objects(BBQS.revision_of)), set())          # not allowed yet
        self.assertEqual(objects(self.g, MODEL, "trained_on"), {BID[DATASET]})
        self.assertEqual(objects(self.g, BENCHMARK, "evaluates"), {BID[SOFTWARE]})
        self.assertIn("resource_links: 2 written, 4 skipped", self.said)

    def test_an_unknown_predicate_is_skipped(self):
        self.assertEqual(set(self.g.subject_objects(BBQS.uses_software)), set())

    def test_a_row_whose_end_is_not_a_node_is_skipped(self):
        self.assertNotIn((BID[BENCHMARK], BBQS.evaluates, BID[DELETED]), self.g)        # no dangling link
        self.assertEqual(set(self.g.predicate_objects(BID[LEGACY_PROJECT])), set())     # nor a node for a skipped type
        self.assertEqual(set(self.g.subjects(BBQS.produced, BID[DATASET])), set())

    def test_a_missing_table_is_noted_and_the_export_completes(self):
        kg, g, said, _ = export(tables=LINK_TABLES, missing={"resource_links"}, missing_code="PGRST205")
        self.assertEqual(kg.unreadable["resource_links"], "HTTP 404 PGRST205")
        self.assertIn("resource_links not readable (HTTP 404 PGRST205)", said)
        self.assertIn("resource_links: 0 written, 0 skipped", said)
        self.assertEqual(set(g.subject_objects(BBQS.revision_of)) | set(g.subject_objects(BBQS.trained_on)), set())
        self.assertEqual(len(set(g.subjects(RDF.type, BBQS.Job))), 6)                   # the rest is there
        self.assertEqual(objects(g, JOB_SPINE_ORG, "part_of_org"), {BID[ORG_A]})

    def test_an_orcid_with_a_lower_case_x_is_written_with_x_upper_case(self):
        one = URIRef("https://orcid.org/0000-0002-1825-009X")
        self.assertEqual(objects(self.g, PAT, "orcid"), {one})                          # investigators_public.orcid
        self.assertEqual(objects(self.g, PUBLISHED, "author_orcids"), {one})            # publications.author_orcids

    def test_the_round_trip_counts_the_links_as_links(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bbqs.ttl"
            self.g.serialize(destination=str(path), format="turtle")
            env = {"SUPABASE_URL": "https://stand-in.invalid", "SUPABASE_KEY": "anon-key"}
            with mock.patch("urllib.request.urlopen", FakePostgrest(LINK_TABLES)), mock.patch.dict(os.environ, env), \
                    contextlib.redirect_stderr(io.StringIO()):
                table = RoundTrip(path).table("resource_links")
        self.assertEqual((table["rows"], table["links"], table["carried"]), (6, 6, 2))
        self.assertNotIn("cells", table)                     # links are not fact cells, and add none to the total


class FundersAndSoftware(unittest.TestCase):
    """funding_opportunity_orgs and project_software_tools (20261103130000, 20261103140000): the
    organizations behind a call, and the software a project is recorded as using. Both are link
    tables the site already shows; each row is one link, written only between two nodes."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export(tables=FUNDER_TABLES)

    def test_each_funder_of_a_call_is_a_link_to_its_organization(self):
        self.assertIn("funding_opportunity_orgs", self.fake.asked)
        self.assertEqual(objects(self.g, CALL, "funding_org"), {BID[ORG_A], BID[ORG_B]})
        self.assertEqual(objects(self.g, CALL_NO_ISSUER, "funding_org"), {BID[ORG_B]})
        self.assertIn("funding_org links (funding_opportunity_orgs): 3", self.said)

    def test_the_issuer_stays_the_calls_organization_and_is_a_funder_too(self):
        # part_of_org says who issued the call (its spine row), funding_org who pays: one does not stand in for the other
        self.assertEqual(objects(self.g, CALL, "part_of_org"), {BID[ORG_A]})
        self.assertIn((BID[CALL], BBQS.funding_org, BID[ORG_A]), self.g)
        self.assertEqual(objects(self.g, CALL_NO_ISSUER, "part_of_org"), set())

    def test_a_funder_row_whose_end_is_not_a_node_is_skipped(self):
        self.assertEqual(len(set(self.g.subject_objects(BBQS.funding_org))), 3)
        for _, o in self.g.subject_objects(BBQS.funding_org):
            self.assertIn((o, RDF.type, BBQS.ResearchOrganization), self.g)

    def test_software_a_project_uses_is_a_link_to_the_tool(self):
        self.assertIn("project_software_tools", self.fake.asked)
        self.assertEqual(objects(self.g, PROJECT, "uses_software"), {BID[TOOL_USED]})
        self.assertIn("uses_software links (project_software_tools): 1", self.said)

    def test_a_relation_other_than_uses_is_not_called_uses(self):
        self.assertNotIn((BID[PROJECT], BBQS.uses_software, BID[TOOL_MADE]), self.g)
        self.assertEqual(set(self.g.subjects(None, BID[TOOL_MADE])), set())      # and nothing else links it
        self.assertIn("1 with a relation other than uses (not written)", self.said)

    def test_a_software_row_whose_end_is_not_a_node_is_skipped(self):
        self.assertEqual(set(self.g.subject_objects(BBQS.uses_software)), {(BID[PROJECT], BID[TOOL_USED])})
        self.assertEqual(set(self.g.subjects(None, BID[TOOL_UNUSED])), set())    # a tool nobody is recorded as using

    def test_only_the_two_columns_of_each_pair_are_asked_for(self):
        self.assertEqual(self.fake.selects["funding_opportunity_orgs"], ["funding_opportunity_id,organization_id"])
        self.assertEqual(self.fake.selects["project_software_tools"], ["project_id,software_tool_id,relation"])

    def test_a_table_that_is_not_there_is_noted_and_the_export_completes(self):
        kg, g, said, _ = export(tables=FUNDER_TABLES, missing={"funding_opportunity_orgs", "project_software_tools"})
        self.assertEqual(kg.unreadable["funding_opportunity_orgs"], "HTTP 404 42P01")
        self.assertIn("funding_opportunity_orgs not readable (HTTP 404 42P01)", said)
        self.assertIn("project_software_tools not readable (HTTP 404 42P01)", said)
        self.assertEqual(set(g.subject_objects(BBQS.funding_org)) | set(g.subject_objects(BBQS.uses_software)), set())
        self.assertEqual(objects(g, CALL, "part_of_org"), {BID[ORG_A]})                 # the rest is there

    def test_the_schema_declares_both_links(self):
        schema = (Path(__file__).resolve().parent / "bbqs.linkml.yaml").read_text(encoding="utf8")
        owl = (Path(__file__).resolve().parent / "bbqs.owl.ttl").read_text(encoding="utf8")
        for slot in ("funding_org", "uses_software"):
            self.assertRegex(schema, rf"(?m)^  {slot}:\s")
            self.assertIn(f"bbqs:{slot} a owl:ObjectProperty", owl)


class WhatADatasetIsAbout(unittest.TestCase):
    """dandisets.species: the species a dataset's own DANDI record names. Six EMBER datasets carried
    nothing else, so they had no link at all although the mirror row said what they are about."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export(tables=DATASET_SPECIES_TABLES)

    def test_the_species_on_the_record_is_a_link_to_the_species_node(self):
        self.assertEqual(objects(self.g, DS_MOUSE, "dataset_species"), {BID[MOUSE]})
        self.assertIn((BID[MOUSE], RDF.type, BBQS.Species), self.g)

    def test_each_half_of_the_way_dandi_writes_it_is_tried(self):
        # "Drosophila melanogaster - Fruit fly": no alias knows the scientific name here, the common name is a row's
        self.assertEqual(objects(self.g, DS_TWO, "dataset_species"), {BID[FLY], BID[MOUSE]})

    def test_a_value_that_names_no_species_is_not_written_and_is_counted(self):
        self.assertEqual(objects(self.g, DS_UNKNOWN, "dataset_species"), set())
        self.assertEqual(set(self.g.predicate_objects(BID[DS_UNKNOWN])) & {(BBQS.dataset_species, Literal("Unidentified"))}, set())
        self.assertIn("dataset_species links (dandisets.species): 3", self.said)
        self.assertIn("1 value(s) that name no species node (not written): 000903 'Unidentified'", self.said)

    def test_a_record_with_no_species_and_a_hidden_upload_write_nothing(self):
        self.assertEqual(objects(self.g, DS_PLAIN, "dataset_species"), set())
        self.assertEqual(len(set(self.g.subject_objects(BBQS.dataset_species))), 3)

    def test_the_round_trip_counts_a_linked_species_as_carried(self):
        # The same forms the exporter tries, so the measure agrees with what was written: 000901 and
        # 000902 are carried (every value of 000902 resolves), 000903 names no species. 000905 is
        # hidden, so it has no node on purpose: counted as hidden, not as cells the graph dropped.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bbqs.ttl"
            self.g.serialize(destination=str(path), format="turtle")
            env = {"SUPABASE_URL": "https://stand-in.invalid", "SUPABASE_KEY": "anon-key"}
            with mock.patch("urllib.request.urlopen", FakePostgrest(DATASET_SPECIES_TABLES)), \
                    mock.patch.dict(os.environ, env), contextlib.redirect_stderr(io.StringIO()):
                table = RoundTrip(path).table("dandisets")
        species = table["columns"]["species"]
        self.assertEqual((table["rows"], table["hidden"], table["noded"]), (5, 1, 4))
        self.assertEqual((species["cells"], species["carried"], species["examples"]), (3, 2, ["['Unidentified']"]))

    def test_the_schema_declares_the_link(self):
        schema = (Path(__file__).resolve().parent / "bbqs.linkml.yaml").read_text(encoding="utf8")
        owl = (Path(__file__).resolve().parent / "bbqs.owl.ttl").read_text(encoding="utf8")
        self.assertRegex(schema, r"(?m)^  dataset_species:\s.*range: Species")
        self.assertIn("bbqs:dataset_species a owl:ObjectProperty", owl)


class WhatADandisetHolds(unittest.TestCase):
    """dandisets (#578): the license and access are written as the strings the database stores, the
    file count and size as xsd:integer (0 written, a size above 2^31 exact), and kg/roundtrip.py counts
    them as carried on every row that has a node. A hidden row writes nothing, even one that still
    names a resource id."""

    FOUR = ("license", "access", "file_count", "size_bytes")

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export(tables=DANDISET_FACT_TABLES)

    def test_license_and_access_are_the_strings_as_stored(self):
        self.assertEqual(objects(self.g, DS_FULL, "license"), {Literal("spdx:CC-BY-4.0")})
        self.assertEqual(objects(self.g, DS_FULL, "access"), {Literal("dandi:OpenAccess")})

    def test_file_count_and_size_are_integers_zero_is_written_and_a_large_size_is_exact(self):
        self.assertEqual(objects(self.g, DS_FULL, "file_count"), {Literal(0)})
        self.assertEqual(objects(self.g, DS_FULL, "size_bytes"), {Literal(BIG_SIZE)})
        for slot in ("file_count", "size_bytes"):
            (o,) = objects(self.g, DS_FULL, slot)
            self.assertEqual(o.datatype, XSD.integer, slot)
        (size,) = objects(self.g, DS_FULL, "size_bytes")
        self.assertEqual(size.toPython(), BIG_SIZE)

    def test_a_dandiset_with_none_of_the_four_writes_none_of_them(self):
        for slot in self.FOUR:
            self.assertEqual(objects(self.g, DS_EMPTY, slot), set(), slot)

    def test_a_hidden_row_writes_nothing_even_with_a_resource_id(self):
        self.assertEqual(set(self.g.predicate_objects(BID[DS_HIDDEN_RID])), set())
        for value in ("spdx:CC0-1.0", 2, 3, 4, 2048, 4096, 1024):
            self.assertEqual(set(self.g.subjects(None, Literal(value))), set(), value)

    def test_the_round_trip_counts_the_four_as_carried_on_noded_rows(self):
        # 000911 is carried in all four; 000912 has nothing to carry; 000913 is visible but has no
        # node, so its four cells are not carried; 000914 and 000915 are counted as hidden.
        with mock.patch("urllib.request.urlopen", FakePostgrest(DANDISET_FACT_TABLES)), \
                contextlib.redirect_stderr(io.StringIO()):
            table = RoundTrip(graph=self.g, kg=self.kg).table("dandisets")
        self.assertEqual((table["rows"], table["hidden"], table["noded"]), (5, 2, 2))
        self.assertEqual({c: (table["columns"][c]["cells"], table["columns"][c]["carried"]) for c in self.FOUR},
                         {c: (2, 1) for c in self.FOUR})

    def test_the_schema_gives_a_dandiset_the_four_slots(self):
        classes = yaml.safe_load((HERE / "bbqs.linkml.yaml").read_text(encoding="utf8"))["classes"]
        slots = set(classes["Dataset"]["slots"]) | set(classes["Dandiset"]["slots"])
        self.assertLessEqual(set(self.FOUR), slots)
        self.assertEqual(classes["Dandiset"]["is_a"], "Dataset")


class WhatAFundingCallSays(unittest.TestCase):
    """funding_opportunities (#580): each due date is one literal, the JSON of its object with sorted
    keys (the form kg/roundtrip.py compares); each relevance tag and each participating organization
    is one literal, as written; the budget is xsd:float, the range its slots give it; the notes go to
    the `notes` slot. A call with none of them writes none of them, and the round trip counts each
    column as carried."""

    SIX = ("due_dates", "relevance_tags", "participating_orgs", "budget_ceiling", "budget_floor", "notes")

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export(tables=CALL_FACT_TABLES)

    def test_each_due_date_is_one_literal_of_its_sorted_json(self):
        self.assertEqual(objects(self.g, CALL_FULL, "due_dates"),
                         {Literal(json.dumps(d, sort_keys=True)) for d in DUE_DATES})
        self.assertIn(Literal('{"date": "2027-02-05", "type": "standard"}'), objects(self.g, CALL_FULL, "due_dates"))

    def test_each_tag_and_each_organization_is_one_literal_as_written(self):
        self.assertEqual(objects(self.g, CALL_FULL, "relevance_tags"), {Literal("behavior"), Literal("neuroethics")})
        self.assertEqual(objects(self.g, CALL_FULL, "participating_orgs"),
                         {Literal("NINDS"), Literal("National Institute of Mental Health")})

    def test_the_budget_is_a_float_whether_the_database_holds_an_int_or_a_float(self):
        self.assertEqual(objects(self.g, CALL_FULL, "budget_ceiling"), {Literal(500000.0, datatype=XSD.float)})
        self.assertEqual(objects(self.g, CALL_FULL, "budget_floor"), {Literal(125000.5, datatype=XSD.float)})

    def test_the_notes_go_to_their_own_slot(self):
        self.assertEqual(objects(self.g, CALL_FULL, "notes"),
                         {Literal("Forecast replaced by the published notice; questions go to the program mailbox.")})

    def test_a_call_with_none_of_the_six_writes_none_of_them(self):
        for slot in self.SIX:
            self.assertEqual(objects(self.g, CALL_BARE, slot), set(), slot)

    def test_the_round_trip_counts_the_six_as_carried(self):
        with mock.patch("urllib.request.urlopen", FakePostgrest(CALL_FACT_TABLES)), \
                contextlib.redirect_stderr(io.StringIO()):
            columns = RoundTrip(graph=self.g, kg=self.kg).table("funding_opportunities")["columns"]
        self.assertEqual({c: (columns[c]["cells"], columns[c]["carried"]) for c in self.SIX},
                         {c: (1, 1) for c in self.SIX})

    def test_the_schema_declares_notes_and_due_dates_is_multivalued(self):
        schema = yaml.safe_load((HERE / "bbqs.linkml.yaml").read_text(encoding="utf8"))
        self.assertLessEqual(set(self.SIX), set(schema["classes"]["FundingOpportunity"]["slots"]))
        self.assertIn("notes", schema["slots"])
        self.assertIs(schema["slots"]["due_dates"].get("multivalued"), True)
        self.assertEqual(schema["slots"]["budget_ceiling"]["range"], "float")
        owl = (HERE / "bbqs.owl.ttl").read_text(encoding="utf8")
        self.assertRegex(owl, r"bbqs:notes a owl:DatatypeProperty")


class ASpeciesTaxonomy(unittest.TestCase):
    """species (#581): the order, family and genus are written as xsd:string to the slots the schema
    already has for them, beside the class that was written before. A null writes nothing, and the
    round trip counts each column as carried."""

    THREE = ("taxonomy_order", "taxonomy_family", "taxonomy_genus")

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export(tables=SPECIES_TAXON_TABLES)

    def test_order_family_and_genus_are_the_strings_as_stored(self):
        self.assertEqual(objects(self.g, SP_FULL, "taxonomy_order"), {Literal("Rodentia")})
        self.assertEqual(objects(self.g, SP_FULL, "taxonomy_family"), {Literal("Muridae")})
        self.assertEqual(objects(self.g, SP_FULL, "taxonomy_genus"), {Literal("Mus")})
        self.assertEqual(objects(self.g, SP_FULL, "taxonomy_class"), {Literal("Mammalia")})
        for slot in self.THREE:
            (o,) = objects(self.g, SP_FULL, slot)
            self.assertIn(o.datatype, (None, XSD.string), slot)

    def test_a_null_genus_writes_no_genus_and_the_rest_still_go(self):
        self.assertEqual(objects(self.g, SP_NO_GENUS, "taxonomy_genus"), set())
        self.assertEqual(objects(self.g, SP_NO_GENUS, "taxonomy_order"), {Literal("Primates")})
        self.assertEqual(objects(self.g, SP_NO_GENUS, "taxonomy_family"), {Literal("Callitrichidae")})
        self.assertEqual(len(set(self.g.subject_objects(BBQS.taxonomy_genus))), 1)

    def test_the_round_trip_counts_the_three_as_carried(self):
        with mock.patch("urllib.request.urlopen", FakePostgrest(SPECIES_TAXON_TABLES)), \
                contextlib.redirect_stderr(io.StringIO()):
            columns = RoundTrip(graph=self.g, kg=self.kg).table("species")["columns"]
        self.assertEqual({c: (columns[c]["cells"], columns[c]["carried"]) for c in self.THREE},
                         {"taxonomy_order": (2, 2), "taxonomy_family": (2, 2), "taxonomy_genus": (1, 1)})

    def test_the_schema_gives_a_species_the_three_slots(self):
        classes = yaml.safe_load((HERE / "bbqs.linkml.yaml").read_text(encoding="utf8"))["classes"]
        self.assertLessEqual(set(self.THREE), set(classes["Species"]["slots"]))


class ASpeciesNcbiTaxonId(unittest.TestCase):
    """species (#593): a "NCBITaxon:<id>" in ncbi_taxon_id is written as the species' OBO NCBITaxon IRI,
    to the slot the schema already gives Species. Any other form, a null, or no such column at all
    writes nothing, and the round trip counts the cell as carried by that IRI."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export(tables=SPECIES_TAXON_ID_TABLES)

    def test_a_curie_is_written_as_the_obo_iri(self):
        self.assertEqual(objects(self.g, TX_MOUSE, "ncbi_taxon_id"), {URIRef(NCBI + "10090")})
        self.assertEqual(objects(self.g, TX_FISH, "ncbi_taxon_id"), {URIRef(NCBI + "7955")})

    def test_a_null_or_malformed_value_writes_nothing(self):
        for rid in [TX_NULL] + TX_BAD:
            self.assertEqual(objects(self.g, rid, "ncbi_taxon_id"), set(), rid)
        self.assertEqual(len(set(self.g.subject_objects(BBQS.ncbi_taxon_id))), 2)

    def test_a_database_without_the_column_writes_nothing_and_still_exports_the_species(self):
        before = {**SPECIES_TAXON_ID_TABLES,
                  "species": [{k: v for k, v in r.items() if k != "ncbi_taxon_id"}
                              for r in SPECIES_TAXON_ID_TABLES["species"]]}
        _, g, _, _ = export(tables=before)
        self.assertEqual(set(g.subject_objects(BBQS.ncbi_taxon_id)), set())
        self.assertEqual(set(g.objects(BID[TX_MOUSE], BBQS.common_name)), {Literal("House Mouse")})

    def test_the_round_trip_counts_a_written_id_as_carried_and_a_malformed_one_not(self):
        with mock.patch("urllib.request.urlopen", FakePostgrest(SPECIES_TAXON_ID_TABLES)), \
                contextlib.redirect_stderr(io.StringIO()):
            column = RoundTrip(graph=self.g, kg=self.kg).table("species")["columns"]["ncbi_taxon_id"]
        self.assertEqual((column["cells"], column["carried"]), (2 + len(TX_MALFORMED), 2))

    def test_the_schema_gives_a_species_the_slot_and_the_prefix_is_the_iri_written(self):
        schema = yaml.safe_load((HERE / "bbqs.linkml.yaml").read_text(encoding="utf8"))
        self.assertIn("ncbi_taxon_id", schema["classes"]["Species"]["slots"])
        self.assertEqual(schema["prefixes"]["NCBITaxon"], NCBI)


class WhatAnAnnouncementSays(unittest.TestCase):
    """announcements (#582): the body goes to `content` as a string and the link to `link` as
    xsd:anyURI, a site path ("/jobs") as it is. link_text and is_external_link are not written. A view
    that is missing or refused is skipped with a note, and the round trip counts both as carried."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export(tables=ANNOUNCEMENT_TABLES)

    def test_the_view_is_read_by_its_public_columns(self):
        self.assertIn("announcements", self.fake.asked)
        self.assertEqual(set(self.fake.selects["announcements"]), {PUBLIC_COLUMNS["announcements"]})

    def test_the_body_is_the_string_as_stored(self):
        self.assertEqual(objects(self.g, ANN_ABS, "content"), {Literal(ANN_BODY)})
        self.assertEqual(objects(self.g, ANN_REL, "content"), {Literal("New positions are posted.")})

    def test_the_link_is_an_any_uri_and_a_site_path_is_kept_as_it_is(self):
        self.assertEqual(objects(self.g, ANN_ABS, "link"),
                         {Literal("https://meeting.example.org/spring", datatype=XSD.anyURI)})
        self.assertEqual(objects(self.g, ANN_REL, "link"), {Literal("/jobs", datatype=XSD.anyURI)})

    def test_a_post_with_neither_writes_neither(self):
        self.assertEqual(objects(self.g, ANN_BARE, "content"), set())
        self.assertEqual(objects(self.g, ANN_BARE, "link"), set())

    def test_the_link_text_and_external_flag_are_not_written(self):
        for slot in ("link_text", "is_external_link"):
            self.assertEqual(set(self.g.subject_objects(BBQS[slot])), set(), slot)

    def test_the_round_trip_counts_content_and_link_as_carried(self):
        with mock.patch("urllib.request.urlopen", FakePostgrest(ANNOUNCEMENT_TABLES)), \
                contextlib.redirect_stderr(io.StringIO()):
            columns = RoundTrip(graph=self.g, kg=self.kg).table("announcements")["columns"]
        self.assertEqual({c: (columns[c]["cells"], columns[c]["carried"]) for c in ("content", "link")},
                         {"content": (2, 2), "link": (2, 2)})

    def test_a_missing_or_refused_view_is_skipped_with_a_note(self):
        for kind, reason in (("missing", "HTTP 404 42P01"), ("refused", "HTTP 401 42501")):
            kg, g, said, _ = export(tables=ANNOUNCEMENT_TABLES, **{kind: {"announcements"}})
            self.assertEqual(kg.unreadable["announcements"], reason)
            self.assertIn(f"announcements not readable ({reason})", said)
            self.assertEqual(set(g.subject_objects(BBQS.content)), set(), kind)
            self.assertEqual(set(g.subjects(RDF.type, BBQS.Announcement)),                # the spine stays
                             set(self.g.subjects(RDF.type, BBQS.Announcement)), kind)

    def test_the_schema_gives_an_announcement_both_slots(self):
        schema = yaml.safe_load((HERE / "bbqs.linkml.yaml").read_text(encoding="utf8"))
        self.assertLessEqual({"content", "link"}, set(schema["classes"]["Announcement"]["slots"]))
        self.assertEqual(schema["slots"]["link"]["range"], "uriorcurie")


class PublicationFacts(unittest.TestCase):
    """publications (#577): the author string, citations, RCR and keywords are written, each in the
    datatype the schema gives its slot, and an author_orcids cell counts as carried when every author's
    ORCID is linked from the paper and every name is in its `authors`. The author's name is carried by
    `authors`, not copied from author_orcids. A citation count or an RCR is carried only by its own slot."""

    @classmethod
    def setUpClass(cls):
        cls.kg, cls.g, cls.said, cls.fake = export(tables=PUBLICATION_TABLES)

    def test_the_author_string_is_written_as_it_is(self):
        self.assertEqual(objects(self.g, PAPER, "authors"), {Literal("First Author, Second Author, Outside Coauthor")})
        self.assertEqual(objects(self.g, PAPER_CITED, "authors"), {Literal("First Author")})

    def test_citations_are_integers_and_zero_is_written(self):
        self.assertEqual(objects(self.g, PAPER, "citations"), {Literal(0)})
        self.assertEqual(objects(self.g, PAPER_CITED, "citations"), {Literal(12)})
        for o in objects(self.g, PAPER, "citations") | objects(self.g, PAPER_CITED, "citations"):
            self.assertEqual(o.datatype, XSD.integer)

    def test_rcr_is_a_float_whether_the_database_holds_an_int_or_a_float(self):
        self.assertEqual(objects(self.g, PAPER, "rcr"), {Literal(0.0, datatype=XSD.float)})
        self.assertEqual(objects(self.g, PAPER_CITED, "rcr"), {Literal(1.37, datatype=XSD.float)})

    def test_each_keyword_is_one_literal(self):
        self.assertEqual(objects(self.g, PAPER, "keywords"), {Literal("behavior"), Literal("pose estimation")})
        self.assertEqual(objects(self.g, PAPER_CITED, "keywords"), set())

    def test_a_paper_with_none_of_the_four_writes_none_of_them(self):
        for slot in ("authors", "citations", "rcr", "keywords", "author_orcids"):
            self.assertEqual(objects(self.g, PAPER_BARE, slot), set(), slot)

    def test_author_orcids_are_links_and_no_name_is_copied_from_them(self):
        self.assertEqual(objects(self.g, PAPER, "author_orcids"),
                         {URIRef(f"https://orcid.org/{ORCID_ONE}"), URIRef(f"https://orcid.org/{ORCID_TWO}")})
        self.assertEqual(objects(self.g, PAPER_CITED, "author_orcids"), {URIRef(f"https://orcid.org/{ORCID_ONE}")})
        names = {"First Author", "Second Author", "An Author With No ORCID"}
        self.assertEqual({(s, p, o) for s, p, o in self.g if isinstance(o, Literal) and str(o) in names},
                         {(BID[PAPER_CITED], BBQS.authors, Literal("First Author"))})   # the author string, nothing else

    def measured(self, graph, tables=PUBLICATION_TABLES):
        with mock.patch("urllib.request.urlopen", FakePostgrest(tables)), \
                contextlib.redirect_stderr(io.StringIO()):
            return RoundTrip(graph=graph, kg=self.kg).table("publications")["columns"]

    def without(self, slot):
        """The export with every statement in `slot` taken out."""
        less = Graph()
        for t in self.g:
            if t[1] != BBQS[slot]:
                less.add(t)
        return less

    @staticmethod
    def renamed(name_of):
        """PUBLICATION_TABLES with each author_orcids item's name replaced by name_of(name)."""
        return {**PUBLICATION_TABLES, "publications": [
            dict(r, author_orcids=[dict(x, name=name_of(x["name"])) for x in r["author_orcids"]])
            for r in PUBLICATION_TABLES["publications"]]}

    def test_the_round_trip_counts_the_four_as_carried(self):
        columns = self.measured(self.g)
        self.assertEqual({c: (columns[c]["cells"], columns[c]["carried"]) for c in ("authors", "citations", "rcr", "keywords")},
                         {"authors": (2, 2), "citations": (2, 2), "rcr": (2, 2), "keywords": (1, 1)})

    def test_an_author_orcids_cell_is_carried_when_every_orcid_is_linked(self):
        # PAPER: both ORCIDs are linked, so the cell is carried. PAPER_CITED: one author has no ORCID,
        # so nothing on the node stands for that author and the cell is not carried.
        orcids = self.measured(self.g)["author_orcids"]
        self.assertEqual((orcids["cells"], orcids["carried"]), (2, 1))

    def test_it_is_not_carried_when_one_orcid_is_not_linked(self):
        less = Graph()
        for t in self.g:
            less.add(t)
        less.remove((BID[PAPER], BBQS.author_orcids, URIRef(f"https://orcid.org/{ORCID_TWO}")))
        orcids = self.measured(less)["author_orcids"]
        self.assertEqual((orcids["cells"], orcids["carried"]), (2, 0))

    def test_it_is_not_carried_when_a_name_is_not_in_the_authors(self):
        # The ORCIDs are all linked, but nothing on the node names the people they belong to.
        orcids = self.measured(self.g, self.renamed(lambda _: "No Such Author"))["author_orcids"]
        self.assertEqual((orcids["cells"], orcids["carried"]), (2, 0))

    def test_a_name_is_found_in_the_authors_without_regard_to_case(self):
        orcids = self.measured(self.g, self.renamed(str.lower))["author_orcids"]
        self.assertEqual((orcids["cells"], orcids["carried"]), (2, 1))

    def test_a_number_is_carried_only_by_its_own_slot(self):
        # PAPER's citations and RCR are both 0: with one slot gone, the other's 0 must not stand in for it.
        for gone, kept in (("rcr", "citations"), ("citations", "rcr")):
            columns = self.measured(self.without(gone))
            self.assertEqual((columns[gone]["cells"], columns[gone]["carried"]), (2, 0), gone)
            self.assertEqual((columns[kept]["cells"], columns[kept]["carried"]), (2, 2), kept)


class TheQuestionsReadWhatTheExporterWrites(unittest.TestCase):
    """CQ18, CQ35, CQ36 and CQ37 (competency_questions.yaml), asked of what export() writes."""

    @classmethod
    def setUpClass(cls):
        spec = yaml.safe_load((HERE / "competency_questions.yaml").read_text(encoding="utf8"))
        cls.prologue = "".join(f"PREFIX {k}: <{v}>\n" for k, v in spec["prefixes"].items())
        cls.questions = {q["id"]: q for q in spec["questions"]}
        cls.g = export()[1]

    def rows(self, name):
        return sorted(tuple(None if v is None else v.toPython() for v in row)
                      for row in self.g.query(self.prologue + self.questions[name]["sparql"]))

    def test_the_four_need_only_what_anon_may_read(self):
        self.assertEqual({name: self.questions[name]["access"] for name in ("CQ18", "CQ35", "CQ36", "CQ37")},
                         dict.fromkeys(("CQ18", "CQ35", "CQ36", "CQ37"), "anon"))

    def test_cq18_names_the_linked_organization_or_else_the_institution_as_written(self):
        self.assertEqual(self.rows("CQ18"), [("Data engineer", "B INSTITUTE"), ("Lab technician", "Lab of Nowhere"),
                                             ("Postdoc in vision", "UNIVERSITY OF A"),
                                             ("Research scientist", "Elsewhere University")])

    def test_cq35_groups_the_jobs_by_institution(self):
        self.assertEqual(self.rows("CQ35"), [("B INSTITUTE", 1, "Data engineer"), ("Elsewhere University", 1, "Research scientist"),
                                             ("Lab of Nowhere", 1, "Lab technician"), ("UNIVERSITY OF A", 1, "Postdoc in vision")])

    def test_cq36_counts_the_kinds(self):
        self.assertEqual(self.rows("CQ36"), [("engineer", 2), ("phd", 1), ("postdoc", 1), ("research_scientist", 1)])

    def test_cq37_names_the_poster_of_the_one_job_with_a_poster_link(self):
        self.assertEqual(self.rows("CQ37"), [("Postdoc in vision", "Pat Poster")])


class AQuestionThatListsExceptions(unittest.TestCase):
    """CQ24 (`reads: exceptions`) lists people who hold more than one kind of role. Finding none is
    an answer only while the export carries the roles at all: with no bbqs:project_role the query
    also returns nothing, and that must read as missing data ("empty"), not as "none found"."""

    @classmethod
    def setUpClass(cls):
        from quality import KGQuality
        cls.KGQuality = KGQuality

    def cq24(self, data_file):
        return next(r for r in self.KGQuality(data_file=data_file).competency() if r["id"] == "CQ24")

    def test_on_the_committed_export_it_finds_none(self):
        row = self.cq24(HERE / "export" / "bbqs.ttl")
        self.assertEqual((row["row_count"], row["status"]), (0, "none"))

    def test_with_the_roles_gone_it_is_empty_not_none(self):
        from rdflib import Graph
        g = Graph().parse(str(HERE / "export" / "bbqs.ttl"), format="turtle")
        g.remove((None, BBQS.project_role, None))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "no_roles.ttl"
            g.serialize(str(path), format="turtle")
            row = self.cq24(path)
        self.assertEqual((row["row_count"], row["status"]), (0, "empty"))


class WhatRunsOnlyInTheInternalBuild(unittest.TestCase):
    """The provenance questions (`access: full`) and the four shapes anon cannot exercise (#15 email,
    #12, #18, #19 provenance) run only in the internal, full-access build (decided 2026-12-17, #575).
    The public page says so instead of reading them as missing data, and the gate counts the same."""

    INTERNAL = {"ConflictingVerifiedProvenanceShape", "EmailUniquePerPersonShape",
                "GradedProvenancePrecedenceShape", "NodeHasProvenanceShape"}

    @classmethod
    def setUpClass(cls):
        from quality import KGQuality
        cls.KGQuality = KGQuality
        cls.anon = {s["shape"]: s for s in KGQuality(data_file=HERE / "export" / "bbqs.ttl").shape_exercise()}
        cls.template = (HERE / "browser" / "template.html").read_text(encoding="utf8")

    def test_on_anon_exactly_the_four_are_internal_only(self):
        self.assertEqual({name for name, s in self.anon.items() if s["internal_only"]}, self.INTERNAL)

    def test_a_shape_with_no_targets_yet_is_not_called_internal(self):
        self.assertFalse(self.anon["RevisionOfLinksTwoPublicationsShape"]["internal_only"])

    def test_the_internal_build_runs_them_itself(self):
        full = self.KGQuality(data_file=HERE / "export" / "bbqs.ttl", access="full").shape_exercise()
        self.assertFalse(any(s["internal_only"] for s in full))

    def test_the_gate_counts_what_it_counted(self):
        self.assertFalse(any(self.anon[name]["exercised"] for name in self.INTERNAL))

    def test_every_internal_shape_is_a_shape(self):
        from quality import INTERNAL_ONLY_SHAPES
        self.assertEqual({str(s).rsplit("#", 1)[1] for s in INTERNAL_ONLY_SHAPES}, self.INTERNAL)
        shapes = set(self.KGQuality(data_file=HERE / "export" / "bbqs.ttl").shapes.subjects(RDF.type, URIRef("http://www.w3.org/ns/shacl#NodeShape")))
        self.assertLessEqual(set(INTERNAL_ONLY_SHAPES), shapes)

    def test_the_page_says_internal_build_only(self):
        # assertTrue, not assertIn: a failure would print the whole page.
        self.assertTrue('"n/a": { cls: "na", text: "internal build only", '
                        'tip: "Runs in the internal build, on data that is not public (decided 2026-12-17)" }'
                        in self.template, "STATUS[\"n/a\"] does not say internal build only")
        self.assertFalse("n/a on anon" in self.template, "the page still says n/a on anon")
        self.assertTrue("s.internal_only" in self.template, "the Shapes tab does not label internal-only shapes")


if __name__ == "__main__":
    unittest.main(verbosity=1)
