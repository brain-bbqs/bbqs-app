-- PIs see and manage their own grant's team from the dashboard (#549).
--
-- Includes 20261119170000_onboard_collaborator, which was never applied: on 2026-12-08 the live
-- onboard_member and role_label_from_token were still 20260811120000's. Do not apply that file
-- after this one; it would put back an onboard_member without the PI path.
--
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt.
BEGIN;
SELECT public.set_actor('migration:20261208120000_pi_team_management');

-- The live bodies this file was written against (md5 of prosrc, read 2026-12-08). Anything else
-- means someone changed them since; stop rather than overwrite that.
DO $guard$
DECLARE r record;
BEGIN
  FOR r IN SELECT p.oid::regprocedure::text AS sig, md5(p.prosrc) AS h FROM pg_proc p
            WHERE p.oid IN ('public.onboard_member(text, text, text, text[], text, text, uuid, text[])'::regprocedure,
                            'public.offboard_member(uuid, uuid)'::regprocedure,
                            'public.role_label_from_token(text)'::regprocedure) LOOP
    IF r.h NOT IN ('0a95a68ac8c45d3af2713d74655dd7dc',   -- onboard_member, 20260811120000
                   '831670762e34238c94016fd3d98c1e35',   -- offboard_member, 20260810120000
                   'bef515addd0061cb9d500b98f9955b9a')   -- role_label_from_token, 20260811120000
       AND position('app.pi_team_grant' IN (SELECT prosrc FROM pg_proc WHERE oid = r.sig::regprocedure)) = 0
       AND position('''collaborator''' IN (SELECT prosrc FROM pg_proc WHERE oid = r.sig::regprocedure)) = 0 THEN
      RAISE EXCEPTION '% changed since 2026-12-08 (md5 %); nothing applied', r.sig, r.h;
    END IF;
  END LOOP;
END
$guard$;

-- From 20261119170000: collaborator is a role people can be onboarded with.
CREATE OR REPLACE FUNCTION public.role_label_from_token(_role text)
RETURNS text LANGUAGE sql IMMUTABLE AS $fn$
  SELECT CASE lower(btrim(coalesce(_role, '')))
    WHEN 'pi'               then 'Principal Investigator (PI)'
    WHEN 'contact_pi'       then 'Principal Investigator (PI)'
    WHEN 'co_pi'            then 'Principal Investigator (PI)'
    WHEN 'mpi'              then 'Principal Investigator (PI)'
    WHEN 'co-investigator'  then 'Co-Investigator'
    WHEN 'co_investigator'  then 'Co-Investigator'
    WHEN 'postdoc'          then 'Postdoc/Grad Student'
    WHEN 'graduate_student' then 'Postdoc/Grad Student'
    WHEN 'grad_student'     then 'Postdoc/Grad Student'
    WHEN 'grad student'     then 'Postdoc/Grad Student'
    WHEN 'research_staff'   then 'Research Staff (Scientist and others)'
    WHEN 'data_manager'     then 'Data Manager'
    WHEN 'project_manager'  then 'Project Manager'
    WHEN 'nih_program'      then 'NIH Program'
    WHEN 'collaborator'     then 'Collaborator'
    ELSE NULL                          -- not a machine token: leave the free text alone
  END
$fn$;

-- Who counts as a PI on a grant: the roster's NIH PI roles, the same set as pi@ and the data
-- questionnaire. co-investigator is not one.
CREATE OR REPLACE FUNCTION public.is_pi_role(_role text)
RETURNS boolean LANGUAGE sql IMMUTABLE AS $fn$
  SELECT lower(btrim(coalesce(_role, ''))) IN ('pi', 'contact_pi', 'co_pi', 'mpi')
$fn$;

CREATE OR REPLACE FUNCTION public.is_grant_pi(_grant_id uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $fn$
  SELECT auth.uid() IS NOT NULL AND EXISTS (
    SELECT 1 FROM public.grant_investigators gi
      JOIN public.investigators i ON i.id = gi.investigator_id
     WHERE gi.grant_id = _grant_id AND i.user_id = auth.uid() AND public.is_pi_role(gi.role))
$fn$;

-- 20261119170000's body; only the permission check differs.
CREATE OR REPLACE FUNCTION public.onboard_member(
  _email text, _name text, _role text DEFAULT 'research_staff',
  _working_groups text[] DEFAULT '{}', _pending_role text DEFAULT NULL,
  _institution text DEFAULT NULL, _grant_id uuid DEFAULT NULL,
  _secondary_emails text[] DEFAULT '{}'
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
  _uid uuid := auth.uid();
  _email_n text := lower(trim(_email));
  _role_n text := lower(trim(coalesce(_role, '')));
  _pending app_role;
  _inv_id uuid; _existing jsonb; _seed jsonb; _merged jsonb;
  _is_pi boolean; _is_trainee boolean; _grant_linked boolean := false;
  _sec text[] := coalesce(_secondary_emails, '{}');
  _name_n text;
  _stub_id uuid;
  _reconciled text := NULL;   -- 'adopted_stub' | 'merged_stub' | NULL
BEGIN
  -- pi_onboard_team_member sets app.pi_team_grant for this call only, once it has checked that the
  -- caller is a PI on that grant and the role is not a PI role.
  IF NOT (public.has_role(_uid, 'admin') OR public.has_role(_uid, 'curator')
          OR (_grant_id IS NOT NULL AND _pending_role IS NULL
              AND current_setting('app.pi_team_grant', true) = _grant_id::text)) THEN
    RAISE EXCEPTION 'Only admins or curators can onboard members';
  END IF;
  IF _email_n = '' OR _email_n !~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$' THEN
    RAISE EXCEPTION 'A valid email is required';
  END IF;
  IF coalesce(trim(_name), '') = '' THEN RAISE EXCEPTION 'A name is required'; END IF;

  _role_n := CASE _role_n
    WHEN 'pi' THEN 'PI' WHEN 'contact_pi' THEN 'contact_pi' WHEN 'co_pi' THEN 'co_pi'
    WHEN 'mpi' THEN 'mpi' WHEN 'co-investigator' THEN 'co-investigator' WHEN 'co_investigator' THEN 'co-investigator'
    WHEN 'postdoc' THEN 'postdoc' WHEN 'graduate_student' THEN 'graduate_student' WHEN 'grad_student' THEN 'graduate_student'
    WHEN 'research_staff' THEN 'research_staff' WHEN 'data_manager' THEN 'data_manager' WHEN 'project_manager' THEN 'project_manager'
    WHEN 'nih_program' THEN 'nih_program' WHEN 'admin' THEN 'admin' WHEN 'other' THEN 'other'
    WHEN 'collaborator' THEN 'collaborator'
    ELSE 'research_staff' END;
  _is_pi := _role_n IN ('PI', 'contact_pi', 'co_pi', 'mpi', 'co-investigator');
  _is_trainee := _role_n IN ('postdoc', 'graduate_student');
  _pending := CASE lower(coalesce(_pending_role, ''))
    WHEN 'admin' THEN 'admin'::app_role WHEN 'curator' THEN 'curator'::app_role ELSE NULL END;

  IF _grant_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.grants WHERE id = _grant_id) THEN
    RAISE EXCEPTION 'Grant % not found', _grant_id;
  END IF;

  SELECT id, onboarding_checklist INTO _inv_id, _existing
    FROM public.investigators WHERE lower(email) = _email_n LIMIT 1;

  -- Find an email-less twin of this person (a RePORTER import stub). Whitespace runs are collapsed
  -- and case is folded, because that is exactly how the stubs differ from a hand-typed name.
  -- Prefer the candidate carrying grant-roster rows, then the oldest: those are the rows other
  -- tables already point at, so adopting them preserves history instead of orphaning it.
  _name_n := lower(regexp_replace(btrim(_name), '[[:space:]]+', ' ', 'g'));
  SELECT i.id INTO _stub_id
    FROM public.investigators i
   WHERE (i.email IS NULL OR btrim(i.email) = '')
     AND lower(regexp_replace(btrim(i.name), '[[:space:]]+', ' ', 'g')) = _name_n
     AND (_inv_id IS NULL OR i.id <> _inv_id)
   ORDER BY (SELECT count(*) FROM public.grant_investigators g WHERE g.investigator_id = i.id) DESC,
            i.created_at ASC
   LIMIT 1;

  IF _inv_id IS NULL AND _stub_id IS NOT NULL THEN
    -- ADOPT: this person is already in the table without an email. Claim that row.
    _inv_id := _stub_id;
    _reconciled := 'adopted_stub';
    SELECT onboarding_checklist INTO _existing FROM public.investigators WHERE id = _inv_id;
    -- A welcome cannot have been delivered to a record that had no address.
    _existing := coalesce(_existing, '{}'::jsonb) - 'welcome_email';

  ELSIF _inv_id IS NOT NULL AND _stub_id IS NOT NULL THEN
    -- MERGE: repoint every referencing row onto the emailed keeper, skipping pairs it already has
    -- (each target has a composite unique key, so a blind UPDATE would collide). Anything left
    -- behind is removed by the CASCADE on the DELETE below.
    UPDATE public.grant_investigators gi SET investigator_id = _inv_id
     WHERE gi.investigator_id = _stub_id
       AND NOT EXISTS (SELECT 1 FROM public.grant_investigators k
                        WHERE k.investigator_id = _inv_id AND k.grant_id = gi.grant_id);
    UPDATE public.investigator_organizations io SET investigator_id = _inv_id
     WHERE io.investigator_id = _stub_id
       AND NOT EXISTS (SELECT 1 FROM public.investigator_organizations k
                        WHERE k.investigator_id = _inv_id AND k.organization_id = io.organization_id);
    UPDATE public.personality_scores ps SET investigator_id = _inv_id
     WHERE ps.investigator_id = _stub_id
       AND NOT EXISTS (SELECT 1 FROM public.personality_scores k WHERE k.investigator_id = _inv_id);

    DELETE FROM public.investigators WHERE id = _stub_id;   -- before any rename (23505 guard)
    _reconciled := 'merged_stub';
  END IF;

  IF _inv_id IS NULL THEN
    INSERT INTO public.investigators (name, email, role, working_groups, pending_role, institution, secondary_emails)
    VALUES (trim(_name), _email_n, public.role_label_from_token(_role_n), _working_groups, _pending, nullif(trim(_institution), ''),
            CASE WHEN array_length(_sec, 1) > 0 THEN _sec ELSE NULL END)
    RETURNING id INTO _inv_id;
  ELSE
    UPDATE public.investigators SET
      name = coalesce(nullif(trim(_name), ''), name),
      email = _email_n,                      -- required on the ADOPT path; a no-op when matched by email
      -- PROJECT role belongs in grant_investigators (set below), NOT here. This column is a
      -- free-text consortium/career label, and writing the token put contact_pi/co_pi on five
      -- profiles (issue #283). Fill it only when EMPTY: an existing value may be a curated
      -- service role like "Working Group Chair" that an onboard must not overwrite.
      role = coalesce(nullif(btrim(role), ''), public.role_label_from_token(_role_n)),
      working_groups = _working_groups,
      pending_role = coalesce(_pending, pending_role),
      institution = coalesce(nullif(trim(_institution), ''), institution),
      secondary_emails = CASE WHEN array_length(_sec, 1) > 0 THEN _sec ELSE secondary_emails END
    WHERE id = _inv_id;
  END IF;

  IF _grant_id IS NOT NULL THEN
    INSERT INTO public.grant_investigators (grant_id, investigator_id, role)
    VALUES (_grant_id, _inv_id, _role_n) ON CONFLICT DO NOTHING;
    _grant_linked := true;
  END IF;

  -- Base steps for everyone. data_questionnaire is added ONLY for PI roles (fix P6-A).
  _seed := jsonb_build_object('pre_check','done','kg_created','done','consortium_group','done',
                              'welcome_email','not_started','slack','not_started');
  IF public.role_owns_questionnaire(_role_n) THEN
    _seed := _seed || jsonb_build_object('data_questionnaire', 'not_started');
  END IF;
  IF _is_pi THEN _seed := _seed || jsonb_build_object('pi_group', 'done'); END IF;
  IF _is_trainee THEN _seed := _seed || jsonb_build_object('young_investigators_group', 'done'); END IF;
  IF coalesce(array_length(_working_groups, 1), 0) > 0 THEN _seed := _seed || jsonb_build_object('wg_groups', 'done'); END IF;
  IF _grant_linked THEN _seed := _seed || jsonb_build_object('grant_link', 'done');
  ELSIF _is_pi THEN _seed := _seed || jsonb_build_object('grant_link', 'not_started'); END IF;

  -- An adopted stub may already carry a grant roster row even when the wizard passed no grant.
  IF NOT _grant_linked AND EXISTS (
    SELECT 1 FROM public.grant_investigators g WHERE g.investigator_id = _inv_id
  ) THEN
    _seed := _seed || jsonb_build_object('grant_link', 'done');
    _grant_linked := true;
  END IF;

  _existing := coalesce(_existing, '{}'::jsonb) - 'status' - 'offboarded_at';
  IF NOT public.role_owns_questionnaire(_role_n) THEN _existing := _existing - 'data_questionnaire'; END IF;

  SELECT coalesce(jsonb_object_agg(k, val), '{}'::jsonb) INTO _merged
  FROM (
    SELECT k, CASE WHEN (_existing ? k) AND public.onboarding_status_rank(_existing ->> k) >= public.onboarding_status_rank(_seed ->> k)
                   THEN _existing -> k ELSE _seed -> k END AS val
    FROM (SELECT jsonb_object_keys(_existing) AS k UNION SELECT jsonb_object_keys(_seed) AS k) keys
  ) m;

  UPDATE public.investigators SET onboarding_checklist = _merged, onboarding_completed_at = NULL WHERE id = _inv_id;

  RETURN jsonb_build_object('ok', true, 'investigator_id', _inv_id, 'email', _email_n,
                            'role', _role_n, 'grant_linked', _grant_linked,
                            'reconciled', _reconciled, 'checklist', _merged);
END;
$$;

-- 20260810120000's body; only the permission check differs.
CREATE OR REPLACE FUNCTION public.offboard_member(
  _investigator_id uuid,
  _grant_id        uuid DEFAULT NULL   -- NULL = leaving the consortium entirely (all grants)
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
  _uid uuid := auth.uid();
  _email text;
  _name text;
  _wgs text[];
  _removed int := 0;
  _remaining_roles text[];
  _remaining_grants text[];
  _full boolean;
  _groups text[] := '{}';
BEGIN
  -- pi_offboard_team_member sets app.pi_team_grant for this call only, once it has checked that the
  -- caller is a PI on that grant and the member is not.
  IF NOT (public.has_role(_uid, 'admin') OR public.has_role(_uid, 'curator')
          OR (_grant_id IS NOT NULL
              AND current_setting('app.pi_team_grant', true) = _grant_id::text)) THEN
    RAISE EXCEPTION 'Only admins or curators can offboard members';
  END IF;

  SELECT email, name, coalesce(working_groups, '{}')
    INTO _email, _name, _wgs
  FROM public.investigators WHERE id = _investigator_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Investigator % not found', _investigator_id;
  END IF;

  -- 1. Remove the roster row(s) for the grant being left (or all rows for a full departure).
  IF _grant_id IS NULL THEN
    DELETE FROM public.grant_investigators WHERE investigator_id = _investigator_id;
  ELSE
    DELETE FROM public.grant_investigators
     WHERE investigator_id = _investigator_id AND grant_id = _grant_id;
  END IF;
  GET DIAGNOSTICS _removed = ROW_COUNT;

  -- 2. What still justifies access?
  SELECT coalesce(array_agg(DISTINCT gi.role), '{}'),
         coalesce(array_agg(DISTINCT g.grant_number), '{}')
    INTO _remaining_roles, _remaining_grants
  FROM public.grant_investigators gi
  JOIN public.grants g ON g.id = gi.grant_id
  WHERE gi.investigator_id = _investigator_id;

  _full := coalesce(array_length(_remaining_grants, 1), 0) = 0;

  -- 3. Which Google Groups are no longer justified.
  IF _full THEN
    _groups := ARRAY['consortium@brain-bbqs.org', 'pi@brain-bbqs.org', 'young-investigators@brain-bbqs.org'];
    _groups := _groups || coalesce((
      SELECT array_agg('wg-' || lower(replace(wg, 'WG-', '')) || '@brain-bbqs.org')
      FROM unnest(_wgs) wg
    ), '{}');
  ELSE
    -- Partial departure: consortium@ and the wg-*@ lists stay (a grant remains). Only the
    -- ROLE-derived lists can lapse.
    IF NOT EXISTS (SELECT 1 FROM unnest(_remaining_roles) r
                    WHERE lower(r) IN ('pi', 'contact_pi', 'co_pi', 'mpi')) THEN
      _groups := _groups || ARRAY['pi@brain-bbqs.org'];
    END IF;
    IF NOT EXISTS (SELECT 1 FROM unnest(_remaining_roles) r
                    WHERE lower(r) IN ('postdoc', 'graduate_student')) THEN
      _groups := _groups || ARRAY['young-investigators@brain-bbqs.org'];
    END IF;
  END IF;

  -- 4. On a FULL departure only, mark the record offboarded (mirrors the agent's
  --    offboardedInvestigatorPatch). A partial departure leaves onboarding state intact.
  IF _full THEN
    UPDATE public.investigators
       SET onboarding_completed_at = NULL,
           onboarding_checklist = jsonb_build_object(
             'status', 'offboarded',
             'offboarded_at', to_char(now(), 'YYYY-MM-DD"T"HH24:MI:SSOF'))
     WHERE id = _investigator_id;
  END IF;

  RETURN jsonb_build_object(
    'ok', true,
    'investigator_id', _investigator_id,
    'name', _name,
    'email', _email,
    'roster_rows_removed', _removed,
    'full_departure', _full,
    'remaining_grants', _remaining_grants,
    'remaining_roles', _remaining_roles,
    'groups_to_remove', _groups,
    'slack_removal_recommended', _full
  );
END;
$$;

-- The caller's grants where they are a PI, each with its whole roster; [] for anyone else, so the
-- dashboard shows My team only to PIs. A PI sees the email addresses of their own team.
CREATE OR REPLACE FUNCTION public.my_grant_teams()
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $fn$
  SELECT coalesce(jsonb_agg(t ORDER BY t ->> 'grant_number'), '[]'::jsonb)
  FROM (
    SELECT jsonb_build_object(
      'grant_id', g.id,
      'grant_number', g.grant_number,
      'title', g.title,
      'members', (
        SELECT coalesce(jsonb_agg(jsonb_build_object(
                 'investigator_id', i.id,
                 'name', i.name,
                 'email', i.email,
                 'role', gi.role,
                 'role_label', coalesce(public.role_label_from_token(gi.role), initcap(replace(gi.role, '_', ' '))),
                 'is_pi', public.is_pi_role(gi.role),
                 'is_me', coalesce(i.user_id = auth.uid(), false),
                 'signed_in', i.user_id IS NOT NULL,
                 'invited', coalesce(i.onboarding_checklist ->> 'welcome_email', '') IN ('done', 'skipped'),
                 'onboarded', i.onboarding_completed_at IS NOT NULL)
               ORDER BY public.is_pi_role(gi.role) DESC, i.name), '[]'::jsonb)
          FROM public.grant_investigators gi
          JOIN public.investigators i ON i.id = gi.investigator_id
         WHERE gi.grant_id = g.id)) AS t
    FROM public.grants g
   WHERE public.is_grant_pi(g.id)
  ) x;
$fn$;

-- A PI adds someone to their grant's team. Rules (#549):
--   * Only non-PI roles; PI roles come from the NIH award, so the BBQS team sets them.
--   * An address BBQS already holds (primary or secondary) adds that person to the grant and changes
--     nothing else about them: their own name and working groups are passed back to onboard_member.
--   * If the person's name matches a record with no email, the request is refused, on both paths.
--     That record may be someone else (a RePORTER PI stub): onboard_member would give it this
--     address, or merge it into the existing person, and either way hand over its roster roles.
CREATE OR REPLACE FUNCTION public.pi_onboard_team_member(
  _grant_id uuid, _email text, _name text, _role text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _email_n text := lower(btrim(coalesce(_email, '')));
  _role_n  text := lower(btrim(coalesce(_role, '')));
  _name_t  text := btrim(coalesce(_name, ''));
  _pid     uuid;
  _pname   text;
  _pemail  text;
  _pwgs    text[];
  _result  jsonb;
  _inv     uuid;
BEGIN
  IF NOT public.is_grant_pi(_grant_id) THEN
    RAISE EXCEPTION 'Only a PI on this grant can add people to its team' USING ERRCODE = '42501';
  END IF;
  IF _role_n NOT IN ('co-investigator', 'postdoc', 'graduate_student', 'research_staff',
                     'data_manager', 'project_manager', 'collaborator', 'other') THEN
    RAISE EXCEPTION 'Choose a team role. PI roles come from the NIH award, so the BBQS team sets them.'
      USING ERRCODE = '22023';
  END IF;
  IF _email_n !~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$' THEN
    RAISE EXCEPTION 'A valid email address is required' USING ERRCODE = '22023';
  END IF;

  SELECT i.id, i.name, nullif(btrim(i.email), ''), coalesce(i.working_groups, '{}')
    INTO _pid, _pname, _pemail, _pwgs
    FROM public.investigators i
   WHERE lower(i.email) = _email_n
      OR _email_n = ANY (SELECT lower(x) FROM unnest(coalesce(i.secondary_emails, '{}')) x)
   ORDER BY (lower(i.email) = _email_n) DESC NULLS LAST
   LIMIT 1;

  IF _pid IS NOT NULL AND EXISTS (SELECT 1 FROM public.grant_investigators
                                   WHERE grant_id = _grant_id AND investigator_id = _pid) THEN
    RETURN jsonb_build_object('ok', true, 'already_on_team', true, 'investigator_id', _pid,
                              'name', _pname, 'email', coalesce(_pemail, _email_n));
  END IF;

  IF _pid IS NULL AND _name_t = '' THEN
    RAISE EXCEPTION 'A name is required' USING ERRCODE = '22023';
  END IF;
  IF EXISTS (SELECT 1 FROM public.investigators i
              WHERE (i.email IS NULL OR btrim(i.email) = '')
                AND (_pid IS NULL OR i.id <> _pid)
                AND lower(regexp_replace(btrim(i.name), '[[:space:]]+', ' ', 'g'))
                  = lower(regexp_replace(btrim(coalesce(_pname, _name_t)), '[[:space:]]+', ' ', 'g'))) THEN
    RAISE EXCEPTION 'BBQS has another record for % with no email address. Ask the BBQS team (dcaic-admin@brain-bbqs.org) to add them, so the right record is used.', coalesce(_pname, _name_t)
      USING ERRCODE = '42501';
  END IF;

  PERFORM set_config('app.pi_team_grant', _grant_id::text, true);
  IF _pid IS NULL THEN
    _result := public.onboard_member(_email_n, _name_t, _role_n, '{}'::text[], NULL, NULL, _grant_id, '{}'::text[]);
  ELSE
    _result := public.onboard_member(coalesce(_pemail, _email_n), _pname, _role_n, _pwgs, NULL, NULL, _grant_id, '{}'::text[]);
  END IF;
  PERFORM set_config('app.pi_team_grant', '', true);

  _inv := (_result ->> 'investigator_id')::uuid;
  RETURN _result || (
    SELECT jsonb_build_object(
      'already_on_team', false,
      'existing', _pid IS NOT NULL,
      'name', i.name,
      'role_label', i.role,
      'working_groups', to_jsonb(coalesce(i.working_groups, '{}')),
      'signed_in', i.user_id IS NOT NULL,
      'grant_number', (SELECT grant_number FROM public.grants WHERE id = _grant_id))
      FROM public.investigators i WHERE i.id = _inv);
END;
$fn$;

-- A PI removes a non-PI member from their grant's team. offboard_member does the rest: the last
-- grant gone means offboarded, and the mailing lists that no longer apply are returned, not removed
-- (curators remove them from the group audit, as for every offboarding).
CREATE OR REPLACE FUNCTION public.pi_offboard_team_member(_grant_id uuid, _investigator_id uuid)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
  _role   text;
  _result jsonb;
BEGIN
  IF NOT public.is_grant_pi(_grant_id) THEN
    RAISE EXCEPTION 'Only a PI on this grant can remove people from its team' USING ERRCODE = '42501';
  END IF;
  SELECT role INTO _role FROM public.grant_investigators
   WHERE grant_id = _grant_id AND investigator_id = _investigator_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'This person is not on this grant''s team' USING ERRCODE = '22023';
  END IF;
  IF public.is_pi_role(_role) THEN
    RAISE EXCEPTION 'PIs on the award are managed by the BBQS team' USING ERRCODE = '42501';
  END IF;

  PERFORM set_config('app.pi_team_grant', _grant_id::text, true);
  _result := public.offboard_member(_investigator_id, _grant_id);
  PERFORM set_config('app.pi_team_grant', '', true);
  RETURN _result;
END;
$fn$;

REVOKE ALL ON FUNCTION public.is_grant_pi(uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.my_grant_teams() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.pi_onboard_team_member(uuid, text, text, text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.pi_offboard_team_member(uuid, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.is_grant_pi(uuid) TO authenticated;
GRANT EXECUTE ON FUNCTION public.my_grant_teams() TO authenticated;
GRANT EXECUTE ON FUNCTION public.pi_onboard_team_member(uuid, text, text, text) TO authenticated;
GRANT EXECUTE ON FUNCTION public.pi_offboard_team_member(uuid, uuid) TO authenticated;

-- ── Check (read-only) ────────────────────────────────────────────────────────────────────
SELECT proname FROM pg_proc
 WHERE proname IN ('is_pi_role', 'is_grant_pi', 'my_grant_teams', 'pi_onboard_team_member', 'pi_offboard_team_member')
 ORDER BY proname;
SELECT public.role_label_from_token('collaborator') AS collaborator_label,
       position('app.pi_team_grant' IN (SELECT prosrc FROM pg_proc
         WHERE oid = 'public.onboard_member(text, text, text, text[], text, text, uuid, text[])'::regprocedure)) > 0 AS onboard_pi_path,
       position('app.pi_team_grant' IN (SELECT prosrc FROM pg_proc
         WHERE oid = 'public.offboard_member(uuid, uuid)'::regprocedure)) > 0 AS offboard_pi_path;
COMMIT;
