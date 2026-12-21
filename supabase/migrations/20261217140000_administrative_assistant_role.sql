-- administrative_assistant: a grant role for the person who answers the grant's BBQS email. They are
-- copied on the PIs' onboarding and data-questionnaire emails (send-onboarding-reminder reads
-- admin_assistants_for), may return the questionnaire, are added by a PI from My team or by a
-- curator, and join no mailing list or Slack by default: the PI adds them to consortium@ from My team
-- if they choose. Decided by the owner 2026-12-17.
--
-- Replaces four functions, each only if its live body is the one read on 2026-12-17 (md5 of prosrc)
-- or already this file's. Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt; one transaction.

BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT public.set_actor('migration:20261217140000_administrative_assistant_role');

DO $guard$
DECLARE r record;
BEGIN
  FOR r IN SELECT p.oid::regprocedure::text AS sig, md5(p.prosrc) AS h, p.prosrc AS src FROM pg_proc p
            WHERE p.oid IN ('public.normalize_grant_role(text)'::regprocedure,
                            'public.role_label_from_token(text)'::regprocedure,
                            'public.onboard_member(text,text,text,text[],text,text,uuid,text[])'::regprocedure,
                            'public.pi_onboard_team_member(uuid,text,text,text)'::regprocedure) LOOP
    IF r.h NOT IN ('3fc3be52f851d10636d2122777a05704',    -- normalize_grant_role, 20261118140000
                   '1df16953e32bbfd4f5de85608be105d5',    -- role_label_from_token, 20261208120000
                   'b8051d4c4d3a53f83550e5e74f0e0f7a',    -- onboard_member, 20261208120000
                   '9944c1ec51b718426b77ce9a5e7d728d')    -- pi_onboard_team_member, 20261208120000
       AND position('administrative_assistant' IN r.src) = 0 THEN
      RAISE EXCEPTION '% changed since 2026-12-17 (md5 %); nothing applied', r.sig, r.h;
    END IF;
  END LOOP;
END
$guard$;

CREATE OR REPLACE FUNCTION public.normalize_grant_role(_role text)
RETURNS text LANGUAGE sql IMMUTABLE AS $fn$
  SELECT CASE lower(btrim(coalesce(_role, '')))
    WHEN 'pi'                then 'PI'
    WHEN 'contact_pi'        then 'contact_pi'
    WHEN 'contact pi'        then 'contact_pi'
    WHEN 'co_pi'             then 'co_pi'
    WHEN 'co-pi'             then 'co_pi'
    WHEN 'mpi'               then 'mpi'
    WHEN 'co-investigator'   then 'co-investigator'
    WHEN 'co_investigator'   then 'co-investigator'
    WHEN 'collaborator'      then 'collaborator'       -- offered by the roster screens; a role since 2026-11-18
    WHEN 'postdoc'           then 'postdoc'
    WHEN 'post-doc'          then 'postdoc'
    WHEN 'graduate_student'  then 'graduate_student'
    WHEN 'grad_student'      then 'graduate_student'
    WHEN 'grad student'      then 'graduate_student'   -- leaked form label, 1 row
    WHEN 'staff'             then 'research_staff'     -- leaked, 3 rows
    WHEN 'research_staff'    then 'research_staff'
    WHEN 'data_manager'      then 'data_manager'
    WHEN 'project_manager'   then 'project_manager'
    WHEN 'administrative_assistant' then 'administrative_assistant'   -- answers the grant's email; a role since 2026-12-17
    WHEN 'administrative assistant' then 'administrative_assistant'
    WHEN 'admin_assistant'   then 'administrative_assistant'
    WHEN 'nih_program'       then 'nih_program'
    WHEN 'admin'             then 'admin'
    WHEN 'other'             then 'other'
    -- 'trainee' (1 row) is deliberately PASSED THROUGH, not mapped: it could mean postdoc or
    -- graduate_student and guessing would assert a career stage nobody stated. isYoungInvestigator
    -- already matches it by substring, so it entitles correctly as-is.
    ELSE nullif(btrim(coalesce(_role, '')), '')
  END
$fn$;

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
    WHEN 'administrative_assistant' then 'Administrative Assistant'
    ELSE NULL                          -- not a machine token: leave the free text alone
  END
$fn$;

-- 20261208120000's body plus the role and its seed.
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
    WHEN 'administrative_assistant' THEN 'administrative_assistant'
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
  -- An administrative assistant answers the grant's email. Mailing lists and Slack are the PI's call
  -- later (My team), so neither is a step for them.
  IF _role_n = 'administrative_assistant' THEN _seed := _seed - 'consortium_group' - 'slack'; END IF;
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

-- 20261208120000's body; a PI may add an administrative assistant.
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
                     'data_manager', 'project_manager', 'collaborator', 'administrative_assistant',
                     'other') THEN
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

-- Who to copy on a PI's emails: the administrative assistants on every grant where this address (or
-- a secondary of the same person) holds a PI role. [] for anyone else.
CREATE OR REPLACE FUNCTION public.admin_assistants_for(_email text)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $fn$
  WITH me AS (
    SELECT i.id FROM public.investigators i
     WHERE lower(btrim(i.email)) = lower(btrim(_email))
        OR lower(btrim(_email)) = ANY (SELECT lower(btrim(x)) FROM unnest(coalesce(i.secondary_emails, '{}')) x)
  )
  SELECT coalesce(jsonb_agg(DISTINCT jsonb_build_object('email', lower(btrim(a.email)), 'name', a.name,
                                                        'grant_number', g.grant_number)), '[]'::jsonb)
    FROM public.grant_investigators pi
    JOIN me ON me.id = pi.investigator_id
    JOIN public.grants g ON g.id = pi.grant_id
    JOIN public.grant_investigators aa ON aa.grant_id = pi.grant_id AND aa.role = 'administrative_assistant'
    JOIN public.investigators a ON a.id = aa.investigator_id
   WHERE public.is_pi_role(pi.role)
     AND nullif(btrim(a.email), '') IS NOT NULL
     AND a.id NOT IN (SELECT id FROM me);
$fn$;

REVOKE ALL ON FUNCTION public.normalize_grant_role(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.normalize_grant_role(text) TO authenticated, service_role;
REVOKE ALL ON FUNCTION public.admin_assistants_for(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.admin_assistants_for(text) TO service_role;

DO $selftest$
BEGIN
  IF public.normalize_grant_role(' Administrative Assistant ') IS DISTINCT FROM 'administrative_assistant'
     OR public.role_label_from_token('administrative_assistant') IS DISTINCT FROM 'Administrative Assistant'
     OR public.is_pi_role('administrative_assistant')
     OR public.role_owns_questionnaire('administrative_assistant') THEN
    RAISE EXCEPTION 'administrative_assistant self-test failed; nothing applied';
  END IF;
END
$selftest$;

COMMIT;

-- Verify: expect administrative_assistant / Administrative Assistant / false
SELECT public.normalize_grant_role('administrative assistant') AS token,
       public.role_label_from_token('administrative_assistant') AS label,
       public.is_pi_role('administrative_assistant') AS is_pi;
