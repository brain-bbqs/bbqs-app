-- Follow-up to #532 (#527). A grant has one questionnaire and one person filling it in. Once it is
-- started, that person's step stays open until they return it, and every other PI on the grant is
-- excused. "Started" is any filled field, whoever filled it, because a questionnaire can be filled
-- and never returned. Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt.

SELECT public.set_actor('migration:20261130180000_onboarding_questionnaire_owner');

-- Who has taken on a grant's questionnaire: the roster member who returned it, else the one who last
-- wrote a questionnaire field (data_audit_log), else the contact PI. NULL when the roster has none.
CREATE OR REPLACE FUNCTION public.questionnaire_owner(_grant_id uuid)
RETURNS uuid LANGUAGE sql STABLE SET search_path = public AS $fn$
  WITH roster AS (
    SELECT i.id, i.user_id, gi.role,
           array_remove(lower(i.email) || coalesce((SELECT array_agg(lower(x)) FROM unnest(i.secondary_emails) x),
                                                    '{}'::text[]), NULL) AS emails, i.name
      FROM public.grant_investigators gi JOIN public.investigators i ON i.id = gi.investigator_id
     WHERE gi.grant_id = _grant_id
  )
  SELECT coalesce(
    (SELECT r.id FROM roster r JOIN public.projects p ON p.grant_id = _grant_id
      WHERE lower(p.metadata ->> 'questionnaire_submitted_by') = ANY (r.emails) LIMIT 1),
    (SELECT r.id FROM public.projects p
       JOIN public.data_audit_log a ON a.table_name = 'projects' AND a.record_id = p.id::text
       JOIN roster r ON a.actor_id = r.user_id OR lower(a.actor_label) = ANY (r.emails)
      WHERE p.grant_id = _grant_id
        AND EXISTS (SELECT 1 FROM unnest(public.questionnaire_fields()) f
                     WHERE a.new_data -> 'metadata' -> f IS DISTINCT FROM a.old_data -> 'metadata' -> f)
      ORDER BY a.occurred_at DESC LIMIT 1),
    (SELECT r.id FROM roster r WHERE lower(r.role) = 'contact_pi' ORDER BY r.name LIMIT 1));
$fn$;

REVOKE ALL ON FUNCTION public.questionnaire_owner(uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.questionnaire_owner(uuid) TO authenticated, service_role;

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
  _q_done    boolean;
  _q_excused boolean;
  _q_owns    boolean;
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

    -- Done: a grant of theirs is complete, or they returned its questionnaire. Excused: a grant of
    -- theirs was returned, or started by someone else who owns it, and they own no unreturned one.
    IF _r.cl ->> 'data_questionnaire' IN ('pending', 'queued', 'not_started') THEN
      SELECT coalesce(bool_or(q.status = 'complete' OR lower(q.submitted_by) = ANY (_r.emails)), false),
             coalesce(bool_or(q.submitted_by IS NOT NULL
                              OR (q.status = 'partial' AND q.owner IS NOT NULL AND q.owner <> _r.id)), false),
             coalesce(bool_or(q.status = 'partial' AND q.submitted_by IS NULL AND q.owner = _r.id), false)
        INTO _q_done, _q_excused, _q_owns
        FROM (SELECT s.status, s.submitted_by, public.questionnaire_owner(s.grant_id) AS owner
                FROM public.grant_investigators gi
                JOIN public.project_questionnaire_status s ON s.grant_id = gi.grant_id
               WHERE gi.investigator_id = _r.id) q;
      IF _q_done THEN
        _patch := _patch || jsonb_build_object('data_questionnaire', 'done');
      ELSIF _q_excused AND NOT _q_owns THEN
        _patch := _patch || jsonb_build_object('data_questionnaire', 'skipped');
      END IF;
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
SELECT g.grant_number, i.name AS questionnaire_owner
  FROM public.grants g JOIN public.investigators i ON i.id = public.questionnaire_owner(g.id)
 WHERE g.grant_number IN ('U01MH144347', 'R61MH138967', 'R61MH142354');
