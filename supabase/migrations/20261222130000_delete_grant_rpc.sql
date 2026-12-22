-- delete_grant(): an admin removes a grant record that nothing hangs from, such as a test grant left
-- in production (TEST-PI-TEAM, #549). A real award is refused: it has a project, a roster, a graph
-- node or a RePORTER record. The deleted row stays in data_audit_log.
--
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt, then deploy bbqs-mcp. This file deletes
-- nothing. A second run changes nothing.

SELECT public.set_actor('migration:delete_grant_rpc');

CREATE OR REPLACE FUNCTION public.delete_grant(_grant_number text)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $fn$
DECLARE
  _g    public.grants%ROWTYPE;
  _held text[];
BEGIN
  IF public.has_role(auth.uid(), 'admin') IS NOT TRUE THEN
    RAISE EXCEPTION 'Only admins can delete a grant';
  END IF;

  -- The lock keeps a project, roster or dataset row from being added between the checks and the delete.
  SELECT * INTO _g FROM public.grants WHERE grant_number = upper(btrim(_grant_number)) FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Grant % not found', _grant_number;
  END IF;

  _held := array_remove(ARRAY[
    CASE WHEN EXISTS (SELECT 1 FROM public.projects WHERE grant_id = _g.id OR grant_number = _g.grant_number)
         THEN 'a project' END,
    CASE WHEN EXISTS (SELECT 1 FROM public.grant_investigators WHERE grant_id = _g.id)
         THEN 'people on its roster' END,
    CASE WHEN EXISTS (SELECT 1 FROM public.grant_dandisets WHERE grant_id = _g.id)
         THEN 'linked datasets' END,
    CASE WHEN _g.resource_id IS NOT NULL THEN 'a node in the knowledge graph' END,
    CASE WHEN _g.reporter_project_num IS NOT NULL OR _g.nih_link IS NOT NULL
         THEN 'an NIH RePORTER record' END
  ], NULL);
  IF cardinality(_held) > 0 THEN
    RAISE EXCEPTION 'Grant % has %: nothing deleted', _g.grant_number, array_to_string(_held, ', ');
  END IF;

  DELETE FROM public.grants WHERE id = _g.id;

  RETURN jsonb_build_object('ok', true, 'deleted', to_jsonb(_g));
END;
$fn$;

REVOKE ALL ON FUNCTION public.delete_grant(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.delete_grant(text) TO authenticated;

-- Expect false, true.
SELECT has_function_privilege('anon', 'public.delete_grant(text)', 'EXECUTE')          AS anon_can_call,
       has_function_privilege('authenticated', 'public.delete_grant(text)', 'EXECUTE') AS signed_in_can_call;
