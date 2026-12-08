-- ================================================================================================
-- link_isolated_nodes_2: the knowledge-graph nodes that still have no link (second pass)
-- ================================================================================================
-- WHAT THIS IS
--   The export of 2026-12-07 has 57 nodes with no link in or out (73 before the exporter learned
--   funding organizations and project software; 189 before the first pass, 20261116150000). This
--   script is the part of the remainder a curator can settle in the SQL editor. One file, one
--   transaction, the same report format as the first pass.
--
-- HOW TO RUN IT (Supabase SQL editor, project vpexxhfpvghlejljwpvt)
--   1. Paste the whole file and run it as it is. It is a DRY RUN: every block runs, the report shows
--      what WOULD be written, and everything is rolled back. Nothing changes.
--   2. Read the report (the editor shows it as the result). Rows marked "question" are things only a
--      person can say. Each names its line in the ANSWERS section below; fill in the ones you can.
--      An unanswered question writes nothing.
--   3. Run again (still a dry run) and check the rows marked "done".
--   4. Change the dry-run switch to 'off' and run once more. That run is committed.
--   It is safe to run again at any time: a second run reports 0 rows written.
--
-- WHAT IT WRITES WITHOUT ASKING (each is evidenced; the evidence is quoted in the block and stored
-- with the link where the table has a place for it)
--   links-01   DLC Benchmarks evaluates DeepLabCut                      (resource_links)
--   links-02   DLC Model Zoo trained_on SuperAnimal-Quadruped-80K       (resource_links)
--   orgs-01    Psych-DS is part of MASSACHUSETTS INSTITUTE OF TECHNOLOGY (resources.organization_id)
--   people-01  a name-only person record is linked to an organization ONLY when no answer is filled
--              in for that person and the person's own row, or their approved access request filed
--              under the record's own address, states an institution that is (case and spacing
--              apart) the name of exactly one organization node (investigator_organizations).
--              Otherwise the row says what the record holds and asks.
--   Prefilled answers (medium confidence; the evidence is real but one step is inferred, so each is
--   an answer you can change to 'no' before applying):
--   links-02   DLC Model Zoo trained_on SuperAnimal-TopViewMouse-5K     (answer topview_5k = yes)
--   links-03   VCL Benchmark evaluates Vocalocator                      (answer vcl_vocalocator = yes)
--   orgs-02    BENTO is part of CALIFORNIA INSTITUTE OF TECHNOLOGY       (answer bento_org = caltech)
--
-- WHAT IT ASKS (nothing is written until answered)
--   people-02    Jongwoon Kim: NYU Langone, Columbia, or both
--   people-03    the two duplicate pairs: what blocks each merge (read-only; the merges themselves
--                are blocks people-03 and people-10-merge of 20261116150000)
--   datasets-01  EMBER 000474 BBQS Snippets: gone, or still there (consortium / EMBER collection)
--   datasets-02  EMBER 000469, 000470, 000471 (Pozu): gone, or EMBER's own collections
--   datasets-03  EMBER 000265, 000398 (SLEAP sample data): EMBER demos, or copies to hide
--   datasets-04  EMBER 000534: R34DA059718, R34DA059723, its contact only, or none
--   datasets-05  EMBER 000564 DooM: U01DA063581, its contact only, or none
--   datasets-06  EMBER 000465, 000532, 000632 (one lab): which BBQS award, if any
--   tools-01..06 senselab, fastplotlib, SimBA, Dynestyx, SSL, Vocalocator-SSL
--   catalog-01   DLC Organization (a hosting account filed as a model): remove or keep
--   catalog-02   Animal Pose Leaderboard (its link is dead): retire or keep
--   pubs-01      PMID 39500574: did R34DA059718 support it
--   species-01   Cricket: does R34DA059512 study it
--
-- WHAT SQL CANNOT FIX (who)
--   * Six EMBER datasets (000265, 000465, 000466, 000532, 000632, 000636) carry a species on their
--     own DANDI record and nothing else. The exporter now writes that as dataset_species (same
--     commit as this file), so they stop being isolated at the next export with no database write.
--   * DeepSqueak, JAABA, MARS name a species in resources.metadata.species; the schema has no slot
--     from a tool to a species yet (developer).
--   * Twelve device categories (biofluid, temperature, depth_camera, ecg_hr, genomics,
--     infrared_camera, lidar_radar, meg_opm, ppg, respiration, smartphone_camera, survey_task): no
--     cataloged device model is of that kind and no project's harvested methods evidence names it.
--     Block devices-report lists which projects' own questionnaire answers do name them; publishing
--     those as links is an owner decision (the answers are internal), then a developer's change.
--   * CEBRA, DeepPoseKit, idtracker.ai, DLC 3D Pose Protocol, EMBER 000479 (its award, U01NS117838,
--     is not a BBQS grant): no record ties them to a project, person or organization. They stay
--     unlinked catalog entries until a project names them.
--   * ML models and benchmarks becoming software and datasets (owner decision of 2026-11): not in
--     this script. It needs resource_links_check_types(), the seed functions, the Resources page and
--     the exporter changed together; the links here are written first because they pass today's rule.
--
-- VERIFY AFTERWARDS
--   Block state-report (the last rows of the report) says, per node, which live rows now link it.
--   Then re-export the graph: python kg/export.py, then python kg/quality.py; the Inspector's
--   count of isolated nodes is the measure.
-- ================================================================================================

BEGIN;
-- No lock wait longer than 5 s, in the dry run as in the real run (both take the same locks). A
-- block that waits longer gets 55P03, reports it as an error row, and the run then changes nothing.
SET LOCAL lock_timeout = '5s';
-- Principle X: a SQL-editor write has no auth.uid(), so the script names itself before any write.
-- Both settings are transaction-local; the runner re-declares them before every block.
SELECT public.set_actor('migration:link_isolated_nodes_2');
SELECT public.set_source_class('curator_fill');

-- +-------------------------------- DRY-RUN SWITCH (the one line to edit) --------------------------------+
--   'on'  = rehearse: run every block, show the report, then roll everything back (nothing changes).
--   'off' = apply: the same run, committed.  Any other value is treated as 'on'.
SELECT set_config('bbqs.dry_run', 'on', true);
-- +------------------------------------------------------------------------------------------------------+
-- +----------------------------------- ANSWERS (edit the middle value) ---------------------------------+
--   'ask' = not answered: the block reports the question and writes nothing.
--   'no'  = answered, leave the node as it is (the question is not asked again).
--   The report row of each question says more than the comment here.
-- Prefilled (evidence quoted in the block; change to 'no' to skip):
SELECT set_config('bbqs.ans_topview_5k',      'yes',     true);  -- yes | no    DLC Model Zoo trained_on SuperAnimal-TopViewMouse-5K
SELECT set_config('bbqs.ans_vcl_vocalocator', 'yes',     true);  -- yes | no    VCL Benchmark evaluates Vocalocator
SELECT set_config('bbqs.ans_bento_org',       'caltech', true);  -- caltech | northwestern | no    BENTO's organization
-- People
SELECT set_config('bbqs.ans_kim_org',         'ask', true);  -- nyu | columbia | both | no    Jongwoon Kim: NYU Langone, Columbia, or both today
--   The five below are asked when people-01 cannot read an organization from the record itself. An
--   answer comes first: an organizations.id links that organization, 'no' leaves the person as they
--   are. This script removes no link. The value:  SELECT id, name FROM public.organizations WHERE name ILIKE '%yale%';
SELECT set_config('bbqs.ans_org_58c31e98',    'ask', true);  -- organizations.id | no    Anibal Heinsfeld
SELECT set_config('bbqs.ans_org_e7f5f7e5',    'ask', true);  -- organizations.id | no    Chaoyi Zhang
SELECT set_config('bbqs.ans_org_2a03a500',    'ask', true);  -- organizations.id | no    Latane Bullock
SELECT set_config('bbqs.ans_org_17b63cd3',    'ask', true);  -- organizations.id | no    Omid Sharafi
SELECT set_config('bbqs.ans_org_e1424ffb',    'ask', true);  -- organizations.id | no    Jeffrey Walker, only if he is NOT the Yale 'Jeffery Walker'
-- Datasets on EMBER-DANDI
SELECT set_config('bbqs.ans_ember_000474',    'ask', true);  -- gone | consortium | ember | no    BBQS Snippets: does the page still open
SELECT set_config('bbqs.ans_ember_pozu',      'ask', true);  -- gone | ember | no    000469, 000470, 000471: gone, or EMBER confirms they are its own
SELECT set_config('bbqs.ans_sleap_rehosts',   'ask', true);  -- ember | hide | no    000265, 000398: EMBER storage demos, or copies of public sample data
SELECT set_config('bbqs.ans_ember_000534',    'ask', true);  -- r34da059718 | r34da059723 | contact | no    Respiratory dynamics ...
SELECT set_config('bbqs.ans_ember_000564',    'ask', true);  -- u01da063581 | contact | no    Days of our Mice (DooM)
SELECT set_config('bbqs.ans_lab_trio_award',  'ask', true);  -- a BBQS grant number | no    000465, 000532, 000632 (already linked by species; this adds the project)
-- Tools
SELECT set_config('bbqs.ans_senselab_org',    'ask', true);  -- mit | no
SELECT set_config('bbqs.ans_fastplotlib_org', 'ask', true);  -- nyu | duke | no
SELECT set_config('bbqs.ans_simba_org',       'ask', true);  -- uw | no
SELECT set_config('bbqs.ans_dynestyx',        'ask', true);  -- author | no    attribute it to the member author whose ORCID is in its citation file
SELECT set_config('bbqs.ans_ssl',             'ask', true);  -- produced | no    did R34DA059513 make SSL
SELECT set_config('bbqs.ans_vocalocator_ssl', 'ask', true);  -- produced | no    did R34DA059513 make Vocalocator-SSL
-- Catalog entries
SELECT set_config('bbqs.ans_dlc_organization',        'ask', true);  -- remove | remove_and_drop_comments | keep
SELECT set_config('bbqs.ans_animal_pose_leaderboard', 'ask', true);  -- retire | retire_and_drop_comments | keep
-- A publication and a species
SELECT set_config('bbqs.ans_pmid_39500574',   'ask', true);  -- yes | no    did R34DA059718 support PMID 39500574
SELECT set_config('bbqs.ans_cricket',         'ask', true);  -- yes | no    does R34DA059512 study the cricket (its prey) as a species
-- +----------------------------------------------------------------------------------------------------+
-- ================================================================================================
-- 0. SETUP: the report table and the helpers, reused from the first pass (20261116150000). Temp objects only (schema pg_temp): nothing in this
--    section writes to a real table. Dropped first, so a second run in the same editor session
--    starts from a clean report.
-- ================================================================================================
-- Every pg_temp.kg_* function an earlier run left in this editor session goes first, whatever its
-- arguments: CREATE OR REPLACE keeps an old overload whose arguments differ, and two overloads make
-- a call ambiguous (42725).
DO $drop$
DECLARE _f text;
BEGIN
  FOR _f IN
    SELECT format('pg_temp.%I(%s)', p.proname, pg_get_function_identity_arguments(p.oid))
      FROM pg_proc p
     WHERE p.pronamespace = pg_my_temp_schema() AND p.proname LIKE 'kg\_%'
  LOOP
    EXECUTE 'DROP FUNCTION ' || _f;
  END LOOP;
END
$drop$;
DROP TABLE IF EXISTS pg_temp.kg_fix_report;
-- One row per decision a block takes (a 'question' is a decision only a person can take), plus one
-- summary row per block and one RESULT row. The block
-- and its position come from the runner (bbqs.block / bbqs.block_ord), so a helper only names the
-- decision. The last statement of this script prints it (pg_temp.kg_report()).
CREATE TEMP TABLE kg_fix_report (
  seq     bigserial PRIMARY KEY,
  ord     int  NOT NULL DEFAULT coalesce(nullif(current_setting('bbqs.block_ord', true), '')::int, 0),
  block   text NOT NULL DEFAULT coalesce(nullif(current_setting('bbqs.block', true), ''), 'setup'),
  kind    text NOT NULL DEFAULT 'decision' CHECK (kind IN ('result', 'summary', 'decision')),
  item    text NOT NULL,
  target  text,
  outcome text NOT NULL CHECK (outcome IN ('done', 'noop', 'skipped', 'question', 'report', 'error')),
  n_rows  bigint,
  detail  text
);

-- Run one block: name it, re-declare the actor (Principle X), run it in its own savepoint, then
-- write its summary row. The row count is read back from the audit trail itself: every data_audit_log
-- row this transaction wrote since the block began (occurred_at = now() is this transaction's start
-- time), plus the two tables that have no audit trigger (knowledge_embeddings, species_aliases),
-- plus the field_provenance claims recorded. An error inside a block is caught here, the block's own
-- writes are rolled back to its savepoint, and an 'error' row is written: the runner then rolls the
-- WHOLE script back (a real run never commits a partial result).
CREATE OR REPLACE FUNCTION pg_temp.kg_run(_ord int, _block text, _title text, _fn text)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _a0 bigint; _p0 bigint; _k0 bigint; _s0 bigint; _q0 bigint;
  _k1 bigint; _s1 bigint; _np bigint; _nw bigint;
  _writes text; _other text; _outs text; _agg text;
  _st text; _msg text; _ctx text;
BEGIN
  PERFORM set_config('bbqs.block', _block, true);
  PERFORM set_config('bbqs.block_ord', _ord::text, true);
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');
  SELECT coalesce(max(id), 0) INTO _a0 FROM public.data_audit_log;
  SELECT coalesce(max(id), 0) INTO _p0 FROM public.field_provenance;
  SELECT count(*) INTO _k0 FROM public.knowledge_embeddings;
  SELECT count(*) INTO _s0 FROM public.species_aliases;
  SELECT coalesce(max(seq), 0) INTO _q0 FROM pg_temp.kg_fix_report;

  BEGIN
    EXECUTE format('SELECT %s()', _fn);
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS _st = RETURNED_SQLSTATE, _msg = MESSAGE_TEXT, _ctx = PG_EXCEPTION_CONTEXT;
    INSERT INTO pg_temp.kg_fix_report (item, target, outcome, detail)
    VALUES (_title, 'whole block', 'error',
            format('%s: %s. This block''s writes were rolled back, and a real run changes nothing while any error stands. Context: %s',
                   _st, _msg, left(regexp_replace(_ctx, '\s+', ' ', 'g'), 240)));
  END;
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');

  SELECT coalesce(string_agg(format('%s %s %s', t.table_name, t.operation, t.n), ', '
                             ORDER BY t.table_name, t.operation), 'none'),
         coalesce(sum(t.n), 0)
    INTO _writes, _nw
    FROM (SELECT d.table_name, d.operation, count(*) AS n
            FROM public.data_audit_log d
           WHERE d.id > _a0 AND d.occurred_at = now()
           GROUP BY 1, 2) t;
  -- Any audit row of this transaction that does NOT carry the script's label would be a Principle X
  -- gap; none is expected (every block re-declares set_actor).
  SELECT string_agg(DISTINCT coalesce(d.actor_label, '(null)'), ', ') INTO _other
    FROM public.data_audit_log d
   WHERE d.id > _a0 AND d.occurred_at = now()
     AND d.actor_label IS DISTINCT FROM 'migration:link_isolated_nodes_2';
  SELECT count(*) INTO _k1 FROM public.knowledge_embeddings;
  SELECT count(*) INTO _s1 FROM public.species_aliases;
  SELECT count(*) INTO _np FROM public.field_provenance WHERE id > _p0;

  SELECT string_agg(format('%s %s', o.outcome, o.n), ' | ' ORDER BY o.pos),
         CASE WHEN bool_or(o.outcome = 'error') THEN 'error'
              WHEN bool_or(o.outcome = 'done') THEN 'done'
              WHEN bool_or(o.outcome = 'question') THEN 'question'
              WHEN bool_or(o.outcome = 'skipped') THEN 'skipped'
              WHEN bool_or(o.outcome = 'noop') THEN 'noop'
              ELSE 'report' END
    INTO _outs, _agg
    FROM (SELECT r.outcome, count(*) AS n,
                 array_position(ARRAY['done', 'noop', 'skipped', 'question', 'report', 'error'], r.outcome) AS pos
            FROM pg_temp.kg_fix_report r
           WHERE r.seq > _q0 AND r.kind = 'decision'
           GROUP BY r.outcome) o;

  INSERT INTO pg_temp.kg_fix_report (kind, item, outcome, n_rows, detail)
  VALUES ('summary', _title || ' [' || coalesce(_outs, 'no decisions') || ']', coalesce(_agg, 'report'),
          _nw + abs(_k1 - _k0) + abs(_s1 - _s0),
          format('audited writes: %s; not audited: knowledge_embeddings %s, species_aliases %s; field_provenance claims recorded: %s%s',
                 _writes, CASE WHEN _k1 > _k0 THEN '+' ELSE '' END || (_k1 - _k0),
                 CASE WHEN _s1 > _s0 THEN '+' ELSE '' END || (_s1 - _s0), _np,
                 CASE WHEN _other IS NOT NULL THEN '; WARNING: audit rows labelled ' || _other ELSE '' END));
END
$fn$;

-- The RESULT row: what happened, totals, the open questions, and how to flip the switch.
CREATE OR REPLACE FUNCTION pg_temp.kg_result(_dry boolean)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _sw   text := coalesce(current_setting('bbqs.dry_run', true), '(unset)');
  _tot  bigint;
  _dec  text;
  _blk  int;
  _err  int;
  _q    int;
BEGIN
  SELECT coalesce(sum(n_rows), 0), count(*) INTO _tot, _blk FROM pg_temp.kg_fix_report WHERE kind = 'summary';
  SELECT string_agg(format('%s %s', o.outcome, o.n), ', ' ORDER BY o.pos),
         coalesce(sum(o.n) FILTER (WHERE o.outcome = 'error'), 0),
         coalesce(sum(o.n) FILTER (WHERE o.outcome = 'question'), 0)
    INTO _dec, _err, _q
    FROM (SELECT outcome, count(*) AS n,
                 array_position(ARRAY['done', 'noop', 'skipped', 'question', 'report', 'error'], outcome) AS pos
            FROM pg_temp.kg_fix_report WHERE kind = 'decision' GROUP BY outcome) o;
  PERFORM set_config('bbqs.block', 'RESULT', true);
  PERFORM set_config('bbqs.block_ord', '0', true);
  INSERT INTO pg_temp.kg_fix_report (kind, item, outcome, n_rows, detail)
  VALUES ('result',
          CASE WHEN _dry THEN 'DRY RUN: every block ran, then everything was rolled back. NOTHING WAS CHANGED.'
               ELSE 'APPLIED: committed as one transaction under migration:link_isolated_nodes_2.' END,
          CASE WHEN _err > 0 THEN 'error' WHEN _dry THEN 'report' ELSE 'done' END,
          _tot,
          format('%s block(s) ran; decisions: %s; rows%s written: %s (summary rows below; rows = audited writes + search-index and alias rows). ',
                 _blk, coalesce(_dec, 'none'), CASE WHEN _dry THEN ' that WOULD be' ELSE '' END, _tot)
          || CASE WHEN _q > 0
                  THEN format('%s QUESTION(S) OPEN: each row marked "question" names its line in the ANSWERS section near the top. An unanswered question writes nothing; ''no'' closes it. ', _q)
                  ELSE 'No question is open. ' END
          || CASE WHEN _dry AND _err > 0 THEN format('%s ERROR(S): a real run would change nothing until they are fixed (rows marked error). ', _err) ELSE '' END
          || CASE WHEN _dry THEN format('The dry-run switch is %L. To apply: change it to ''off'' in the line  SELECT set_config(''bbqs.dry_run'', ''on'', true);  near the top, and run the whole script again.', _sw)
                  ELSE 'Running it again changes nothing (every block reports 0 rows). Next: re-export the graph (see VERIFY in the header).' END);
END
$fn$;

-- The report the editor shows (the script's last statement): RESULT first, then one summary row per
-- block in run order, then every decision in the order it was taken.
CREATE OR REPLACE FUNCTION pg_temp.kg_report()
RETURNS TABLE (block text, action text, "rows" bigint, detail text)
LANGUAGE sql STABLE AS
$fn$
  SELECT r.block,
         CASE WHEN r.kind = 'decision'
              THEN r.outcome || ' | ' || r.item || coalesce(' | ' || r.target, '')
              ELSE r.item END,
         r.n_rows,
         r.detail
    FROM pg_temp.kg_fix_report r
   ORDER BY CASE r.kind WHEN 'result' THEN 0 WHEN 'summary' THEN 1 ELSE 2 END, r.ord, r.seq
$fn$;

-- ================================================================================================
-- 1. HELPERS used by several blocks (pg_temp, gone at the end of the session)
-- ================================================================================================

-- Whitespace- and case-folded name: the comparison onboard_member uses for RePORTER stubs
-- (20260810130000: lower(regexp_replace(btrim(name), '[[:space:]]+', ' ', 'g'))).
CREATE OR REPLACE FUNCTION pg_temp.kg_norm(_s text) RETURNS text
LANGUAGE sql IMMUTABLE AS
$fn$ SELECT lower(regexp_replace(btrim(coalesce(_s, '')), '[[:space:]]+', ' ', 'g')) $fn$;

-- The core award of a grant number in any spelling ('1R61MH135114-01' -> 'R61MH135114'), the way
-- the exporter compares them (kg/bbqs_kg.py core_award). NULL for an empty value.
CREATE OR REPLACE FUNCTION pg_temp.kg_core_award(_s text) RETURNS text
LANGUAGE sql IMMUTABLE AS
$fn$ SELECT coalesce(substring(upper(_s) FROM '[A-Z][A-Z0-9]{2}[A-Z]{2}[0-9]{6}'), nullif(upper(btrim(_s)), '')) $fn$;

-- A jsonb cell value, normalized for comparing two records of one person: NULL for null, for an
-- empty or blank string and for an empty array or object; strings trimmed, also inside arrays,
-- whose blank elements are dropped. Lower-cased only when _fold (a free-text column): in an
-- identifier such as scholar_id or a profile_url's path, letter case is part of the value.
CREATE OR REPLACE FUNCTION pg_temp.kg_jnorm(_v jsonb, _fold boolean) RETURNS jsonb
LANGUAGE sql IMMUTABLE AS
$fn$
  SELECT CASE jsonb_typeof(_v)
           WHEN 'string' THEN to_jsonb(nullif(CASE WHEN _fold THEN lower(btrim(_v #>> '{}')) ELSE btrim(_v #>> '{}') END, ''))
           WHEN 'array'  THEN (SELECT jsonb_agg(x.v ORDER BY x.n)
                                 FROM (SELECT CASE WHEN jsonb_typeof(e.v) = 'string'
                                                   THEN to_jsonb(nullif(CASE WHEN _fold THEN lower(btrim(e.v #>> '{}')) ELSE btrim(e.v #>> '{}') END, ''))
                                                   ELSE e.v END AS v, e.n
                                         FROM jsonb_array_elements(_v) WITH ORDINALITY AS e(v, n)) x
                                WHERE x.v IS NOT NULL AND jsonb_typeof(x.v) <> 'null')
           WHEN 'object' THEN CASE WHEN _v = '{}'::jsonb THEN NULL ELSE _v END
           WHEN 'null'   THEN NULL
           ELSE _v END
$fn$;

-- The columns among _cols in which the duplicate record holds something the keeper does not: a
-- non-empty value the keeper lacks or holds differently (an array or object counts as held only
-- when the keeper's contains every element or key of the duplicate's). Letter case counts, except
-- in the columns named in _fold (free text). A merge that went ahead would drop it from the live
-- tables, keeping it only as old_data in data_audit_log. NULL when there is none. A column this
-- database does not have is simply not compared.
CREATE OR REPLACE FUNCTION pg_temp.kg_merge_conflicts(_keep jsonb, _drop jsonb, _cols text[], _fold text[]) RETURNS text
LANGUAGE sql IMMUTABLE AS
$fn$
  SELECT string_agg(c, ', ' ORDER BY c)
    FROM unnest(_cols) AS c
   WHERE pg_temp.kg_jnorm(_drop -> c, c = ANY (_fold)) IS NOT NULL
     AND NOT coalesce(pg_temp.kg_jnorm(_keep -> c, c = ANY (_fold)) @> pg_temp.kg_jnorm(_drop -> c, c = ANY (_fold)), false)
$fn$;

-- Rows that reference _id through ANY declared foreign key to _target, except the
-- "schema.table.column" names in _skip. The scan 20261106130000 step 3 uses, read from
-- pg_constraint so a table types.ts does not know about (mcp_usage_log, #512's link tables, ...)
-- is still seen. Returns '' when nothing references the row.
CREATE OR REPLACE FUNCTION pg_temp.kg_fk_refs(_target regclass, _id uuid, _skip text[] DEFAULT '{}')
RETURNS text LANGUAGE plpgsql AS
$fn$
DECLARE c record; _n bigint; _refs text := '';
BEGIN
  FOR c IN
    SELECT format('%I.%I', n.nspname, cl.relname) AS tbl, a.attname AS col,
           n.nspname || '.' || cl.relname || '.' || a.attname AS qual
      FROM pg_constraint k
      JOIN pg_class cl     ON cl.oid = k.conrelid
      JOIN pg_namespace n  ON n.oid = cl.relnamespace
      JOIN pg_attribute a  ON a.attrelid = k.conrelid AND a.attnum = ANY (k.conkey)
     WHERE k.contype = 'f' AND k.confrelid = _target
  LOOP
    CONTINUE WHEN c.qual = ANY (_skip);
    EXECUTE format('SELECT count(*) FROM %s WHERE %I = $1', c.tbl, c.col) INTO _n USING _id;
    IF _n > 0 THEN _refs := _refs || format('%s=%s ', c.qual, _n); END IF;
  END LOOP;
  RETURN btrim(_refs);
END
$fn$;

-- The organizations.id behind an exported organization node. organizations.id is not in the
-- export, so it is found by the node id (= organizations.resource_id) and the exported name; if
-- the spine row was re-keyed, by the folded name, but only when exactly one organization that has
-- a spine row carries it. NULL when neither finds one (the caller reports and skips).
CREATE OR REPLACE FUNCTION pg_temp.kg_org_of(_org_rid uuid, _org_label text) RETURNS uuid
LANGUAGE plpgsql STABLE AS
$fn$
DECLARE _ids uuid[];
BEGIN
  SELECT array_agg(o.id ORDER BY o.created_at) INTO _ids
    FROM public.organizations o JOIN public.resources r ON r.id = o.resource_id
   WHERE o.resource_id = _org_rid AND r.resource_type::text = 'organization'
     AND (pg_temp.kg_norm(o.name) = pg_temp.kg_norm(_org_label)
          OR pg_temp.kg_norm(r.name) = pg_temp.kg_norm(_org_label));
  IF cardinality(_ids) >= 1 THEN RETURN _ids[1]; END IF;
  SELECT array_agg(o.id) INTO _ids
    FROM public.organizations o JOIN public.resources r ON r.id = o.resource_id
   WHERE pg_temp.kg_norm(o.name) = pg_temp.kg_norm(_org_label) AND r.resource_type::text = 'organization';
  RETURN CASE WHEN cardinality(_ids) = 1 THEN _ids[1] END;
END
$fn$;

-- Folded person-name tokens: lower-case runs of letters, 2+ characters, as a sorted set.
-- 'Wilbrecht, Linda' (DANDI's "Last, First") and 'Linda Wilbrecht' (investigators.name) give the
-- same set; initials such as 'D' or 'W.' drop out.
CREATE OR REPLACE FUNCTION pg_temp.kg_ds_tokens(_s text) RETURNS text[]
LANGUAGE sql IMMUTABLE AS
$fn$
  SELECT coalesce(array_agg(DISTINCT t ORDER BY t), '{}'::text[])
    FROM regexp_split_to_table(lower(coalesce(_s, '')), '[^[:alpha:]]+') AS t
   WHERE length(t) >= 2
$fn$;

-- The ORCID iD inside any common spelling (bare, orcid.org/..., https://orcid.org/...), else NULL.
CREATE OR REPLACE FUNCTION pg_temp.kg_ds_orcid(_s text) RETURNS text
LANGUAGE sql IMMUTABLE AS
$fn$ SELECT upper(substring(coalesce(_s, '') from '[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9Xx]')) $fn$;

-- Who on _grant_id's roster (grant_investigators: the system of record for "who is on this
-- project", Principle III) the dandiset's own DANDI record names, as contact_name or as a Person
-- contributor in raw->'contributor', matched by ORCID or by full name. NULL when nobody matches.
CREATE OR REPLACE FUNCTION pg_temp.kg_ds_roster_match(_grant_id uuid, _contact text, _raw jsonb)
RETURNS text LANGUAGE sql STABLE AS
$fn$
  WITH named AS (
    SELECT _contact AS name, NULL::text AS orcid
    UNION ALL
    SELECT c ->> 'name', pg_temp.kg_ds_orcid(c ->> 'identifier')
      FROM jsonb_array_elements(CASE WHEN jsonb_typeof(_raw -> 'contributor') = 'array'
                                     THEN _raw -> 'contributor' ELSE '[]'::jsonb END) AS c
     WHERE coalesce(c ->> 'schemaKey', 'Person') = 'Person'
  ), roster AS (
    SELECT DISTINCT i.name, pg_temp.kg_ds_orcid(i.orcid) AS orcid, pg_temp.kg_ds_tokens(i.name) AS toks
      FROM public.grant_investigators gi
      JOIN public.investigators i ON i.id = gi.investigator_id
     WHERE gi.grant_id = _grant_id
  )
  SELECT string_agg(DISTINCT r.name || CASE WHEN n.orcid IS NOT NULL AND n.orcid = r.orcid
                                            THEN ' (by ORCID)' ELSE ' (by name)' END, '; ')
    FROM roster r
    JOIN named n
      ON (n.orcid IS NOT NULL AND n.orcid = r.orcid)
      OR (cardinality(pg_temp.kg_ds_tokens(n.name)) >= 2
          AND pg_temp.kg_ds_tokens(n.name) <@ r.toks)
$fn$;

-- set_dandiset_hidden(_hidden => true) for ONE dandiset, minus its auth.uid() gate (the editor has
-- no JWT; the actor is the set_actor label, and hidden_by = auth.uid() stays NULL there). The same
-- writes in the same order as 20261105120000:47-54: hidden / hidden_reason / hidden_by / hidden_at
-- and resource_id = NULL on the mirror row, then DELETE the resources row (audited by
-- trg_audit_resources). Plus the chat-index copy of the spine row, as 20261106130000 step 2 does,
-- because embed-knowledge only ever upserts. A dataset a curator already hid, whose node the old
-- ember sync re-created, is RE-hidden when that node is the one the export named: its hidden_reason,
-- hidden_by and hidden_at are who decided and why (20261105120000:17-18), so they are kept; only
-- resource_id is cleared and the re-created resources row deleted. A node re-created under another
-- id is skipped, and a curator decides. Every guard failure is a 'skipped' report row, never an exception, and
-- any error rolls back this one dandiset only (the EXCEPTION block's savepoint).
CREATE OR REPLACE FUNCTION pg_temp.kg_ds_hide(
  _item text, _dandiset_id text, _export_rid uuid, _name_re text, _reason text,
  _allow_linked boolean DEFAULT false)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _d     record;
  _tgt   text := _dandiset_id;
  _links text;
  _rtype text;
  _refs  text;
  _ke    int := 0;
  _rehide boolean;
  _orgnm text;
BEGIN
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');

  SELECT d.id, d.name, d.resource_id, d.hidden, d.hidden_reason, d.hidden_by, d.hidden_at,
         d.file_count, d.award_numbers INTO _d
    FROM public.dandisets d
   WHERE d.instance = 'ember' AND d.dandiset_id = _dandiset_id
     FOR UPDATE;
  IF NOT FOUND THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', 'not in the ember mirror (public.dandisets)');
    RETURN;
  END IF;
  _tgt := _dandiset_id || ' ' || _d.name;

  -- Same upload as the export named? A renamed dandiset may have become real data.
  IF _d.name !~* _name_re THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', format('mirror name is now %L (expected ~* %L); a curator decides', _d.name, _name_re));
    RETURN;
  END IF;

  IF _d.hidden AND _d.resource_id IS NULL THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'noop', 'already hidden, no resources row');
    RETURN;
  END IF;
  _rehide := coalesce(_d.hidden, false);   -- hidden, but the old sync gave it a node again

  -- Linked since the export? Hiding drops the node and its funded_datasets edge (the
  -- grant_dandisets row itself stays, and an unhide restores both), so it needs a person's yes.
  SELECT string_agg(g.grant_number || ' (' || gd.match_source || ')', ', ' ORDER BY g.grant_number)
    INTO _links
    FROM public.grant_dandisets gd JOIN public.grants g ON g.id = gd.grant_id
   WHERE gd.dandiset_id = _d.id;
  IF NOT _allow_linked AND (_links IS NOT NULL OR coalesce(cardinality(_d.award_numbers), 0) > 0) THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped',
            format('%snow linked (grant_dandisets: %s; DANDI awards: %s); not hiding a linked dataset',
                   CASE WHEN _rehide THEN 'hidden by a curator, but its node was re-created and it is ' ELSE '' END,
                   coalesce(_links, 'none'), coalesce(array_to_string(_d.award_numbers, ', '), 'none')));
    RETURN;
  END IF;

  IF _d.resource_id IS NOT NULL THEN
    SELECT r.resource_type::text INTO _rtype FROM public.resources r WHERE r.id = _d.resource_id;
    IF _rtype IS DISTINCT FROM 'dataset' AND _rtype IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _tgt, 'skipped', format('resources row %s is a %s, not a dataset', _d.resource_id, _rtype));
      RETURN;
    END IF;
    -- Second pass: the node must be the one this script names, and part of no organization (the
    -- delete below takes the spine row, and an organization link with it).
    IF _d.resource_id IS DISTINCT FROM _export_rid THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _tgt, 'skipped',
              format('the mirror row now points at node %s (%L), not at the node this script names (%s); a curator decides',
                     _d.resource_id, (SELECT r.name FROM public.resources r WHERE r.id = _d.resource_id), _export_rid));
      RETURN;
    END IF;
    IF EXISTS (SELECT 1 FROM public.resources r WHERE r.id = _d.resource_id AND r.organization_id IS NOT NULL) THEN
      SELECT o.name INTO _orgnm
        FROM public.resources r JOIN public.organizations o ON o.id = r.organization_id
       WHERE r.id = _d.resource_id;
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _tgt, 'skipped',
              format('%sit is part of %s now (resources.organization_id); not hiding a linked dataset',
                     CASE WHEN _rehide THEN 'hidden by a curator, but its node was re-created and ' ELSE '' END,
                     coalesce(_orgnm, 'an organization')));
      RETURN;
    END IF;
    -- Anything else pointing at the spine row (entity_comments = someone's words, a detail table,
    -- a newer link table) stops the delete. dandisets.resource_id is cleared below; the
    -- knowledge_embeddings copy is deleted below.
    _refs := pg_temp.kg_fk_refs('public.resources'::regclass, _d.resource_id,
               ARRAY['public.dandisets.resource_id', 'public.knowledge_embeddings.resource_id']);
    IF _refs <> '' THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _tgt, 'skipped', format('resources row %s is still referenced (%s); not deleting it', _d.resource_id, _refs));
      RETURN;
    END IF;
    -- The skip above covers THIS mirror row only: another dandiset on the same spine row would lose
    -- its node through dandisets_resource_id_fkey ON DELETE SET NULL.
    IF EXISTS (SELECT 1 FROM public.dandisets o WHERE o.resource_id = _d.resource_id AND o.id <> _d.id) THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _tgt, 'skipped', format('another mirror row shares resources row %s; a curator decides', _d.resource_id));
      RETURN;
    END IF;
  END IF;

  IF _rehide THEN
    -- The hide record is the curator's: who decided and why stay as they are.
    UPDATE public.dandisets SET resource_id = NULL WHERE id = _d.id;
  ELSE
    UPDATE public.dandisets
       SET hidden = true, hidden_reason = btrim(_reason), hidden_by = auth.uid(), hidden_at = now(),
           resource_id = NULL
     WHERE id = _d.id;
  END IF;

  IF _d.resource_id IS NOT NULL THEN
    DELETE FROM public.knowledge_embeddings
     WHERE resource_id = _d.resource_id OR source_id = _d.resource_id::text;
    GET DIAGNOSTICS _ke = ROW_COUNT;
    DELETE FROM public.resources WHERE id = _d.resource_id;
  END IF;

  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _tgt, 'done',
          CASE WHEN _rehide
               THEN format('re-hidden: hidden since %s by %s for %L, which is kept as recorded; ',
                           coalesce(_d.hidden_at::text, '(no date)'), coalesce(_d.hidden_by::text, '(no user: the SQL editor)'),
                           _d.hidden_reason)
               ELSE format('hidden (%s); ', _reason) END
          || CASE WHEN _d.resource_id IS NULL THEN 'it had no resources row'
                  ELSE format('%sresources row %s deleted, %s search-index row(s) removed',
                              CASE WHEN _rehide THEN 'its re-created ' ELSE '' END, _d.resource_id, _ke) END
          || CASE WHEN _d.resource_id IS DISTINCT FROM _export_rid
                  THEN format(' (this script expected node %s)', _export_rid) ELSE '' END);
EXCEPTION WHEN OTHERS THEN
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _tgt, 'error', SQLSTATE || ': ' || SQLERRM);
END
$fn$;

-- One curator grant_dandisets row (grant -> dandiset, match_source 'curator'), the route #517
-- block 10 used for 000207 and 000598 on 2026-11-03. The exporter turns it into
-- (Project) bbqs:funded_datasets (Dataset) via grants.resource_id and dandisets.resource_id
-- (kg/bbqs_kg.py:395-398). ember-dandiset-sync deletes only match_source = 'award_number' rows
-- (index.ts:185-189), so a curator row survives every nightly run.
--   _require 'roster'          the dandiset's contact or a Person contributor is on the grant's roster
--   _require 'contact:<regex>' contact_name ~* <regex> AND that person is on the grant's roster
--   _require 'curator'         a person said yes (optional blocks only); the roster match is recorded if any
CREATE OR REPLACE FUNCTION pg_temp.kg_ds_link(
  _item text, _dandiset_id text, _export_rid uuid, _name_re text, _grant_number text,
  _require text, _evidence text)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _d     record;
  _g     record;
  _tgt   text := _dandiset_id || ' -> ' || _grant_number;
  _links text;
  _who   text;
  _gd    uuid;
BEGIN
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');

  SELECT d.id, d.name, d.resource_id, coalesce(d.hidden, false) AS hidden, d.file_count,
         d.award_numbers, d.contact_name, d.raw
    INTO _d
    FROM public.dandisets d
   WHERE d.instance = 'ember' AND d.dandiset_id = _dandiset_id;
  IF NOT FOUND THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', 'not in the ember mirror (public.dandisets)');
    RETURN;
  END IF;
  _tgt := _dandiset_id || ' ' || _d.name || ' -> ' || _grant_number;

  IF _d.name !~* _name_re THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', format('mirror name is now %L (expected ~* %L); a curator decides', _d.name, _name_re));
    RETURN;
  END IF;
  IF _d.hidden OR _d.resource_id IS NULL
     OR NOT EXISTS (SELECT 1 FROM public.resources r WHERE r.id = _d.resource_id AND r.resource_type = 'dataset') THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', 'hidden, or has no dataset resources row: there is no KG node to link');
    RETURN;
  END IF;

  SELECT g.id, g.grant_number, g.resource_id INTO _g FROM public.grants g WHERE g.grant_number = _grant_number;
  IF NOT FOUND OR _g.resource_id IS NULL THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', format('grant %s missing or without a spine row (no Project node)', _grant_number));
    RETURN;
  END IF;

  IF EXISTS (SELECT 1 FROM public.grant_dandisets WHERE grant_id = _g.id AND dandiset_id = _d.id) THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, _tgt, 'noop', 'link already present');
    RETURN;
  END IF;
  -- Still unlinked: this is the isolation being fixed. A link to another grant, or an award on the
  -- DANDI record, is someone else's (or the archive's) answer; do not add a second project.
  SELECT string_agg(g.grant_number || ' (' || gd.match_source || ')', ', ' ORDER BY g.grant_number)
    INTO _links
    FROM public.grant_dandisets gd JOIN public.grants g ON g.id = gd.grant_id
   WHERE gd.dandiset_id = _d.id;
  IF _links IS NOT NULL OR coalesce(cardinality(_d.award_numbers), 0) > 0 THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped',
            format('already linked (grant_dandisets: %s; DANDI awards: %s); not adding %s',
                   coalesce(_links, 'none'), coalesce(array_to_string(_d.award_numbers, ', '), 'none'), _grant_number));
    RETURN;
  END IF;

  IF _require = 'roster' THEN
    _who := pg_temp.kg_ds_roster_match(_g.id, _d.contact_name, _d.raw);
    IF _who IS NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _tgt, 'skipped',
              format('DANDI contact %L and the record''s Person contributors are not on %s''s roster; a curator decides (the optional block links it on a yes)',
                     coalesce(_d.contact_name, '(none)'), _grant_number));
      RETURN;
    END IF;
  ELSIF _require LIKE 'contact:%' THEN
    IF coalesce(_d.contact_name, '') !~* substr(_require, 9) THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _tgt, 'skipped',
              format('DANDI contact is %L, not ~* %L as the evidence says; a curator decides',
                     coalesce(_d.contact_name, '(none)'), substr(_require, 9)));
      RETURN;
    END IF;
    _who := pg_temp.kg_ds_roster_match(_g.id, _d.contact_name, NULL);
    IF _who IS NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _tgt, 'skipped', format('contact %L is not on %s''s roster', _d.contact_name, _grant_number));
      RETURN;
    END IF;
  ELSIF _require = 'curator' THEN
    _who := coalesce(pg_temp.kg_ds_roster_match(_g.id, _d.contact_name, _d.raw), 'nobody on the roster (linked on a curator''s yes)');
  ELSE
    RAISE EXCEPTION 'unknown _require %', _require;
  END IF;

  INSERT INTO public.grant_dandisets (grant_id, dandiset_id, match_source)
  VALUES (_g.id, _d.id, 'curator')
  ON CONFLICT (grant_id, dandiset_id) DO NOTHING
  RETURNING id INTO _gd;
  IF _gd IS NULL THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, _tgt, 'noop', 'link already present');
    RETURN;
  END IF;

  -- The AFTER INSERT recorder stamps each cell at curator_fill; this says WHY, which it cannot know
  -- (the confirm_species_candidate pattern, 20260822120000:132-136).
  PERFORM public.record_field_provenance(
    'grant_dandisets', _gd, 'match_source', 'curator_fill', 'linked_by_curator',
    NULL, 'EMBER-DANDI ' || _dandiset_id || ' (dandisets.contact_name, raw.contributor) + grant_investigators',
    'curator',
    format('%s DANDI contact: %s. On the %s roster: %s.', _evidence,
           coalesce(_d.contact_name, '(none)'), _grant_number, _who));

  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _tgt, 'done',
          format('grant_dandisets row added (curator); roster match: %s%s', _who,
                 CASE WHEN _d.resource_id IS DISTINCT FROM _export_rid
                      THEN format(' (node is now %s; this script expected %s)', _d.resource_id, _export_rid) ELSE '' END));
EXCEPTION WHEN OTHERS THEN
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _tgt, 'error', SQLSTATE || ': ' || SQLERRM);
END
$fn$;

-- -- tools helpers ------------------------------------------------------------------------------
-- Fill one spine row's organization (resources.organization_id; the exporter writes it as
-- part_of_org, kg/bbqs_kg.py:154-155) where it is empty. _rid/_label/_type name the exported node,
-- _org_rid/_org_label the exported organization node (organizations.id is not in the export, so
-- kg_org_of finds it). _evidence_ok is the evidence re-checked against the live data by the caller.
-- Never overwrites: a different organization already set is a curator's choice and is reported.
CREATE OR REPLACE FUNCTION pg_temp.kg_tools_set_org(
  _item text, _rid uuid, _label text, _type text, _org_rid uuid, _org_label text,
  _evidence_ok boolean, _evidence text)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _tgt  text := _label || ' -> ' || _org_label;
  _r    public.resources%ROWTYPE;
  _org  uuid;
  _have text;
BEGIN
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');

  SELECT * INTO _r FROM public.resources WHERE id = _rid;
  IF NOT FOUND OR _r.resource_type::text <> _type
     OR pg_temp.kg_norm(_r.name) <> pg_temp.kg_norm(_label) THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', format('spine row %s is gone, retyped or renamed (expected %s %L)', _rid, _type, _label));
    RETURN;
  END IF;
  _org := pg_temp.kg_org_of(_org_rid, _org_label);
  IF _org IS NULL THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', format('organization node %s (%s) has no organizations row on its spine row', _org_rid, _org_label));
    RETURN;
  END IF;
  IF _r.organization_id = _org THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, _tgt, 'noop', 'organization already set');
    RETURN;
  END IF;
  IF _r.organization_id IS NOT NULL THEN
    SELECT o.name INTO _have FROM public.organizations o WHERE o.id = _r.organization_id;
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', format('already part of %s; not overwriting it', coalesce(_have, _r.organization_id::text)));
    RETURN;
  END IF;
  IF NOT coalesce(_evidence_ok, false) THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', 'the evidence no longer holds in the live data: ' || _evidence);
    RETURN;
  END IF;
  -- An evidence text that still carries a <placeholder> records nothing.
  IF _evidence ~ '<[^<>]+>' THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', 'the evidence is still a placeholder: ' || _evidence || '; write where the link is stated, then run again');
    RETURN;
  END IF;

  UPDATE public.resources SET organization_id = _org WHERE id = _rid AND organization_id IS NULL;
  INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, _tgt, 'done', _evidence);
END
$fn$;

-- Record one curated link between two spine rows in public.resource_links (block tools-04). Both ends must
-- still be the exported nodes (same resource_type, same folded name); _evidence_ok re-checks the
-- evidence against the live data. Every guard failure is a 'skipped' report row, never an exception.
CREATE OR REPLACE FUNCTION pg_temp.kg_tools_link(
  _item text, _s uuid, _s_label text, _s_type text, _pred text,
  _o uuid, _o_label text, _o_type text, _basis text, _evidence text, _evidence_ok boolean)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _tgt text := format('%s %s %s', _s_label, _pred, _o_label);
  _n   int;
BEGIN
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');

  IF to_regclass('public.resource_links') IS NULL THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', 'public.resource_links does not exist (block tools-04 of 20261116150000 has not run)');
    RETURN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.resources r
                  WHERE r.id = _s AND r.resource_type::text = _s_type
                    AND pg_temp.kg_norm(r.name) = pg_temp.kg_norm(_s_label)) THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', format('subject %s is gone, retyped or renamed (expected %s %L)', _s, _s_type, _s_label));
    RETURN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.resources r
                  WHERE r.id = _o AND r.resource_type::text = _o_type
                    AND pg_temp.kg_norm(r.name) = pg_temp.kg_norm(_o_label)) THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', format('object %s is gone, retyped or renamed (expected %s %L)', _o, _o_type, _o_label));
    RETURN;
  END IF;
  IF NOT coalesce(_evidence_ok, false) THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', 'the evidence no longer holds in the live data: ' || _evidence);
    RETURN;
  END IF;
  -- An evidence text that still carries a <placeholder> records nothing.
  IF _evidence ~ '<[^<>]+>' THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _tgt, 'skipped', 'the evidence is still a placeholder: ' || _evidence || '; write where the link is stated, then run again');
    RETURN;
  END IF;

  INSERT INTO public.resource_links (subject_id, predicate, object_id, basis, evidence)
  VALUES (_s, _pred, _o, _basis, _evidence)
  ON CONFLICT (subject_id, predicate, object_id) DO NOTHING;
  GET DIAGNOSTICS _n = ROW_COUNT;
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _tgt, CASE WHEN _n > 0 THEN 'done' ELSE 'noop' END,
          CASE WHEN _n > 0 THEN _evidence ELSE 'link already recorded' END);
END
$fn$;

-- ---- helpers new in this pass -------------------------------------------------------------------

-- A curator's answer to one question: the value of bbqs.ans_<key> from the ANSWERS section, folded
-- to lower case; 'ask' when it is unset or empty.
CREATE OR REPLACE FUNCTION pg_temp.kg_ans(_key text) RETURNS text
LANGUAGE sql STABLE AS
$fn$ SELECT coalesce(nullif(lower(btrim(current_setting('bbqs.ans_' || _key, true))), ''), 'ask') $fn$;

-- One 'question' report row: the question was not answered, or the answer is not one the block
-- knows. Nothing is written for a question.
CREATE OR REPLACE FUNCTION pg_temp.kg_question(_item text, _target text, _key text, _question text, _options text)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE _a text := pg_temp.kg_ans(_key);
BEGIN
  PERFORM pg_temp.kg_question_as(_item, _target, _key,
    CASE WHEN _a = 'ask' THEN '' ELSE format('The answer %L is not one this block knows. ', _a) END,
    _question, _options);
END
$fn$;

-- The same row, for an answer the block did read but cannot act on: _lead says what it found.
CREATE OR REPLACE FUNCTION pg_temp.kg_question_as(_item text, _target text, _key text, _lead text, _question text, _options text)
RETURNS void LANGUAGE sql AS
$fn$
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _target, 'question',
          coalesce(_lead, '') || _question
          || format(' ANSWER: in the ANSWERS section near the top, the line that sets bbqs.ans_%s takes one of: ', _key)
          || _options)
$fn$;

-- The answer was 'no' (or 'keep'): say so once, write nothing.
CREATE OR REPLACE FUNCTION pg_temp.kg_declined(_item text, _target text, _key text)
RETURNS void LANGUAGE sql AS
$fn$
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _target, 'noop', format('answered %L (bbqs.ans_%s): nothing written, the node stays as it is', pg_temp.kg_ans(_key), _key))
$fn$;

-- Link one person (investigators.id) to one organization (organizations.id; when _org_name is
-- given it must still be that organization's name). The organization must have a node. Keyed
-- (investigator_id, organization_id), so ON CONFLICT DO NOTHING is the house pattern.
CREATE OR REPLACE FUNCTION pg_temp.kg_person_org(_item text, _inv uuid, _org uuid, _org_name text, _evidence text)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _name  text;
  _oname text;
  _n     int;
BEGIN
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');
  SELECT i.name INTO _name FROM public.investigators i WHERE i.id = _inv;
  IF NOT FOUND THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _inv::text, 'skipped', 'no investigators row with that id');
    RETURN;
  END IF;
  SELECT o.name INTO _oname
    FROM public.organizations o
    JOIN public.resources r ON r.id = o.resource_id AND r.resource_type::text = 'organization'
   WHERE o.id = _org;
  IF NOT FOUND THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _name, 'skipped',
            format('no organization %s that has a node (the value is organizations.id, not the node id): SELECT id, name FROM public.organizations WHERE resource_id IS NOT NULL ORDER BY name;', _org));
    RETURN;
  END IF;
  IF _org_name IS NOT NULL AND pg_temp.kg_norm(_oname) <> pg_temp.kg_norm(_org_name) THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _name || ' -> ' || _org_name, 'skipped', format('organization %s is now named %L; a curator decides', _org, _oname));
    RETURN;
  END IF;
  INSERT INTO public.investigator_organizations (investigator_id, organization_id)
  VALUES (_inv, _org)
  ON CONFLICT DO NOTHING;
  GET DIAGNOSTICS _n = ROW_COUNT;
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _name || ' -> ' || _oname, CASE WHEN _n = 1 THEN 'done' ELSE 'noop' END,
          CASE WHEN _n = 1 THEN 'linked; evidence: ' || _evidence ELSE 'link already present' END);
EXCEPTION WHEN OTHERS THEN
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, coalesce(_name, _inv::text), 'error', SQLSTATE || ': ' || SQLERRM);
END
$fn$;

-- Remove one catalog entry (a resources row that is not what it was filed as, or whose source is
-- gone). Never a linked node: a curated link, an organization or any other row that points at it
-- stops the removal. Member comments are someone's words: with any attached, the removal waits for
-- the explicit '..._and_drop_comments' answer, and each comment is then printed into this report
-- before it goes with the entry. The search-index copy is deleted first, as 20261106130000 does.
-- A reply under one of its comments (at any depth: a reply to a reply) goes with them, through
-- entity_comments_parent_id_fkey ON DELETE CASCADE, wherever it is filed. One filed on another
-- entry is not this entry's to remove, so it stops the removal, unless that other entry is retired
-- with its comments in this same run (_together, from kg_retire_together): then it goes either
-- way, and it is printed here, with the comment it replies to.

-- What kg_retire checks first, as the reason it would give; NULL when the entry may go.
CREATE OR REPLACE FUNCTION pg_temp.kg_retire_check(_rid uuid, _label text, _type text) RETURNS text
LANGUAGE plpgsql AS
$fn$
DECLARE
  _r    public.resources%ROWTYPE;
  _refs text;
BEGIN
  SELECT * INTO _r FROM public.resources WHERE id = _rid;
  IF NOT FOUND THEN
    RETURN 'already gone';
  END IF;
  IF _r.resource_type::text <> _type OR pg_temp.kg_norm(_r.name) <> pg_temp.kg_norm(_label) THEN
    RETURN format('spine row %s was retyped or renamed (now %s %L); a curator decides', _rid, _r.resource_type, _r.name);
  END IF;
  IF _r.organization_id IS NOT NULL
     OR (to_regclass('public.resource_links') IS NOT NULL
         AND EXISTS (SELECT 1 FROM public.resource_links l WHERE _rid IN (l.subject_id, l.object_id))) THEN
    RETURN 'it is linked now (an organization or a curated link); not removing a linked node';
  END IF;
  _refs := pg_temp.kg_fk_refs('public.resources'::regclass, _rid,
             ARRAY['public.knowledge_embeddings.resource_id', 'public.entity_comments.resource_id',
                   'public.resource_links.subject_id', 'public.resource_links.object_id']);
  IF _refs <> '' THEN
    RETURN format('still referenced (%s); not deleting it', _refs);
  END IF;
  RETURN NULL;
END
$fn$;

-- Every comment under one of this entry's comments (a reply, a reply to that, and so on), wherever
-- it is filed: what ON DELETE CASCADE takes with them. None where entity_comments has no parent_id
-- (a migration not applied here yet), and then there is nothing to cascade either.
CREATE OR REPLACE FUNCTION pg_temp.kg_comment_descendants(_rid uuid)
RETURNS TABLE (comment_id uuid, on_entry uuid, created date, content text)
LANGUAGE plpgsql AS
$fn$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = 'public' AND table_name = 'entity_comments' AND column_name = 'parent_id') THEN
    RETURN;
  END IF;
  RETURN QUERY EXECUTE $q$
    WITH RECURSIVE d AS (
      SELECT x.id, x.resource_id, x.created_at, x.content
        FROM public.entity_comments x
       WHERE x.parent_id IN (SELECT ec.id FROM public.entity_comments ec WHERE ec.resource_id = $1)
      UNION
      SELECT x.id, x.resource_id, x.created_at, x.content
        FROM public.entity_comments x JOIN d ON x.parent_id = d.id
    )
    SELECT d.id::uuid, d.resource_id::uuid, d.created_at::date, d.content::text FROM d$q$
  USING _rid;
END
$fn$;

-- The catalog entries this run retires WITH their comments: answered with the '..._and_drop_comments'
-- form, the row still where its block expects it, and kg_retire_check passed. An entry stays in the
-- set only while every comment under its own is filed on itself or on another entry of the set,
-- checked again until nothing changes. So the set does not depend on which block runs first, and a
-- second run, with these entries gone, finds the same and nothing left to do.
CREATE OR REPLACE FUNCTION pg_temp.kg_retire_together() RETURNS uuid[]
LANGUAGE plpgsql AS
$fn$
DECLARE
  _set  uuid[] := '{}';
  _prev uuid[];
BEGIN
  IF pg_temp.kg_ans('dlc_organization') = 'remove_and_drop_comments'
     AND EXISTS (SELECT 1 FROM public.resources r WHERE r.id = '0a91143c-35e4-4cf1-a1d5-301b6a8651ae'
                    AND coalesce(r.external_url, '') ILIKE '%huggingface.co/DeepLabCut%')
     AND pg_temp.kg_retire_check('0a91143c-35e4-4cf1-a1d5-301b6a8651ae', 'DLC Organization', 'ml_model') IS NULL THEN
    _set := _set || '0a91143c-35e4-4cf1-a1d5-301b6a8651ae'::uuid;
  END IF;
  IF pg_temp.kg_ans('animal_pose_leaderboard') = 'retire_and_drop_comments'
     AND EXISTS (SELECT 1 FROM public.resources r WHERE r.id = '83f2b36c-b0c8-4d4e-a1aa-08639a4068ae'
                    AND coalesce(r.external_url, '') ILIKE '%paperswithcode.com%')
     AND pg_temp.kg_retire_check('83f2b36c-b0c8-4d4e-a1aa-08639a4068ae', 'Animal Pose Leaderboard', 'benchmark') IS NULL THEN
    _set := _set || '83f2b36c-b0c8-4d4e-a1aa-08639a4068ae'::uuid;
  END IF;
  LOOP
    _prev := _set;
    SELECT coalesce(array_agg(e), '{}') INTO _set
      FROM unnest(_prev) AS e
     WHERE NOT EXISTS (SELECT 1 FROM pg_temp.kg_comment_descendants(e) d
                        WHERE d.on_entry IS DISTINCT FROM e
                          AND NOT coalesce(d.on_entry = ANY (_prev), false));
    EXIT WHEN cardinality(_set) = cardinality(_prev);
  END LOOP;
  RETURN _set;
END
$fn$;

CREATE OR REPLACE FUNCTION pg_temp.kg_retire(
  _item text, _rid uuid, _label text, _type text, _drop_comments boolean, _key text, _why text, _followup text,
  _together uuid[])
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _r    public.resources%ROWTYPE;
  _no   text;
  _nc   int;
  _nx   int;
  _ncas int := 0;
  _ke   int := 0;
  _txt  text;
  _othr text;
  c     record;
BEGIN
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');
  SELECT * INTO _r FROM public.resources WHERE id = _rid FOR UPDATE;
  IF NOT FOUND THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, _label, 'noop', 'already gone');
    RETURN;
  END IF;
  _no := pg_temp.kg_retire_check(_rid, _label, _type);
  IF _no IS NOT NULL THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, _label, 'skipped', _no);
    RETURN;
  END IF;
  -- A comment under this entry's comments, filed on another entry that stays, would go with them.
  SELECT count(*), string_agg(DISTINCT coalesce(pg_temp.kg_name(d.on_entry), d.on_entry::text, 'no entry'), ', ')
    INTO _nx, _othr
    FROM pg_temp.kg_comment_descendants(_rid) d
   WHERE d.on_entry IS DISTINCT FROM _rid
     AND NOT coalesce(d.on_entry = ANY (_together), false);
  IF _nx > 0 THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _label, 'skipped',
            format('%s comment(s) filed on another entry (%s) are replies under this entry''s comments, directly or through other replies, and removing the entry would remove them too; not removing it, a curator decides', _nx, _othr));
    RETURN;
  END IF;

  SELECT count(*),
         string_agg(format('[%s] %s', ec.created_at::date, left(regexp_replace(ec.content, '\s+', ' ', 'g'), 300)), ' || ' ORDER BY ec.created_at)
    INTO _nc, _txt
    FROM public.entity_comments ec WHERE ec.resource_id = _rid;
  IF _nc > 0 AND NOT _drop_comments THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _label, 'question',
            format('%s member comment(s) are attached to this entry: %s. Removing the entry removes them too. To go ahead, change the answer bbqs.ans_%s to its ''..._and_drop_comments'' form; to keep the entry, answer ''keep''.',
                   _nc, _txt, _key));
    RETURN;
  END IF;
  IF _nc > 0 THEN
    FOR c IN SELECT ec.id, ec.created_at, ec.content FROM public.entity_comments ec WHERE ec.resource_id = _rid ORDER BY ec.created_at LOOP
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _label, 'report',
              format('comment %s of %s, removed with the entry. Its text, also kept as old_data in data_audit_log by the audit trigger: %s', c.id, c.created_at::date, c.content));
    END LOOP;
    -- Replies under them filed on an entry this run retires too: they go now, with what they answer.
    FOR c IN SELECT d.comment_id, d.on_entry, d.created, d.content FROM pg_temp.kg_comment_descendants(_rid) d
              WHERE d.on_entry IS DISTINCT FROM _rid ORDER BY d.created, d.comment_id LOOP
      _ncas := _ncas + 1;
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _label, 'report',
              format('comment %s of %s, filed on %s, which this run retires too: removed now, with the comment it replies to. Its text, also kept as old_data in data_audit_log by the audit trigger: %s',
                     c.comment_id, c.created, coalesce(pg_temp.kg_name(c.on_entry), c.on_entry::text), c.content));
    END LOOP;
    DELETE FROM public.entity_comments WHERE resource_id = _rid;
  END IF;
  DELETE FROM public.knowledge_embeddings WHERE resource_id = _rid OR source_id = _rid::text;
  GET DIAGNOSTICS _ke = ROW_COUNT;
  DELETE FROM public.resources WHERE id = _rid;
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _label, 'done',
          format('%s; resources row %s deleted, %s search-index row(s) and %s comment(s) removed%s. %s', _why, _rid, _ke, _nc,
                 CASE WHEN _ncas > 0 THEN format(' (and %s reply(ies) under them, filed on an entry this run retires too)', _ncas) ELSE '' END,
                 _followup));
EXCEPTION WHEN OTHERS THEN
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, _label, 'error', SQLSTATE || ': ' || SQLERRM);
END
$fn$;

-- The current name of a spine row (NULL when it is gone): lets a block name a node without the
-- file repeating a person's name or a title that carries non-ASCII characters.
CREATE OR REPLACE FUNCTION pg_temp.kg_name(_rid uuid) RETURNS text
LANGUAGE sql STABLE AS
$fn$ SELECT r.name FROM public.resources r WHERE r.id = _rid $fn$;

-- What already links one spine row, in words; NULL while nothing does (no organization, no curated
-- link, no project that uses or develops it). A block asks its question only while this is NULL.
CREATE OR REPLACE FUNCTION pg_temp.kg_node_state(_rid uuid) RETURNS text
LANGUAGE plpgsql STABLE AS
$fn$
DECLARE
  _org text;
  _n   int;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.resources r WHERE r.id = _rid) THEN
    RETURN 'the entry is gone (removed, hidden or merged)';
  END IF;
  SELECT o.name INTO _org
    FROM public.resources r JOIN public.organizations o ON o.id = r.organization_id
   WHERE r.id = _rid;
  IF _org IS NOT NULL THEN RETURN 'it is part of ' || _org; END IF;
  SELECT count(*) INTO _n FROM public.resource_links l WHERE _rid IN (l.subject_id, l.object_id);
  IF _n > 0 THEN RETURN format('%s curated link(s) name it', _n); END IF;
  SELECT count(*) INTO _n
    FROM public.software_tools st JOIN public.project_software_tools pst ON pst.software_tool_id = st.id
   WHERE st.resource_id = _rid;
  IF _n > 0 THEN RETURN format('%s project(s) use or develop it', _n); END IF;
  RETURN NULL;
END
$fn$;

-- The same for one EMBER dandiset: NULL while it is a visible node with no project, no
-- organization and no curated link.
CREATE OR REPLACE FUNCTION pg_temp.kg_ds_state(_dandiset_id text) RETURNS text
LANGUAGE plpgsql STABLE AS
$fn$
DECLARE
  _d     record;
  _links text;
BEGIN
  SELECT d.id, d.resource_id, coalesce(d.hidden, false) AS hidden INTO _d
    FROM public.dandisets d WHERE d.instance = 'ember' AND d.dandiset_id = _dandiset_id;
  IF NOT FOUND THEN RETURN 'it is no longer in the ember mirror (public.dandisets)'; END IF;
  IF _d.resource_id IS NULL THEN
    RETURN CASE WHEN _d.hidden THEN 'it is hidden and has no node' ELSE 'it has no node' END;
  END IF;
  SELECT string_agg(g.grant_number || ' (' || gd.match_source || ')', ', ' ORDER BY g.grant_number) INTO _links
    FROM public.grant_dandisets gd JOIN public.grants g ON g.id = gd.grant_id
   WHERE gd.dandiset_id = _d.id;
  IF _links IS NOT NULL THEN RETURN 'it is linked to ' || _links; END IF;
  RETURN pg_temp.kg_node_state(_d.resource_id);
END
$fn$;

-- When the nightly sync last read one dandiset, next to its newest read of any: the sync upserts
-- every dandiset EMBER lists, so a row far behind the newest is one EMBER no longer lists (or
-- whose record no longer loads).
CREATE OR REPLACE FUNCTION pg_temp.kg_ds_seen(_dandiset_id text) RETURNS text
LANGUAGE sql STABLE AS
$fn$
  SELECT format('the nightly sync last read it on %s; its newest read of any dandiset is %s',
                coalesce((SELECT d.last_synced_at::date::text FROM public.dandisets d
                           WHERE d.instance = 'ember' AND d.dandiset_id = _dandiset_id), '(not in the mirror)'),
                coalesce((SELECT max(d.last_synced_at)::date::text FROM public.dandisets d WHERE d.instance = 'ember'), '(none)'))
$fn$;

-- Hide one dandiset because EMBER no longer publishes it. A curator's answer says so, and the
-- mirror must agree (Principle III): a row the sync read within three days of its newest read is
-- still listed on EMBER, and is not hidden as gone.
CREATE OR REPLACE FUNCTION pg_temp.kg_ds_hide_gone(_item text, _dandiset_id text, _export_rid uuid, _name_re text)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _seen   timestamptz;
  _hidden boolean;
  _newest timestamptz;
  _name   text;
BEGIN
  SELECT d.last_synced_at, coalesce(d.hidden, false), d.name INTO _seen, _hidden, _name
    FROM public.dandisets d WHERE d.instance = 'ember' AND d.dandiset_id = _dandiset_id;
  SELECT max(d.last_synced_at) INTO _newest FROM public.dandisets d WHERE d.instance = 'ember';
  IF _seen IS NOT NULL AND NOT _hidden AND _seen >= _newest - interval '3 days' THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, _dandiset_id || coalesce(' ' || _name, ''), 'skipped',
            format('the nightly sync read it on %s (its newest read of any dandiset: %s), so EMBER still lists it: not hiding it as gone. To hide it for another reason, a signed-in curator uses the MCP tool set_dandiset_hidden with that reason.',
                   _seen::date, _newest::date));
    RETURN;
  END IF;
  PERFORM pg_temp.kg_ds_hide(_item, _dandiset_id, _export_rid, _name_re,
            format('no longer published on EMBER-DANDI (the nightly sync last read it on %s)',
                   coalesce(_seen::date::text, 'an unknown date')));
END
$fn$;

-- Record a dataset's DANDI contact as the agent it is attributed to (prov:wasAttributedTo), for
-- the answer "no BBQS award is known for it". Written only while the contact on the mirror row is
-- still that member's full name (the same name tokens, in either order).
CREATE OR REPLACE FUNCTION pg_temp.kg_ds_contact(_item text, _dandiset_id text, _rid uuid, _person_rid uuid)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE _ok boolean;
BEGIN
  SELECT cardinality(pg_temp.kg_ds_tokens(d.contact_name)) >= 2
         AND pg_temp.kg_ds_tokens(d.contact_name) <@ pg_temp.kg_ds_tokens(i.name)
    INTO _ok
    FROM public.dandisets d, public.investigators i
   WHERE d.instance = 'ember' AND d.dandiset_id = _dandiset_id AND d.resource_id = _rid
     AND i.resource_id = _person_rid;
  PERFORM pg_temp.kg_tools_link(
    _item, _rid, pg_temp.kg_name(_rid), 'dataset', 'was_attributed_to',
    _person_rid, pg_temp.kg_name(_person_rid), 'investigator', 'curator_fill',
    format('EMBER-DANDI %s: the contact on its DANDI record (public.dandisets.contact_name) is the full name of this consortium member; recorded as its contact only, on a curator''s answer, because no record names a BBQS award for the dataset', _dandiset_id),
    coalesce(_ok, false));
END
$fn$;

-- ================================================================================================
-- 2. THE BLOCKS, in run order. Each is a pg_temp function; section 3 runs them. A block reports
--    every decision (done / noop / skipped / question / report / error) and never writes past a
--    failed guard. Every id below was read from the live database on 2026-12-08.
-- ================================================================================================

-- ------------------------------------------------------------------------------------------------
-- [links-01] DLC Benchmarks evaluates DeepLabCut
-- The benchmark row points at benchmark.deeplabcut.org. DeepLabCut's own benchmark repository says
-- what that site is and what it scores (read 2026-12-07, github.com/DeepLabCut/benchmark@0bbf1642):
--   docs/CNAME                          "benchmark.deeplabcut.org"
--   docs/_sources/index.rst.txt:9       "This page hosts the official DeepLabCut Benchmark."
--   benchmark/baselines/deeplabcut.py:1 "Benchmark submission using multi-animal DeepLabCut"
-- and github.com/DeepLabCut/DeepLabCut@66936716 docs/benchmark.md:10 sends readers to it as "the
-- official homepage". Type rule: evaluates is benchmark -> software.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_links_01() RETURNS void LANGUAGE plpgsql AS
$do$
BEGIN
  PERFORM pg_temp.kg_tools_link(
    'curated link', '858afe90-ab36-4d22-bfde-b4d7630a72ef', 'DLC Benchmarks', 'benchmark', 'evaluates',
    '4009a1f6-c173-495b-9725-bb51571a3cdf', 'DeepLabCut', 'software', 'curator_fill',
    'benchmark.deeplabcut.org is the official DeepLabCut benchmark and its baseline submission is multi-animal DeepLabCut: github.com/DeepLabCut/benchmark@0bbf1642 docs/CNAME, docs/_sources/index.rst.txt:9 ("This page hosts the official DeepLabCut Benchmark."), benchmark/baselines/deeplabcut.py:1 ("Benchmark submission using multi-animal DeepLabCut"); github.com/DeepLabCut/DeepLabCut@66936716 docs/benchmark.md:10',
    EXISTS (SELECT 1 FROM public.resources r
             WHERE r.id = '858afe90-ab36-4d22-bfde-b4d7630a72ef' AND r.external_url ILIKE '%benchmark.deeplabcut.org%'));
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [links-02] DLC Model Zoo trained_on the two SuperAnimal training sets
-- The first pass left this open: which node holds the SuperAnimal models, DLC Model Zoo
-- (huggingface.co/mwmathis) or DLC Organization (huggingface.co/DeepLabCut)? DeepLabCut's own
-- documentation answers it (github.com/DeepLabCut/DeepLabCut@66936716, read 2026-12-07):
--   docs/ModelZoo.md:39 "superanimal_quadruped_x is trained on SuperAnimal-Quadruped-80K"
--   docs/ModelZoo.md:47 model card huggingface.co/mwmathis/DeepLabCutModelZoo-SuperAnimal-Quadruped
--   docs/ModelZoo.md:67 model card huggingface.co/mwmathis/DeepLabCutModelZoo-SuperAnimal-TopViewMouse
--   README.md:115       "These models are trained on the SuperAnimal-Quadruped dataset ... and the
--                        SuperAnimal-TopViewMouse dataset"
-- and DLClibrary's modelzoo_urls.yaml serves both sets of weights from the mwmathis account (the
-- top-view weights file is named DLC_ma_supertopview5k_resnet_50). So the models are the DLC Model
-- Zoo node. The Quadruped link is stated word for word. The TopViewMouse link is a prefilled answer:
-- no source read spells "SuperAnimal-TopViewMouse-5K" next to "trained on"; that the node's Hugging
-- Face dataset is that dataset rests on its name, its publisher account and the "5k" in the weights
-- file name. The Hugging Face cards and the Zenodo records could not be opened from the session
-- that prepared this. Type rule: trained_on is ml_model -> dataset.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_links_02() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _zoo  constant uuid := 'de29b286-d343-4108-90d9-3d11f8adc030';
  _a    text := pg_temp.kg_ans('topview_5k');
  _zoo_ok boolean;
BEGIN
  _zoo_ok := EXISTS (SELECT 1 FROM public.resources r WHERE r.id = _zoo AND r.external_url ILIKE '%huggingface.co/mwmathis%');
  PERFORM pg_temp.kg_tools_link(
    'curated link', _zoo, 'DLC Model Zoo', 'ml_model', 'trained_on',
    '7d9026cf-064c-4070-a81c-858dc1303c4a', 'SuperAnimal-Quadruped-80K', 'dataset', 'curator_fill',
    'github.com/DeepLabCut/DeepLabCut@66936716 docs/ModelZoo.md:39: "superanimal_quadruped_x is trained on SuperAnimal-Quadruped-80K"; :47 gives the model card huggingface.co/mwmathis/DeepLabCutModelZoo-SuperAnimal-Quadruped, under the account this model node points at',
    _zoo_ok AND EXISTS (SELECT 1 FROM public.resources r
                         WHERE r.id = '7d9026cf-064c-4070-a81c-858dc1303c4a' AND r.external_url ILIKE '%SuperAnimal-Quadruped-80K%'));

  IF _a = 'yes' THEN
    PERFORM pg_temp.kg_tools_link(
      'curated link', _zoo, 'DLC Model Zoo', 'ml_model', 'trained_on',
      'd49fe87c-2047-4788-8247-2130a5e0d931', 'SuperAnimal-TopViewMouse-5K', 'dataset', 'curator_fill',
      'github.com/DeepLabCut/DeepLabCut@66936716 README.md:115: the pretrained SuperAnimal-TopViewMouse models "are trained on ... the SuperAnimal-TopViewMouse dataset"; docs/ModelZoo.md:67 gives the model card huggingface.co/mwmathis/DeepLabCutModelZoo-SuperAnimal-TopViewMouse, under the account this model node points at; DLClibrary names the weights DLC_ma_supertopview5k_resnet_50. Inferred, confirmed by a curator: that this node, the DeepLabCut account''s dataset SuperAnimal-TopViewMouse-5K, is that dataset',
      _zoo_ok AND EXISTS (SELECT 1 FROM public.resources r
                           WHERE r.id = 'd49fe87c-2047-4788-8247-2130a5e0d931' AND r.external_url ILIKE '%SuperAnimal-TopViewMouse-5K%'));
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('curated link', 'DLC Model Zoo trained_on SuperAnimal-TopViewMouse-5K', 'topview_5k');
  ELSE
    PERFORM pg_temp.kg_question('curated link', 'DLC Model Zoo trained_on SuperAnimal-TopViewMouse-5K', 'topview_5k',
      'Is the dataset SuperAnimal-TopViewMouse-5K (huggingface.co/datasets/DeepLabCut) the "SuperAnimal-TopViewMouse dataset" that DeepLabCut''s README says its top-view mouse models are trained on?',
      '''yes'' | ''no''');
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [links-03] VCL Benchmark evaluates Vocalocator (prefilled answer)
-- The first pass found no column tying the two. One does: the benchmark row's own metadata.repoUrl
-- is the Vocalocator repository (github.com/neurostatslab/vocalocator), and that repository's
-- README (@9b16636b, read 2026-12-07) is titled "Vocal Call Locator", documents "performing
-- inference via a pretrained model with VCL", and scores a model on a held-out test split with
-- "python -m vocalocator.assess". The link connects Vocalocator, through the benchmark, to
-- R34DA059513 (the live link "R34DA059513 produced VCL Benchmark"). Medium confidence: the VCL
-- paper itself (PMID 39345431) could not be opened to see it name this repository as its code.
-- Type rule: evaluates is benchmark -> software.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_links_03() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE _a text := pg_temp.kg_ans('vcl_vocalocator');
BEGIN
  IF _a = 'yes' THEN
    PERFORM pg_temp.kg_tools_link(
      'curated link', '4921bfdf-7432-48ac-911d-0cb825184ef1', 'VCL Benchmark', 'benchmark', 'evaluates',
      '515ee9e5-9453-4797-8017-f55c6dd7f1f7', 'Vocalocator', 'software', 'curator_fill',
      'the VCL Benchmark row''s own metadata.repoUrl is https://github.com/neurostatslab/vocalocator, this tool; its README (@9b16636b) is titled Vocal Call Locator and documents inference via a pretrained model with VCL and scoring on a held-out test split with python -m vocalocator.assess',
      EXISTS (SELECT 1 FROM public.resources r
               WHERE r.id = '4921bfdf-7432-48ac-911d-0cb825184ef1' AND r.metadata ->> 'repoUrl' ILIKE '%neurostatslab/vocalocator%')
      AND EXISTS (SELECT 1 FROM public.resources r
                   WHERE r.id = '515ee9e5-9453-4797-8017-f55c6dd7f1f7' AND r.external_url ILIKE '%neurostatslab/vocalocator%'));
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('curated link', 'VCL Benchmark evaluates Vocalocator', 'vcl_vocalocator');
  ELSE
    PERFORM pg_temp.kg_question('curated link', 'VCL Benchmark evaluates Vocalocator', 'vcl_vocalocator',
      'Does the VCL Benchmark score Vocalocator? The benchmark row''s own repository field is the Vocalocator repository.',
      '''yes'' | ''no''');
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [orgs-01] Psych-DS is part of MASSACHUSETTS INSTITUTE OF TECHNOLOGY
-- The first pass had only a talk listing. The project's own documentation says where it lives
-- (github.com/psych-ds/psychds-docs@a8d4eb1d docs/team/index.md:3, read 2026-12-07): "Psych-DS is
-- an open-source project funded by the NIH BRAIN Initiative. It is developed and maintained by a
-- small team within the MIT Early Childhood Cognition Lab". The award on this row, RF1MH132747, is
-- the grant number the project's own site lists as its funder (psych-ds.github.io@3c3e597d
-- _data/en.yml:75-78), which ties the row to that project. Not written: was_attributed_to a person
-- (the first pass's optional tools-03); the organization link already connects the node.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_orgs_01() RETURNS void LANGUAGE plpgsql AS
$do$
BEGIN
  PERFORM pg_temp.kg_tools_set_org(
    'organization', '8e67d548-47b3-4b48-9a70-e5e22c56f062', 'Psych-DS: A FAIR data standard for behavioral datasets', 'standard',
    '7924e7d9-5b53-4525-95ef-3f5a6b9112a5', 'MASSACHUSETTS INSTITUTE OF TECHNOLOGY',
    EXISTS (SELECT 1 FROM public.resources r
             WHERE r.id = '8e67d548-47b3-4b48-9a70-e5e22c56f062' AND r.metadata -> 'award_numbers' ? 'RF1MH132747'),
    'github.com/psych-ds/psychds-docs@a8d4eb1d docs/team/index.md:3: "It is developed and maintained by a small team within the MIT Early Childhood Cognition Lab"; the award on this row, RF1MH132747, is the grant number the project''s own site lists as its funder');
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [orgs-02] BENTO is part of CALIFORNIA INSTITUTE OF TECHNOLOGY (prefilled answer)
-- The first pass listed BENTO under "no known user or maker". Its license names its owner
-- (github.com/neuroethology/bentoMAT LICENSE.txt, read 2026-12-07): "The Behavior Ensemble and
-- Neural Trajectory Observatory (BENTO) ... Copyright (c) 2019, California Institute of Technology
-- (Caltech). All rights reserved."; that repository's README says "Bento is licensed through
-- Caltech" and sends readers to the repository this row points at for its wiki and license.
-- Medium confidence, hence an answer: the README's contact address is at northwestern.edu, so the
-- present maintainer may sit at Northwestern, which is also an organization node. 'northwestern'
-- records that instead; the stated copyright holder is Caltech.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_orgs_02() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _a  text := pg_temp.kg_ans('bento_org');
  _ok boolean;
BEGIN
  _ok := EXISTS (SELECT 1 FROM public.resources r WHERE r.id = 'bb9dc9ee-cda3-4d2a-a016-1a0aa705bdec' AND r.external_url ILIKE '%/bento%');
  IF _a = 'caltech' THEN
    PERFORM pg_temp.kg_tools_set_org(
      'organization', 'bb9dc9ee-cda3-4d2a-a016-1a0aa705bdec', 'BENTO', 'software',
      '1424d10f-795c-47e5-a6d7-d6705fad611a', 'CALIFORNIA INSTITUTE OF TECHNOLOGY', _ok,
      'github.com/neuroethology/bentoMAT LICENSE.txt: "The Behavior Ensemble and Neural Trajectory Observatory (BENTO) ... Copyright (c) 2019, California Institute of Technology (Caltech). All rights reserved."; its README says Bento is licensed through Caltech and points to this row''s repository for the wiki and license');
  ELSIF _a = 'northwestern' THEN
    PERFORM pg_temp.kg_tools_set_org(
      'organization', 'bb9dc9ee-cda3-4d2a-a016-1a0aa705bdec', 'BENTO', 'software',
      'ef820011-b44d-40f5-a4ab-2069fa9805df', 'NORTHWESTERN UNIVERSITY AT CHICAGO', _ok,
      'a curator chose the maintainer''s present institution: the contact address in the README of github.com/neuroethology/bentoMAT is at northwestern.edu (the stated copyright holder is Caltech)');
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('organization', 'BENTO', 'bento_org');
  ELSE
    PERFORM pg_temp.kg_question('organization', 'BENTO', 'bento_org',
      'Which organization is BENTO part of: Caltech, its stated copyright holder, or Northwestern, where its README''s contact address is?',
      '''caltech'' | ''northwestern'' | ''no''');
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [people-01] The name-only person records: link each to the organization its own record states
-- Approving an access request with "Approve & invite" creates the person with a name and an e-mail
-- address only (src/pages/AdminAccessRequests.tsx:198-215); the institution the person stated
-- stays on the access request. A visitor reads neither, so the export cannot link these people;
-- the SQL editor can read both. Principle III: the link is taken from the system of record, never
-- guessed. A person is linked only when
--   * the record has no organization and no project role yet, and
--   * no answer is filled in for the person, and
--   * the institution on the person's own row, or else on their latest APPROVED access request
--     filed under one of the record's own addresses, is (case and spacing apart) the name of
--     exactly ONE organization that has a node.
-- A request matched by name only is never used. For the Walker record the same organization as
-- the linked "Jeffery Walker" record is taken as a sign of one person recorded twice, and is asked,
-- not written. Whatever cannot be decided is reported with what the record holds, as a question
-- whose answer is an organizations.id. An answer comes first and is read strictly: an
-- organizations.id, or 'no'; anything else is asked again. This script removes no link: an answer
-- given after a person was linked adds its organization and keeps the other (the row says so),
-- and 'no' then leaves the person as they are.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_people_01() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _item constant text := 'person -> organization';
  v      record;
  _i     public.investigators%ROWTYPE;
  _ar    record;
  _ans   text;
  _inst  text;
  _src   text;
  _assoc text;
  _have  text;
  _roles text;
  _ids   uuid[];
  _org   uuid;
  _how   constant text := 'an organizations.id (SELECT id, name FROM public.organizations WHERE resource_id IS NOT NULL AND name ILIKE ''%part of the name%'';) | ''no''';
BEGIN
  FOR v IN
    SELECT * FROM (VALUES
      ('58c31e98-4899-43df-a516-2ee6781b289e'::uuid, 'org_58c31e98', NULL::uuid),
      ('e7f5f7e5-8074-41a9-b866-bfd7112d37c2'::uuid, 'org_e7f5f7e5', NULL::uuid),
      ('2a03a500-1fba-4367-85bb-25ce04eaba0e'::uuid, 'org_2a03a500', NULL::uuid),
      ('17b63cd3-e0b6-47c0-97ca-58ef6197e8e4'::uuid, 'org_17b63cd3', NULL::uuid),
      ('e1424ffb-1cc6-4d9a-932e-464c967a68f9'::uuid, 'org_e1424ffb', '7a5a1c11-f5f8-4643-b444-71228b1f298a'::uuid)
    ) AS t(rid, ans_key, twin_rid)
  LOOP
    SELECT i.* INTO _i FROM public.investigators i WHERE i.resource_id = v.rid;
    IF NOT FOUND THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, 'node ' || v.rid, 'noop', 'no person record on this node any more (merged or deleted)');
      CONTINUE;
    END IF;
    SELECT string_agg(o.name, '; ' ORDER BY o.name) INTO _have
      FROM public.investigator_organizations io JOIN public.organizations o ON o.id = io.organization_id
     WHERE io.investigator_id = _i.id;
    SELECT string_agg(g.grant_number || ':' || gi.role, ', ' ORDER BY g.grant_number) INTO _roles
      FROM public.grant_investigators gi JOIN public.grants g ON g.id = gi.grant_id
     WHERE gi.investigator_id = _i.id;
    -- 1. A curator's answer comes first: an organizations.id (any form PostgreSQL reads as a uuid)
    --    or 'no'. Anything else is asked again, and nothing is written for it.
    _ans := pg_temp.kg_ans(v.ans_key);
    _org := NULL;
    IF _ans NOT IN ('ask', 'no') THEN
      BEGIN
        _org := _ans::uuid;
      EXCEPTION WHEN invalid_text_representation THEN
        _org := NULL;
      END;
      IF _org IS NULL THEN
        PERFORM pg_temp.kg_question(_item, _i.name, v.ans_key,
          'The answer is the organizations.id of the organization this person is at, or ''no''.', _how);
        CONTINUE;
      END IF;
    END IF;

    -- Already linked: this script removes no link. An answer naming another organization adds it
    -- (what is there stays, and the row says so); 'no' leaves the person as they are.
    IF _have IS NOT NULL OR _roles IS NOT NULL THEN
      IF _org IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.investigator_organizations io
                                           WHERE io.investigator_id = _i.id AND io.organization_id = _org) THEN
        PERFORM pg_temp.kg_person_org(_item, _i.id, _org, NULL,
          format('a curator''s answer (bbqs.ans_%s). Linked before (organization: %s; project roles: %s), which stays: this script removes no link, so a wrong one is removed by hand',
                 v.ans_key, coalesce(_have, 'none'), coalesce(_roles, 'none')));
      ELSE
        INSERT INTO kg_fix_report (item, target, outcome, detail)
        VALUES (_item, _i.name, 'noop',
                format('already linked (organization: %s; project roles: %s)%s', coalesce(_have, 'none'), coalesce(_roles, 'none'),
                       CASE WHEN _ans = 'no' THEN '; the answer ''no'' leaves it as it is (this script removes no link)'
                            WHEN _org IS NOT NULL THEN '; the answer names an organization it is already part of'
                            ELSE '' END));
      END IF;
      CONTINUE;
    END IF;
    IF _org IS NOT NULL THEN
      PERFORM pg_temp.kg_person_org(_item, _i.id, _org, NULL, format('a curator''s answer (bbqs.ans_%s)', v.ans_key));
      CONTINUE;
    ELSIF _ans = 'no' THEN
      PERFORM pg_temp.kg_declined(_item, _i.name, v.ans_key);
      CONTINUE;
    END IF;

    -- 2. What the system of record states.
    _inst  := nullif(btrim(_i.institution), '');
    _src   := 'the institution on the person''s own row';
    _assoc := NULL;
    IF _inst IS NULL THEN
      SELECT a.institution, a.association, a.created_at INTO _ar
        FROM public.access_requests a
       WHERE a.status = 'approved'
         AND lower(btrim(a.email)) IN (SELECT lower(btrim(x))
                                         FROM unnest(array_append(coalesce(_i.secondary_emails, '{}'::text[]), _i.email)) AS x
                                        WHERE x IS NOT NULL AND btrim(x) <> '')
       ORDER BY a.created_at DESC
       LIMIT 1;
      IF FOUND THEN
        _inst  := nullif(btrim(_ar.institution), '');
        _assoc := nullif(btrim(_ar.association), '');
        _src   := format('the approved access request of %s, filed under the record''s own address', _ar.created_at::date);
      END IF;
    END IF;
    IF _inst IS NULL THEN
      PERFORM pg_temp.kg_question(_item, _i.name, v.ans_key,
        'This record holds a name only: no institution on its own row, and no approved access request under its address states one. Which organization is this person at (ask them, or whoever approved the request)?',
        _how);
      CONTINUE;
    END IF;

    SELECT array_agg(o.id) INTO _ids
      FROM public.organizations o
      JOIN public.resources r ON r.id = o.resource_id AND r.resource_type::text = 'organization'
     WHERE pg_temp.kg_norm(o.name) = pg_temp.kg_norm(_inst);
    IF coalesce(cardinality(_ids), 0) <> 1 THEN
      PERFORM pg_temp.kg_question(_item, _i.name, v.ans_key,
        format('The record states an institution, %L (%s%s), which is not (case and spacing apart) the name of exactly one organization node. Which organization node is it?',
               _inst, _src, coalesce('; association stated there: ' || quote_literal(_assoc), '')),
        _how);
      CONTINUE;
    END IF;
    IF v.twin_rid IS NOT NULL AND EXISTS (
         SELECT 1 FROM public.investigator_organizations io
           JOIN public.investigators t ON t.id = io.investigator_id
          WHERE t.resource_id = v.twin_rid AND io.organization_id = _ids[1]) THEN
      PERFORM pg_temp.kg_question(_item, _i.name, v.ans_key,
        format('The record states the same organization (%L, %s) as the linked record on node %s: probably one person recorded twice. If so, merge them with the optional block people-10-merge of 20261116150000 instead of linking. If they are two people, answer with that organization''s organizations.id (%s).',
               _inst, _src, v.twin_rid, _ids[1]),
        _how);
      CONTINUE;
    END IF;
    PERFORM pg_temp.kg_person_org(_item, _i.id, _ids[1], NULL,
      format('%s: %L, the name of exactly one organization node (case and spacing apart)%s', _src, _inst,
             coalesce('; association stated there: ' || quote_literal(_assoc), '')));
  END LOOP;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [people-02] Jongwoon Kim: NYU Langone, Columbia, or both
-- The first pass held him back on purpose (its optional people-09): his sources disagree about
-- where he is today. His form answer names both ("NYU, Columbia University"), his primary address
-- is an NYU Langone one, and the 2026-09-08 seating plan seats him at Columbia. Both organization
-- nodes exist; only a person can say which holds today.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_people_02() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _item constant text := 'person -> organization';
  _a    text := pg_temp.kg_ans('kim_org');
  _inv  uuid;
  _name text;
BEGIN
  SELECT i.id, i.name INTO _inv, _name FROM public.investigators i
   WHERE i.resource_id = 'e055175b-7bfb-471e-8e80-d8697b484b9d';
  IF NOT FOUND THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, 'node e055175b-7bfb-471e-8e80-d8697b484b9d', 'noop', 'no person record on this node any more');
    RETURN;
  END IF;
  IF _a IN ('nyu', 'both') THEN
    PERFORM pg_temp.kg_person_org(_item, _inv, '89d5fdad-c675-4cb3-ab9c-ba5e10d196a0', 'NEW YORK UNIVERSITY SCHOOL OF MEDICINE',
      'a curator''s answer (bbqs.ans_kim_org); his form answer reads "NYU, Columbia University" and his primary address is an NYU Langone one');
  END IF;
  IF _a IN ('columbia', 'both') THEN
    PERFORM pg_temp.kg_person_org(_item, _inv, 'fc77d584-013d-4364-ad5a-be814903822b', 'COLUMBIA UNIVERSITY HEALTH SCIENCES',
      'a curator''s answer (bbqs.ans_kim_org); his form answer reads "NYU, Columbia University" and the 2026-09-08 seating plan seats him at Columbia');
  END IF;
  IF _a = 'no' THEN
    PERFORM pg_temp.kg_declined(_item, _name, 'kim_org');
  ELSIF _a NOT IN ('nyu', 'columbia', 'both') THEN
    IF EXISTS (SELECT 1 FROM public.investigator_organizations io WHERE io.investigator_id = _inv) THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, _name, 'noop', 'already has an organization');
    ELSE
      PERFORM pg_temp.kg_question(_item, _name, 'kim_org',
        'Is he at NYU Langone (NEW YORK UNIVERSITY SCHOOL OF MEDICINE), at Columbia (COLUMBIA UNIVERSITY HEALTH SCIENCES), or both today? His form answer names both.',
        '''nyu'' | ''columbia'' | ''both'' | ''no''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [people-03] The two duplicate pairs: what blocks each merge (read-only)
-- "Niegil Francis Muttath Joseph" (83e96042) is a second record of "Niegil Francis" (af80d437), and
-- "Jeffrey Walker" (e1424ffb) may be a second record of "Jeffery Walker" (7a5a1c11, Yale). A
-- duplicate is merged, never linked: linking it would leave two nodes for one person. The merge
-- blocks exist in 20261116150000 (people-03, which skipped on 2026-11-17, and the optional
-- people-10-merge). This block reads what those blocks' guards read and says which one stops the
-- merge, so a person can clear it. It writes nothing and prints no address.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_people_03() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _item constant text := 'duplicate person record';
  v     record;
  _d    public.investigators%ROWTYPE;
  _k    public.investigators%ROWTYPE;
  _extra int;
  _conf text;
BEGIN
  FOR v IN
    SELECT * FROM (VALUES
      ('83e96042-a116-4e27-ab65-787db78d29f2'::uuid, 'af80d437-679c-42d0-aeed-fc7129b8a7b7'::uuid, 'block people-03', true),
      ('e1424ffb-1cc6-4d9a-932e-464c967a68f9'::uuid, '7a5a1c11-f5f8-4643-b444-71228b1f298a'::uuid, 'the optional block people-10-merge', false)
    ) AS t(dup, keep, merge_block, certain)
  LOOP
    SELECT i.* INTO _d FROM public.investigators i WHERE i.resource_id = v.dup;
    IF NOT FOUND THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, 'node ' || v.dup, 'noop', 'no person record on this node any more (merged or deleted)');
      CONTINUE;
    END IF;
    SELECT i.* INTO _k FROM public.investigators i WHERE i.resource_id = v.keep;
    IF NOT FOUND THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (_item, _d.name, 'report', format('the record it would merge into (node %s) is gone; a curator decides', v.keep));
      CONTINUE;
    END IF;
    SELECT count(*) INTO _extra
      FROM unnest(array_append(coalesce(_d.secondary_emails, '{}'::text[]), _d.email)) AS x
     WHERE x IS NOT NULL AND btrim(x) <> ''
       AND lower(btrim(x)) NOT IN (SELECT lower(btrim(y))
                                     FROM unnest(array_append(coalesce(_k.secondary_emails, '{}'::text[]), _k.email)) AS y
                                    WHERE y IS NOT NULL);
    _conf := pg_temp.kg_merge_conflicts(
               to_jsonb(_k), to_jsonb(_d),
               ARRAY['institution', 'role', 'orcid', 'profile_url', 'scholar_id', 'working_groups', 'requested_working_groups',
                     'research_areas', 'skills', 'onboarding_checklist', 'onboarding_completed_at', 'pending_role', 'reporter_profile_id'],
               ARRAY['institution', 'role']);
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, format('%s -> %s', _d.name, _k.name), 'report',
            format('%s The record to remove: sign-in %s, %s address(es) the kept record does not hold, values the kept record lacks: %s. The kept record: sign-in %s. %s',
                   CASE WHEN v.certain THEN 'One person, two records.'
                        ELSE 'Possibly one person, two records: first decide whether they are the same person (the people-01 row for this record shows the institution it states).' END,
                   CASE WHEN _d.user_id IS NOT NULL THEN 'YES' ELSE 'no' END, _extra, coalesce(_conf, 'none'),
                   CASE WHEN _k.user_id IS NOT NULL THEN 'yes' ELSE 'no' END,
                   CASE WHEN _d.user_id IS NOT NULL
                        THEN 'A sign-in on the record to remove needs a developer first: which record keeps the sign-in is not a SQL-editor decision.'
                        WHEN _extra > 0 OR _conf IS NOT NULL
                        THEN format('To merge: confirm the extra address(es) and value(s) are this person''s, then run %s of 20261116150000 (dry run first; its own report row names the guard and the line to edit).', v.merge_block)
                        ELSE format('Nothing a visitor cannot see blocks the merge: run 20261116150000 as shipped (a dry run) and read the row of %s; then apply it.', v.merge_block) END));
  END LOOP;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [datasets-01] EMBER 000474 "BBQS Snippets": gone, or still there
-- Its DANDI record names no award and no grant_dandisets row names it. The first pass linked EMBER
-- collections to R24MH136632 only where the record's contact was on that grant's roster; this
-- contact is a consortium member with no project role, so nothing was written. New since then: the
-- nightly sync has not read this dandiset since 2026-08-23, although it reads every dandiset EMBER
-- lists and read the others on 2026-12-07. So the page is probably gone; EMBER could not be opened
-- from the session that prepared this script, so a person looks.
--   gone        hide it (the same writes as set_dandiset_hidden; refused while the sync still reads it)
--   consortium  it still opens: make it part of the BBQS Consortium, which its own description
--               names ("A collection of video snippets from across the BBQS.")
--   ember       it still opens and the EMBER team confirms it is its own collection: the
--               consortium link, and also the project link to R24MH136632
CREATE OR REPLACE FUNCTION pg_temp.kg_b_datasets_01() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _rid constant uuid := '1cabb668-d89d-4bbb-a9c2-ea79f7a93708';
  _a   text := pg_temp.kg_ans('ember_000474');
  _st  text;
BEGIN
  IF _a = 'gone' THEN
    PERFORM pg_temp.kg_ds_hide_gone('hide (gone from EMBER-DANDI)', '000474', _rid, 'snippets');
  ELSIF _a IN ('consortium', 'ember') THEN
    PERFORM pg_temp.kg_tools_set_org(
      'organization', _rid, 'BBQS Snippets', 'dataset',
      '766331fd-daea-4a31-86c4-589737e533ea', 'BBQS Consortium',
      EXISTS (SELECT 1 FROM public.resources r WHERE r.id = _rid AND r.description ILIKE '%from across the BBQS%'),
      'its own description on EMBER-DANDI: "A collection of video snippets from across the BBQS." (public.resources.description of this node); a curator confirmed that the page still opens (bbqs.ans_ember_000474)');
    IF _a = 'ember' THEN
      PERFORM pg_temp.kg_ds_link('project link (curator)', '000474', _rid, 'snippets', 'R24MH136632', 'curator',
        'A curator confirmed with the EMBER team that this is EMBER''s own collection (bbqs.ans_ember_000474 = ember).');
    END IF;
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('EMBER 000474', 'BBQS Snippets', 'ember_000474');
  ELSE
    _st := pg_temp.kg_ds_state('000474');
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES ('EMBER 000474', 'BBQS Snippets', 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('EMBER 000474', 'BBQS Snippets', 'ember_000474',
        format('Does dandi.emberarchive.org/dandiset/000474 still open? In the mirror, %s. Its record names no award, and its contact is a consortium member with no project role.',
               pg_temp.kg_ds_seen('000474')),
        '''gone'' (hide it) | ''consortium'' (it opens: make it part of the BBQS Consortium, which its own description names) | ''ember'' (it opens and the EMBER team confirms it is its own collection: also link it to R24MH136632) | ''no''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [datasets-02] EMBER 000469, 000470, 000471 (the Pozu collections): gone, or EMBER's own
-- Same shape as 000474: no award, a contact with no project role, and the nightly sync has not
-- read any of the three since 2026-11-12. One look at EMBER answers all three.
--   gone   hide each (refused for one the sync still reads)
--   ember  they still open and the EMBER team confirms they are its own: link each to R24MH136632
CREATE OR REPLACE FUNCTION pg_temp.kg_b_datasets_02() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _a    text := pg_temp.kg_ans('ember_pozu');
  v     record;
  _st   text;
  _open text[] := '{}';
BEGIN
  FOR v IN
    SELECT * FROM (VALUES
      ('000469', 'b5f65a35-ad99-4779-ab8c-2f211803ca2e'::uuid, 'bounding box'),
      ('000470', '0c4561e1-221b-4444-ac15-6c2220beb292'::uuid, 'labels'),
      ('000471', '1e988b46-bfe4-4e41-843e-b6b0ae88efcb'::uuid, 'transcoding')
    ) AS t(did, rid, name_re)
  LOOP
    IF _a = 'gone' THEN
      PERFORM pg_temp.kg_ds_hide_gone('hide (gone from EMBER-DANDI)', v.did, v.rid, v.name_re);
    ELSIF _a = 'ember' THEN
      PERFORM pg_temp.kg_ds_link('project link (curator)', v.did, v.rid, v.name_re, 'R24MH136632', 'curator',
        'A curator confirmed with the EMBER team that this is EMBER''s own Pozu collection (bbqs.ans_ember_pozu = ember).');
    ELSIF _a = 'no' THEN
      PERFORM pg_temp.kg_declined('EMBER ' || v.did, coalesce(pg_temp.kg_name(v.rid), v.did), 'ember_pozu');
    ELSE
      _st := pg_temp.kg_ds_state(v.did);
      IF _st IS NOT NULL THEN
        INSERT INTO kg_fix_report (item, target, outcome, detail)
        VALUES ('EMBER ' || v.did, coalesce(pg_temp.kg_name(v.rid), v.did), 'noop', 'nothing to ask: ' || _st);
      ELSE
        _open := _open || v.did;
      END IF;
    END IF;
  END LOOP;
  IF cardinality(_open) > 0 THEN
    PERFORM pg_temp.kg_question('EMBER Pozu collections', array_to_string(_open, ', '), 'ember_pozu',
      format('Do these still open on dandi.emberarchive.org, and if so does the EMBER team confirm them as its own Pozu collections? For %s, %s. None names an award; their contact is a consortium member with no project role.',
             _open[1], pg_temp.kg_ds_seen(_open[1])),
      '''gone'' (hide them) | ''ember'' (they open and EMBER confirms them: link each to R24MH136632) | ''no''');
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [datasets-03] EMBER 000265 and 000398 (public SLEAP sample data re-hosted on EMBER-DANDI)
-- The first pass asked this (its optional datasets-O2a) and nobody answered. Both still exist on
-- EMBER (the sync read them on 2026-12-07); neither names an award; their contact is not a member.
--   ember  they are EMBER storage demos: link each to R24MH136632
--   hide   they are copies of public sample data: hide each
-- With 'no', 000265 still gets a species link at the next export (its record names Mus musculus).
CREATE OR REPLACE FUNCTION pg_temp.kg_b_datasets_03() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _a    text := pg_temp.kg_ans('sleap_rehosts');
  v     record;
  _st   text;
  _open text[] := '{}';
BEGIN
  FOR v IN
    SELECT * FROM (VALUES
      ('000265', '41b331ec-b7ab-400f-9899-6c314e9eea6e'::uuid),
      ('000398', '9cac1ce6-16e0-400b-adda-ad5d2a8597a9'::uuid)
    ) AS t(did, rid)
  LOOP
    IF _a = 'ember' THEN
      PERFORM pg_temp.kg_ds_link('project link (curator)', v.did, v.rid, 'sleap', 'R24MH136632', 'curator',
        'A curator confirmed that this re-host of public SLEAP sample data is an EMBER storage demo (bbqs.ans_sleap_rehosts = ember).');
    ELSIF _a = 'hide' THEN
      PERFORM pg_temp.kg_ds_hide('hide (copy of public sample data)', v.did, v.rid, 'sleap',
        'copy of public SLEAP example data (sleap.ai)');
    ELSIF _a = 'no' THEN
      PERFORM pg_temp.kg_declined('EMBER ' || v.did, coalesce(pg_temp.kg_name(v.rid), v.did), 'sleap_rehosts');
    ELSE
      _st := pg_temp.kg_ds_state(v.did);
      IF _st IS NOT NULL THEN
        INSERT INTO kg_fix_report (item, target, outcome, detail)
        VALUES ('EMBER ' || v.did, coalesce(pg_temp.kg_name(v.rid), v.did), 'noop', 'nothing to ask: ' || _st);
      ELSE
        _open := _open || v.did;
      END IF;
    END IF;
  END LOOP;
  IF cardinality(_open) > 0 THEN
    PERFORM pg_temp.kg_question('EMBER SLEAP re-hosts', array_to_string(_open, ', '), 'sleap_rehosts',
      'Are these re-hosts of public sleap.ai sample data EMBER storage demos to credit to R24MH136632, or copies to hide? Their records name no award and their contact is not a member.',
      '''ember'' (link each to R24MH136632) | ''hide'' | ''no''');
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [datasets-04] EMBER 000534 (respiratory dynamics, resident-intruder): which project, if any
-- No award on its DANDI record. Its contact is a consortium member at the University of Florida
-- with no project role on record; R34DA059718's three RePORTER PIs are all at the University of
-- Florida, and issue #444 suggested R34DA059718 and R34DA059723 by topic. An affiliation and a
-- topic are not a record that the grant produced the data, so a person says. It holds 0 files.
--   r34da059718 | r34da059723  link it to that project (grant_dandisets, match_source curator)
--   contact                    no award known: record only that its DANDI contact is this member
CREATE OR REPLACE FUNCTION pg_temp.kg_b_datasets_04() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _rid constant uuid := '93329bb6-37be-42e7-ab57-1fd03dde223b';
  _a   text := pg_temp.kg_ans('ember_000534');
  _lbl text := coalesce(pg_temp.kg_name('93329bb6-37be-42e7-ab57-1fd03dde223b'), '000534');
  _st  text;
BEGIN
  IF _a IN ('r34da059718', 'r34da059723') THEN
    PERFORM pg_temp.kg_ds_link('project link (curator)', '000534', _rid, 'respiratory dynamics', upper(_a), 'curator',
      format('A curator confirmed that this dataset is a product of %s (bbqs.ans_ember_000534).', upper(_a)));
  ELSIF _a = 'contact' THEN
    PERFORM pg_temp.kg_ds_contact('contact (curator)', '000534', _rid, '8d6214d3-a2d9-40c2-8cf6-f5e0d0e6afa9');
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('EMBER 000534', _lbl, 'ember_000534');
  ELSE
    _st := pg_temp.kg_ds_state('000534');
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES ('EMBER 000534', _lbl, 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('EMBER 000534', _lbl, 'ember_000534',
        'Is 000534 a dataset of R34DA059718? Its DANDI record names no award; its contact is a consortium member at the University of Florida with no project role on record; that grant''s three RePORTER PIs are all at the University of Florida. It holds 0 files today.',
        '''r34da059718'' | ''r34da059723'' (issue #444''s other topic suggestion) | ''contact'' (no award known: record only that its DANDI contact is this member) | ''no''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [datasets-05] EMBER 000564 "Days of our Mice (DooM)": which project, if any
-- No award on its DANDI record. Its contact is a co-PI on U01DA063581's RePORTER roster, but that
-- grant's abstract is about gerbil family vocal communication, and no record says the grant made
-- this cross-laboratory mouse dataset. A roster match of the contact is not that statement.
--   u01da063581  link it to that project
--   contact      no award known: record only that its DANDI contact is this member
CREATE OR REPLACE FUNCTION pg_temp.kg_b_datasets_05() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _rid constant uuid := '2e4c95a3-a0bb-4a43-a647-7077547dedf0';
  _a   text := pg_temp.kg_ans('ember_000564');
  _lbl text := coalesce(pg_temp.kg_name('2e4c95a3-a0bb-4a43-a647-7077547dedf0'), '000564');
  _st  text;
BEGIN
  IF _a = 'u01da063581' THEN
    PERFORM pg_temp.kg_ds_link('project link (curator)', '000564', _rid, 'days of our mice', 'U01DA063581', 'curator',
      'A curator confirmed that this dataset is a product of U01DA063581 (bbqs.ans_ember_000564).');
  ELSIF _a = 'contact' THEN
    PERFORM pg_temp.kg_ds_contact('contact (curator)', '000564', _rid, '93a3260d-e267-451b-9960-06cc9ae3a40c');
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('EMBER 000564', _lbl, 'ember_000564');
  ELSE
    _st := pg_temp.kg_ds_state('000564');
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES ('EMBER 000564', _lbl, 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('EMBER 000564', _lbl, 'ember_000564',
        'Did U01DA063581 fund or produce DooM (000564)? Its DANDI record names no award; its contact is a co-PI on that grant''s roster; the grant''s abstract is about gerbil family vocal communication.',
        '''u01da063581'' | ''contact'' (no award known: record only that its DANDI contact is this member) | ''no''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [datasets-06] EMBER 000465, 000532, 000632 (one lab): which BBQS award, if any
-- One lab deposited all three (the same DANDI contact, who is not in the member list); none names
-- an award. All three stop being isolated at the next export without any write, through the
-- species on their own DANDI record. This block only adds the project, when a person names it.
-- Issue #444 suggested R34DA059509 for two of them by topic; nothing in the database supports it.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_datasets_06() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _a    text := pg_temp.kg_ans('lab_trio_award');
  _core text;
  _gn   text[];
  _bare text[];
  v     record;
  _st   text;
  _open text[] := '{}';
  _num  text;
  _lead text;
  _q    text := 'Which BBQS award, if any, produced these? One lab deposited them (the same DANDI contact, who is not in the member list) and none names an award. Issue #444 suggested R34DA059509 by topic only. Without an answer each keeps the species link the exporter writes.';
BEGIN
  IF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('EMBER lab datasets', '000465, 000532, 000632', 'lab_trio_award');
    RETURN;
  END IF;
  IF _a <> 'ask' THEN
    -- One grant number and nothing else, case and spaces apart: the core number ('R34DA059718') or
    -- the full one, with its type and support year ('1R34DA059718-01', '5R34DA059718-02A1'). Two
    -- numbers, a sentence or a 'not' ('R34DA059718-R34DA059723', 'R34DA059509 - no') name none, and
    -- nothing is written for them.
    _num := regexp_replace(_a, '\s+', '', 'g');
    IF _num ~ '^[0-9]?[a-z][a-z0-9]{2}[a-z]{2}[0-9]{6}(-[0-9]{2}([a-z][0-9]+)*)?$' THEN
      _core := pg_temp.kg_core_award(_num);
    END IF;
    IF _core IS NOT NULL THEN
      -- A grant recorded under exactly this number is the one meant; failing that, every grant with
      -- this core number is a candidate.
      SELECT array_agg(g.grant_number ORDER BY g.grant_number) FILTER (WHERE g.resource_id IS NOT NULL),
             array_agg(g.grant_number ORDER BY g.grant_number) FILTER (WHERE g.resource_id IS NULL)
        INTO _gn, _bare
        FROM public.grants g
       WHERE lower(regexp_replace(g.grant_number, '\s+', '', 'g')) = _num;
      IF coalesce(cardinality(_gn), 0) + coalesce(cardinality(_bare), 0) = 0 THEN
        SELECT array_agg(g.grant_number ORDER BY g.grant_number) FILTER (WHERE g.resource_id IS NOT NULL),
               array_agg(g.grant_number ORDER BY g.grant_number) FILTER (WHERE g.resource_id IS NULL)
          INTO _gn, _bare
          FROM public.grants g
         WHERE pg_temp.kg_core_award(g.grant_number) = _core;
      END IF;
    END IF;
    IF _core IS NULL THEN
      _q := 'The answer is one grant number and nothing else, for example ''R34DA059509''. ' || _q;
    ELSIF coalesce(cardinality(_gn), 0) = 0 AND coalesce(cardinality(_bare), 0) > 0 THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES ('EMBER lab datasets', '000465, 000532, 000632', 'skipped',
              format('the answer names grant %s, which has no project node yet (grants.resource_id is empty), so there is nothing to link the datasets to; give the grant its node, then run again', _bare[1]));
      RETURN;
    ELSIF coalesce(cardinality(_gn), 0) = 0 THEN
      _lead := format('The answer %L names no BBQS grant: none has the number %s. ', _a, upper(_core));
    ELSIF cardinality(_gn) > 1 THEN
      _lead := format('The answer %L matches more than one BBQS grant (%s); answer with the full number of one, as the grants table has it. ', _a, array_to_string(_gn, ', '));
    END IF;
  END IF;
  FOR v IN
    SELECT * FROM (VALUES
      ('000465', 'a177387c-24d4-4e12-8f7d-76994130f853'::uuid, 'naturalistic mouse behavior'),
      ('000532', '199d9cea-460f-4470-957d-c9f458c237f1'::uuid, 'semicircle foraging'),
      ('000632', '4d91ac05-5c53-49d7-93b4-64184b795b2d'::uuid, 'tracking motor representations')
    ) AS t(did, rid, name_re)
  LOOP
    IF coalesce(cardinality(_gn), 0) = 1 THEN
      PERFORM pg_temp.kg_ds_link('project link (curator)', v.did, v.rid, v.name_re, _gn[1], 'curator',
        format('A curator confirmed that this lab''s datasets are products of %s (bbqs.ans_lab_trio_award).', _gn[1]));
    ELSE
      _st := pg_temp.kg_ds_state(v.did);
      IF _st IS NOT NULL THEN
        INSERT INTO kg_fix_report (item, target, outcome, detail)
        VALUES ('EMBER ' || v.did, coalesce(pg_temp.kg_name(v.rid), v.did), 'noop', 'nothing to ask: ' || _st);
      ELSE
        _open := _open || v.did;
      END IF;
    END IF;
  END LOOP;
  IF cardinality(_open) > 0 AND _lead IS NOT NULL THEN
    PERFORM pg_temp.kg_question_as('EMBER lab datasets', array_to_string(_open, ', '), 'lab_trio_award', _lead, _q,
      'a BBQS grant number that has a project node, for example ''R34DA059509'' | ''no''');
  ELSIF cardinality(_open) > 0 THEN
    PERFORM pg_temp.kg_question('EMBER lab datasets', array_to_string(_open, ', '), 'lab_trio_award', _q,
      'a BBQS grant number that has a project node, for example ''R34DA059509'' | ''no''');
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [tools-01] senselab: part of MASSACHUSETTS INSTITUTE OF TECHNOLOGY?
-- No project, person or organization is recorded for it, and the row has no URL. Its package
-- metadata (pyproject.toml, read 2026-12-07) gives each author and maintainer an mit.edu address,
-- but no file names an institution in a sentence and its funding list names no BBQS award. An
-- e-mail domain implies an organization; it does not state one, so a person confirms.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_tools_01() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _rid constant uuid := 'c6be2ee8-73b8-412e-8331-4eac1f2937de';
  _a   text := pg_temp.kg_ans('senselab_org');
  _st  text;
BEGIN
  IF _a = 'mit' THEN
    PERFORM pg_temp.kg_tools_set_org(
      'organization', _rid, 'senselab', 'software',
      '7924e7d9-5b53-4525-95ef-3f5a6b9112a5', 'MASSACHUSETTS INSTITUTE OF TECHNOLOGY', true,
      'a curator''s answer (bbqs.ans_senselab_org = mit); the package''s pyproject.toml gives each author and maintainer an mit.edu address, and no file names an institution in a sentence');
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('organization', 'senselab', 'senselab_org');
  ELSE
    _st := pg_temp.kg_node_state(_rid);
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES ('organization', 'senselab', 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('organization', 'senselab', 'senselab_org',
        'Is the Massachusetts Institute of Technology the organization behind senselab? Its repository does not say so in a sentence; its pyproject.toml gives each author and maintainer an mit.edu address.',
        '''mit'' | ''no''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [tools-02] fastplotlib: part of NEW YORK UNIVERSITY, of DUKE UNIVERSITY, or of neither?
-- The row's own contributor list (resources.metadata.contributors) gives one contributor the
-- affiliation "NYU" and one "Duke University"; neither is a member. Its README thanks five
-- institutions and names no home. The organization column holds one value, so a person chooses,
-- or leaves it. Low confidence either way.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_tools_02() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _rid constant uuid := 'd07c77d3-110d-43dd-bfe3-51535e38ae71';
  _a   text := pg_temp.kg_ans('fastplotlib_org');
  _st  text;
BEGIN
  IF _a = 'nyu' THEN
    PERFORM pg_temp.kg_tools_set_org(
      'organization', _rid, 'fastplotlib', 'software',
      '5b794afd-cf08-4107-81c8-522a29714830', 'NEW YORK UNIVERSITY',
      EXISTS (SELECT 1 FROM public.resources r
               WHERE r.id = _rid AND (r.metadata -> 'contributors')::text ~* '"affiliation"\s*:\s*"NYU"'),
      'a curator''s answer (bbqs.ans_fastplotlib_org = nyu): the row''s own contributor list gives one contributor the affiliation NYU and one Duke University; the README names no home institution');
  ELSIF _a = 'duke' THEN
    PERFORM pg_temp.kg_tools_set_org(
      'organization', _rid, 'fastplotlib', 'software',
      '93fa0810-51f4-4e71-badf-e5e8d3e40dc3', 'DUKE UNIVERSITY',
      EXISTS (SELECT 1 FROM public.resources r
               WHERE r.id = _rid AND (r.metadata -> 'contributors')::text ~* '"affiliation"\s*:\s*"Duke University"'),
      'a curator''s answer (bbqs.ans_fastplotlib_org = duke): the row''s own contributor list gives one contributor the affiliation Duke University and one NYU; the README names no home institution');
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('organization', 'fastplotlib', 'fastplotlib_org');
  ELSE
    _st := pg_temp.kg_node_state(_rid);
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES ('organization', 'fastplotlib', 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('organization', 'fastplotlib', 'fastplotlib_org',
        'fastplotlib''s own row lists two contributors, one with the affiliation NYU and one with Duke University, and its README thanks five institutions without naming a home. Should the node be part of NEW YORK UNIVERSITY, of DUKE UNIVERSITY, or of no organization?',
        '''nyu'' | ''duke'' | ''no''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [tools-03] SimBA: part of University of Washington?
-- Its repository says SimBA is developed and maintained by one named developer, who holds the
-- copyright. A lab appears only as the hosting account and as a link label ending "Lab, UW"; "UW"
-- is never spelled out. An organization implied by an account name needs a person's yes. Low.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_tools_03() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _rid constant uuid := 'c7ddfa55-b28b-4143-a94f-ebddaf38bd77';
  _a   text := pg_temp.kg_ans('simba_org');
  _st  text;
BEGIN
  IF _a = 'uw' THEN
    PERFORM pg_temp.kg_tools_set_org(
      'organization', _rid, 'SimBA', 'software',
      'dfbfe6e3-bfae-4813-af08-0ded1cc2a3e9', 'University of Washington',
      EXISTS (SELECT 1 FROM public.resources r WHERE r.id = _rid AND r.external_url ILIKE '%sgoldenlab/simba%'),
      'a curator''s answer (bbqs.ans_simba_org = uw): the repository this row points at lists its lab with the label "Lab, UW"; the repository says SimBA is developed and maintained by one named developer, who holds the copyright');
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('organization', 'SimBA', 'simba_org');
  ELSE
    _st := pg_temp.kg_node_state(_rid);
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES ('organization', 'SimBA', 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('organization', 'SimBA', 'simba_org',
        'Is the lab the SimBA repository lists ("... Lab, UW") at the University of Washington, and should SimBA be part of that organization? The repository itself says SimBA is developed and maintained by one named developer, who holds the copyright.',
        '''uw'' | ''no''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [tools-04] Dynestyx: attributed to its member author?
-- The tool's own citation file (CITATION.cff of github.com/BasisResearch/dynestyx, read
-- 2026-12-07) lists an author with ORCID 0000-0003-2679-0138, which is the ORCID on one consortium
-- member's record: an identifier match, not a name resemblance. The institute behind the tool has
-- no organization node, so part_of_org cannot be written. Whether was_attributed_to may say who
-- made a tool is the question the first pass left open (its optional tools-03), so a person says.
-- The slot holds one agent per node.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_tools_04() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _rid constant uuid := '2759fdf8-4690-4aea-b5d6-3a44bd3270e4';
  _who constant uuid := '60b6dd1c-dbb1-46e3-9a33-abc7aca65a8a';
  _a   text := pg_temp.kg_ans('dynestyx');
  _st  text;
BEGIN
  IF _a = 'author' THEN
    PERFORM pg_temp.kg_tools_link(
      'curated link', _rid, 'Dynestyx', 'software', 'was_attributed_to',
      _who, pg_temp.kg_name(_who), 'investigator', 'curator_fill',
      'CITATION.cff of github.com/BasisResearch/dynestyx lists an author with ORCID 0000-0003-2679-0138, the ORCID on this consortium member''s record; recorded on a curator''s answer (bbqs.ans_dynestyx = author)',
      EXISTS (SELECT 1 FROM public.investigators i
               WHERE i.resource_id = _who AND pg_temp.kg_ds_orcid(i.orcid) = '0000-0003-2679-0138'));
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('curated link', 'Dynestyx', 'dynestyx');
  ELSE
    _st := pg_temp.kg_node_state(_rid);
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES ('curated link', 'Dynestyx', 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('curated link', 'Dynestyx', 'dynestyx',
        'Dynestyx is made by consortium members whose institute has no organization node. Should it be recorded as attributed to the member author whose ORCID is in its citation file? (This also decides that was_attributed_to may say who made a tool.)',
        '''author'' | ''no''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [tools-05] SSL (rodent USV detection & segmentation): did R34DA059513 make it?
-- [tools-06] Vocalocator-SSL: did R34DA059513 make it?
-- Both rows were added on 2026-11-05 with the VCL Benchmark, which R34DA059513 is recorded as
-- producing. Neither repository names a grant, a project or an institution. Vocalocator-SSL calls
-- itself "Vocal Call Locator 2.0" and sends users to the VCL Benchmark site for its datasets (so
-- yes is the likelier answer); SSL's only tie is a shared lab name in a data path. Whether the
-- award made them is a fact the project team holds. Type rule: produced is grant -> software.
CREATE OR REPLACE FUNCTION pg_temp.kg_produced_by_r34da059513(_rid uuid, _label text, _key text, _question text)
RETURNS void LANGUAGE plpgsql AS
$fn$
DECLARE
  _grant constant uuid := '492fdfe9-53d5-4926-8ef0-933e957fed18';
  _a     text := pg_temp.kg_ans(_key);
  _st    text;
BEGIN
  IF _a = 'produced' THEN
    PERFORM pg_temp.kg_tools_link(
      'curated link', _grant, pg_temp.kg_name(_grant), 'grant', 'produced',
      _rid, _label, 'software', 'curator_fill',
      format('a curator''s answer (bbqs.ans_%s = produced): the R34DA059513 team confirmed that the award made this tool; its repository names no grant', _key),
      EXISTS (SELECT 1 FROM public.grants g WHERE g.resource_id = _grant AND g.grant_number = 'R34DA059513'));
  ELSIF _a = 'no' THEN
    PERFORM pg_temp.kg_declined('curated link', _label, _key);
  ELSE
    _st := pg_temp.kg_node_state(_rid);
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES ('curated link', _label, 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('curated link', _label, _key, _question, '''produced'' | ''no''');
    END IF;
  END IF;
END
$fn$;

CREATE OR REPLACE FUNCTION pg_temp.kg_b_tools_05() RETURNS void LANGUAGE plpgsql AS
$do$
BEGIN
  PERFORM pg_temp.kg_produced_by_r34da059513(
    '8c8402e7-5b64-4903-957e-8c7f3548512d', 'SSL (rodent USV detection & segmentation)', 'ssl',
    'Was SSL built under BBQS award R34DA059513, the project already recorded as producing the VCL Benchmark? Its repository names no grant; ask the R34DA059513 team, or whoever added the three vocalization rows on 2026-11-05.');
END
$do$;

CREATE OR REPLACE FUNCTION pg_temp.kg_b_tools_06() RETURNS void LANGUAGE plpgsql AS
$do$
BEGIN
  PERFORM pg_temp.kg_produced_by_r34da059513(
    '16b2b3ec-077a-4101-9a4a-0f85f06b984e', 'Vocalocator-SSL', 'vocalocator_ssl',
    'Is Vocalocator-SSL ("Vocal Call Locator 2.0") a product of BBQS award R34DA059513, the project recorded as producing the VCL Benchmark? Its repository points to the benchmark site for its datasets and names no grant.');
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [catalog-01] DLC Organization: a hosting account filed as a model
-- The row points at huggingface.co/DeepLabCut, the account that hosts DeepLabCut's datasets, demos
-- and backbone weights; its own text reads "Centralized repository of pose estimation models and
-- demos". It is filed as an ML model, and no record links it. The SuperAnimal models are the DLC
-- Model Zoo node (block links-02); the datasets under this account are their own nodes.
--   remove  delete the entry (refused while anything links it; waits while member comments are
--           attached, see 'remove_and_drop_comments')
--   keep    it stays an unlinked catalog entry
-- After a removal a developer drops the seed entries (supabase/functions/seed-resources/index.ts:24
-- and src/data/resources.ts:171), or a re-run of the seed function re-creates the row.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_catalog_01() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _rid constant uuid := '0a91143c-35e4-4cf1-a1d5-301b6a8651ae';
  _a   text := pg_temp.kg_ans('dlc_organization');
  _st  text;
BEGIN
  IF _a IN ('remove', 'remove_and_drop_comments') THEN
    IF EXISTS (SELECT 1 FROM public.resources r WHERE r.id = _rid AND coalesce(r.external_url, '') NOT ILIKE '%huggingface.co/DeepLabCut%') THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES ('remove catalog entry', 'DLC Organization', 'skipped', 'the row no longer points at huggingface.co/DeepLabCut; a curator decides');
      RETURN;
    END IF;
    PERFORM pg_temp.kg_retire('remove catalog entry', _rid, 'DLC Organization', 'ml_model',
      _a = 'remove_and_drop_comments', 'dlc_organization',
      'removed on a curator''s answer: huggingface.co/DeepLabCut is a hosting account, not a model',
      'Follow-up for a developer: drop the seed entries (supabase/functions/seed-resources/index.ts:24 and src/data/resources.ts:171), or a re-run of seed-resources re-creates the row.',
      pg_temp.kg_retire_together());
  ELSIF _a IN ('keep', 'no') THEN
    PERFORM pg_temp.kg_declined('remove catalog entry', 'DLC Organization', 'dlc_organization');
  ELSE
    _st := pg_temp.kg_node_state(_rid);
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES ('remove catalog entry', 'DLC Organization', 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('remove catalog entry', 'DLC Organization', 'dlc_organization',
        'This entry is the Hugging Face account huggingface.co/DeepLabCut, filed as an ML model. Remove it from the catalog (the SuperAnimal models are the DLC Model Zoo node), or keep it as an unlinked entry?',
        '''remove'' | ''keep''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [catalog-02] Animal Pose Leaderboard: its link no longer shows a leaderboard
-- Seeded on 2026-02-19 as a benchmark pointing at a third-party task page on paperswithcode.com.
-- No record links it, and its own text ("Comparative ranking of pose estimation methods") names
-- nothing it ranks. A member comment on the row (2026-05-13) reports that the link now leads to an
-- unrelated page and asks whether it should be listed. The first pass left "repoint or retire"
-- open; no evaluates link can be written for a ranking that is no longer served.
--   retire  delete the entry; with a comment attached the block first shows it and waits for
--           'retire_and_drop_comments'
--   keep    it stays, for example as a placeholder for a comparison BBQS publishes itself
-- After a retirement a developer drops the seed entries (supabase/functions/seed-resources/index.ts:31
-- and src/data/resources.ts:214).
CREATE OR REPLACE FUNCTION pg_temp.kg_b_catalog_02() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _rid constant uuid := '83f2b36c-b0c8-4d4e-a1aa-08639a4068ae';
  _a   text := pg_temp.kg_ans('animal_pose_leaderboard');
  _st  text;
BEGIN
  IF _a IN ('retire', 'retire_and_drop_comments') THEN
    IF EXISTS (SELECT 1 FROM public.resources r WHERE r.id = _rid AND coalesce(r.external_url, '') NOT ILIKE '%paperswithcode.com%') THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES ('retire catalog entry', 'Animal Pose Leaderboard', 'skipped', 'the row no longer points at paperswithcode.com (it was repointed); a curator decides');
      RETURN;
    END IF;
    PERFORM pg_temp.kg_retire('retire catalog entry', _rid, 'Animal Pose Leaderboard', 'benchmark',
      _a = 'retire_and_drop_comments', 'animal_pose_leaderboard',
      'retired on a curator''s answer: the page it names no longer shows a leaderboard',
      'Follow-up for a developer: drop the seed entries (supabase/functions/seed-resources/index.ts:31 and src/data/resources.ts:214), or a re-run of seed-resources re-creates the row.',
      pg_temp.kg_retire_together());
  ELSIF _a IN ('keep', 'no') THEN
    PERFORM pg_temp.kg_declined('retire catalog entry', 'Animal Pose Leaderboard', 'animal_pose_leaderboard');
  ELSE
    _st := pg_temp.kg_node_state(_rid);
    IF _st IS NOT NULL THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES ('retire catalog entry', 'Animal Pose Leaderboard', 'noop', 'nothing to ask: ' || _st);
    ELSE
      PERFORM pg_temp.kg_question('retire catalog entry', 'Animal Pose Leaderboard', 'animal_pose_leaderboard',
        'The link behind this entry (paperswithcode.com) no longer shows a leaderboard, and a member comment on the row asks whether it should be listed at all. Retire the entry, or keep it as a placeholder for a pose-model comparison BBQS publishes itself?',
        '''retire'' | ''keep''');
    END IF;
  END IF;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [pubs-01] PMID 39500574: did R34DA059718 support it?
-- "A Multiparadigm Approach to Characterize Dominance Behaviors in CD1 and C57BL6 Male Mice"
-- (eNeuro 2024). For: public/bbqs_marr.yaml lists it under R34DA059718 from an earlier RePORTER
-- pull; its last author is that grant's contact PI; its first author is a consortium member.
-- Against: the current RePORTER pull, the system of record for this link (Principle III), does not
-- return it for any BBQS grant, and the #444 review recorded "no NIH credit". So the lab or a
-- curator says. If it is out of scope instead, it should be deleted, not linked. (The first pass's
-- optional datasets-O5, now an answer.)
CREATE OR REPLACE FUNCTION pg_temp.kg_b_pubs_01() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _item constant text := 'credit PMID 39500574 to R34DA059718';
  _a    text := pg_temp.kg_ans('pmid_39500574');
  _pub  record;
  _pid  uuid;
  _have text;
  _n    int;
BEGIN
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');
  SELECT id, resource_id, authors INTO _pub FROM public.publications WHERE pmid = '39500574';
  IF NOT FOUND THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, '39500574', 'noop', 'the publication is not in the catalog any more');
    RETURN;
  END IF;
  SELECT string_agg(p.grant_number, ', ' ORDER BY p.grant_number) INTO _have
    FROM public.project_publications pp JOIN public.projects p ON p.id = pp.project_id
   WHERE pp.publication_id = _pub.id;
  IF _have IS NOT NULL THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, '39500574', 'noop', 'already credited to ' || _have);
    RETURN;
  END IF;
  IF _a = 'no' THEN
    PERFORM pg_temp.kg_declined(_item, '39500574', 'pmid_39500574');
    RETURN;
  ELSIF _a <> 'yes' THEN
    PERFORM pg_temp.kg_question(_item, '39500574', 'pmid_39500574',
      'Did R34DA059718 support PMID 39500574 (eNeuro 2024; its last author is that grant''s contact PI)? RePORTER, the system of record, does not credit it to any BBQS grant, and the #444 review recorded "no NIH credit".',
      '''yes'' | ''no''');
    RETURN;
  END IF;

  SELECT id INTO _pid FROM public.projects WHERE grant_number = 'R34DA059718';
  IF _pid IS NULL THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, '39500574', 'skipped', 'no R34DA059718 project row');
    RETURN;
  END IF;
  IF coalesce(_pub.authors, '') !~* 'padilla[- ]?coreano' THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, '39500574', 'skipped', 'the author list no longer names the grant''s contact PI; a curator decides');
    RETURN;
  END IF;
  INSERT INTO public.project_publications (project_id, publication_id)
  SELECT _pid, _pub.id
   WHERE NOT EXISTS (SELECT 1 FROM public.project_publications WHERE project_id = _pid AND publication_id = _pub.id);
  GET DIAGNOSTICS _n = ROW_COUNT;
  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, '39500574 -> R34DA059718', CASE WHEN _n = 1 THEN 'done' ELSE 'noop' END,
          'project_publications row added on a curator''s answer (bbqs.ans_pmid_39500574 = yes). RePORTER does not credit it; the publication importer only adds links, so this row stays');
EXCEPTION WHEN OTHERS THEN
  INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, '39500574', 'error', SQLSTATE || ': ' || SQLERRM);
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [species-01] Cricket: does R34DA059512 study it?
-- The species harvester proposed Cricket for R34DA059512 from the grant abstract ("prey
-- (cricket)", candidate confidence 'strong'). On 2026-11-03 a curator confirmed the project's Mus
-- musculus and set study_species to that alone, which left the Cricket species node with no
-- project. Whether the prey counts as a studied species is a judgement, so a person says. On yes:
-- Cricket is appended to the project's study_species (with its provenance claim), and the alias
-- cricket -> Gryllidae is added so project_species does not list it as unmapped. (The first pass's
-- optional datasets-O3, now an answer.)
CREATE OR REPLACE FUNCTION pg_temp.kg_b_species_01() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  _item constant text := 'confirm Cricket for R34DA059512 (append)';
  _a    text := pg_temp.kg_ans('cricket');
  _c    record;
  _p    record;
  _new  text[];
  _na   int;
  _can  text;
BEGIN
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  PERFORM public.set_source_class('curator_fill');   -- the projects guard refuses an undeclared write over a curated value

  SELECT id, study_species INTO _p FROM public.projects WHERE grant_number = 'R34DA059512';
  IF NOT FOUND THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, 'R34DA059512', 'skipped', 'no project row');
    RETURN;
  END IF;
  IF EXISTS (SELECT 1 FROM unnest(coalesce(_p.study_species, '{}'::text[])) s WHERE lower(btrim(s)) = 'cricket') THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, 'R34DA059512', 'noop', 'already lists Cricket: ' || array_to_string(_p.study_species, ', '));
    RETURN;
  END IF;
  IF _a = 'no' THEN
    PERFORM pg_temp.kg_declined(_item, 'R34DA059512', 'cricket');
    RETURN;
  ELSIF _a <> 'yes' THEN
    PERFORM pg_temp.kg_question(_item, 'R34DA059512', 'cricket',
      format('Does R34DA059512 study the cricket (its prey) as a species? Its study_species is %s today; the harvester''s candidate comes from the grant abstract.',
             coalesce(nullif(array_to_string(_p.study_species, ', '), ''), '(empty)')),
      '''yes'' | ''no''');
    RETURN;
  END IF;

  SELECT * INTO _c FROM public.species_candidates WHERE grant_number = 'R34DA059512' AND candidate = 'Cricket';
  IF NOT FOUND THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, 'R34DA059512', 'skipped', 'no Cricket candidate row to confirm (public.species_candidates)');
    RETURN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.species
                  WHERE lower(btrim(name)) = 'cricket' OR lower(btrim(common_name)) = 'cricket') THEN
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (_item, 'R34DA059512', 'skipped', 'no Cricket species row: the claim would point at nothing');
    RETURN;
  END IF;

  _new := coalesce(_p.study_species, '{}'::text[]) || 'Cricket'::text;   -- appended, the order kept (not listed yet: checked above)
  UPDATE public.projects SET study_species = _new WHERE id = _p.id;
  PERFORM public.record_field_provenance(
    'projects', _p.id, 'study_species', 'curator_fill', 'confirmed_species_candidate',
    NULL, _c.source, array_to_string(_new, ', '),
    format('Confirmed by %s from the grant abstract: "%s"', public.current_actor_via(), _c.evidence));

  INSERT INTO public.species_aliases (alias, canonical, kind, common_name, note)
  VALUES ('cricket', 'Gryllidae', 'taxon_assumed', 'cricket',
          'Prey in R34DA059512''s prey-capture paradigm ("prey (cricket)"); the abstract does not name the species, so family level is a judgement.')
  ON CONFLICT (alias) DO NOTHING;
  GET DIAGNOSTICS _na = ROW_COUNT;
  IF _na = 0 THEN
    SELECT a.canonical INTO _can FROM public.species_aliases a WHERE a.alias = 'cricket';
  END IF;

  INSERT INTO kg_fix_report (item, target, outcome, detail)
  VALUES (_item, 'R34DA059512', 'done',
          format('study_species %s -> %s; %s',
                 array_to_string(coalesce(_p.study_species, '{}'::text[]), ', '), array_to_string(_new, ', '),
                 CASE WHEN _na = 1 THEN 'alias cricket -> Gryllidae (taxon_assumed) added'
                      ELSE format('the alias cricket already exists (-> %s) and is left as it is', coalesce(_can, 'unknown')) END));
EXCEPTION WHEN OTHERS THEN
  INSERT INTO kg_fix_report (item, target, outcome, detail) VALUES (_item, 'R34DA059512', 'error', SQLSTATE || ': ' || SQLERRM);
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [devices-report] The twelve device categories with no link (read-only)
-- A device category is linked by a cataloged device model of that kind (device_models.device_class)
-- or by a project whose harvested methods evidence names it (the project_device_usage view). These
-- twelve have neither. The first pass added their crosswalk rows, so a harvested mention would
-- link them; none exists. What does exist is in the projects' own questionnaire answers
-- (projects.metadata), which are internal: this block lists, per category, the projects whose
-- answers match that kind of device, as candidates for the owner's decision. It writes nothing,
-- and prints grant numbers only.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_devices_report() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  v      record;
  _label text;
  _nm    int;
  _nu    int;
  _cand  text;
BEGIN
  FOR v IN
    SELECT * FROM (VALUES
      ('biofluid',          'cortisol|epinephrine|saliva|biochemical|biofluid'),
      ('temperature',       'body temperature|core temperature|\mtemperature\M'),
      ('depth_camera',      '3d camera|depth camera|kinect|realsense'),
      ('ecg_hr',            '\m(ekg|ecg)\M|heart rate|electrocardio'),
      ('genomics',          'genomic|sequencing|transcriptom'),
      ('infrared_camera',   'infrared|thermal imaging'),
      ('lidar_radar',       'lidar|mmwave|\mradar\M'),
      ('meg_opm',           '\mopm\M|opm-meg|magnetometer'),
      ('ppg',               '\mppg\M|photoplethysmo'),
      ('respiration',       'respirat|breathing'),
      ('smartphone_camera', 'smartphone|smart devices|mobile app|tablet'),
      ('survey_task',       'self-report|\mema\M|survey|questionnaire')
    ) AS t(cat_key, re)
  LOOP
    SELECT c.label INTO _label FROM public.device_categories c WHERE c.key = v.cat_key;
    IF NOT FOUND THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES ('device category', v.cat_key, 'report', 'no such category row any more');
      CONTINUE;
    END IF;
    SELECT count(*) INTO _nm FROM public.device_models m WHERE m.device_class = v.cat_key;
    SELECT count(*) INTO _nu FROM public.project_device_usage u WHERE u.category_key = v.cat_key;
    IF _nm > 0 OR _nu > 0 THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES ('device category', _label, 'report', format('linked now: %s cataloged model(s), %s project(s) with harvested evidence', _nm, _nu));
      CONTINUE;
    END IF;
    SELECT string_agg(p.grant_number, ', ' ORDER BY p.grant_number) INTO _cand
      FROM public.projects p
     WHERE p.metadata IS NOT NULL AND p.metadata::text ~* v.re;
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES ('device category', _label, 'report',
            format('no cataloged model of this kind and no harvested evidence. Projects whose own questionnaire answers match /%s/: %s. Candidates only: the answers are internal, so publishing them as project-device links is the owner''s decision, then a developer''s change (or add a device model of this kind to the catalog).',
                   v.re, coalesce(_cand, 'none')));
  END LOOP;
END
$do$;

-- ------------------------------------------------------------------------------------------------
-- [state-report] Every node of the 2026-12-07 isolated list: what links it now, what settles it
-- (read-only; runs last, so in a dry run it describes the state the run WOULD leave)
-- One row per node. "now" is read from the tables the exporter reads; "settled by" names the block,
-- the answer or the person that decides it. A node whose only link is one the exporter derives
-- (a species on a DANDI record) says so: it leaves the isolated list at the next export.
CREATE OR REPLACE FUNCTION pg_temp.kg_b_state_report() RETURNS void LANGUAGE plpgsql AS
$do$
DECLARE
  v      record;
  _r     record;
  _now   text;
BEGIN
  FOR v IN
    SELECT * FROM (VALUES
      (1, '1cabb668-d89d-4bbb-a9c2-ea79f7a93708'::uuid, 'dataset', 'block datasets-01 (answer ember_000474): gone, or still there'),
      (2, '2e4c95a3-a0bb-4a43-a647-7077547dedf0'::uuid, 'dataset', 'block datasets-05 (answer ember_000564): which project, if any'),
      (3, '5d041fa1-d9fa-416b-a937-3844a9df5f0b'::uuid, 'dataset', 'left as is: its DANDI record names award U01NS117838, which is not a BBQS grant; the lab adds a BBQS award on EMBER-DANDI if one applies'),
      (4, 'b5194cbe-f475-4c93-829a-ea024a618356'::uuid, 'dataset', 'the exporter (species on its DANDI record); no BBQS award is on record for it'),
      (5, 'b5211490-2071-4d4d-8ce6-9ca471210299'::uuid, 'dataset', 'the exporter (species on its DANDI record); its own description names the National Institute on Aging as funder, not a BBQS award'),
      (6, '199d9cea-460f-4470-957d-c9f458c237f1'::uuid, 'dataset', 'the exporter (species on its DANDI record); its project: block datasets-06 (answer lab_trio_award)'),
      (7, 'a177387c-24d4-4e12-8f7d-76994130f853'::uuid, 'dataset', 'the exporter (species on its DANDI record); its project: block datasets-06 (answer lab_trio_award)'),
      (8, 'b5f65a35-ad99-4779-ab8c-2f211803ca2e'::uuid, 'dataset', 'block datasets-02 (answer ember_pozu): gone, or EMBER''s own'),
      (9, '0c4561e1-221b-4444-ac15-6c2220beb292'::uuid, 'dataset', 'block datasets-02 (answer ember_pozu): gone, or EMBER''s own'),
      (10, '1e988b46-bfe4-4e41-843e-b6b0ae88efcb'::uuid, 'dataset', 'block datasets-02 (answer ember_pozu): gone, or EMBER''s own'),
      (11, '93329bb6-37be-42e7-ab57-1fd03dde223b'::uuid, 'dataset', 'block datasets-04 (answer ember_000534): which project, if any'),
      (12, '41b331ec-b7ab-400f-9899-6c314e9eea6e'::uuid, 'dataset', 'the exporter (species on its DANDI record); its project or hiding: block datasets-03 (answer sleap_rehosts)'),
      (13, '9cac1ce6-16e0-400b-adda-ad5d2a8597a9'::uuid, 'dataset', 'block datasets-03 (answer sleap_rehosts): EMBER demo, or a copy to hide'),
      (14, '7d9026cf-064c-4070-a81c-858dc1303c4a'::uuid, 'dataset', 'block links-02, written without asking'),
      (15, 'd49fe87c-2047-4788-8247-2130a5e0d931'::uuid, 'dataset', 'block links-02 (prefilled answer topview_5k)'),
      (16, '4d91ac05-5c53-49d7-93b4-64184b795b2d'::uuid, 'dataset', 'the exporter (species on its DANDI record); its project: block datasets-06 (answer lab_trio_award)'),
      (17, 'bb9dc9ee-cda3-4d2a-a016-1a0aa705bdec'::uuid, 'software', 'block orgs-02 (prefilled answer bento_org)'),
      (18, 'c7d588c7-1778-4d8c-b7f6-03d8060463fb'::uuid, 'software', 'left as is: no record ties it to a project, person or organization; it links when a project names it'),
      (19, '5370de26-7bb9-4adb-8ba9-43d30ce5c78a'::uuid, 'software', 'a developer: its species is in resources.metadata.species, and the schema has no slot from a tool to a species yet'),
      (20, '2759fdf8-4690-4aea-b5d6-3a44bd3270e4'::uuid, 'software', 'block tools-04 (answer dynestyx)'),
      (21, 'd07c77d3-110d-43dd-bfe3-51535e38ae71'::uuid, 'software', 'block tools-02 (answer fastplotlib_org)'),
      (22, '0ab38ea2-777f-4cb2-af86-77491c07a3bb'::uuid, 'software', 'left as is: no record ties it to a project, person or organization; it links when a project names it'),
      (23, 'e6bf3fa7-714c-43a8-9676-3cef1b1da171'::uuid, 'software', 'a developer: its species is in resources.metadata.species, and the schema has no slot from a tool to a species yet'),
      (24, '693dd13f-6181-46e2-9d89-956c8fd3c78e'::uuid, 'software', 'a developer: its species is in resources.metadata.species, and the schema has no slot from a tool to a species yet'),
      (25, 'c6be2ee8-73b8-412e-8331-4eac1f2937de'::uuid, 'software', 'block tools-01 (answer senselab_org)'),
      (26, 'c7ddfa55-b28b-4143-a94f-ebddaf38bd77'::uuid, 'software', 'block tools-03 (answer simba_org)'),
      (27, '8c8402e7-5b64-4903-957e-8c7f3548512d'::uuid, 'software', 'block tools-05 (answer ssl)'),
      (28, '515ee9e5-9453-4797-8017-f55c6dd7f1f7'::uuid, 'software', 'block links-03 (prefilled answer vcl_vocalocator)'),
      (29, '16b2b3ec-077a-4101-9a4a-0f85f06b984e'::uuid, 'software', 'block tools-06 (answer vocalocator_ssl)'),
      (30, '739c57c7-7580-45e4-b1fd-c4ed51529353'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (31, '76a90dc5-13f0-4837-9acf-f00d5be08b90'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (32, 'f55eaf7c-d38c-46a6-a6ce-1d78c826ff59'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (33, '18d4c4a6-7d69-4425-8792-de1e60d0b35f'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (34, '62d4c224-70de-42ed-90d6-a7ac86823c0b'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (35, 'f5c11310-96a7-43c3-9d34-dc134237ed45'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (36, '77124e96-cb5e-403b-8ca4-d4fc15b6f95c'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (37, '39e960bb-6537-484d-94e9-62dde0ee3680'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (38, '8ae4d852-9f43-4d4e-a7fb-6cef12ef9af8'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (39, '9e20b70e-9f64-4e32-bc64-18efbf8293bd'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (40, '5d5d31be-c34b-4cf6-a08f-273856add625'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (41, '4d4eeeec-1126-4407-b7e9-80ad309522b4'::uuid, 'device category', 'the owner, then a developer: no cataloged model and no harvested evidence (see block devices-report for candidates)'),
      (42, '58c31e98-4899-43df-a516-2ee6781b289e'::uuid, 'person', 'block people-01: an answer org_58c31e98, else what the record itself states'),
      (43, 'e7f5f7e5-8074-41a9-b866-bfd7112d37c2'::uuid, 'person', 'block people-01: an answer org_e7f5f7e5, else what the record itself states'),
      (44, 'e1424ffb-1cc6-4d9a-932e-464c967a68f9'::uuid, 'person', 'blocks people-01 and people-03: a possible second record of the Yale member; merged, or answer org_e1424ffb'),
      (45, 'e055175b-7bfb-471e-8e80-d8697b484b9d'::uuid, 'person', 'block people-02 (answer kim_org)'),
      (46, '2a03a500-1fba-4367-85bb-25ce04eaba0e'::uuid, 'person', 'block people-01: an answer org_2a03a500, else what the record itself states'),
      (47, '83e96042-a116-4e27-ab65-787db78d29f2'::uuid, 'person', 'block people-03: a second record of one person; merged by block people-03 of 20261116150000, not linked'),
      (48, '17b63cd3-e0b6-47c0-97ca-58ef6197e8e4'::uuid, 'person', 'block people-01: an answer org_17b63cd3, else what the record itself states'),
      (49, '9a8ccd3e-8d5a-4169-8ee9-6c64bc650803'::uuid, 'ML model', 'left as is: no record ties it to a project, person or organization; it links when a project names it'),
      (50, 'de29b286-d343-4108-90d9-3d11f8adc030'::uuid, 'ML model', 'block links-02, written without asking'),
      (51, '0a91143c-35e4-4cf1-a1d5-301b6a8651ae'::uuid, 'ML model', 'block catalog-01 (answer dlc_organization): remove, or keep'),
      (52, '83f2b36c-b0c8-4d4e-a1aa-08639a4068ae'::uuid, 'benchmark', 'block catalog-02 (answer animal_pose_leaderboard): retire, or keep'),
      (53, '858afe90-ab36-4d22-bfde-b4d7630a72ef'::uuid, 'benchmark', 'block links-01, written without asking'),
      (54, '6cddb30f-f477-4ed4-be06-30e6ed290ec1'::uuid, 'protocol', 'left as is: no record ties it to a project, person or organization; it links when a project names it'),
      (55, '36f00adf-1d84-4267-85c0-0af7379df8cc'::uuid, 'publication', 'block pubs-01 (answer pmid_39500574)'),
      (56, '34318c67-9a08-4465-8859-5ded31edb62e'::uuid, 'species', 'block species-01 (answer cricket)'),
      (57, '8e67d548-47b3-4b48-9a70-e5e22c56f062'::uuid, 'standard', 'block orgs-01, written without asking')
    ) AS t(ord, rid, kind, plan)
    ORDER BY ord
  LOOP
    SELECT r.name, r.resource_type::text AS rtype, r.organization_id INTO _r FROM public.resources r WHERE r.id = v.rid;
    IF NOT FOUND THEN
      INSERT INTO kg_fix_report (item, target, outcome, detail)
      VALUES (v.kind, 'node ' || v.rid, 'report', 'now: no longer a node (removed, hidden or merged). Settled by: ' || v.plan);
      CONTINUE;
    END IF;
    _now := concat_ws('; ',
      (SELECT 'part of ' || o.name FROM public.organizations o WHERE o.id = _r.organization_id),
      (SELECT 'curated link: ' || string_agg(
                CASE WHEN l.subject_id = v.rid THEN l.predicate || ' ' || coalesce(pg_temp.kg_name(l.object_id), l.object_id::text)
                     ELSE coalesce(pg_temp.kg_name(l.subject_id), l.subject_id::text) || ' ' || l.predicate || ' it' END, ', ')
         FROM public.resource_links l WHERE v.rid IN (l.subject_id, l.object_id)),
      (SELECT 'project: ' || string_agg(g.grant_number, ', ' ORDER BY g.grant_number)
         FROM public.dandisets d JOIN public.grant_dandisets gd ON gd.dandiset_id = d.id JOIN public.grants g ON g.id = gd.grant_id
        WHERE d.resource_id = v.rid),
      (SELECT 'species on its DANDI record: ' || array_to_string(d.species, ', ') || ' (the exporter writes it as dataset_species where it resolves)'
         FROM public.dandisets d WHERE d.resource_id = v.rid AND coalesce(cardinality(d.species), 0) > 0),
      (SELECT 'organization: ' || string_agg(o.name, ', ' ORDER BY o.name)
         FROM public.investigators i JOIN public.investigator_organizations io ON io.investigator_id = i.id
         JOIN public.organizations o ON o.id = io.organization_id
        WHERE i.resource_id = v.rid),
      (SELECT 'project role: ' || string_agg(g.grant_number, ', ' ORDER BY g.grant_number)
         FROM public.investigators i JOIN public.grant_investigators gi ON gi.investigator_id = i.id
         JOIN public.grants g ON g.id = gi.grant_id
        WHERE i.resource_id = v.rid),
      (SELECT 'project: ' || string_agg(p.grant_number, ', ' ORDER BY p.grant_number)
         FROM public.publications pb JOIN public.project_publications pp ON pp.publication_id = pb.id
         JOIN public.projects p ON p.id = pp.project_id
        WHERE pb.resource_id = v.rid),
      (SELECT 'used or developed by: ' || string_agg(p.grant_number, ', ' ORDER BY p.grant_number)
         FROM public.software_tools st JOIN public.project_software_tools pst ON pst.software_tool_id = st.id
         JOIN public.projects p ON p.id = pst.project_id
        WHERE st.resource_id = v.rid),
      (SELECT 'studied by: ' || string_agg(p.grant_number, ', ' ORDER BY p.grant_number)
         FROM public.species s JOIN public.projects p
           ON EXISTS (SELECT 1 FROM unnest(coalesce(p.study_species, '{}'::text[])) x
                       WHERE lower(btrim(x)) IN (lower(btrim(s.name)), lower(btrim(coalesce(s.common_name, s.name)))))
        WHERE s.resource_id = v.rid),
      (SELECT format('%s cataloged model(s), %s project(s) with harvested evidence',
                     (SELECT count(*) FROM public.device_models m WHERE m.device_class = c.key),
                     (SELECT count(*) FROM public.project_device_usage u WHERE u.category_key = c.key))
         FROM public.device_categories c
        WHERE c.resource_id = v.rid
          AND (EXISTS (SELECT 1 FROM public.device_models m WHERE m.device_class = c.key)
               OR EXISTS (SELECT 1 FROM public.project_device_usage u WHERE u.category_key = c.key))));
    INSERT INTO kg_fix_report (item, target, outcome, detail)
    VALUES (v.kind, _r.name, 'report',
            format('now: %s. Settled by: %s', coalesce(nullif(_now, ''), 'no link in the database'), v.plan));
  END LOOP;
END
$do$;

-- ================================================================================================
-- 3. RUN. One DO block runs every block above in order, inside one savepoint:
--    * dry run ('on'): at the end the savepoint is rolled back (every write), and the report rows
--      are put back, so the editor still shows them;
--    * real run ('off'): committed below, unless any block reported an error: then NOTHING is
--      changed and the editor shows the errors.
-- ================================================================================================
DO $kg$
DECLARE
  kg_dry  constant boolean := coalesce(current_setting('bbqs.dry_run', true), 'on') IS DISTINCT FROM 'off';
  kg_keep pg_temp.kg_fix_report[];
  kg_errs int := 0;
  kg_list text;
BEGIN
  BEGIN
    -- written without asking (evidence in each block)
    PERFORM pg_temp.kg_run(1, 'links-01', 'DLC Benchmarks evaluates DeepLabCut', 'pg_temp.kg_b_links_01');
    PERFORM pg_temp.kg_run(2, 'links-02', 'DLC Model Zoo trained_on SuperAnimal-Quadruped-80K, and (answer topview_5k) SuperAnimal-TopViewMouse-5K', 'pg_temp.kg_b_links_02');
    PERFORM pg_temp.kg_run(3, 'links-03', 'VCL Benchmark evaluates Vocalocator (answer vcl_vocalocator)', 'pg_temp.kg_b_links_03');
    PERFORM pg_temp.kg_run(4, 'orgs-01', 'Psych-DS -> MASSACHUSETTS INSTITUTE OF TECHNOLOGY', 'pg_temp.kg_b_orgs_01');
    PERFORM pg_temp.kg_run(5, 'orgs-02', 'BENTO -> CALIFORNIA INSTITUTE OF TECHNOLOGY (answer bento_org)', 'pg_temp.kg_b_orgs_02');
    PERFORM pg_temp.kg_run(6, 'people-01', 'The name-only person records -> the organization their own record states', 'pg_temp.kg_b_people_01');
    -- answered by a curator
    PERFORM pg_temp.kg_run(7, 'people-02', 'Jongwoon Kim: NYU Langone, Columbia, or both (answer kim_org)', 'pg_temp.kg_b_people_02');
    PERFORM pg_temp.kg_run(8, 'people-03', 'The two duplicate pairs: what blocks each merge (read-only)', 'pg_temp.kg_b_people_03');
    PERFORM pg_temp.kg_run(9, 'datasets-01', 'EMBER 000474 BBQS Snippets: gone, or still there (answer ember_000474)', 'pg_temp.kg_b_datasets_01');
    PERFORM pg_temp.kg_run(10, 'datasets-02', 'EMBER 000469, 000470, 000471 (Pozu): gone, or EMBER''s own (answer ember_pozu)', 'pg_temp.kg_b_datasets_02');
    PERFORM pg_temp.kg_run(11, 'datasets-03', 'EMBER 000265, 000398 (SLEAP sample data): EMBER demos, or copies to hide (answer sleap_rehosts)', 'pg_temp.kg_b_datasets_03');
    PERFORM pg_temp.kg_run(12, 'datasets-04', 'EMBER 000534: which project, if any (answer ember_000534)', 'pg_temp.kg_b_datasets_04');
    PERFORM pg_temp.kg_run(13, 'datasets-05', 'EMBER 000564 DooM: which project, if any (answer ember_000564)', 'pg_temp.kg_b_datasets_05');
    PERFORM pg_temp.kg_run(14, 'datasets-06', 'EMBER 000465, 000532, 000632 (one lab): which BBQS award, if any (answer lab_trio_award)', 'pg_temp.kg_b_datasets_06');
    PERFORM pg_temp.kg_run(15, 'tools-01', 'senselab -> MASSACHUSETTS INSTITUTE OF TECHNOLOGY (answer senselab_org)', 'pg_temp.kg_b_tools_01');
    PERFORM pg_temp.kg_run(16, 'tools-02', 'fastplotlib -> NEW YORK UNIVERSITY or DUKE UNIVERSITY (answer fastplotlib_org)', 'pg_temp.kg_b_tools_02');
    PERFORM pg_temp.kg_run(17, 'tools-03', 'SimBA -> University of Washington (answer simba_org)', 'pg_temp.kg_b_tools_03');
    PERFORM pg_temp.kg_run(18, 'tools-04', 'Dynestyx was_attributed_to its member author (answer dynestyx)', 'pg_temp.kg_b_tools_04');
    PERFORM pg_temp.kg_run(19, 'tools-05', 'R34DA059513 produced SSL (answer ssl)', 'pg_temp.kg_b_tools_05');
    PERFORM pg_temp.kg_run(20, 'tools-06', 'R34DA059513 produced Vocalocator-SSL (answer vocalocator_ssl)', 'pg_temp.kg_b_tools_06');
    PERFORM pg_temp.kg_run(21, 'catalog-01', 'DLC Organization: remove the hosting account filed as a model, or keep (answer dlc_organization)', 'pg_temp.kg_b_catalog_01');
    PERFORM pg_temp.kg_run(22, 'catalog-02', 'Animal Pose Leaderboard: retire the dead link, or keep (answer animal_pose_leaderboard)', 'pg_temp.kg_b_catalog_02');
    PERFORM pg_temp.kg_run(23, 'pubs-01', 'PMID 39500574 -> R34DA059718 (answer pmid_39500574)', 'pg_temp.kg_b_pubs_01');
    PERFORM pg_temp.kg_run(24, 'species-01', 'Cricket -> R34DA059512 study_species (answer cricket)', 'pg_temp.kg_b_species_01');
    -- read-only reports, last, so they describe the end state
    PERFORM pg_temp.kg_run(25, 'devices-report', 'The twelve unlinked device categories: candidates from the questionnaire (read-only)', 'pg_temp.kg_b_devices_report');
    PERFORM pg_temp.kg_run(26, 'state-report', 'Every node of the 2026-12-07 isolated list: what links it now, what settles it (read-only)', 'pg_temp.kg_b_state_report');

    SELECT count(*) INTO kg_errs FROM pg_temp.kg_fix_report WHERE kind = 'decision' AND outcome = 'error';
    IF kg_dry OR kg_errs > 0 THEN
      SELECT array_agg(r ORDER BY r.seq) INTO kg_keep FROM pg_temp.kg_fix_report r;
      RAISE EXCEPTION USING ERRCODE = 'KG000', MESSAGE = 'link_isolated_nodes_2: rolling the run back';
    END IF;
  EXCEPTION WHEN SQLSTATE 'KG000' THEN
    -- Every write above is undone at this point; only the report survives (it was copied first).
    INSERT INTO pg_temp.kg_fix_report SELECT * FROM unnest(kg_keep);
  END;
  PERFORM public.set_actor('migration:link_isolated_nodes_2');
  IF NOT kg_dry AND kg_errs > 0 THEN
    SELECT string_agg(format('[%s] %s | %s | %s', r.block, r.item, coalesce(r.target, ''), r.detail), E'\n' ORDER BY r.seq)
      INTO kg_list FROM pg_temp.kg_fix_report r WHERE r.kind = 'decision' AND r.outcome = 'error';
    RAISE EXCEPTION E'link_isolated_nodes_2: NOTHING WAS CHANGED, % error(s):\n%', kg_errs, kg_list
      USING HINT = 'Set the dry-run switch back to ''on'' and run again to see the whole report; fix the cause, or comment out that block''s line in section 3.';
  END IF;
  PERFORM pg_temp.kg_result(kg_dry);
END
$kg$;

COMMIT;

-- The report (the editor shows only this last result): RESULT, then one summary row per block
-- (rows = rows written), then every decision. In a dry run it shows what WOULD be written.
SELECT * FROM pg_temp.kg_report();
