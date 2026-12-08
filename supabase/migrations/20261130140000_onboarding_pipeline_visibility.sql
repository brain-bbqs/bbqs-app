-- Follow-up to #527. After the first reconcile, 13 people with open steps were in no list: never
-- completed, never stuck. 9 of them were held only by grant_link, a step onboard_member now seeds
-- for PIs alone. Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt.

SELECT public.set_actor('migration:20261130140000_onboarding_pipeline_visibility');

-- One rule added to 20261130120000: grant_link is skipped when the checklist has no pi_group step,
-- because onboard_member seeds the two together. Those checklists predate the PI-only rule.
CREATE OR REPLACE FUNCTION public.reconcile_onboarding_steps(_in_groups jsonb DEFAULT '{}'::jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _claims  jsonb := nullif(current_setting('request.jwt.claims', true), '')::jsonb;
  _r       record;
  _patch   jsonb;
  _k       text;
  _in      boolean;
  _slack   boolean;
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
    SELECT i.id, i.user_id, i.onboarding_checklist AS cl,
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

    IF _r.cl ->> 'data_questionnaire' IN ('pending', 'queued', 'not_started')
       AND EXISTS (SELECT 1 FROM public.grant_investigators gi
                     JOIN public.project_questionnaire_status s ON s.grant_id = gi.grant_id
                    WHERE gi.investigator_id = _r.id AND s.status = 'complete') THEN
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

-- The final SELECT used to keep only people with a grant or a pending step. base already limits the
-- view to people who began onboarding, so that filter hid only real people with not_started steps.
CREATE OR REPLACE VIEW public.onboarding_pipeline
WITH (security_invoker = true)
AS
WITH base AS (
  SELECT i.id, i.name, i.email, i.role, i.working_groups, i.created_at,
         i.onboarding_checklist AS checklist,
         i.last_reminder_sent_at, coalesce(i.reminder_count, 0) AS reminder_count,
         -- The clock: when onboarding began, else the record's own age when we cannot know.
         coalesce(
           nullif(i.onboarding_checklist ->> 'started_at', '')::timestamptz,
           i.created_at
         ) AS clock_from,
         coalesce((SELECT count(*) FROM public.grant_investigators gi WHERE gi.investigator_id = i.id), 0) AS live_grant_count
  FROM public.investigators i
  WHERE i.onboarding_completed_at IS NULL
    AND i.onboarding_checklist ->> 'pre_check' = 'done'
    AND coalesce(i.onboarding_checklist ->> 'status', '') <> 'offboarded'
),
steps AS (
  SELECT b.id,
    count(*) FILTER (
      WHERE kv.key <> 'pre_check'
        AND kv.value IN ('done','skipped','pending','queued','not_started')
    ) AS steps_total,
    count(*) FILTER (
      WHERE kv.key <> 'pre_check'
        AND kv.value IN ('done','skipped')
    ) AS steps_done,
    count(*) FILTER (
      WHERE kv.key NOT IN ('pre_check','wg_groups','working_groups')
        AND kv.value IN ('pending','queued','not_started')
    ) AS required_incomplete,
    count(*) FILTER (
      WHERE kv.key <> 'pre_check'
        AND kv.value IN ('pending','queued')
    ) AS steps_in_flight
  FROM base b
  LEFT JOIN LATERAL jsonb_each_text(b.checklist) AS kv ON true
  GROUP BY b.id
)
SELECT b.id, b.name, b.email, b.role, b.working_groups, b.created_at, b.checklist, b.live_grant_count,
  floor(extract(epoch FROM (now() - b.clock_from)) / 86400)::int AS days_since_created,
  coalesce(s.steps_done, 0) AS steps_done,
  coalesce(s.steps_total, 0) AS steps_total,
  (floor(extract(epoch FROM (now() - b.clock_from)) / 86400) > 14
     AND coalesce(s.required_incomplete, 0) > 0) AS is_stuck,
  b.last_reminder_sent_at,
  b.reminder_count
FROM base b JOIN steps s ON s.id = b.id;

-- No client writes through a view (tests/guards/view-write-privileges). 20261117174500 took the write
-- privileges from every view that existed and CREATE OR REPLACE keeps a view's grants, so on a
-- database where that migration has run this changes nothing. Who reads the view is left as it is.
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE public.onboarding_pipeline FROM anon, authenticated;

COMMENT ON VIEW public.onboarding_pipeline IS
  'Everyone whose onboarding is open: began (pre_check done), not completed, not offboarded. days_since_created and is_stuck measure from onboarding_checklist->>started_at, falling back to investigators.created_at. A checklist entry counts as a step only when its VALUE is a status. security_invoker: investigators RLS gates visibility.';

-- ── Check (read-only) ────────────────────────────────────────────────────────────────────
SELECT count(*) AS in_pipeline, count(*) FILTER (WHERE is_stuck) AS stuck FROM public.onboarding_pipeline;
