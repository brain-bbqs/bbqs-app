#!/usr/bin/env python3
"""Is the graph still what the database says? The measure behind the Graph Inspector's Sync tab.

Three things are compared, each read once:

  the graph      an export file (the one the page shows)
  the database   every table the exporter and the round trip read, as it is now
  a fresh graph  the exporter run on those same rows, written to Turtle and parsed back

Every fact cell the round trip counts (kg/roundtrip.py: its tables, its rules, its code) is then
`in_sync` (the graph carries the value, and on those slots nothing the fresh graph lacks), `stale`
(it does not, the fresh graph does: the database changed since the export) or `not_exported`
(neither does: the exporter never writes it). A cell the database emptied while the graph still
holds a value for it counts too, as stale. The headline is in_sync / cells. For a fresh export
that is the round trip's own percentage, the project board's "Database facts carried in the
graph" (#451).

Also recorded: the statements the two graphs do not share, by node; the competency questions and
SHACL results that differ between them; the slots and classes each table feeds (measured: the
export is run again with the table's rows withheld); and a fingerprint of each cell in a column
that carries something, so the page can read the same tables later through a curator's connector
and say what changed since.

    python kg/sync.py [DATA_FILE] [--json OUT]      # kg/export/bbqs.ttl -> kg/export/sync.json

Always the public key, whatever SUPABASE_KEY says: the record is public, so it measures the public
projection. Of a row it keeps the id, and of a cell the value only when a graph carries it: a cell
the exporter leaves out is counted, never copied. Its fingerprint is kept only when its column has
a cell in sync or behind, and of a row a curator hid only the flag's.
"""
import contextlib
import io
import json
import re
import struct
import tempfile
import urllib.request
from collections import Counter, defaultdict, namedtuple
from datetime import datetime, timezone
from pathlib import Path

import click
from rdflib import URIRef
from rdflib.namespace import RDF

import roundtrip as rt
from bbqs_kg import BID, HERE, RESOURCE_LINK_SLOTS, TYPE_CLASS, BBQSKnowledgeGraph
from quality import KGQuality, file_sha256, local, shown

STATUSES = ("in_sync", "stale", "not_exported")
STATES = ("gone", "changed", "new")            # the order `changes` lists nodes in
# (GROUP_CONCAT(?x; separator=", ") AS ?names): the separator, and the column it fills.
CONCAT = re.compile(r'GROUP_CONCAT\([^)]*;\s*separator\s*=\s*"([^"]*)"\s*\)\s*AS\s*\?(\w+)', re.I)

# A row as the round trip judges it against both graphs. here / fresh: its node is in this graph /
# in the fresh one. For a cell: this graph / the fresh one carries its value. slots: the predicates
# that carry it in the fresh one.
Row = namedtuple("Row", "row node here fresh hidden cells")
Cell = namedtuple("Cell", "column value here fresh slots")


# ---- fingerprints ---------------------------------------------------------------------------------
# One database value -> one text (enc) -> a 32-bit hash. The page (kg/browser/template.html) holds
# the same rules in JavaScript for the rows it reads live, and tests/guards/kg-sync-fingerprint
# holds the two together. The scheme's name changes when a rule does.
SCHEME = "enc1/fnv1a32-utf16"


def units(s: str):
    b = s.encode("utf-16-le", "surrogatepass")
    return struct.unpack("<%dH" % (len(b) // 2), b)


def unit_order(s: str) -> bytes:
    return s.encode("utf-16-be", "surrogatepass")


def num(x) -> str:
    try:
        r = repr(float(x))
    except OverflowError:
        return "inf"
    if r in ("inf", "-inf", "nan"):
        return "inf"
    neg = r.startswith("-")
    mant, _, exp = r.lstrip("-").partition("e")
    e = int(exp) if exp else 0
    whole, _, frac = mant.partition(".")
    digits = (whole + frac).lstrip("0")
    e -= len(frac)
    if not digits:
        return "0"
    kept = digits.rstrip("0")
    e += len(digits) - len(kept)
    return ("-" if neg else "") + kept + "e" + str(e)


def enc(v) -> str:
    """A value as one text, by rules both languages can follow exactly: a number is an IEEE double,
    written as its shortest digits and a power of ten (0.85 -> 85e-2); a string carries its length
    in UTF-16 code units, the unit JavaScript counts in; a list is a multiset, its items sorted,
    since the graph keeps no order; an object's keys are sorted, by UTF-16 code unit."""
    if v is None:
        return "n"
    if v is True:
        return "t"
    if v is False:
        return "f"
    if isinstance(v, (int, float)):
        return "d" + num(v) + ";"
    if isinstance(v, str):
        return "s" + str(len(units(v))) + ":" + v
    if isinstance(v, (list, tuple)):
        return "a" + str(len(v)) + ":" + "".join(sorted((enc(x) for x in v), key=unit_order))
    if isinstance(v, dict):
        return "o" + str(len(v)) + ":" + "".join(enc(k) + enc(v[k]) for k in sorted(v, key=unit_order))
    raise TypeError(f"not a JSON value: {type(v).__name__}")


def fnv(s: str) -> str:
    h = 0x811C9DC5
    for u in units(s):
        h ^= u
        h = (h * 0x01000193) & 0xFFFFFFFF
    return "%08x" % h


def fingerprint(v) -> str:
    return fnv(enc(v))


def empty(v) -> bool:
    """No cell: what kg/roundtrip.py cell_values() gives no value for."""
    if v is None or v == "" or v == [] or v == {}:
        return True
    if isinstance(v, list):
        return all(empty(x) for x in v)
    return False


# ---- the database, read once ----------------------------------------------------------------------

class Snapshot(BBQSKnowledgeGraph):
    """The exporter's reader, keeping every read: the exporter and the round trip are then answered
    from the same rows."""

    def __init__(self):
        key = self._client_default("VITE_SUPABASE_PUBLISHABLE_KEY")
        if not key:                    # never SUPABASE_KEY in its place: what that reads is not public
            raise SystemExit("kg/sync.py reads with the public key in src/integrations/supabase/client.ts: "
                             "run it from the repo.")
        super().__init__(key=key)
        self.at = datetime.now(timezone.utc).isoformat(timespec="seconds")      # when the reading began
        self.read = {}                 # table -> {select: rows}
        self.withheld = None           # the table a copy made by without() serves as empty, or (table, column)

    def fetch(self, table, select="*"):
        """As the exporter's fetch(), asking the network once for each (table, select). A select is
        answered from a wider read of the table held already, when that read has every column asked for."""
        if table == self.withheld:
            return []
        held = self.read.setdefault(table, {})
        if select not in held:
            columns = select.split(",")
            wider = next((rows for rows in held.values() if rows and set(columns) <= set(rows[0])), None)
            held[select] = (super().fetch(table, select) if wider is None
                            else [{c: r.get(c) for c in columns} for r in wider])
        if isinstance(self.withheld, tuple) and self.withheld[0] == table:     # that column emptied
            return [dict(r, **{self.withheld[1]: None}) if self.withheld[1] in r else r for r in held[select]]
        return held[select]

    def reported(self, table):
        """The row count the database itself gives for a table that was read, or None when it gives
        none. The same read, of one row, with Prefer: count=exact is answered Content-Range: 0-0/632."""
        rows = next((rows for rows in self.read.get(table, {}).values() if rows), None)
        if not rows:
            return None
        request = urllib.request.Request(
            f"{self.url}/rest/v1/{table}?select={','.join(rows[0])}",
            headers={"apikey": self.key, "Authorization": f"Bearer {self.key}",
                     "Prefer": "count=exact", "Range-Unit": "items", "Range": "0-0"})
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                return int((r.headers.get("Content-Range") or "").rpartition("/")[2])
        except (OSError, ValueError):                  # refused or unreachable, or no total in the header
            return None

    def without(self, table, column=None):
        """A copy that serves one table (or one column of it) as empty and asks the network for nothing new."""
        other = Snapshot()
        other.read, other.withheld = self.read, table if column is None else (table, column)
        return other


# ---- the measure ----------------------------------------------------------------------------------

def pct(part, whole):
    """One decimal, never 100.0 for less than all or 0.0 for some (the page's syShare says "over 99.9%"
    and "under 0.1%" there)."""
    if not whole:
        return None
    return min(max(round(100 * part / whole, 1), 0.1 if part else 0.0), 99.9 if part < whole else 100.0)


def status(here, fresh) -> str:
    return "in_sync" if here else "stale" if fresh else "not_exported"


def slot_names(predicates) -> list:
    """Slot names for the record. rdf:type is not one: what it carries shows as a class."""
    return sorted({local(p) for p in predicates if p != RDF.type})


def settled(q) -> Counter:
    """A question's answer as a multiset of rows, each GROUP_CONCAT cell put in order. The order
    inside such a cell is the order the store gave its parts in, which two loads of one graph do
    not share: left as it came, a question would read as changed when nothing had."""
    joined = {q["columns"].index(var): sep for sep, var in CONCAT.findall(q["sparql"]) if var in q["columns"]}

    def cell(i, v):
        sep = joined.get(i)
        return sep.join(sorted(v.split(sep))) if sep and v is not None else v

    return Counter(tuple(cell(i, v) for i, v in enumerate(row)) for row in q["rows"])


class Sync:
    def __init__(self, data_file=None):
        self.data_file = Path(data_file) if data_file else BBQSKnowledgeGraph.DEFAULT_EXPORT_PATH
        self.db = Snapshot()
        with tempfile.TemporaryDirectory() as folder:
            fresh = Path(folder) / "fresh.ttl"
            # The exporter prints its progress. The tables it could not read are kept in db.unreadable.
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                # Each round-trip table whole, before the exporter asks for part of any: its reads are
                # then answered from the rows the cells are judged on.
                self.rows = {name: self.db.fetch(name) for name in rt.TABLES}
                self.db.export(fresh)
                for name, held in sorted(self.db.read.items()):          # what else the exporter read, as it asked
                    self.rows.setdefault(name, next(iter(held.values())))
                self.reported = {name: self.db.reported(name) for name, rows in self.rows.items() if rows}
                # What each table that has rows feeds, measured: export again without its rows and see
                # which statements differ. In memory against in memory, so only the rows make a difference.
                base, self.feeds = set(self.db.graph), {}
                for name in self.reported:
                    less = self.db.without(name)
                    less.export(Path(folder) / "less.ttl")
                    differ = base ^ set(less.graph)
                    self.feeds[name] = {"slots": slot_names(p for _, p, _ in differ),
                                        "classes": sorted({local(o) for _, p, o in differ if p == RDF.type})}
                # The same for each column of a node's row that names another row: the slots it links by.
                self.links_by = {}
                for name in self.reported:
                    row = self.rows[name][0]
                    named = set(row) & rt.STRUCTURAL - {"id", "resource_id"}
                    for column in named if name in rt.NODE_OF or "resource_id" in row else ():
                        less = self.db.without(name, column)
                        less.export(Path(folder) / "less.ttl")
                        self.links_by[name, column] = set(slot_names(p for _, p, _ in base ^ set(less.graph)))
            self.fresh = KGQuality(fresh)
        self.graph = KGQuality(self.data_file)
        self.only = {"graph": set(self.graph.graph) - set(self.fresh.graph),
                     "database": set(self.fresh.graph) - set(self.graph.graph)}
        # "Carried" is decided by the round trip's own checked(), once for each graph.
        self.before = rt.RoundTrip(graph=self.graph.graph, kg=self.db)
        self.after = rt.RoundTrip(graph=self.fresh.graph, kg=self.db)
        self.cells = {name: list(self.judged(name, rows)) for name, rows in self.rows.items()
                      if rows and name in rt.TABLES and name not in rt.LINKS}

    def judged(self, name, rows):
        """The rows of a table whose cells are counted, judged against this graph and the fresh one.
        The round trip asks only whether the graph holds the database's values. In sync also needs
        the graph to hold nothing more on those slots than a fresh export: a value the database
        removed would linger. A cell the database emptied is behind too while the graph still holds
        a value on its column's slots and a fresh export holds none: such a cell is added, empty."""
        g, f = self.graph.graph, self.fresh.graph

        def held(kg, node, slots):
            return {(p, o) for p in slots for o in kg.objects(node, p)}

        pairs = list(zip(self.before.checked(name, rows), self.after.checked(name, rows)))
        column_slots = defaultdict(set)            # a column's slots, from the cells a fresh export carries
        for _, (_, _, _, _, fresh_cells) in pairs:
            for column, _, _, slots in fresh_cells:
                column_slots[column] |= slots
        for (row, node, has, hidden, cells), (_, _, fresh_has, _, fresh_cells) in pairs:
            found = [Cell(column, value, carried and held(g, node, slots) == held(f, node, slots), fresh_carried, slots)
                     for (column, value, carried, _), (_, _, fresh_carried, slots) in zip(cells, fresh_cells)]
            filled = {c.column for c in found}
            # Only a cell the database emptied: one that holds no fact (roundtrip.FACT_PART) is not counted.
            found += [Cell(column, row.get(column), False, True, slots) for column, slots in column_slots.items()
                      if has and column not in filled and empty(row.get(column))
                      and held(g, node, slots) and not held(f, node, slots)]
            yield Row(row, node, has, fresh_has, hidden, found)

    def named(self, node) -> dict:
        """A node's class and label as this graph has them, or the fresh one when it is not here."""
        kg = self.graph if node in self.graph.types else self.fresh
        return {"class": kg.types.get(node), "label": kg.label(node)}

    def agree(self, name, counted, total, carried):
        """The round trip's own count of the fresh graph must be this one's. Both come from checked(),
        so a difference means the rule was forked: stop rather than publish two numbers."""
        theirs = self.after.table(name)
        if (theirs[counted], theirs["carried"]) != (total, carried):
            raise RuntimeError(f"{name}: a fresh export carries {carried} of {total} {counted} by kg/sync.py, "
                               f"{theirs['carried']} of {theirs[counted]} by kg/roundtrip.py")

    def cell_table(self, name) -> dict:
        judged = self.cells[name]
        cols = defaultdict(lambda: {"cells": 0, **dict.fromkeys(STATUSES, 0), "slots": set()})
        for r in judged:
            for c in r.cells:
                col = cols[c.column]
                col["cells"] += 1
                col[status(c.here, c.fresh)] += 1
                col["slots"] |= c.slots
        # No example values, unlike the round trip's report: a cell the graph does not carry is
        # counted, not copied (see the top).
        columns = {c: {**d, "slots": slot_names(d["slots"])} for c, d in sorted(cols.items())}
        total = {k: sum(d[k] for d in columns.values()) for k in ("cells", *STATUSES)}
        emptied = sum(empty(c.value) for r in judged for c in r.cells)       # the round trip does not count these
        self.agree(name, "cells", total["cells"] - emptied, sum(c.fresh for r in judged for c in r.cells) - emptied)
        return {**({"hidden": sum(r.hidden for r in judged)} if name in rt.HIDEABLE else {}),
                "noded": sum(r.here for r in judged), "new_rows": sum(r.fresh and not r.here for r in judged),
                **total, "pct": pct(total["in_sync"], total["cells"]),
                "classes": sorted({self.fresh.types[r.node] for r in judged if r.node in self.fresh.types}),
                "feeds": self.feeds[name], "columns": columns}

    def link_table(self, name) -> dict:
        """A link table's rows are judged as links: each stands for one triple (roundtrip.LINKS)."""
        links = [rt.LINKS[name](r) for r in self.rows[name]]
        found = Counter(status(t in self.graph.graph, t in self.fresh.graph) for t in links)
        self.agree(name, "links", len(links), sum(t in self.fresh.graph for t in links))
        return {"links": len(links), **{k: found[k] for k in STATUSES}, "pct": pct(found["in_sync"], len(links)),
                "feeds": self.feeds[name]}

    def tables(self) -> list:
        """The round trip's tables in its order, then what else the exporter read that has rows."""
        out = []
        for name, rows in self.rows.items():
            size = {"rows": len(rows), "reported": self.reported.get(name)}
            if name not in rt.TABLES:
                if rows:
                    out.append({"table": name, "measured": False, **size, "feeds": self.feeds[name]})
            elif name in self.db.unreadable:
                out.append({"table": name, "measured": True, "readable": False, "error": self.db.unreadable[name]})
            elif not rows:
                out.append({"table": name, "measured": True, "readable": True, "rows": 0})
            else:
                counts = self.link_table(name) if name in rt.LINKS else self.cell_table(name)
                out.append({"table": name, "measured": True, "readable": True, **size, **counts})
        return out

    def stale(self) -> dict:
        """Every cell the database changed since the export: what it holds now ("" when it emptied the
        cell), what this graph holds."""
        g, rows = self.graph, []
        for name, judged in self.cells.items():
            for r in judged:
                for c in r.cells:
                    if status(c.here, c.fresh) != "stale":
                        continue
                    have = rt.node_values(g.graph, r.node) if r.here else set()
                    held = sorted({g.label(o) if o in g.types else str(o)
                                   for p in c.slots - {RDF.type} for o in g.graph.objects(r.node, p)})
                    text = ("" if empty(c.value) else c.value if isinstance(c.value, str)
                            else json.dumps(c.value, ensure_ascii=False, sort_keys=True))
                    rows.append({"table": name, "row": r.row.get("id"), "node": str(r.node), **self.named(r.node),
                                 "column": c.column, "database": text[:160],
                                 "missing": [v[:80] for v in rt.cell_values(rt.fact_part(name, c.column, c.value))
                                             if v not in have][:6],
                                 "slots": slot_names(c.slots), "graph": [v[:80] for v in held[:6]],
                                 "new_row": not r.here})
        return {"total": len(rows), "rows": rows[:400]}

    def sources(self):
        """Where in the database a statement the two graphs do not share comes from, as keys alone.
        Returns source_of(node, slot, obj, gone): for a literal (obj None) the cells behind it, each
        {table, column, key, row}; for a link to obj, also the cell of the node's own row that names
        obj's row, and the row of a link table that names both ends, {table, columns, row: {column:
        id}}. A column is a source only of the slots its cells carry. A link table's row is found by
        its two ids only for a link the database removed (gone): the row that is gone, which asked
        for returns nothing. What is not found is left out, never guessed."""
        cells, rows_of, ids = defaultdict(list), defaultdict(list), defaultdict(set)
        carries = defaultdict(set, self.links_by)  # a column's slots: from its cells, or measured (links_by)
        for name, judged in self.cells.items():
            for r in judged:
                for c in r.cells:
                    carries[name, c.column] |= set(slot_names(c.slots))
                    if status(c.here, c.fresh) == "stale" and r.row.get("id") is not None:
                        for p in c.slots:
                            cells[r.node, "rdf:type" if p == RDF.type else local(p)].append(
                                {"table": name, "column": c.column, "key": "id", "row": str(r.row["id"])})
        for name, rows in self.rows.items():
            for row in rows:
                n = self.after.node_for(name, row) if row.get("id") is not None else None
                if n is not None:
                    rows_of[n].append((name, row))
                    ids[str(row["id"])].add((name, n))
        # The tables whose rows are links, not nodes: each column that names rows, and their tables.
        links = {}
        for name, rows in self.rows.items():
            if rows and name in self.feeds and all(self.after.node_for(name, r) is None for r in rows):
                named = defaultdict(set)
                for r in rows:
                    for c, v in r.items():
                        named[c] |= {t for t, _ in ids.get(str(v), ())} if c != "id" else set()
                if name in rt.LINKS:              # its two ends, in order, and the column naming its slot
                    s, p, o = (local(t) for t in rt.LINKS[name]({c: c for c in rows[0]}))
                    # A table with one slot (public_job_posters: posted_by) names it in no column: its
                    # slot is what it feeds, as for a join table.
                    links[name] = (named, [(s, o)], rows, p if p in rows[0] else None)
                else:
                    links[name] = (named, [(a, b) for a in named for b in named if a != b and named[a] and named[b]], rows, None)

        def source_of(node, slot, obj=None, gone=False):
            out = [dict(c, to=str(obj)) if obj is not None else c for c in cells.get((node, slot), [])]
            if obj is None:
                if slot == "rdf:type" and not out:            # a node minted from its own row
                    out = [{"table": t, "column": "id", "key": "id", "row": str(r["id"])}
                           for t, r in rows_of.get(node, []) if t in rt.NODE_OF]
                return out
            out += [{"table": t, "column": c, "key": "id", "row": str(r["id"]), "to": str(obj)}
                    for t, r in rows_of.get(node, []) for c, v in r.items()
                    if slot in carries[t, c] and v is not None and any(n == obj for _, n in ids.get(str(v), ()))]
            for name, (named, pairs, rows, p) in links.items():
                # A row of resource_links (LINKS) names its slot, one of those the exporter writes from it.
                # Any other link table feeds the slots measured for it.
                if slot not in (RESOURCE_LINK_SLOTS if p else self.feeds[name]["slots"]):
                    continue
                ends = [(a, str(x["id"]), b, str(y["id"])) for a, b in pairs
                        for t, x in rows_of.get(node, []) if t in named[a]
                        for u, y in rows_of.get(obj, []) if u in named[b]]
                held = [e for e in ends if any(str(r.get(e[0])) == e[1] and str(r.get(e[2])) == e[3]
                                               and (not p or r.get(p) == slot) for r in rows)]
                found = held or (ends if gone else [])           # a row by its two ends: only one that is gone
                if len(found) == 1:
                    a, x, b, y = found[0]
                    out.append({"table": name, "columns": [a, b], "to": str(obj),
                                "row": {a: x, **({p: slot} if p else {}), b: y}})
            return out

        return source_of

    def changes(self) -> dict:
        """The statements the two graphs do not share, by the node they are about: gone from the
        database, changed, or new in it. A value is a literal's text, or a linked node's id and label.
        Each slot is an entity difference (a literal, or the node's class) or an edge (a link to
        another node), with its source: the database cells and link-table rows behind it (sources())."""
        source_of = self.sources()
        by_node = defaultdict(lambda: defaultdict(lambda: {"graph": [], "database": []}))
        for side, kg in (("graph", self.graph), ("database", self.fresh)):
            for s, p, o in self.only[side]:
                value = {"id": str(o), "label": kg.label(o)} if o in kg.types else (
                    local(o) if p == RDF.type else str(o))[:160]
                by_node[s]["rdf:type" if p == RDF.type else local(p)][side].append(value)
        rows = []
        for node, slots in by_node.items():
            here, fresh = node in self.graph.types, node in self.fresh.types
            listed = []
            for slot, sides in sorted(slots.items()):
                values = {side: sorted(found, key=lambda v: (v["label"], v["id"]) if isinstance(v, dict) else (v, ""))
                          for side, found in sides.items()}
                more = sum(max(0, len(vs) - 8) for vs in values.values())
                listed_values = {side: vs[:8] for side, vs in values.items()}
                linked = [(side, v["id"]) for side, vs in listed_values.items() for v in vs if isinstance(v, dict)]
                source = ([c for side, o in linked for c in source_of(node, slot, URIRef(o), side == "graph")]
                          if linked else source_of(node, slot))
                listed.append({"slot": slot, "kind": "edge" if linked else "entity", **listed_values,
                               **({"more": more} if more else {}),
                               "source": list({json.dumps(c, sort_keys=True): c for c in source}.values())})
            rows.append({"node": str(node), **self.named(node),
                         "state": "new" if fresh and not here else "gone" if here and not fresh else "changed",
                         "slots": listed})
        rows.sort(key=lambda r: (STATES.index(r["state"]), r["class"] or "", r["label"].lower(), r["node"]))
        return {"total": len(rows), "rows": rows[:300]}

    def questions(self) -> dict:
        """The competency questions (adopted, and proposed when there is such a file) whose status or
        rows, as a multiset, differ between this graph and the fresh one."""
        def asked(kg):
            rows = kg.competency(limit=None)
            if kg.cq_proposed_file.exists():
                rows += kg.competency(kg.cq_proposed_file, "proposed", limit=None)
            return rows

        here, rows = asked(self.graph), []
        for a, b in zip(here, asked(self.fresh)):
            was, now = settled(a), settled(b)
            if a["status"] == b["status"] and was == now:
                continue
            removed = sorted(map(list, (was - now).elements()), key=json.dumps)
            added = sorted(map(list, (now - was).elements()), key=json.dumps)
            rows.append({**{k: a[k] for k in ("id", "set", "area", "question", "terms")},
                         "status_graph": a["status"], "status_fresh": b["status"],
                         "rows_graph": a["row_count"], "rows_fresh": b["row_count"],
                         "removed": len(removed), "added": len(added), "columns": a["columns"],
                         "removed_rows": removed[:25], "added_rows": added[:25]})
        return {"total": len(here), "changed": len(rows), "rows": rows}

    def shapes(self) -> dict:
        """The SHACL results that differ: those a fresh export would clear, and those that would appear."""
        def results(kg):
            out = defaultdict(Counter)                     # (shape, severity) -> its focus nodes
            for node, found in kg.violations().items():
                for v in found:
                    out[v["shape"], v["severity"]][node] += 1
            return out

        here, fresh = results(self.graph), results(self.fresh)
        rows = []
        for shape, severity in sorted(here.keys() | fresh.keys()):
            was, now = here[shape, severity], fresh[shape, severity]
            if was != now:
                rows.append({"shape": shape, "severity": severity,
                             "graph": sum(was.values()), "fresh": sum(now.values()),
                             "cleared": [{"node": n, "label": self.graph.label(URIRef(n))}
                                         for n in sorted((was - now).elements())][:25],
                             "appeared": [{"node": n, "label": self.fresh.label(URIRef(n))}
                                          for n in sorted((now - was).elements())][:25]})

        def count(found, severity):
            return sum(sum(nodes.values()) for (_, s), nodes in found.items() if s == severity)

        return {"violations_graph": count(here, "violation"), "violations_fresh": count(fresh, "violation"),
                "warnings_graph": count(here, "warning"), "warnings_fresh": count(fresh, "warning"),
                "changed": len(rows), "rows": rows}

    def live(self) -> dict:
        """What the page needs to read the same tables later and say what changed: for each table the
        read to make, and a fingerprint of each cell in a column that carries something. Only a table
        that had rows: one the public key reads as empty may be a private one, and a curator's read of
        it would return its rows."""
        tables = {}
        for name, rows in self.rows.items():
            if not rows:
                continue
            read = list(dict.fromkeys(c for r in rows for c in r))
            cols = [c for c in read if c not in ("created_at", "updated_at")]
            key = "id" if "id" in cols else None
            created = "created_at" if "created_at" in read else None
            judged = self.cells.get(name)                  # a table whose cells are counted, or None
            hide = "hidden" if name in rt.HIDEABLE else None
            # A fingerprint of a value the graph never holds would keep the value (a flag, a small
            # number, a name in a dictionary), so: of a counted table, its keys and the columns with a
            # cell in sync or behind; of a link table, its link; of a table the round trip does not
            # count, the columns the exporter asks it for, which are the rows as read.
            if judged:
                carry = {c.column for r in judged for c in r.cells if c.here or c.fresh}
                cols = [c for c in cols if c in rt.STRUCTURAL or c in carry or c == hide]
            elif name in rt.LINKS:
                link = {local(t) for t in rt.LINKS[name]({c: c for c in cols})}
                cols = [c for c in cols if c == key or c in link]
            if key:
                # Per row: each column's fingerprint, then each column's status (i, s or n; - for none).
                # Of a hidden row only the flag: the graph holds nothing of it.
                marks = ([{c.column: status(c.here, c.fresh)[0] for c in r.cells} for r in judged]
                         if judged else [{}] * len(rows))
                found = {str(r["id"]): "".join("--------" if empty(r.get(c)) or (r.get(hide) is True and c != hide)
                                               else fingerprint(r.get(c)) for c in cols)
                         + "|" + "".join(mark.get(c, "-") for c in cols) for r, mark in zip(rows, marks)}
            else:                                          # no key to tell rows apart by: the rows as a multiset
                found = sorted(fingerprint({c: r.get(c) for c in cols}) for r in rows)
            # How a row finds its node, asked of node_for() itself: for a row whose cells hold their
            # own column names, the node it gives names the column it went by.
            node = self.after.node_for(name, {c: c for c in cols})
            size = len(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) / len(rows)
            tables[name] = {
                "path": f"{name}?select={','.join(cols + [created] if created else cols)}",
                "order": key or ",".join(cols), "key": key, "created": created, "cols": cols,
                "kinds": "".join("f" if judged and c not in rt.STRUCTURAL and (name, c) not in rt.NOT_FACTS else "k"
                                 for c in cols),
                "hide": hide,
                "node": {BID["id"]: "id", BID["role/id"]: "role", BID["resource_id"]: "resource_id"}.get(node),
                "count": len(rows),
                # The facts in columns left out: never in sync, so the page counts them as they were.
                "unread": sum(c.column not in cols for r in judged for c in r.cells) if judged else 0,
                # Rows asked for at a time, so that one answer is about 150 KB of JSON.
                "page": min(max(25, min(1000, int(150_000 / size))), len(rows) + 100),
                "rows": found}
        return {"scheme": SCHEME, "type_class": TYPE_CLASS, "tables": tables}

    def report(self) -> dict:
        tables = self.tables()
        cells = {k: sum(t[k] for t in tables if "cells" in t) for k in ("cells", *STATUSES)}
        links = {k: sum(t[k] for t in tables if "links" in t) for k in ("links", *STATUSES)}
        after = sum(c.fresh for judged in self.cells.values() for r in judged for c in r.cells)
        shared = len(self.graph.graph) - len(self.only["graph"])
        return {
            "kind": "bbqs-sync", "version": 1,
            "measured_at": self.db.at,
            "access": "anon",
            "graph": {"data_file": shown(self.data_file), "sha256": file_sha256(self.data_file),
                      "triples": len(self.graph.graph), "nodes": len(self.graph.types)},
            "fresh": {"triples": len(self.fresh.graph), "nodes": len(self.fresh.types)},
            "cells": {"total": cells["cells"], **{k: cells[k] for k in STATUSES}},
            "pct": pct(cells["in_sync"], cells["cells"]),
            # What a fresh export carries: the round trip's number for it, the board's measure (with
            # the cells the database emptied since, which a fresh export settles, counted in).
            "pct_after_export": pct(after, cells["cells"]),
            "links": {"total": links["links"], **{k: links[k] for k in STATUSES}},
            "statements": {"shared": shared, "graph_only": len(self.only["graph"]),
                           "database_only": len(self.only["database"]),
                           "pct": pct(shared, shared + len(self.only["graph"]) + len(self.only["database"]))},
            "nodes": {"new": len(self.fresh.types.keys() - self.graph.types.keys()),
                      "gone": len(self.graph.types.keys() - self.fresh.types.keys())},
            "tables": tables,
            "stale": self.stale(),
            "changes": self.changes(),
            "questions": self.questions(),
            "shapes": self.shapes(),
            "unreadable": dict(sorted(self.db.unreadable.items())),
            "truncated": [t["table"] for t in tables if (t.get("reported") or 0) > t.get("rows", 0)],
            "live": self.live(),
        }


@click.command()
@click.argument("data_file", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=False)
@click.option("--json", "json_path", type=click.Path(dir_okay=False, path_type=Path),
              default=HERE / "export" / "sync.json", show_default=True)
def main(data_file, json_path):
    """Measure how far DATA_FILE (default kg/export/bbqs.ttl) is from the database as it is now."""
    rep = Sync(data_file).report()
    json_path.write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    c, s, n, q, sh = rep["cells"], rep["statements"], rep["nodes"], rep["questions"], rep["shapes"]
    click.echo(f"sync: {rep['pct']}% of {c['total']:,} database facts in this graph ({c['stale']:,} behind, "
               f"{c['not_exported']:,} not carried); {rep['pct_after_export']}% after a fresh export")
    click.echo(f"statements: {s['pct']}% shared ({s['shared']:,}); {s['graph_only']:,} only in this graph, "
               f"{s['database_only']:,} only in a fresh export; {n['new']} new nodes, {n['gone']} gone")
    click.echo(f"questions: {q['changed']} of {q['total']} would change"
               + (": " + ", ".join(r["id"] for r in q["rows"]) if q["rows"] else ""))
    click.echo(f"shapes: {sh['changed']} would change"
               + (": " + ", ".join(r["shape"] for r in sh["rows"]) if sh["rows"] else ""))
    for table, why in rep["unreadable"].items():
        click.echo(f"not readable with the public key: {table} ({why})")
    for table in rep["truncated"]:
        click.echo(f"read cut short: {table} (the database reports more rows than were read)")
    click.echo(f"\nwrote {shown(json_path)}")


if __name__ == "__main__":
    main()
