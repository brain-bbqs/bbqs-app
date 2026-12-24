-- Anyone signed in can insert their own curation_audit_log rows with any contents, and
-- revert_curation_change replays a row with full database rights. So only curators may revert.
SELECT public.set_actor('migration:curation_revert_curators_only');

CREATE OR REPLACE FUNCTION public.user_can_revert_audit(_user_id uuid, _audit_id uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public
AS $fn$
  SELECT public.is_curator_or_admin(_user_id)
$fn$;

REVOKE ALL ON FUNCTION public.user_can_revert_audit(uuid, uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.revert_curation_change(uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.user_can_revert_audit(uuid, uuid) TO authenticated;
GRANT EXECUTE ON FUNCTION public.revert_curation_change(uuid) TO authenticated;

-- Expect: false, true, 0
SELECT has_function_privilege('anon', 'public.revert_curation_change(uuid)', 'execute') AS anon_can_revert,
       bool_and(public.user_can_revert_audit(r.user_id, NULL)) AS curators_can_revert,
       (SELECT count(*) FROM auth.users u
         WHERE public.user_can_revert_audit(u.id, NULL)
           AND NOT public.is_curator_or_admin(u.id)) AS others_who_can_revert
  FROM public.user_roles r
 WHERE r.role IN ('admin', 'curator');
