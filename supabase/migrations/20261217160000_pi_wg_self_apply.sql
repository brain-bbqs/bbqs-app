-- A PI's own working-group change is applied, not queued (#589).
--
-- member_self_update filed every member's working-group change as requested_working_groups, so a PI
-- waited for approve_working_groups before trg_sync_member_groups (which fires on working_groups)
-- touched the Google Groups. A PI on any grant roster now writes working_groups directly; anyone else
-- still files a request. "PI" is grant_investigators.role through is_pi_role, the same test as
-- is_grant_pi and pi@, never investigators.role (#283).
--
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt.
BEGIN;
SELECT public.set_actor('migration:20261217160000_pi_wg_self_apply');

-- The live body this file was written against (md5 of prosrc, read 2026-12-17: the body from
-- 20261028130000_working_group_cross_species). Anything else means someone changed it since.
DO $guard$
DECLARE _h text;
BEGIN
  SELECT md5(prosrc) INTO _h FROM pg_proc
   WHERE oid = 'public.member_self_update(text, text, text[], text[], text[], text[])'::regprocedure;
  IF _h <> 'ad2c511700344a014d09189e374d6621'
     AND position('is_any_grant_pi' IN (SELECT prosrc FROM pg_proc
       WHERE oid = 'public.member_self_update(text, text, text[], text[], text[], text[])'::regprocedure)) = 0 THEN
    RAISE EXCEPTION 'member_self_update changed since 2026-12-17 (md5 %); nothing applied', _h;
  END IF;
END
$guard$;

-- Is the caller a PI on any grant? is_grant_pi without the grant.
CREATE OR REPLACE FUNCTION public.is_any_grant_pi()
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $fn$
  SELECT auth.uid() IS NOT NULL AND EXISTS (
    SELECT 1 FROM public.grant_investigators gi
      JOIN public.investigators i ON i.id = gi.investigator_id
     WHERE i.user_id = auth.uid() AND public.is_pi_role(gi.role))
$fn$;

-- 20261028130000's body; only the working-group write differs.
CREATE OR REPLACE FUNCTION public.member_self_update(
  _institution              text     DEFAULT NULL,
  _orcid                    text     DEFAULT NULL,
  _research_areas           text[]   DEFAULT NULL,
  _skills                   text[]   DEFAULT NULL,
  _secondary_emails         text[]   DEFAULT NULL,
  _requested_working_groups text[]   DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
  _uid uuid := auth.uid();
  _inv_id uuid;
  _req text[];
  _apply boolean;
BEGIN
  IF _uid IS NULL THEN RAISE EXCEPTION 'Not authenticated'; END IF;
  SELECT id INTO _inv_id FROM public.investigators WHERE user_id = _uid LIMIT 1;
  IF _inv_id IS NULL THEN RAISE EXCEPTION 'No investigator record is linked to your account'; END IF;

  -- Canonicalize the WG request to the valid tokens (drop anything else). NULL = leave as-is.
  IF _requested_working_groups IS NOT NULL THEN
    SELECT coalesce(array_agg(DISTINCT wg), '{}') INTO _req
    FROM (SELECT public.canonical_working_group(trim(w)) AS wg
          FROM unnest(_requested_working_groups) w
          WHERE w IS NOT NULL AND length(trim(w)) > 0) t
    WHERE wg = ANY (public.working_group_tokens());
  END IF;

  _apply := _requested_working_groups IS NOT NULL AND public.is_any_grant_pi();

  UPDATE public.investigators SET
    institution      = coalesce(nullif(trim(_institution), ''), institution),
    orcid            = coalesce(nullif(trim(_orcid), ''), orcid),
    research_areas   = coalesce(_research_areas, research_areas),
    skills           = coalesce(_skills, skills),
    secondary_emails = coalesce(_secondary_emails, secondary_emails),
    working_groups   = CASE WHEN _apply THEN _req ELSE working_groups END,
    requested_working_groups = CASE WHEN _requested_working_groups IS NULL THEN requested_working_groups
                                    WHEN _apply THEN NULL ELSE _req END
  WHERE id = _inv_id;

  RETURN jsonb_build_object('ok', true, 'investigator_id', _inv_id, 'working_groups_applied', _apply);
END;
$$;

REVOKE ALL ON FUNCTION public.is_any_grant_pi() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.member_self_update(text, text, text[], text[], text[], text[]) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.is_any_grant_pi() TO authenticated;
GRANT EXECUTE ON FUNCTION public.member_self_update(text, text, text[], text[], text[], text[]) TO authenticated;

-- -- Check (read-only) ----------------------------------------------------------------------
-- Expect true, true: the new body is live and the helper exists.
SELECT position('is_any_grant_pi' IN (SELECT prosrc FROM pg_proc
         WHERE oid = 'public.member_self_update(text, text, text[], text[], text[], text[])'::regprocedure)) > 0
         AS member_self_update_applies_for_pis,
       to_regprocedure('public.is_any_grant_pi()') IS NOT NULL AS is_any_grant_pi_exists;
COMMIT;
