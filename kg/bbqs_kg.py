#!/usr/bin/env python3
"""BBQS knowledge graph pipeline as one object.

`BBQSKnowledgeGraph` wraps the exporter (Supabase `resources` spine -> instance Turtle) and the
SHACL validator (pyshacl) as methods of a single class. `export.py` and `validate.py` are now thin
click CLIs over this class, so their documented commands keep working; `main.py` runs the two
steps in sequence with one call.

Spine-first: since the Phase-5 backfill EVERY entity is in `resources`, so every node is minted from
resources.id and each detail table is joined on by resource_id. An unknown/deprecated resource_type
(e.g. legacy `project`, superseded by `grant` since Project=Grant) is skipped, never noded.

    python kg/main.py [out.ttl]        # export, then validate the result
Requires rdflib (already in kg/.venv from pyshacl).
"""
import collections
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from identity_keys import nih_award_core, orcid_key

HERE = Path(__file__).resolve().parent
BBQS = Namespace("https://brain-bbqs.org/schema#")
BID = Namespace("https://brain-bbqs.org/id/")

# The resource_links predicates the exporter writes, each a kg/bbqs.linkml.yaml slot: the predicates
# resource_links_predicate_check lets the table hold (tests/guards/kg-resource-links-parity holds
# the two equal). A row with any other predicate is never written.
RESOURCE_LINK_SLOTS = frozenset({"trained_on", "evaluates", "was_attributed_to", "produced"})

# resources.resource_type -> bbqs class local name. A type absent here (e.g. deprecated `project`)
# is NOT minted as a node.
TYPE_CLASS = {
    "investigator": "Investigator", "organization": "ResearchOrganization", "grant": "Project",
    "publication": "Publication", "software": "SoftwareTool", "tool": "Tool", "dataset": "Dataset",
    "protocol": "Protocol", "benchmark": "Benchmark", "ml_model": "MLModel", "job": "Job",
    "announcement": "Announcement", "funding": "FundingOpportunity", "species": "Species",
    "device": "Device", "device_category": "DeviceCategory", "device_manufacturer": "DeviceManufacturer",
    "working_group": "WorkingGroup", "event": "Event", "standard": "Standard",
}

# The columns anon may read of the objects whose anon access is column by column (migration
# 20261117190000_hide_private_columns_from_anon). PostgREST runs select=* as SELECT *, which needs
# every column, so anon is refused it on these: fetch() asks for these columns instead. None is a
# private column (auth user id, e-mail address, review note); tests/guards/anon-private-columns and
# kg/test_anon_columns.py check that against the migration, and test_exporter.py serves these objects
# the way PostgREST does after it. Every column here exists live (types.ts), so the lists work before
# the migration too.
# projects.metadata (the questionnaire answers) is left out: the export writes nothing from it.
PUBLIC_COLUMNS = {
    "resources": "id,name,resource_type,description,external_url,metadata,organization_id,created_at,updated_at",
    "projects": "id,grant_number,grant_id,organization_id,resource_id,metadata_completeness,keywords,"
                "study_species,study_human,website,onboarding_status,created_at,updated_at",
    "investigators_public": "id,name,orcid,profile_url,role,working_groups,research_areas,skills,resource_id,"
                            "scholar_id,created_at,updated_at,onboarded",
    "dandisets": "id,resource_id,instance,dandiset_id,name,description,contact_name,file_count,size_bytes,"
                 "license,access,species,award_numbers,draft_url,api_url,neurosift_url,last_synced_at,"
                 "created_at,updated_at,hidden",
    "announcements": "id,title,content,link,link_text,is_external_link,organization_id,resource_id,"
                     "created_at,updated_at",
}


def _shown(path) -> str:
    """A path for log lines, relative to kg/ when it can be (relpath fails across Windows drives)."""
    try:
        return os.path.relpath(path, HERE)
    except ValueError:
        return str(path)


class BBQSKnowledgeGraph:
    """Exports the BBQS KG from Supabase and validates it against the SHACL validation shapes."""

    DEFAULT_EXPORT_PATH = HERE / "export" / "bbqs.ttl"
    DEFAULT_SHAPES_DIR = HERE / "shapes"

    def __init__(self, url=None, key=None):
        self.url = (url or os.environ.get("SUPABASE_URL") or self._client_default("VITE_SUPABASE_URL") or "").rstrip("/")
        self.key = key or os.environ.get("SUPABASE_KEY") or self._client_default("VITE_SUPABASE_PUBLISHABLE_KEY") or ""
        if not self.url or not self.key:
            raise SystemExit(
                "Set SUPABASE_URL and SUPABASE_KEY, or run from the repo so BBQSKnowledgeGraph can "
                "read the public values from src/integrations/supabase/client.ts."
            )
        self.graph = Graph()
        self.graph.bind("bbqs", BBQS)
        self.graph.bind("bid", BID)
        self.unreadable = {}       # table -> why fetch() got no rows (HTTP status, PostgREST code)
        self.missing_columns = {}  # table -> PUBLIC_COLUMNS entries this database does not have (42703)

    @staticmethod
    def _client_default(js_const):
        """Read a public fallback value from the app's supabase client (single source of truth)."""
        try:
            txt = (HERE / ".." / "src" / "integrations" / "supabase" / "client.ts").read_text(encoding="utf8")
        except OSError:
            return None
        m = re.search(js_const + r'\s*\|\|\s*"([^"]+)"', txt)
        return m.group(1) if m else None

    def fetch(self, table, select="*"):
        """All rows of a table via PostgREST (tables here are < 1000 rows, so one request).

        "*" means every column anon may read: PUBLIC_COLUMNS for an object anon reads column by column.

        A table or view this key may not read, or that does not exist (a migration not applied yet),
        gives no rows: the export goes on without it, and the reason is printed and kept in
        self.unreadable, e.g. "HTTP 404 42P01" (missing) or "HTTP 401 42501" (refused)."""
        if select == "*":
            select = PUBLIC_COLUMNS.get(table, "*")
        columns = None if select == "*" else [c.strip() for c in select.split(",") if c.strip()]
        if columns:                                # a column found missing earlier in this run: not asked again
            columns = [c for c in columns if c not in self.missing_columns.get(table, ())] or columns
        while True:
            req = urllib.request.Request(
                f"{self.url}/rest/v1/{table}?select={','.join(columns) if columns else '*'}",
                headers={"apikey": self.key, "Authorization": f"Bearer {self.key}", "Range": "0-9999"},
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read() or "[]")
            except urllib.error.HTTPError as e:
                try:                               # PostgREST names the cause in the body: 42P01, PGRST205, 42501
                    body = json.loads(e.read() or b"{}")
                    code, message = body.get("code") or "", body.get("message") or ""
                except (AttributeError, OSError, TypeError, ValueError):
                    code, message = "", ""
                # A column this database does not have (42703: an older or newer schema than the one
                # PUBLIC_COLUMNS names) costs that one column, not the whole table: drop it, say so, and
                # ask again. Anything else still gives no rows.
                gone = re.search(r'column (?:"?\w+"?\.)?"?(\w+)"? does not exist', message)
                if code == "42703" and columns and gone and gone.group(1) in columns:
                    columns.remove(gone.group(1))
                    self.missing_columns.setdefault(table, []).append(gone.group(1))
                    print(f"  ! {table}: column {gone.group(1)} does not exist in this database; "
                          "exported without it", file=sys.stderr)
                    if columns:
                        continue
                self.unreadable[table] = f"HTTP {e.code}" + (f" {code}" if code else "")
                print(f"  ! {table}: {self.unreadable[table]} (RLS hidden or missing)", file=sys.stderr)
                return []

    @staticmethod
    def mechanism(grant_number):
        """NIH activity code (R61/U01/RF1/R34/…) parsed from the grant number."""
        m = re.search(r"([A-Z]{1,3}\d{2})", grant_number or "")
        return m.group(1) if m else None

    @staticmethod
    def orcid_iri(value):
        """An ORCID iD in any common form ('0000-...', 'orcid.org/...', a full URL, a lower-case x) ->
        its one IRI, by the ORCID key (kg/identity_keys.py) the database's unique index uses."""
        key = orcid_key(value) if value else None
        return URIRef(f"https://orcid.org/{key}") if key else None

    NCBI_TAXON = re.compile(r"NCBITaxon:([1-9][0-9]*)")
    NCBI_TAXON_IRI = "http://purl.obolibrary.org/obo/NCBITaxon_"

    @classmethod
    def ncbi_taxon_iri(cls, value):
        """'NCBITaxon:9606' -> <http://purl.obolibrary.org/obo/NCBITaxon_9606>, the IRI the schema's
        NCBITaxon prefix expands to. Only that exact form, the one species.ncbi_taxon_id's CHECK allows
        (20261217190000); any other value, a null or a missing column gives None (#593)."""
        m = cls.NCBI_TAXON.fullmatch(value) if isinstance(value, str) else None
        return URIRef(cls.NCBI_TAXON_IRI + m.group(1)) if m else None

    @staticmethod
    def core_award(value):
        """'1R34DA059723-01' / 'R34DA059723' -> 'R34DA059723', the form grants.grant_number holds
        (the NIH core, kg/identity_keys.py's nih_award_core)."""
        return nih_award_core(value) if value else None

    @staticmethod
    def timestamp(value):
        """A timestamptz as PostgREST writes it ('2026-12-31T23:59:59+00:00') -> an xsd:dateTime literal.
        Anything else -> None: not written, rather than written as a literal of the wrong type."""
        text = str(value or "").strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?", text):
            return Literal(text, datatype=XSD.dateTime)
        return None

    def add(self, subj, pred, value, cast=str, datatype=None):
        if value is not None and value != "":
            v = cast(value) if cast else value
            self.graph.add((subj, BBQS[pred], Literal(v, datatype=datatype) if datatype else Literal(v)))

    def export(self, out_path: Path | str | None = None) -> Path:
        """Build the instance graph from Supabase and serialize it to out_path. Returns out_path.

        Spine-first: one node per `resources` row, keyed by resources.id; each detail table is joined
        onto its spine node by resource_id. Unknown/deprecated resource_types are skipped.
        """
        out_path = Path(out_path) if out_path else self.DEFAULT_EXPORT_PATH
        g = self.graph

        # ---- id -> spine IRI maps (every entity is now in the resources spine) ----
        def id_map(table):
            return {r["id"]: BID[r["resource_id"]]
                    for r in self.fetch(table, "id,resource_id") if r.get("resource_id")}

        org_node = id_map("organizations")
        man_node = id_map("device_manufacturers")
        # investigators is RLS-hidden under anon; investigators_public carries the same id and
        # resource_id, so every role holder resolves either way.
        inv_node = {**id_map("investigators_public"), **id_map("investigators")}
        grant_node, gn_node, cat_node, wg_node, proj_node, pub_node = {}, {}, {}, {}, {}, {}
        spine_class = {}                             # spine node -> its class, to attach detail rows by type

        # ---- 1. Node spine: one node per resources row, typed by resource_type ----
        skipped = collections.Counter()
        for r in self.fetch("resources"):
            cls = TYPE_CLASS.get(r["resource_type"])
            if cls is None:                          # deprecated/unknown type (e.g. legacy 'project')
                skipped[r["resource_type"]] += 1
                continue
            n = BID[r["id"]]
            spine_class[n] = cls
            g.add((n, RDF.type, BBQS[cls]))
            if cls == "WorkingGroup" and r.get("name"):
                wg_node[r["name"].strip().lower()] = n
            self.add(n, "name", r.get("name"))
            self.add(n, "description", r.get("description"))
            self.add(n, "external_url", r.get("external_url"), datatype=XSD.anyURI)
            for award in (r.get("metadata") or {}).get("award_numbers") or []:
                self.add(n, "award_numbers", award)
            if r.get("organization_id") and r["organization_id"] in org_node:
                g.add((n, BBQS["part_of_org"], org_node[r["organization_id"]]))

        # ---- 2. Detail: attach each table's columns to its spine node (by resource_id) ----
        # Project = grants (award facet) enriched by projects (science facet), both on the grant node.
        for gr in self.fetch("grants"):
            rid = gr.get("resource_id")
            if not rid:
                continue
            n = BID[rid]
            grant_node[gr["id"]] = n
            gn_node[gr["grant_number"]] = n
            self.add(n, "grant_number", gr.get("grant_number"))
            self.add(n, "mechanism", self.mechanism(gr.get("grant_number")))
            self.add(n, "title", gr.get("title"))
            self.add(n, "abstract", gr.get("abstract"))
            self.add(n, "nih_link", gr.get("nih_link"), datatype=XSD.anyURI)
            self.add(n, "reporter_project_num", gr.get("reporter_project_num"))
            self.add(n, "award_amount", gr.get("award_amount"), cast=None)
            self.add(n, "fiscal_year", gr.get("fiscal_year"), cast=None)

        # Species detail + a resolver that folds species_aliases (synonyms / scientific names).
        species_by_name, species_rows = {}, []
        for sp in self.fetch("species"):
            rid = sp.get("resource_id")
            if not rid:
                continue
            n = BID[rid]
            species_rows.append((n, sp))
            self.add(n, "common_name", sp.get("common_name"))
            for rank in ("taxonomy_class", "taxonomy_order", "taxonomy_family", "taxonomy_genus"):
                self.add(n, rank, sp.get(rank))   # xsd:string; a null rank writes nothing (#581)
            # The NCBI taxon as its OBO IRI. Before the migration adds the column the key is absent, and a
            # value of any other form is not guessed at: both write nothing (#593).
            if self.ncbi_taxon_iri(sp.get("ncbi_taxon_id")):
                g.add((n, BBQS["ncbi_taxon_id"], self.ncbi_taxon_iri(sp["ncbi_taxon_id"])))
            for key in (sp.get("name"), sp.get("common_name")):
                if key:
                    species_by_name.setdefault(key.strip().lower(), n)

        aliases = self.fetch("species_aliases")
        canon_of = {}
        for a in aliases:
            canon = (a.get("canonical") or a.get("common_name") or a.get("alias") or "").strip().lower()
            if not canon:
                continue
            for form in (a.get("alias"), a.get("canonical"), a.get("common_name")):
                if form:
                    canon_of[form.strip().lower()] = canon
        iri_of_canon = {}
        for n, sp in species_rows:
            for key in (sp.get("name"), sp.get("common_name")):
                if key:
                    c = canon_of.get(key.strip().lower())
                    if c:
                        iri_of_canon.setdefault(c, n)
        for a in aliases:  # emit aliases onto species nodes so shape #7 verifies from the graph itself
            canon = (a.get("canonical") or a.get("common_name") or a.get("alias") or "").strip().lower()
            target = iri_of_canon.get(canon) or species_by_name.get(canon)
            if target is None:
                continue
            for form in (a.get("alias"), a.get("canonical"), a.get("common_name")):
                if form:
                    self.add(target, "aliases", form)

        def resolve_species(value):
            v = str(value).strip().lower()
            if v in species_by_name:
                return species_by_name[v]
            c = canon_of.get(v)
            if c:
                return iri_of_canon.get(c) or species_by_name.get(c)
            return None

        # "No species by design" markers (infrastructure awards): recorded as study_scope, NOT a
        # species claim, so #7 doesn't flag them. Driven by a species_aliases 'not_applicable' subkind
        # when it exists; until then "all species" is the fallback. TBD placeholders (genetic species,
        # requires verification, new model system) are deliberately NOT here -- #7 must keep flagging.
        not_applicable = {"all species"}
        not_applicable |= {a["alias"].strip().lower() for a in aliases
                           if a.get("kind") in ("not_applicable", "no_species") and a.get("alias")}

        dangling_species = []
        for p in self.fetch("projects"):
            n = gn_node.get(p["grant_number"])
            if n is None:
                continue
            proj_node[p["id"]] = n
            if p.get("organization_id") in org_node:
                g.add((n, BBQS["part_of_org"], org_node[p["organization_id"]]))
            self.add(n, "website", p.get("website"), datatype=XSD.anyURI)
            self.add(n, "onboarding_status", p.get("onboarding_status"))
            if p.get("study_human") is not None:
                g.add((n, BBQS["studies_human"], Literal(bool(p["study_human"]))))
            for kw in p.get("keywords") or []:
                self.add(n, "keywords", kw)
            for name in p.get("study_species") or []:
                if str(name).strip().lower() in not_applicable:
                    self.add(n, "study_scope", name)   # names no species by design (e.g. infra awards)
                    continue
                # Link, don't copy: a claim that resolves is the studies_species link alone (the name
                # is the Species node's); only a claim with no node to link to is kept as text.
                target = resolve_species(name)
                if target is not None:
                    g.add((n, BBQS["studies_species"], target))
                else:
                    self.add(n, "studies_species_unresolved", name)
                    dangling_species.append((p["grant_number"], name))

        # Device categories (build key -> node for device_models), then models and manufacturers.
        for cat in self.fetch("device_categories"):
            rid = cat.get("resource_id")
            if not rid:
                continue
            n = BID[rid]
            cat_node[cat["key"]] = n
            self.add(n, "category_key", cat.get("key"))
            self.add(n, "label", cat.get("label"))
            for meas in cat.get("measures") or []:
                self.add(n, "measures", meas)
            for use in cat.get("typical_use_cases") or []:
                self.add(n, "typical_use_cases", use)
            self.add(n, "schema_org_type", cat.get("schema_org_type"))
        for dm in self.fetch("device_models"):
            rid = dm.get("resource_id")
            if not rid:
                continue
            n = BID[rid]
            self.add(n, "model_name", dm.get("model_name"))
            if dm.get("device_class") and dm["device_class"] in cat_node:
                g.add((n, BBQS["device_category"], cat_node[dm["device_class"]]))
            if dm.get("manufacturer_id") and dm["manufacturer_id"] in man_node:
                g.add((n, BBQS["manufacturer"], man_node[dm["manufacturer_id"]]))
            self.add(n, "sampling_rate_hz", dm.get("sampling_rate_hz"), cast=None)
            # The rest of what the catalog says about a model, slot for slot as bbqs.linkml.yaml declares it.
            for al in dm.get("aliases") or []:
                self.add(n, "aliases", al)
            for sig in dm.get("output_signals") or []:
                self.add(n, "output_signals", sig)
            self.add(n, "price_tier", dm.get("price_tier"))
            self.add(n, "regulatory_class", dm.get("regulatory_class"))
            self.add(n, "product_url", dm.get("product_url"), datatype=XSD.anyURI)
            for url in dm.get("manual_urls") or []:
                self.add(n, "manual_urls", url, datatype=XSD.anyURI)
            for url in dm.get("sdk_urls") or []:
                self.add(n, "sdk_urls", url, datatype=XSD.anyURI)
        for man in self.fetch("device_manufacturers"):
            rid = man.get("resource_id")
            if not rid:
                continue
            n = BID[rid]
            self.add(n, "homepage_url", man.get("homepage_url"), datatype=XSD.anyURI)
            self.add(n, "country", man.get("country"))
            for al in man.get("aliases") or []:
                self.add(n, "aliases", al)
        # Which kinds of instrument each project uses: the project_device_usage view (anon-readable),
        # one row per project and device category its methods evidence names. A row whose project or
        # category has no node is skipped, not written as a dangling link.
        uses = 0
        core = {re.sub(r"^\d|-\w+$", "", k or ""): n for k, n in gn_node.items()}   # 1R34DA059723-01 -> R34DA059723
        for u in self.fetch("project_device_usage"):
            proj = (proj_node.get(u.get("project_id")) or gn_node.get(u.get("grant_number"))
                    or core.get(re.sub(r"^\d|-\w+$", "", u.get("grant_number") or "")))
            cat = cat_node.get(u.get("category_key"))
            if proj is not None and cat is not None and (proj, BBQS["uses_device_category"], cat) not in g:
                g.add((proj, BBQS["uses_device_category"], cat))
                uses += 1

        for pub in self.fetch("publications"):
            rid = pub.get("resource_id")
            if not rid:
                continue
            n = pub_node[pub["id"]] = BID[rid]
            self.add(n, "title", pub.get("title"))
            for o in pub.get("author_orcids") or []:
                if self.orcid_iri(o):
                    g.add((n, BBQS["author_orcids"], self.orcid_iri(o)))
            self.add(n, "doi", pub.get("doi"), datatype=XSD.anyURI)
            self.add(n, "pmid", pub.get("pmid"))
            self.add(n, "journal", pub.get("journal"))
            self.add(n, "year", pub.get("year"), cast=None)
            # #577: the author string (the names; author_orcids above links the ORCIDs), the citation
            # count (xsd:integer, a 0 written like any count), the RCR (range float: the database holds
            # an int 0 for most papers and a float for the rest, so both are cast) and each keyword.
            self.add(n, "authors", pub.get("authors"))
            self.add(n, "citations", pub.get("citations"), cast=None)
            self.add(n, "rcr", pub.get("rcr"), cast=float, datatype=XSD.float)
            for kw in pub.get("keywords") or []:
                self.add(n, "keywords", kw)

        tool_node = {}
        for st in self.fetch("software_tools"):
            rid = st.get("resource_id")
            if not rid:
                continue
            n = tool_node[st["id"]] = BID[rid]
            self.add(n, "repo_url", st.get("repo_url"), datatype=XSD.anyURI)
            self.add(n, "docs_url", st.get("docs_url"), datatype=XSD.anyURI)
            self.add(n, "language", st.get("language"))
            self.add(n, "software_license", st.get("license"))
            self.add(n, "version", st.get("version"))
        # Announcements (#582): the post's body and its link, read by the public columns (PUBLIC_COLUMNS;
        # posted_by stays hidden). The link is written as stored, a site path ("/jobs") included: a relative
        # reference is a lexically valid xsd:anyURI. link_text and is_external_link are how the site renders
        # the link (roundtrip.NOT_FACTS) and are not written. A missing or refused view writes neither.
        for an in self.fetch("announcements"):
            rid = an.get("resource_id")
            if not rid:
                continue
            n = BID[rid]
            self.add(n, "content", an.get("content"))
            self.add(n, "link", (an.get("link") or "").strip() or None, datatype=XSD.anyURI)
        fund_node = {}
        for fo in self.fetch("funding_opportunities"):
            rid = fo.get("resource_id")
            if not rid:
                continue
            n = fund_node[fo["id"]] = BID[rid]
            for col in ("fon", "activity_code", "status", "announcement_type"):
                self.add(n, "opportunity_type" if col == "announcement_type" else col, fo.get(col))
            for col in ("open_date", "posted_date", "expiration_date"):   # typed, so date comparisons work
                self.add(n, col, (fo.get(col) or "")[:10] or None, datatype=XSD.date)
            self.add(n, "url", fo.get("url"), datatype=XSD.anyURI)
            for code in fo.get("eligible_activity_codes") or []:
                self.add(n, "eligible_activity_codes", code)
            # #580: one literal per due date, the JSON of its {date, type} object with sorted keys (the
            # form kg/roundtrip.py compares); each relevance tag and each participating organization as
            # written (the funding_org links say who pays; these are the names the notice gives); the
            # budget as xsd:float, its slots' range, an int cast too; the notes in their own slot.
            due = fo.get("due_dates")
            for item in due if isinstance(due, list) else [due]:
                self.add(n, "due_dates", json.dumps(item, sort_keys=True) if isinstance(item, dict) else item)
            for col in ("relevance_tags", "participating_orgs"):
                for value in fo.get(col) or []:
                    self.add(n, col, value)
            for col in ("budget_ceiling", "budget_floor"):
                self.add(n, col, fo.get(col), cast=float, datatype=XSD.float)
            self.add(n, "notes", fo.get("notes"))

        # Jobs: what the job board shows anyone, from the public_jobs view (the jobs table itself is not
        # anon-readable; its contact fields and posted_by are hidden on purpose, 20260515233153, and
        # are never read here). Each row goes onto its Job spine node; a row with none is skipped.
        # Link, don't copy: the institution is the part_of_org link wherever an organization node
        # resolves (the spine row's, or the job row's own organization_id), and the text as written
        # (job_institution) only for a job with no such link.
        job_rows, jobs_unnoded, bad_expiry = [], 0, 0
        for jb in self.fetch("public_jobs"):
            n = BID[jb["resource_id"]] if jb.get("resource_id") else None
            if spine_class.get(n) != "Job":
                jobs_unnoded += 1
                continue
            job_rows.append((n, jb))
            for col in ("job_type", "location", "department"):
                self.add(n, col, jb.get(col))
            self.add(n, "application_url", jb.get("application_url"), datatype=XSD.anyURI)
            expires = self.timestamp(jb.get("expires_at"))
            if expires is not None:
                g.add((n, BBQS["expires_at"], expires))
            elif jb.get("expires_at"):
                bad_expiry += 1
            if jb.get("is_active") is not None:
                g.add((n, BBQS["is_active"], Literal(bool(jb["is_active"]))))
            if jb.get("organization_id") in org_node:
                g.add((n, BBQS["part_of_org"], org_node[jb["organization_id"]]))
        jobs_as_text = set()
        for n, jb in job_rows:                       # after every row's link, so row order cannot matter
            if (n, BBQS["part_of_org"], None) not in g and str(jb.get("institution") or "").strip():
                self.add(n, "job_institution", jb["institution"])
                jobs_as_text.add(n)

        for o in self.fetch("organizations"):        # name/description already come from the spine row
            rid = o.get("resource_id")
            if rid:
                self.add(BID[rid], "external_url", o.get("url"))

        # People: identity and the facts the schema carries. The free-text role is the consortium
        # label (consortium_role), never a project role -- that is the ProjectRole edge (#283).
        for ip in self.fetch("investigators_public"):
            rid = ip.get("resource_id")
            if not rid:
                continue
            n = BID[rid]
            if self.orcid_iri(ip.get("orcid")):
                g.add((n, BBQS["orcid"], self.orcid_iri(ip["orcid"])))
            self.add(n, "consortium_role", ip.get("role"))
            self.add(n, "scholar_id", ip.get("scholar_id"))
            for area in ip.get("research_areas") or []:
                self.add(n, "research_areas", area)
            for skill in ip.get("skills") or []:
                self.add(n, "skills", skill)
            for wg in ip.get("working_groups") or []:
                if str(wg).strip().lower() in wg_node:
                    g.add((n, BBQS["member_of_group"], wg_node[str(wg).strip().lower()]))

        # ---- 3. Links held in join tables ----
        for io in self.fetch("investigator_organizations"):
            org, inv = org_node.get(io.get("organization_id")), inv_node.get(io.get("investigator_id"))
            if org is not None and inv is not None:
                g.add((org, BBQS["members"], inv))
        # Curated links between two spine rows (resource_links, 20261116150000; revision_of since
        # 20261117181500): one row is one (subject, bbqs:<predicate>, object) link. Written only for a
        # predicate in RESOURCE_LINK_SLOTS and only between two typed nodes: a row whose end is gone,
        # or is a type the spine skips, is left out rather than written as a dangling link. A table
        # not there yet (its migration not applied) gives no rows and a note, and the export goes on.
        links_written = links_skipped = 0
        for rl in self.fetch("resource_links", "subject_id,predicate,object_id"):
            s = BID[rl["subject_id"]] if rl.get("subject_id") else None
            o = BID[rl["object_id"]] if rl.get("object_id") else None
            if rl.get("predicate") in RESOURCE_LINK_SLOTS and s in spine_class and o in spine_class:
                g.add((s, BBQS[rl["predicate"]], o))
                links_written += 1
            else:
                links_skipped += 1
        # Who funds each call (funding_opportunity_orgs, 20261103130000): one row per organization
        # behind a call, resolved from its participating_orgs. The issuer is among them, and is the
        # call's part_of_org as well (its spine row): part_of_org says who issued it, funding_org who
        # pays, so "which calls does this institute fund" needs only funding_org. Written between a
        # FundingOpportunity node and a ResearchOrganization node; any other row is skipped.
        funder_links = funder_skipped = 0
        for fo_org in self.fetch("funding_opportunity_orgs", "funding_opportunity_id,organization_id"):
            call, org = fund_node.get(fo_org.get("funding_opportunity_id")), org_node.get(fo_org.get("organization_id"))
            if spine_class.get(call) == "FundingOpportunity" and spine_class.get(org) == "ResearchOrganization":
                g.add((call, BBQS["funding_org"], org))
                funder_links += 1
            else:
                funder_skipped += 1
        # The software a project is recorded as using (project_software_tools, 20261103140000). Only
        # relation 'uses' is written: 'develops' has no slot, and is not called 'uses'.
        software_links = software_skipped = software_other = 0
        for ps in self.fetch("project_software_tools", "project_id,software_tool_id,relation"):
            if (ps.get("relation") or "uses") != "uses":
                software_other += 1
                continue
            proj, tool = proj_node.get(ps.get("project_id")), tool_node.get(ps.get("software_tool_id"))
            if spine_class.get(proj) == "Project" and spine_class.get(tool) == "SoftwareTool":
                g.add((proj, BBQS["uses_software"], tool))
                software_links += 1
            else:
                software_skipped += 1
        for pp in self.fetch("project_publications"):
            proj, pub = proj_node.get(pp.get("project_id")), pub_node.get(pp.get("publication_id"))
            if proj is not None and pub is not None:
                g.add((proj, BBQS["produced"], pub))
        dandi_node = {}
        species_links, species_unnamed = set(), []
        for d in self.fetch("dandisets"):
            # A hidden row has no resources row (20261105120000), so no resource_id; the hidden check
            # is belt and braces, matching roundtrip.HIDEABLE, should one ever keep its resource_id.
            if not d.get("resource_id") or d.get("hidden") is True:
                continue
            n = dandi_node[d["id"]] = BID[d["resource_id"]]
            # License and access as the CURIE strings the DANDI sync stores ("spdx:CC-BY-4.0",
            # "dandi:OpenAccess"), not expanded to IRIs (#578). The counts as xsd:integer: Literal(int)
            # has no size limit, and a live size_bytes is above 2^31. 0 is written.
            self.add(n, "license", d.get("license"))
            self.add(n, "access", d.get("access"))
            self.add(n, "file_count", d.get("file_count"), cast=None)
            self.add(n, "size_bytes", d.get("size_bytes"), cast=None)
            for award in d.get("award_numbers") or []:       # the dataset's own award claim
                self.add(n, "award_numbers", award)
                proj = gn_node.get(self.core_award(award))
                if proj is not None:
                    g.add((proj, BBQS["funded_datasets"], n))
            # The species its own DANDI record names. DANDI writes "<scientific name> - <common name>"
            # ("Mus musculus - House mouse"), which is no species row's name as a whole, so each half is
            # tried after the whole value. Link, don't copy: a value that resolves is the link alone; one
            # that names no species node ("Unidentified") is left out and counted, never a guessed node.
            for value in d.get("species") or []:
                forms = [str(value)] + [half for half in str(value).split(" - ") if half.strip()]
                target = next((t for t in map(resolve_species, forms) if t is not None), None)
                if target is not None:
                    g.add((n, BBQS["dataset_species"], target))
                    species_links.add((n, target))
                else:
                    species_unnamed.append(f"{d.get('dandiset_id')} {str(value)!r}")
        for gd in self.fetch("grant_dandisets"):
            proj, ds = grant_node.get(gd.get("grant_id")), dandi_node.get(gd.get("dandiset_id"))
            if proj is not None and ds is not None:
                g.add((proj, BBQS["funded_datasets"], ds))
        # Who posted each job (public_job_posters, 20261117170000, #575): the job's spine row and its
        # poster's investigator spine row, and nothing else (jobs.posted_by, an auth user id, and the
        # contact fields stay hidden). Written from a Job node to an Investigator node only; a row
        # whose end is no node, or a node of another class, is skipped. A view that is not there yet
        # (its migration not applied) or that anon may not read gives no rows and a note.
        poster_links = poster_skipped = 0
        for jp in self.fetch("public_job_posters", "job_resource_id,poster_resource_id"):
            job = BID[jp["job_resource_id"]] if jp.get("job_resource_id") else None
            poster = BID[jp["poster_resource_id"]] if jp.get("poster_resource_id") else None
            if spine_class.get(job) == "Job" and spine_class.get(poster) == "Investigator":
                g.add((job, BBQS["posted_by"], poster))
                poster_links += 1
            else:
                poster_skipped += 1

        # ---- 4. Reified per-project role (grant_investigators) ----
        roles = 0
        for gi in self.fetch("grant_investigators"):
            n = BID["role/" + gi["id"]]
            g.add((n, RDF.type, BBQS["ProjectRole"]))
            self.add(n, "project_role", gi.get("role"))
            self.add(n, "role_source", gi.get("role_source"))
            if gi.get("grant_id") and gi["grant_id"] in grant_node:
                g.add((n, BBQS["on_project"], grant_node[gi["grant_id"]]))
            held = inv_node.get(gi.get("investigator_id"))
            if held is not None:                          # omit rather than write a dangling edge
                g.add((n, BBQS["held_by"], held))
            roles += 1

        out_path.parent.mkdir(parents=True, exist_ok=True)
        g.serialize(destination=str(out_path), format="turtle")

        counts = {}
        for _, _, o in g.triples((None, RDF.type, None)):
            counts[o.split("#")[-1]] = counts.get(o.split("#")[-1], 0) + 1
        print(f"Wrote {out_path}: {len(g)} triples")
        print("Nodes by type: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        print(f"ProjectRole edges: {roles}")
        print(f"uses_device_category edges: {uses}")
        print(f"Job details (public_jobs): {len(job_rows)} rows on a Job node"
              + (f", {jobs_unnoded} with no Job node (skipped)" if jobs_unnoded else "")
              + f"; institution kept as text for {len(jobs_as_text)} jobs (no organization node to link)"
              + (f"; {bad_expiry} expires_at not a timestamp (not written)" if bad_expiry else ""))
        print(f"resource_links: {links_written} written, {links_skipped} skipped")
        print(f"funding_org links (funding_opportunity_orgs): {funder_links}"
              + (f", {funder_skipped} skipped (an end that is not a node)" if funder_skipped else ""))
        print(f"uses_software links (project_software_tools): {software_links}"
              + (f", {software_skipped} skipped (an end that is not a node)" if software_skipped else "")
              + (f", {software_other} with a relation other than uses (not written)" if software_other else ""))
        print(f"posted_by links (public_job_posters): {poster_links}"
              + (f", {poster_skipped} skipped (an end that is not a node)" if poster_skipped else ""))
        print(f"dataset_species links (dandisets.species): {len(species_links)}"
              + (f", {len(species_unnamed)} value(s) that name no species node (not written): "
                 + ", ".join(species_unnamed) if species_unnamed else ""))
        for table, lost in (("public_jobs", "job details (kind, place, expiry, link, institution text)"),
                            ("public_job_posters", "posted_by"),
                            ("announcements", "announcement content or link"),
                            ("funding_opportunity_orgs", "funding_org"),
                            ("project_software_tools", "uses_software"),
                            ("resource_links", "curated links (" + ", ".join(sorted(RESOURCE_LINK_SLOTS)) + ")")):
            if table in self.unreadable:
                print(f"  {table} not readable ({self.unreadable[table]}): no {lost} in this export")
        if skipped:
            print("Skipped (deprecated/unknown resource_type, not noded): " +
                  ", ".join(f"{k}={v}" for k, v in sorted(skipped.items())))
        if dangling_species:
            print(f"\nUnresolved study_species (dangling -- a real #7 inconsistency): {len(dangling_species)}")
            for gn, name in dangling_species:
                print(f"  {gn}: {name!r} has no matching Species node")

        return out_path

    # ---- explorer (globe -> US map -> graph panel) ----------------------------------------------

    def export_explorer_json(self, out_path: Path | str | None = None) -> Path:
        """Turn the instance graph built by export() into bbqs_explorer.json for kg/explorer/index.html.

        Walks self.graph (run export() first) into {nodes, edges, orgs, unplaced_orgs,
        unplaced_projects}. Edges are tagged "asserted" (already a triple, e.g. on_project) or
        "derived" (computed here, e.g. project<->organization via NIH RePORTER, or project<->project
        affinity from shared species/keywords) -- rendered differently so nobody mistakes a computed
        tie for a triple that's actually in the exported graph. Returns out_path.
        """
        from explorer_geocode import geocode

        out_path = Path(out_path) if out_path else HERE / "explorer" / "bbqs_explorer.json"
        g = self.graph

        nodes = {}
        for s, p, o in g:
            nodes.setdefault(str(s), {"id": str(s), "type": None, "name": None, "props": {}, "triples": []})
        for s, p, o in g.triples((None, RDF.type, None)):
            nodes[str(s)]["type"] = str(o).rsplit("#", 1)[-1]

        orgs_by_name = {}
        for s, p, o in g:
            if p == RDF.type:
                continue
            node = nodes[str(s)]
            local = str(p).rsplit("#", 1)[-1]
            if isinstance(o, Literal):
                node["props"].setdefault(local, []).append(o.toPython())
                node["triples"].append([local, o.toPython()])
                if local == "name":
                    node["name"] = o.toPython()
                    if node["type"] == "ResearchOrganization":
                        orgs_by_name[str(o)] = str(s)
            else:
                node["triples"].append([local, str(o)])

        edges = []
        asserted_predicates = {"on_project", "studies_species", "part_of_org", "held_by",
                                "device_category", "manufacturer", "funding_org", "uses_software"} | RESOURCE_LINK_SLOTS
        for s, p, o in g:
            local = str(p).rsplit("#", 1)[-1]
            if local in asserted_predicates and not isinstance(o, Literal):
                edges.append({"source": str(s), "target": str(o), "type": local, "class": "asserted"})

        # ---- derived: project -> organization, via NIH RePORTER (reporter_project_num) ----
        unplaced_projects = []
        projects = [(nid, n) for nid, n in nodes.items() if n["type"] == "Project"]
        for pid, pnode in projects:
            rpn = (pnode["props"].get("reporter_project_num") or [None])[0]
            gnum = (pnode["props"].get("grant_number") or [None])[0]
            org_name = self._lookup_reporter_org(rpn) if rpn else None
            if org_name and org_name in orgs_by_name:
                edges.append({"source": pid, "target": orgs_by_name[org_name], "type": "awarded_to", "class": "derived"})
            else:
                reason = ("no reporter_project_num" if not rpn else
                          "RePORTER returned no organization" if not org_name else
                          f"RePORTER org {org_name!r} not in graph")
                unplaced_projects.append({"grant_number": gnum, "reporter_project_num": rpn,
                                           "reason": reason})

        # ---- derived: project <-> project affinity, via shared species / shared keywords ----
        # Resolved Species IRIs, not the raw study_species strings: "Mus musculus" and "House Mouse"
        # are one species, and a study_scope value like "All Species" is no species at all.
        species_of = {nid: {str(o) for o in g.objects(URIRef(nid), BBQS.studies_species)}
                      for nid, _n in projects}
        keywords_of = {nid: set(n["props"].get("keywords") or []) for nid, n in projects}
        seen = set()
        for i, (pid_a, _) in enumerate(projects):
            for pid_b, _ in projects[i + 1:]:
                pair = (pid_a, pid_b)
                if pair in seen:
                    continue
                seen.add(pair)
                shared_species = species_of[pid_a] & species_of[pid_b]
                if shared_species:
                    edges.append({"source": pid_a, "target": pid_b, "type": "species_affinity",
                                  "class": "derived", "weight": len(shared_species)})
                shared_kw = keywords_of[pid_a] & keywords_of[pid_b]
                if len(shared_kw) >= 2:            # floor so this doesn't turn into a hairball
                    edges.append({"source": pid_a, "target": pid_b, "type": "keyword_affinity",
                                  "class": "derived", "weight": len(shared_kw)})

        # ---- orgs + geocoding ----
        org_rows, unplaced_orgs = [], []
        for name, nid in orgs_by_name.items():
            coords = geocode(name)
            if coords:
                org_rows.append({"id": nid, "name": name, "lat": coords[0], "lng": coords[1]})
            else:
                unplaced_orgs.append(name)

        # `props` was only ever an internal index (species/keyword affinity, RePORTER lookup inputs
        # above) -- every value in it is already in `triples`, so shipping both would double the
        # literal payload for nothing. Drop it right before serializing.
        shipped_nodes = [{k: v for k, v in n.items() if k != "props"} for n in nodes.values()]

        payload = {
            "nodes": shipped_nodes,
            "edges": edges,
            "orgs": org_rows,
            "unplaced_orgs": sorted(unplaced_orgs),
            "unplaced_projects": unplaced_projects,
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf8")

        print(f"Wrote {out_path}: {len(nodes)} nodes, {len(edges)} edges "
              f"({sum(1 for e in edges if e['class'] == 'derived')} derived)")
        print(f"Orgs geocoded: {len(org_rows)}, unplaced: {len(unplaced_orgs)}")
        if unplaced_projects:
            print(f"Projects without a resolved organization: {len(unplaced_projects)}")
        return out_path

    _reporter_org_cache: dict = {}

    @classmethod
    def _lookup_reporter_org(cls, reporter_project_num: str):
        """Awardee org name for a project, from NIH RePORTER's public API (no key required).

        One-time, offline lookup at explorer-build time -- the awardee organization is not in
        bbqs.ttl or any Supabase table this exporter reads, so this is the only place it exists.
        Cached per process; returns None on any network/parse failure (caller reports it as
        unplaced rather than guessing).
        """
        if reporter_project_num in cls._reporter_org_cache:
            return cls._reporter_org_cache[reporter_project_num]
        org_name = None
        try:
            body = json.dumps({
                "criteria": {"project_nums": [reporter_project_num]},
                "include_fields": ["Organization"],  # "OrganizationName" is not a field: returns {}
                "limit": 1,
            }).encode()
            req = urllib.request.Request(
                "https://api.reporter.nih.gov/v2/projects/search",
                data=body, headers={"Content-Type": "application/json"}, method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as r:
                results = json.loads(r.read() or "{}").get("results") or []
            if results:
                org_name = (results[0].get("organization") or {}).get("org_name")
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError) as e:
            print(f"  ! RePORTER lookup failed for {reporter_project_num}: {e}", file=sys.stderr)
        cls._reporter_org_cache[reporter_project_num] = org_name
        return org_name

    @staticmethod
    def validate(data_file: Path | str, shape_files: list[Path] | None = None):
        """Run SHACL consistency validation over an instance graph. Returns (conforms, report_text).

        If no shapes are given, every kg/shapes/*.ttl is used. Requires:  pip install pyshacl
        """
        try:
            from pyshacl import validate as shacl_validate
        except ImportError:
            sys.exit("pyshacl is not installed. Run:  pip install pyshacl")
        import rdflib

        data_file = Path(data_file)
        shape_files = [Path(s) for s in shape_files] if shape_files else sorted(
            BBQSKnowledgeGraph.DEFAULT_SHAPES_DIR.glob("*.ttl")
        )

        data = rdflib.Graph().parse(str(data_file), format="turtle")
        shapes = rdflib.Graph()
        for s in shape_files:
            shapes.parse(str(s), format="turtle")

        conforms, _report_graph, report_text = shacl_validate(
            data, shacl_graph=shapes, advanced=True, inference="none",
        )
        print(report_text)
        print(f"conforms={conforms}  data={_shown(data_file)}  "
              f"shapes={len(shape_files)} file(s)")
        return conforms, report_text

    @staticmethod
    def reason(data_file: Path | str | None = None, owl_file: Path | str | None = None):
        """Run a DL reasoner (HermiT, via owlready2) over the OWL TBox + the exported instance
        graph. Returns (consistent, report): True / False, or None when the reasoner could not
        decide (a Java error is not a finding about the graph).

        What it can catch: disjoint classes (once owl:disjointWith is emitted) and literals outside
        their datatype. It cannot catch a violated max-cardinality between IRIs or a range
        mismatch: OWL has no unique-name assumption and is open-world, so it infers sameAs / a
        type instead of reporting a contradiction. Those stay SHACL's job.

        Requires:  pip install owlready2, plus a Java runtime installed separately (only the
        HermiT jar ships inside the package). HermiT only supports the OWL2 datatype map, so `xsd:date` range
        restrictions are stripped from the TBox before reasoning (reasoner input only -- the
        committed bbqs.owl.ttl is untouched).
        """
        try:
            import owlready2
        except ImportError:
            sys.exit("owlready2 is not installed. Run:  pip install owlready2")

        data_file = Path(data_file) if data_file else BBQSKnowledgeGraph.DEFAULT_EXPORT_PATH
        owl_file = Path(owl_file) if owl_file else HERE / "bbqs.owl.ttl"

        merged = Graph()
        merged.parse(str(owl_file), format="turtle")
        for t in list(merged.triples((None, None, XSD.date))):
            merged.remove(t)
        merged.parse(str(data_file), format="turtle")

        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".nt", delete=False) as tmp:
                tmp_path = tmp.name
            merged.serialize(destination=tmp_path, format="nt", encoding="utf-8")

            world = owlready2.World()
            onto = world.get_ontology(f"file://{tmp_path}").load()
            try:
                with onto:
                    owlready2.sync_reasoner(world, debug=0)
                consistent = True
                report = "Consistent: no logical contradiction found."
            except owlready2.OwlReadyInconsistentOntologyError:
                consistent = False
                report = ("Inconsistent: the TBox + instance graph together violate a logical "
                           "constraint (disjointness or a literal outside its datatype).")
            except owlready2.OwlReadyJavaError as e:
                consistent = None
                report = ("Reasoner error -- no consistency verdict. Often malformed instance data "
                          f"(e.g. a non-URI value in an anyURI-typed field): {e}")
        finally:
            if tmp_path:
                os.unlink(tmp_path)

        print(report)
        print(f"consistent={consistent}  data={_shown(data_file)}  "
              f"owl={_shown(owl_file)}")
        return consistent, report

    def run(
        self,
        out_path: Path | str | None = None,
        shape_files: list[Path] | None = None,
        explorer_path: Path | str | None = None,
        owl_file: Path | str | None = None,
    ) -> bool:
        """Run the whole pipeline in sequence, one call: export from Supabase, validate the result
        against the SHACL shapes, check it for logical contradictions with the OWL reasoner, then
        build the BBQS Explorer JSON -- all from the same graph. Returns the validator's conforms
        bool (the OWL reasoner's consistency result is printed but doesn't gate the return value,
        since bbqs.owl.ttl's disjointness axioms are still pending -- see kg/README.md).
        """
        out_path = self.export(out_path)
        conforms, _report_text = self.validate(out_path, shape_files)
        self.reason(out_path, owl_file)
        self.export_explorer_json(explorer_path)
        return conforms
