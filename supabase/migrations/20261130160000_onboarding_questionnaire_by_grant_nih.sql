-- Follow-up to #527. Two onboarding steps still held people who had nothing left to do:
--   data_questionnaire  one questionnaire per grant, so once anyone on the grant returns it or starts
--                       it, every PI on that grant is clear. "partial" alone is not that signal: 17 of
--                       20 partial questionnaires were filled by imports, with no person behind them.
--   NIH staff           on no grant, so no grant, questionnaire or group step applies to them.
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt.

SELECT public.set_actor('migration:20261130160000_onboarding_questionnaire_by_grant_nih');

CREATE OR REPLACE FUNCTION public.reconcile_onboarding_steps(_in_groups jsonb DEFAULT '{}'::jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _claims  jsonb := nullif(current_setting('request.jwt.claims', true), '')::jsonb;
  _r       record;
  _patch   jsonb;
  _k       text;
  _in      boolean;
  _slack   boolean;
  _nih     boolean;
  _people  int := 0;
  _counts  jsonb := '{}'::jsonb;
  _groups  jsonb := coalesce(_in_groups, '{}'::jsonb);
BEGIN
  IF NOT (coalesce(_claims ->> 'role', '') = 'service_role'
          OR _claims IS NULL
          OR (auth.uid() IS NOT NULL AND public.is_curator_or_admin(auth.uid()))) THEN
    RAISE EXCEPTION 'Only curators, admins or the service role can reconcile onboarding';
  END IF;
  IF auth.uid() IS NULL THEN
    PERFORM public.set_actor('reconcile_onboarding_steps');
  END IF;

  FOR _r IN
    SELECT i.id, i.user_id, i.role, i.onboarding_checklist AS cl,
           array_remove(lower(i.email) || coalesce((SELECT array_agg(lower(x)) FROM unnest(i.secondary_emails) x),
                                                    '{}'::text[]), NULL) AS emails
      FROM public.investigators i
     WHERE i.onboarding_completed_at IS NULL
       AND i.onboarding_checklist ->> 'pre_check' = 'done'
       AND coalesce(i.onboarding_checklist ->> 'status', '') <> 'offboarded'
     ORDER BY i.id
       FOR UPDATE
  LOOP
    _patch := '{}'::jsonb;
    _slack := EXISTS (SELECT 1 FROM public.slack_channel_members m WHERE lower(m.email) = ANY (_r.emails));

    IF _r.cl ->> 'slack' IN ('pending', 'queued', 'not_started') AND _slack THEN
      _patch := _patch || jsonb_build_object('slack', 'done');
    END IF;

    IF _r.cl ->> 'welcome_email' IN ('pending', 'queued', 'not_started')
       AND (_r.user_id IS NOT NULL
            OR _slack
            OR EXISTS (SELECT 1 FROM public.access_requests a
                        WHERE lower(a.email) = ANY (_r.emails) AND a.status = 'approved')) THEN
      _patch := _patch || jsonb_build_object('welcome_email', 'skipped');
    END IF;

    IF _r.cl ->> 'grant_link' IN ('pending', 'queued', 'not_started') THEN
      IF EXISTS (SELECT 1 FROM public.grant_investigators gi WHERE gi.investigator_id = _r.id) THEN
        _patch := _patch || jsonb_build_object('grant_link', 'done');
      ELSIF NOT (_r.cl ? 'pi_group') THEN
        _patch := _patch || jsonb_build_object('grant_link', 'skipped');
      END IF;
    END IF;

    -- Returned: the project names a submitter. Started: someone on that grant's roster wrote a
    -- questionnaire field (data_audit_log; the form import does not always name the submitter).
    IF _r.cl ->> 'data_questionnaire' IN ('pending', 'queued', 'not_started')
       AND EXISTS (
         SELECT 1 FROM public.grant_investigators gi
           JOIN public.project_questionnaire_status s ON s.grant_id = gi.grant_id
          WHERE gi.investigator_id = _r.id
            AND (s.status = 'complete'
                 OR s.submitted_by IS NOT NULL
                 OR EXISTS (
                   SELECT 1 FROM public.data_audit_log a
                     JOIN public.grant_investigators m ON m.grant_id = gi.grant_id
                     JOIN public.investigators p ON p.id = m.investigator_id
                    WHERE a.table_name = 'projects' AND a.record_id = s.project_id::text
                      AND (a.actor_id = p.user_id
                           OR lower(a.actor_label) = lower(p.email)
                           OR lower(a.actor_label) = ANY (SELECT lower(x) FROM unnest(p.secondary_emails) x))
                      AND EXISTS (SELECT 1 FROM unnest(public.questionnaire_fields()) f
                                   WHERE a.new_data -> 'metadata' -> f IS DISTINCT FROM a.old_data -> 'metadata' -> f)))) THEN
      _patch := _patch || jsonb_build_object('data_questionnaire', 'done');
    END IF;

    FOREACH _k IN ARRAY ARRAY['consortium_group', 'pi_group', 'young_investigators_group'] LOOP
      IF _r.cl ->> _k IN ('pending', 'queued', 'not_started') AND jsonb_typeof(_groups -> _k) = 'array' THEN
        SELECT EXISTS (SELECT 1 FROM jsonb_array_elements_text(_groups -> _k) g WHERE lower(g) = ANY (_r.emails))
          INTO _in;
        IF _in THEN
          _patch := _patch || jsonb_build_object(_k, 'done');
        END IF;
      END IF;
    END LOOP;

    _nih := NOT EXISTS (SELECT 1 FROM public.grant_investigators gi WHERE gi.investigator_id = _r.id)
            AND (_r.role ~* '\mnih\M' OR EXISTS (SELECT 1 FROM unnest(_r.emails) e WHERE e ~ '[@.]nih\.gov$'));
    IF _nih THEN
      SELECT _patch || coalesce(jsonb_object_agg(e.k, 'skipped'::text), '{}'::jsonb) INTO _patch
        FROM jsonb_each_text(_r.cl) e(k, v)
       WHERE e.v IN ('pending', 'queued', 'not_started')
         AND e.k NOT IN ('wg_groups', 'working_groups')
         AND NOT (_patch ? e.k);
    END IF;

    IF _patch <> '{}'::jsonb THEN
      UPDATE public.investigators SET onboarding_checklist = onboarding_checklist || _patch WHERE id = _r.id;
      _people := _people + 1;
      FOR _k IN SELECT jsonb_object_keys(_patch) LOOP
        _counts := jsonb_set(_counts, ARRAY[_k], to_jsonb(coalesce((_counts ->> _k)::int, 0) + 1));
      END LOOP;
    END IF;
  END LOOP;

  RETURN jsonb_build_object(
    'ok', true,
    'people_updated', _people,
    'steps_resolved', _counts,
    'groups_checked', (SELECT coalesce(jsonb_agg(k ORDER BY k), '[]'::jsonb) FROM jsonb_object_keys(_groups) k),
    'in_pipeline', (SELECT count(*) FROM public.onboarding_pipeline),
    'stuck', (SELECT count(*) FROM public.onboarding_pipeline WHERE is_stuck));
END;
$fn$;

REVOKE ALL ON FUNCTION public.reconcile_onboarding_steps(jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.reconcile_onboarding_steps(jsonb) TO authenticated, service_role;

-- ── Check (read-only) ────────────────────────────────────────────────────────────────────
SELECT proname FROM pg_proc WHERE proname = 'reconcile_onboarding_steps';
