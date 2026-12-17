-- Three guards around project species (#453).
--   1. species_candidates: evidence whose source is the grant abstract must appear in grants.abstract
--      (case and whitespace folded), and only that source may be 'strong'. A curator's own reading is
--      source 'curator review', confidence 'judgment'.
--   2. species_candidates records who proposed a row (created_by, created_via; hidden from anon), and
--      confirm_species_candidate refuses that person. Rows older than this file have neither: unknown,
--      so any curator may confirm them.
--   3. projects: a write of study_species or study_human that leaves study_human = false with a species
--      that resolves to Homo sapiens (through project_species, as /species resolves it) is refused.
-- Existing rows are left as they are; the last statement lists the ones that break a rule. On
-- 2026-12-10 that was one: R34DA061924's Homo sapiens candidate, whose evidence is not in the abstract.
--
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt. A second run changes nothing.
BEGIN;
SELECT public.set_actor('migration:20261210120000_species_candidate_guards');

-- confirm_species_candidate as 20260822120000 left it (md5 of its body, CR stripped, read 2026-12-10).
DO $guard$
DECLARE _src text;
BEGIN
  SELECT replace(prosrc, E'\r', '') INTO _src FROM pg_proc
   WHERE oid = 'public.confirm_species_candidate(text, text, boolean)'::regprocedure;
  IF md5(_src) <> 'fa9d3100d8f1052d6ef3ed3dfe6d4788' AND position('another curator must confirm' IN _src) = 0 THEN
    RAISE EXCEPTION 'confirm_species_candidate changed since 2026-12-10 (md5 %); nothing applied', md5(_src);
  END IF;
END
$guard$;

-- ── 1 and 2: species_candidates ──────────────────────────────────────────────────────────────────
-- Added without a default first, so existing rows stay NULL instead of taking this session's values.
ALTER TABLE public.species_candidates
  ADD COLUMN IF NOT EXISTS created_by uuid,
  ADD COLUMN IF NOT EXISTS created_via text;
ALTER TABLE public.species_candidates
  ALTER COLUMN created_by SET DEFAULT auth.uid(),
  ALTER COLUMN created_via SET DEFAULT public.current_actor_via();

COMMENT ON TABLE public.species_candidates IS
  'Species a project may study, each with its evidence, for a curator to confirm (confirm_species_candidate). source ''grant abstract (NIH RePORTER)'': the evidence is a verbatim abstract quote; confidence strong (it names the species) or needs_choice (it names a group, so a person must pick). source ''curator review'': a curator''s own reading, confidence judgment. Whoever proposed a candidate cannot confirm it.';
COMMENT ON COLUMN public.species_candidates.created_by IS
  'Who proposed this candidate: the signed-in user, or the user a service-role write names. NULL for a SQL-editor write (created_via names the proposer) and for rows older than 20261210120000. Not readable by anon.';
COMMENT ON COLUMN public.species_candidates.created_via IS
  'current_actor_via() at insert: the set_actor label of a service-role or SQL-editor write. NULL for rows older than 20261210120000. Not readable by anon.';

ALTER TABLE public.species_candidates DROP CONSTRAINT IF EXISTS species_candidates_confidence_check;
ALTER TABLE public.species_candidates DROP CONSTRAINT IF EXISTS species_candidates_source_confidence_check;
ALTER TABLE public.species_candidates ADD CONSTRAINT species_candidates_source_confidence_check CHECK (
  (source = 'grant abstract (NIH RePORTER)' AND confidence IN ('strong', 'needs_choice'))
  OR (source = 'curator review' AND confidence = 'judgment')) NOT VALID;
DO $validate$
BEGIN
  ALTER TABLE public.species_candidates VALIDATE CONSTRAINT species_candidates_source_confidence_check;
EXCEPTION WHEN check_violation THEN
  RAISE NOTICE 'species_candidates_source_confidence_check holds for new writes only: existing rows break it (listed at the end)';
END
$validate$;

CREATE OR REPLACE FUNCTION public.species_evidence_in_abstract(_grant_number text, _evidence text)
RETURNS boolean LANGUAGE sql STABLE SET search_path = public AS $fn$
  SELECT EXISTS (
    SELECT 1 FROM public.grants g
     WHERE g.grant_number = _grant_number
       AND btrim(coalesce(_evidence, '')) <> ''
       AND strpos(lower(regexp_replace(coalesce(g.abstract, ''), '\s+', ' ', 'g')),
                  lower(regexp_replace(btrim(_evidence), '\s+', ' ', 'g'))) > 0)
$fn$;
REVOKE ALL ON FUNCTION public.species_evidence_in_abstract(text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.species_evidence_in_abstract(text, text) TO service_role;

CREATE OR REPLACE FUNCTION public.species_candidate_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _claim_changed boolean := true;
BEGIN
  IF TG_OP = 'INSERT' THEN
    NEW.created_by := coalesce(auth.uid(), NEW.created_by);
    NEW.created_via := coalesce(NEW.created_via, public.current_actor_via());
    IF NEW.created_by IS NULL AND NEW.created_via = 'unknown' THEN
      RAISE EXCEPTION 'Say who is proposing % for %: run SELECT public.set_actor(''<your e-mail>'') first, in the same transaction',
        NEW.candidate, NEW.grant_number
        USING ERRCODE = '23502';
    END IF;
  ELSE
    NEW.created_by := OLD.created_by;
    NEW.created_via := OLD.created_via;
    _claim_changed := (NEW.grant_number, NEW.evidence, NEW.source) IS DISTINCT FROM (OLD.grant_number, OLD.evidence, OLD.source);
  END IF;

  IF _claim_changed AND NEW.source ~* 'abstract'
     AND NOT public.species_evidence_in_abstract(NEW.grant_number, NEW.evidence) THEN
    RAISE EXCEPTION '% for %: the evidence is labeled "%", but it is not in that grant''s abstract',
      NEW.candidate, NEW.grant_number, NEW.source
      USING ERRCODE = '23514',
            HINT = 'Quote the abstract verbatim, or record a curator''s own reading as source ''curator review'' with confidence ''judgment''.';
  END IF;
  RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION public.species_candidate_guard() FROM PUBLIC, anon, authenticated;

-- trg_aa_ sorts first, so the provenance triggers and the audit log see the row as it is stored.
CREATE OR REPLACE TRIGGER trg_aa_species_candidate_guard
  BEFORE INSERT OR UPDATE ON public.species_candidates
  FOR EACH ROW EXECUTE FUNCTION public.species_candidate_guard();

-- Anon reads species_candidates column by column, as 20261117190000 does for the tables it covers.
REVOKE SELECT ON public.species_candidates FROM anon;
DO $grant$
DECLARE _cols text;
BEGIN
  SELECT string_agg(quote_ident(attname), ', ' ORDER BY attnum) INTO _cols
    FROM pg_attribute
   WHERE attrelid = 'public.species_candidates'::regclass AND attnum > 0 AND NOT attisdropped
     AND attname NOT IN ('created_by', 'created_via');
  EXECUTE format('GRANT SELECT (%s) ON public.species_candidates TO anon', _cols);
END
$grant$;

-- 20260822120000's body, with the creator refused, abstract evidence re-checked (an abstract can change
-- after a quote was taken from it) and the provenance note naming the candidate's real source.
CREATE OR REPLACE FUNCTION public.confirm_species_candidate(
  _grant_number text, _candidate text, _replace boolean DEFAULT true)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _pid  uuid;
  _who  text;
  _cand record;
  _new  text[];
BEGIN
  IF auth.uid() IS NULL
     OR NOT (public.has_role(auth.uid(), 'admin') OR public.has_role(auth.uid(), 'curator')) THEN
    RAISE EXCEPTION 'Only admins or curators can confirm a species';
  END IF;

  SELECT * INTO _cand FROM public.species_candidates
   WHERE grant_number = _grant_number AND candidate = _candidate;
  IF _cand IS NULL THEN
    RAISE EXCEPTION 'No such candidate: % for %', _candidate, _grant_number;
  END IF;

  SELECT id INTO _pid FROM public.projects WHERE grant_number = _grant_number;
  IF _pid IS NULL THEN
    RAISE EXCEPTION 'No project for grant %', _grant_number;
  END IF;

  SELECT coalesce(u.email, auth.uid()::text) INTO _who FROM auth.users u WHERE u.id = auth.uid();

  -- A SQL-editor proposal has no created_by; its set_actor label names the proposer instead.
  IF _cand.created_by = auth.uid()
     OR (_cand.created_by IS NULL AND coalesce(_who, '') <> ''
         AND strpos(lower(coalesce(_cand.created_via, '')), lower(_who)) > 0) THEN
    RAISE EXCEPTION 'You proposed % for %, so another curator must confirm it', _candidate, _grant_number
      USING ERRCODE = '42501';
  END IF;

  IF _cand.source ~* 'abstract' AND NOT public.species_evidence_in_abstract(_grant_number, _cand.evidence) THEN
    RAISE EXCEPTION '% for % cites the grant abstract, but its evidence is not in the abstract', _candidate, _grant_number
      USING ERRCODE = '23514',
            HINT = 'A curator''s own reading is source ''curator review'' with confidence ''judgment'', which another curator confirms.';
  END IF;

  -- _replace false ADDS the species, for a project that genuinely studies more than one.
  SELECT CASE WHEN _replace THEN ARRAY[_candidate]
              ELSE array_agg(DISTINCT s) END
    INTO _new
    FROM unnest(
      CASE WHEN _replace THEN ARRAY[_candidate]
           ELSE coalesce((SELECT study_species FROM public.projects WHERE id = _pid), '{}') || _candidate
      END) AS s;

  -- trg_projects_human_species_guard refuses this when study_human is false and _candidate is human.
  UPDATE public.projects SET study_species = _new WHERE id = _pid;

  PERFORM public.record_field_provenance(
    'projects', _pid, 'study_species', 'curator_fill', 'confirmed_species_candidate',
    _who, _cand.source, array_to_string(_new, ', '),
    format('Confirmed by %s from %s: "%s"', _who, _cand.source, _cand.evidence));

  RETURN jsonb_build_object('ok', true, 'grant_number', _grant_number,
                            'study_species', _new, 'confirmed_by', _who);
END;
$fn$;

-- ── 3: projects ──────────────────────────────────────────────────────────────────────────────────
-- AFTER, so project_species sees the row as written. A write that leaves both columns as they were
-- is not refused, so an untouched old violation does not block unrelated edits.
CREATE OR REPLACE FUNCTION public.projects_human_species_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _labels text;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF NEW.study_species IS NOT DISTINCT FROM OLD.study_species
       AND NEW.study_human IS NOT DISTINCT FROM OLD.study_human THEN
      RETURN NULL;
    END IF;
  END IF;
  IF NEW.study_human IS FALSE THEN
    SELECT string_agg(DISTINCT ps.recorded_value, ', ') INTO _labels
      FROM public.project_species ps
     WHERE ps.project_id = NEW.id AND ps.canonical_name = 'Homo sapiens';
    IF _labels IS NOT NULL THEN
      RAISE EXCEPTION '% is marked study_human = false, but its species (%) resolve to Homo sapiens', NEW.grant_number, _labels
        USING ERRCODE = '23514',
              HINT = 'If the project studies people, set study_human = true in the same write; if not, remove the species.';
    END IF;
  END IF;
  RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION public.projects_human_species_guard() FROM PUBLIC, anon, authenticated;

CREATE OR REPLACE TRIGGER trg_projects_human_species_guard
  AFTER INSERT OR UPDATE OF study_species, study_human ON public.projects
  FOR EACH ROW EXECUTE FUNCTION public.projects_human_species_guard();

COMMIT;

-- Existing rows that break a rule (left as they are; the rules refuse new writes).
SELECT 'evidence labeled as the abstract is not in it' AS rule, c.grant_number, c.candidate AS detail
  FROM public.species_candidates c
 WHERE c.source ~* 'abstract' AND NOT public.species_evidence_in_abstract(c.grant_number, c.evidence)
UNION ALL
SELECT 'source and confidence do not pair', c.grant_number, c.candidate || ': ' || c.source || ', ' || c.confidence
  FROM public.species_candidates c
 WHERE NOT ((c.source = 'grant abstract (NIH RePORTER)' AND c.confidence IN ('strong', 'needs_choice'))
            OR (c.source = 'curator review' AND c.confidence = 'judgment'))
UNION ALL
SELECT 'study_human = false, a species resolves to Homo sapiens', ps.grant_number, ps.recorded_value
  FROM public.project_species ps
  JOIN public.projects p ON p.id = ps.project_id
 WHERE p.study_human IS FALSE AND ps.canonical_name = 'Homo sapiens'
 ORDER BY 1, 2, 3;
