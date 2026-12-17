-- Delete the "Test User" test investigator and its spine row (#575, q21).
--
-- What the public key showed on 2026-12-17: resources 43d7d5a8-8912-4a93-b571-f3c97f41bd9d is named
-- 'Test User' (type investigator); the investigator on it is named 'Test PI'; it is on no grant roster
-- and in no organization. It is a test record, so it leaves the graph.
--
-- Guards. Nothing is deleted unless the spine row has that id, that name and that type, and every
-- investigator on it is named 'Test User' or 'Test PI'. A spine row of that id with another name, an
-- investigator with another name, or any grant-roster row stops the file. An investigator with a login
-- (investigators.user_id names an account that exists in auth.users) also stops it: removing an
-- account is not this file's job, so an admin deletes it (Authentication -> Users) and runs this
-- again. The check is that the account exists, not that user_id is set, because the delete rule of
-- investigators.user_id predates the migrations: once the account is gone, a user_id left behind
-- names nothing and does not stop the file. (Found 2026-12-17: the test record had a login.)
--
-- What goes, in this order (each delete rule checked in supabase/migrations on 2026-12-17):
--   investigator_organizations  FK to investigators ON DELETE CASCADE (20260810130000); deleted first anyway
--   investigators               the spine row's FK rule is not in the migrations, so the person goes first
--   resource_links              subject_id/object_id ON DELETE CASCADE (20261116150000); explicit, and
--                               skipped where the table does not exist
--   entity_comments             resource_id FK, delete rule not in the migrations: deleted explicitly
--   knowledge_embeddings        resource_id FK, delete rule not in the migrations; also the rows
--                               embed-knowledge keys by source_id (investigator id, resource id)
--   resources                   the spine row itself
-- Tables whose FK to resources is ON DELETE SET NULL keep their rows. A table whose FK would refuse
-- the delete stops the whole file (it runs in one transaction). The audit log keeps its rows.
-- Google Group membership is not changed by this file: run group_audit afterwards.
--
-- Read-only preview to run first (expect one row: Test PI, has_login false, roster_rows 0):
--   SELECT i.id, i.name, r.name AS spine_name, EXISTS (SELECT 1 FROM auth.users u WHERE u.id = i.user_id) AS has_login,
--          (SELECT count(*) FROM public.grant_investigators gi WHERE gi.investigator_id = i.id) AS roster_rows
--     FROM public.resources r
--     LEFT JOIN public.investigators i ON i.resource_id = r.id
--    WHERE r.id = '43d7d5a8-8912-4a93-b571-f3c97f41bd9d';
--
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt. A second run changes nothing.
BEGIN;
SELECT public.set_actor('migration:20261217191000_delete_test_user_investigator');

DO $del$
DECLARE
  _rid  uuid := '43d7d5a8-8912-4a93-b571-f3c97f41bd9d';
  _name text;
  _type text;
  _invs uuid[];
  _bad  text;
  _n    int;
BEGIN
  SELECT r.name, r.resource_type::text INTO _name, _type FROM public.resources r WHERE r.id = _rid;
  IF NOT FOUND THEN
    RAISE NOTICE 'resources % is gone: nothing to delete', _rid;
    RETURN;
  END IF;
  IF _name IS DISTINCT FROM 'Test User' OR _type IS DISTINCT FROM 'investigator' THEN
    RAISE EXCEPTION 'resources % is now % (%), not ''Test User'' (investigator): nothing deleted', _rid, _name, _type;
  END IF;

  SELECT string_agg(format('%s (%L)', i.id, i.name), ', ') INTO _bad
    FROM public.investigators i
   WHERE i.resource_id = _rid AND i.name IS DISTINCT FROM 'Test User' AND i.name IS DISTINCT FROM 'Test PI';
  IF _bad IS NOT NULL THEN
    RAISE EXCEPTION 'resources % carries investigators other than the test record: %; nothing deleted', _rid, _bad;
  END IF;

  SELECT coalesce(array_agg(i.id), '{}') INTO _invs FROM public.investigators i WHERE i.resource_id = _rid;

  SELECT string_agg(i.id::text, ', ') INTO _bad
    FROM public.investigators i
   WHERE i.id = ANY (_invs)
     AND EXISTS (SELECT 1 FROM auth.users u WHERE u.id = i.user_id);
  IF _bad IS NOT NULL THEN
    RAISE EXCEPTION 'Investigator % has a login (its investigators.user_id names an account in auth.users); nothing deleted', _bad
      USING HINT = 'Remove that account first (auth.users, profiles, user_roles), then run this file again. Deleting an account is not this migration''s job.';
  END IF;

  SELECT string_agg(DISTINCT gi.investigator_id::text, ', ') INTO _bad
    FROM public.grant_investigators gi WHERE gi.investigator_id = ANY (_invs);
  IF _bad IS NOT NULL THEN
    RAISE EXCEPTION 'Investigator % is on a grant roster; nothing deleted', _bad;
  END IF;

  DELETE FROM public.investigator_organizations WHERE investigator_id = ANY (_invs);
  GET DIAGNOSTICS _n = ROW_COUNT;  RAISE NOTICE 'investigator_organizations: % deleted', _n;

  DELETE FROM public.investigators WHERE id = ANY (_invs);
  GET DIAGNOSTICS _n = ROW_COUNT;  RAISE NOTICE 'investigators: % deleted', _n;

  IF to_regclass('public.resource_links') IS NOT NULL THEN
    DELETE FROM public.resource_links WHERE subject_id = _rid OR object_id = _rid;
    GET DIAGNOSTICS _n = ROW_COUNT;  RAISE NOTICE 'resource_links: % deleted', _n;
  END IF;

  IF to_regclass('public.entity_comments') IS NOT NULL THEN
    DELETE FROM public.entity_comments WHERE resource_id = _rid;
    GET DIAGNOSTICS _n = ROW_COUNT;  RAISE NOTICE 'entity_comments: % deleted', _n;
  END IF;

  IF to_regclass('public.knowledge_embeddings') IS NOT NULL THEN
    DELETE FROM public.knowledge_embeddings
     WHERE resource_id = _rid
        OR (source_type = 'investigator' AND source_id = ANY (SELECT unnest(_invs)::text))
        OR (source_type = 'resource' AND source_id = _rid::text);
    GET DIAGNOSTICS _n = ROW_COUNT;  RAISE NOTICE 'knowledge_embeddings: % deleted', _n;
  END IF;

  DELETE FROM public.resources WHERE id = _rid;
  GET DIAGNOSTICS _n = ROW_COUNT;  RAISE NOTICE 'resources: % deleted', _n;
END
$del$;

COMMIT;

-- -- Check (read-only) ----------------------------------------------------------------------
-- Expect 0, 0.
SELECT (SELECT count(*) FROM public.resources WHERE id = '43d7d5a8-8912-4a93-b571-f3c97f41bd9d') AS spine_rows_left,
       (SELECT count(*) FROM public.investigators WHERE resource_id = '43d7d5a8-8912-4a93-b571-f3c97f41bd9d') AS investigators_left;
