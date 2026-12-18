-- Secondary species (#595): a species a project's experiments use or measure without studying it,
-- such as prey or a stimulus animal. Decided by the owner 2026-12-17: /species and list_species list
-- only primary species (study_species, read through project_species); a secondary species goes into
-- the knowledge graph as the Project's secondary_species and is never listed on the species page.
-- The case that asked: R34DA059512 (mouse prey capture) feeds its mice crickets, and the Cricket
-- species node is linked to nothing (20261116150000 datasets-O3, 20261208120000 species-01).
--
-- project_species is left as it is, so every reader of it stays primary-only; secondary species get
-- their own view with the same columns. A name is never both: add_secondary_species refuses a primary
-- species, and a trigger refuses any write that leaves one name (canonicalised through
-- species_aliases) in both columns. species_candidates has no status column, so a candidate this
-- records is left as it is.
--
-- New objects only; no live function is replaced. Apply by hand in the SQL editor for
-- vpexxhfpvghlejljwpvt; one transaction. A second run changes nothing.

BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT public.set_actor('migration:20261217180000_secondary_species');

-- A second run may replace this file's own functions, never another function of the same name.
DO $guard$
DECLARE r record;
BEGIN
  FOR r IN SELECT p.oid::regprocedure::text AS sig, md5(p.prosrc) AS h, p.prosrc AS src,
                  CASE p.proname WHEN 'species_canonical_key' THEN 'species_aliases'
                                 WHEN 'projects_secondary_species_guard' THEN 'both a primary and a secondary species'
                                 ELSE 'is a primary species of' END AS marker
             FROM pg_proc p
            WHERE p.oid IN (to_regprocedure('public.species_canonical_key(text)'),
                            to_regprocedure('public.projects_secondary_species_guard()'),
                            to_regprocedure('public.add_secondary_species(text, text, text)')) LOOP
    IF position(r.marker IN r.src) = 0 THEN
      RAISE EXCEPTION '% exists and is not this file''s (md5 %); nothing applied', r.sig, r.h;
    END IF;
  END LOOP;
END
$guard$;

ALTER TABLE public.projects
  ADD COLUMN IF NOT EXISTS secondary_species text[] NOT NULL DEFAULT '{}';

COMMENT ON COLUMN public.projects.secondary_species IS
  'Species the project''s experiments use or measure without studying them (prey, stimulus animals), as recorded; project_secondary_species resolves them through species_aliases. Never also a study_species value (trg_projects_secondary_species_guard), and never listed on /species or by list_species. Written by add_secondary_species, which records why.';

-- Species are public on /species, and anon reads projects column by column since 20261117190000.
GRANT SELECT (secondary_species) ON public.projects TO anon;

-- The name a species label stands for: its species_aliases canonical name (matched on the alias, then
-- on the common name), else the label itself, lower-cased. "mice" and "Mus musculus" are one key.
CREATE OR REPLACE FUNCTION public.species_canonical_key(_name text)
RETURNS text LANGUAGE sql STABLE SET search_path = public AS $fn$
  SELECT lower(coalesce(
    (SELECT a.canonical FROM public.species_aliases a
      WHERE a.canonical IS NOT NULL
        AND (a.alias = lower(btrim(_name)) OR lower(a.common_name) = lower(btrim(_name)))
      ORDER BY a.alias = lower(btrim(_name)) DESC, a.alias
      LIMIT 1),
    btrim(_name)))
$fn$;
REVOKE ALL ON FUNCTION public.species_canonical_key(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.species_canonical_key(text) TO service_role;

CREATE OR REPLACE FUNCTION public.projects_secondary_species_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _both text;
BEGIN
  SELECT string_agg(DISTINCT s.v, ', ') INTO _both
    FROM unnest(coalesce(NEW.secondary_species, '{}'::text[])) AS s(v)
   WHERE public.species_canonical_key(s.v) IN
         (SELECT public.species_canonical_key(p.v) FROM unnest(coalesce(NEW.study_species, '{}'::text[])) AS p(v));
  IF _both IS NOT NULL THEN
    RAISE EXCEPTION '% lists % as both a primary and a secondary species', NEW.grant_number, _both
      USING ERRCODE = '23514',
            HINT = 'A species the project studies is primary (study_species); one its experiments only use or measure is secondary (secondary_species). Keep it in one of the two.';
  END IF;
  RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION public.projects_secondary_species_guard() FROM PUBLIC, anon, authenticated;

CREATE OR REPLACE TRIGGER trg_projects_secondary_species_guard
  BEFORE INSERT OR UPDATE OF study_species, secondary_species ON public.projects
  FOR EACH ROW EXECUTE FUNCTION public.projects_secondary_species_guard();

-- project_species' columns and resolution. No 'none' row: most projects have no secondary species,
-- and that says nothing about them.
CREATE OR REPLACE VIEW public.project_secondary_species
WITH (security_invoker = true)
AS
SELECT p.id                                  AS project_id,
       p.grant_number,
       raw.value                             AS recorded_value,
       coalesce(a.canonical, raw.value)      AS canonical_name,
       coalesce(a.kind,
                CASE WHEN raw.value ~ '^[A-Z][a-z]+ [a-z]+( [a-z]+)?$' THEN 'taxon' END,
                'unmapped')                  AS kind,
       a.common_name,
       a.note
  FROM public.projects p
 CROSS JOIN LATERAL unnest(p.secondary_species) AS raw(value)
  LEFT JOIN public.species_aliases a ON a.alias = lower(btrim(raw.value));

COMMENT ON VIEW public.project_secondary_species IS
  'Secondary species per project (projects.secondary_species: used or measured in its experiments, not studied), canonicalised as project_species canonicalises study_species. Not read by /species or list_species, which list primary species only (#595).';

GRANT SELECT ON public.project_secondary_species TO anon, authenticated;

-- Appends; study_species is never written here. The evidence defaults to the matching species
-- candidate's quote. Its source is the grant abstract only when the quote is in the abstract (case and
-- whitespace folded, as species_evidence_in_abstract checks), else the curator's own review.
CREATE OR REPLACE FUNCTION public.add_secondary_species(
  _grant_number text, _species text, _evidence text DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _name        text := nullif(btrim(coalesce(_species, '')), '');
  _key         text;
  _proj        record;
  _kind        text;
  _cand_quote  text;
  _quote       text;
  _source      text;
  _who         text;
  _new         text[];
BEGIN
  IF auth.uid() IS NULL
     OR NOT (public.has_role(auth.uid(), 'admin') OR public.has_role(auth.uid(), 'curator')) THEN
    RAISE EXCEPTION 'Only admins or curators can add a secondary species' USING ERRCODE = '42501';
  END IF;
  IF _name IS NULL THEN
    RAISE EXCEPTION 'Name the species' USING ERRCODE = '22023';
  END IF;

  SELECT id, grant_number, study_species, secondary_species INTO _proj
    FROM public.projects WHERE grant_number = _grant_number
     FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'No project for grant %', _grant_number USING ERRCODE = 'P0002';
  END IF;

  SELECT a.kind INTO _kind FROM public.species_aliases a WHERE a.alias = lower(_name);
  IF _kind IN ('category', 'placeholder') THEN
    RAISE EXCEPTION '"%" is a %, not a species', _name, _kind
      USING ERRCODE = '22023', HINT = 'Name the species, e.g. Mus musculus.';
  END IF;
  IF _kind IS NULL
     AND NOT EXISTS (SELECT 1 FROM public.species s
                      WHERE lower(btrim(s.name)) = lower(_name) OR lower(btrim(s.common_name)) = lower(_name))
     AND _name !~ '^[A-Z][a-z]+ [a-z]+( [a-z]+)?$' THEN
    RAISE EXCEPTION 'No species is named "%"', _name
      USING ERRCODE = '22023',
            HINT = 'Use a name from the species list or the species vocabulary (species_aliases), or add the species first.';
  END IF;

  _key := public.species_canonical_key(_name);
  IF EXISTS (SELECT 1 FROM unnest(_proj.study_species) AS p(v) WHERE public.species_canonical_key(p.v) = _key) THEN
    RAISE EXCEPTION '% is a primary species of %: it is in study_species', _name, _grant_number
      USING ERRCODE = '23514',
            HINT = 'A secondary species is one the experiments use or measure without studying it; a species the project studies stays primary.';
  END IF;
  IF EXISTS (SELECT 1 FROM unnest(_proj.secondary_species) AS s(v) WHERE public.species_canonical_key(s.v) = _key) THEN
    RETURN jsonb_build_object('ok', true, 'unchanged', true, 'grant_number', _grant_number,
                              'secondary_species', to_jsonb(_proj.secondary_species),
                              'study_species', to_jsonb(_proj.study_species));
  END IF;

  SELECT c.evidence INTO _cand_quote FROM public.species_candidates c
   WHERE c.grant_number = _grant_number AND public.species_canonical_key(c.candidate) = _key
   ORDER BY c.candidate LIMIT 1;
  _quote := coalesce(nullif(btrim(coalesce(_evidence, '')), ''), _cand_quote);
  IF _quote IS NULL THEN
    RAISE EXCEPTION 'Say why % is a secondary species of %: give the evidence, e.g. a grant-abstract quote', _name, _grant_number
      USING ERRCODE = '22023';
  END IF;

  _source := CASE
    WHEN EXISTS (SELECT 1 FROM public.grants g
                  WHERE g.grant_number = _grant_number
                    AND strpos(lower(regexp_replace(coalesce(g.abstract, ''), '\s+', ' ', 'g')),
                               lower(regexp_replace(_quote, '\s+', ' ', 'g'))) > 0)
      THEN 'grant abstract (NIH RePORTER)'
    ELSE 'curator review' END;

  SELECT coalesce(u.email, u.id::text) INTO _who FROM auth.users u WHERE u.id = auth.uid();
  _who := coalesce(_who, auth.uid()::text);

  _new := _proj.secondary_species || _name;
  -- trg_projects_secondary_species_guard refuses this if another write made the name primary meanwhile.
  UPDATE public.projects SET secondary_species = _new WHERE id = _proj.id;

  PERFORM public.record_field_provenance(
    'projects', _proj.id, 'secondary_species', 'curator_fill', 'added_secondary_species',
    _who, _source, array_to_string(_new, ', '),
    format('%s added %s as a secondary species (used or measured in the experiments, not studied), from %s: "%s"',
           _who, _name, _source, _quote));

  RETURN jsonb_build_object('ok', true, 'grant_number', _grant_number, 'added', _name,
                            'secondary_species', to_jsonb(_new),
                            'study_species', to_jsonb(_proj.study_species),
                            'source', _source, 'evidence', _quote, 'added_by', _who);
END;
$fn$;
REVOKE ALL ON FUNCTION public.add_secondary_species(text, text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.add_secondary_species(text, text, text) TO authenticated;

-- So BBQS-MCP can call add_secondary_species as soon as this commits.
NOTIFY pgrst, 'reload schema';

COMMIT;

-- Verify: one row. Expect text[] default '{}', anon reads the column and the view, signed-in callers
-- (not anon) may call add_secondary_species, provenance grades the column, one guard trigger, no
-- secondary species yet, and project_species unchanged.
SELECT (SELECT format_type(a.atttypid, a.atttypmod) || ' default ' || pg_get_expr(d.adbin, d.adrelid)
          FROM pg_attribute a JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
         WHERE a.attrelid = 'public.projects'::regclass AND a.attname = 'secondary_species') AS secondary_species_column,
       has_column_privilege('anon', 'public.projects', 'secondary_species', 'SELECT')              AS anon_reads_column,
       has_table_privilege('anon', 'public.project_secondary_species', 'SELECT')                   AS anon_reads_view,
       has_function_privilege('authenticated', 'public.add_secondary_species(text, text, text)', 'EXECUTE') AS signed_in_may_call,
       has_function_privilege('anon', 'public.add_secondary_species(text, text, text)', 'EXECUTE')  AS anon_may_call_expect_false,
       public.provenance_is_gradable_column('secondary_species')                                    AS provenance_grades_it,
       (SELECT count(*) FROM pg_trigger
         WHERE tgrelid = 'public.projects'::regclass AND tgname = 'trg_projects_secondary_species_guard') AS guard_triggers,
       (SELECT count(*) FROM public.project_secondary_species)                                       AS secondary_rows,
       (SELECT count(*) FROM public.project_species)                                                 AS project_species_rows;
