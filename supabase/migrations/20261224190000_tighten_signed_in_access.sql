SELECT public.set_actor('migration:tighten_signed_in_access');

-- x-bbqs-client is sent by the caller, so a signed-in caller could write under any name. The email
-- now comes from their verified token; the header only says which app they used.
CREATE OR REPLACE FUNCTION public.current_actor_via()
RETURNS text
LANGUAGE sql STABLE
AS $fn$
  SELECT coalesce(
    nullif(current_setting('app.actor', true), ''),
    CASE
      WHEN auth.uid() IS NULL THEN
        nullif(nullif(current_setting('request.headers', true), '')::jsonb ->> 'x-bbqs-client', '')
      ELSE coalesce(
        nullif(split_part(nullif(current_setting('request.headers', true), '')::jsonb ->> 'x-bbqs-client', ':', 1), '')
          || ':' || coalesce(nullif(nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'email', ''), auth.uid()::text),
        'authenticated-user')
    END,
    'unknown'
  )
$fn$;

-- Maintenance functions: the nightly job and the new-table trigger run them as postgres.
REVOKE ALL ON FUNCTION public.provenance_attach_all() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.provenance_attach_guard(text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.provenance_attach_recorder(text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.provenance_backfill_all() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.provenance_backfill_unknown(text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.provenance_detach_out_of_scope() FROM PUBLIC, anon, authenticated;

-- The site and add_resource already offer this to curators only.
DROP POLICY IF EXISTS "Authenticated can insert resources" ON public.resources;
DROP POLICY IF EXISTS "Curators can insert resources" ON public.resources;
CREATE POLICY "Curators can insert resources" ON public.resources
  FOR INSERT TO authenticated
  WITH CHECK (public.is_curator_or_admin(auth.uid()));

-- Expect: 0, 1, migration:tighten_signed_in_access
SELECT (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public'
           AND p.proname IN ('provenance_attach_all', 'provenance_attach_guard', 'provenance_attach_recorder',
                             'provenance_backfill_all', 'provenance_backfill_unknown', 'provenance_detach_out_of_scope')
           AND has_function_privilege('authenticated', p.oid, 'execute')) AS maintenance_still_open,
       (SELECT count(*) FROM pg_policies
         WHERE schemaname = 'public' AND tablename = 'resources'
           AND cmd = 'INSERT' AND 'authenticated' = ANY (roles)) AS resource_insert_policies,
       public.current_actor_via() AS label;
