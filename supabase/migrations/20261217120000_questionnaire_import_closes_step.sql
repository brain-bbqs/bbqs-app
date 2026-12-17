-- import_questionnaire_response now closes the questionnaire onboarding step itself, and can attribute
-- a response that is already on record.
--
-- U01MH144347's response was imported by migration on 2026-08-26, before questionnaire_submitted_by
-- existed. The step reconciler decides from that key, so the contact PI stayed "stuck" for 130 days and
-- got reminder emails for a form returned in August. Re-importing could not repair it: a call that
-- writes nothing wrote no attribution either.
--
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt. The live body was checked against
-- 20261028120000 (md5 2a98a2429e48fd432379b32e55833476) before this was written.

SELECT public.set_actor('migration:20261217120000_questionnaire_import_closes_step');

CREATE OR REPLACE FUNCTION public.import_questionnaire_response(
  _grant_number     text,
  _respondent_email text,
  _answers          jsonb,
  _submitted_at     timestamptz DEFAULT NULL,
  _response_id      text        DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  _uid      uuid := auth.uid();
  _gn       text := upper(regexp_replace(btrim(coalesce(_grant_number, '')), '-\d+$', ''));
  _resp     text := lower(btrim(coalesce(_respondent_email, '')));
  _n        int;
  _pid      uuid;
  _current  jsonb;
  _key      text;
  _val      jsonb;
  _unknown  text[] := '{}';
  _write    jsonb  := '{}'::jsonb;
  _written  text[] := '{}';
  _skipped  text[] := '{}';
  _same     text[] := '{}';
  _empty    text[] := '{}';
  _recorded boolean;
  _attrib   boolean := false;
  _steps    jsonb;
BEGIN
  IF NOT (public.has_role(_uid, 'admin') OR public.has_role(_uid, 'curator')) THEN
    RAISE EXCEPTION 'Only admins or curators can import questionnaire responses';
  END IF;
  IF _resp !~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$' THEN
    RAISE EXCEPTION 'A valid respondent email is required';
  END IF;
  IF _answers IS NULL OR jsonb_typeof(_answers) <> 'object' THEN
    RAISE EXCEPTION 'answers must be a JSON object of questionnaire key -> value';
  END IF;

  SELECT array_agg(k ORDER BY k) INTO _unknown
    FROM jsonb_object_keys(_answers) AS k
   WHERE NOT (k = ANY (public.questionnaire_metadata_keys()));
  IF coalesce(array_length(_unknown, 1), 0) > 0 THEN
    RAISE EXCEPTION 'Not questionnaire keys (nothing written): %', array_to_string(_unknown, ', ')
      USING HINT = 'Valid keys: SELECT unnest(public.questionnaire_metadata_keys())';
  END IF;

  SELECT count(*) INTO _n FROM public.projects WHERE grant_number = _gn;
  IF _n = 0 THEN RAISE EXCEPTION 'No project for grant %', _gn; END IF;
  IF _n > 1 THEN RAISE EXCEPTION 'Grant % has % project rows; resolve that first', _gn, _n; END IF;
  SELECT id, coalesce(metadata, '{}'::jsonb) INTO _pid, _current
    FROM public.projects WHERE grant_number = _gn;

  IF _response_id IS NOT NULL AND _current ->> 'questionnaire_response_id' = _response_id THEN
    RETURN jsonb_build_object('ok', true, 'already_imported', true, 'grant_number', _gn,
                              'response_id', _response_id);
  END IF;

  FOR _key, _val IN SELECT key, value FROM jsonb_each(_answers) ORDER BY key LOOP
    IF NOT public.jsonb_is_answered(_val) THEN
      _empty := _empty || _key;
    ELSIF public.jsonb_is_answered(_current -> _key) THEN
      _skipped := _skipped || _key;
      IF _current -> _key = _val THEN
        _same := _same || _key;
      END IF;
    ELSE
      _write := _write || jsonb_build_object(_key, _val);
      _written := _written || _key;
    END IF;
  END LOOP;

  -- Nothing new and every answer identical to what is stored: this response is the one on record.
  -- A different respondent's answers would differ somewhere, so they cannot claim it.
  _recorded := coalesce(array_length(_written, 1), 0) = 0
               AND coalesce(array_length(_same, 1), 0) > 0
               AND array_length(_same, 1) = array_length(_skipped, 1);

  IF (coalesce(array_length(_written, 1), 0) > 0 OR _recorded)
     AND NOT public.jsonb_is_answered(_current -> 'questionnaire_submitted_by') THEN
    _write := _write || jsonb_build_object(
      'questionnaire_submitted_by', _resp,
      'questionnaire_submitted_at', to_jsonb(coalesce(_submitted_at, now())));
    IF _response_id IS NOT NULL THEN
      _write := _write || jsonb_build_object('questionnaire_response_id', _response_id);
    END IF;
    _attrib := true;
  END IF;

  IF _write <> '{}'::jsonb THEN
    -- The respondent authored these values; the trigger records each changed key against them.
    PERFORM public.set_actor(_resp);
    PERFORM public.set_source_class('questionnaire');
    UPDATE public.projects
       SET metadata = _current || _write,
           last_edited_by = _resp
     WHERE id = _pid;
  END IF;

  -- The step is decided from the attribution, so close it now rather than leave it to whoever
  -- remembers. The checklist write is the importer's, not the respondent's.
  IF public.jsonb_is_answered((_current || _write) -> 'questionnaire_submitted_by') THEN
    PERFORM public.set_actor('import_questionnaire_response');
    PERFORM public.set_source_class('');
    _steps := public.reconcile_onboarding_steps('{}'::jsonb) -> 'steps_resolved';
  END IF;

  RETURN jsonb_build_object(
    'ok', true,
    'grant_number', _gn,
    'project_id', _pid,
    'respondent', _resp,
    'written', to_jsonb(_written),
    'skipped_already_answered', to_jsonb(_skipped),
    'already_recorded', to_jsonb(_same),
    'ignored_empty', to_jsonb(_empty),
    'attributed', _attrib,
    'submitted_by', (_current || _write) ->> 'questionnaire_submitted_by',
    'steps_resolved', coalesce(_steps, '{}'::jsonb)
  );
END;
$$;

GRANT EXECUTE ON FUNCTION public.import_questionnaire_response(text, text, jsonb, timestamptz, text) TO authenticated;

-- The 2026-08-26 import reached the database through a clipboard that decoded its UTF-8 as
-- Windows-1252, turning one em dash into three characters. It is the only such value in
-- projects.metadata. Escapes keep this file ASCII, so no clipboard can do that to it.
SELECT public.set_source_class('questionnaire');
UPDATE public.projects
   SET metadata = jsonb_set(metadata, '{reuse_data_origins}',
         jsonb_build_array(E'None \u2014 only self-generated', 'Self previous experiments', 'Project internal'))
 WHERE grant_number = 'U01MH144347'
   AND metadata -> 'reuse_data_origins' ->> 0 = E'None \u00e2\u20ac\u201d only self-generated';

-- Verify
SELECT position('reconcile_onboarding_steps' IN pg_get_functiondef(
         'public.import_questionnaire_response(text,text,jsonb,timestamptz,text)'::regprocedure)) > 0
         AS closes_step;                                                         -- expect true
SELECT metadata -> 'reuse_data_origins' ->> 0 = E'None \u2014 only self-generated' AS reuse_fixed
  FROM public.projects WHERE grant_number = 'U01MH144347';                       -- expect true
