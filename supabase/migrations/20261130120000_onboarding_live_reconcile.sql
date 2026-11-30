-- Onboarding steps follow live state (#527). Every step was a flag only a person could set, so it
-- went stale the moment the real system moved on: on 2026-11-30 all 44 people in the pipeline were
-- "stuck", 37 of 39 open Slack steps belonged to people already in Slack, and every open Google
-- Group step belonged to someone already in the group.
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt.

SELECT public.set_actor('migration:20261130120000_onboarding_live_reconcile');

-- Resolves open steps from the systems of record and never reopens one. Group membership lives in
-- Google, not here, so group-audit passes it in: {"consortium_group": [emails], "pi_group": [...],
-- "young_investigators_group": [...]}. A step a checklist does not have is never added.
--   slack               done when the person is in any surveyed channel (slack_channel_members).
--                       Joining is up to them, so an admin marks it done once the invite is sent.
--   welcome_email       skipped when they reached BBQS another way: signed in, an approved access
--                       request (which sends its own email), or already in Slack.
--   grant_link          done when they are on a grant roster.
--   data_questionnaire  done when a grant they are on has a complete questionnaire.
--   *_group             done when Google lists them under any address we hold.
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

    IF _r.cl ->> 'grant_link' IN ('pending', 'queued', 'not_started')
       AND EXISTS (SELECT 1 FROM public.grant_investigators gi WHERE gi.investigator_id = _r.id) THEN
      _patch := _patch || jsonb_build_object('grant_link', 'done');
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

-- send-welcome-email calls this after a successful send, under the caller's identity, so every
-- path that sends the email (console wizard, MCP, cron) closes the step, not only the wizard.
CREATE OR REPLACE FUNCTION public.mark_welcome_email_sent(_email text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _claims jsonb := nullif(current_setting('request.jwt.claims', true), '')::jsonb;
  _em     text := lower(btrim(coalesce(_email, '')));
  _n      int;
BEGIN
  IF NOT (coalesce(_claims ->> 'role', '') = 'service_role'
          OR _claims IS NULL
          OR (auth.uid() IS NOT NULL AND public.is_curator_or_admin(auth.uid()))) THEN
    RAISE EXCEPTION 'Only curators, admins or the service role can mark a welcome email sent';
  END IF;
  IF auth.uid() IS NULL THEN
    PERFORM public.set_actor('send-welcome-email');
  END IF;

  UPDATE public.investigators i
     SET onboarding_checklist = i.onboarding_checklist || '{"welcome_email": "done"}'::jsonb
   WHERE (lower(i.email) = _em OR _em = ANY (SELECT lower(x) FROM unnest(i.secondary_emails) x))
     AND i.onboarding_checklist ? 'welcome_email'
     AND i.onboarding_checklist ->> 'welcome_email' <> 'done';
  GET DIAGNOSTICS _n = ROW_COUNT;
  RETURN jsonb_build_object('ok', true, 'marked', _n);
END;
$fn$;

REVOKE ALL ON FUNCTION public.mark_welcome_email_sent(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.mark_welcome_email_sent(text) TO authenticated, service_role;

-- After the 07:00 Slack survey, so the channel membership it reads is the day's.
SELECT cron.unschedule('onboarding-reconcile-daily')
 WHERE EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'onboarding-reconcile-daily');
SELECT cron.schedule('onboarding-reconcile-daily', '20 7 * * *',
  $cron$SELECT public.cron_invoke('group-audit', '{"action": "reconcile"}'::jsonb, NULL, 120000);$cron$);

-- ── Check (read-only) ────────────────────────────────────────────────────────────────────
SELECT proname FROM pg_proc
 WHERE proname IN ('reconcile_onboarding_steps', 'mark_welcome_email_sent') ORDER BY proname;
SELECT jobname, schedule FROM cron.job WHERE jobname = 'onboarding-reconcile-daily';
