-- Every investigator on a grant roster gets a spine row (#575, q18).
--
-- The exporter puts a person in the graph through their resources row (investigators.resource_id). A
-- person with none is left out, and so is the held_by of every ProjectRole that names them: on
-- 2026-12-17 the public key showed three investigators with resource_id NULL, two of them holding a
-- grant role (research_staff, graduate_student) that therefore exported with no holder.
--
-- Root cause: onboard_member inserts the person without minting a spine row first
-- (20261208120000_pi_team_management.sql line 164, the live body; pi_onboard_team_member reaches it at
-- lines 418 and 420; the earlier body in 20261119170000_onboard_collaborator.sql line 135 did the
-- same). The admin page's invite (src/pages/AdminUsers.tsx line 305) inserts the same way. Older
-- inserts minted the resources row first (e.g. 20260521171202). This file repairs the rows; it adds no
-- trigger, and the insert paths are not changed here, so a person onboarded after this runs can again
-- lack a spine row until those paths are fixed.
--
-- Only investigators on a grant roster (grant_investigators) are repaired: a ProjectRole's held_by is
-- what is missing, and the roster is the system of record for who holds one (Principle III). A person
-- on no roster gets nothing here. That keeps test records out of the public resources table and the
-- graph: on 2026-12-17 the third person with no spine row was the test record 'Test Member', on no
-- roster. It is left as it is, because deleting it was not decided (q21 decided only 'Test User').
--
-- For each such investigator whose resource_id is NULL, or names no resources row, this inserts
-- resources (resource_type 'investigator', name = the investigator's name; metadata names the source
-- row, as 20261116150000 does) and points resource_id at it. Investigators that already have a spine
-- row are not touched. resources needs only name and resource_type; the rest have defaults.
--
-- Read-only check, before and after (after: expect no rows):
--   SELECT i.id, i.name, i.resource_id, r.id IS NOT NULL AS spine
--     FROM public.investigators i
--     LEFT JOIN public.resources r ON r.id = i.resource_id
--    WHERE (i.resource_id IS NULL OR r.id IS NULL)
--      AND EXISTS (SELECT 1 FROM public.grant_investigators gi WHERE gi.investigator_id = i.id);
--
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt. The order with 20261217191000 does not
-- matter: the record that file deletes already has a spine row. A second run changes nothing.
BEGIN;
SELECT public.set_actor('migration:20261217192000_investigator_spine_backfill');

DO $spine$
DECLARE
  _i   record;
  _rid uuid;
  _n   int := 0;
BEGIN
  FOR _i IN
    SELECT i.id, i.name, i.resource_id
      FROM public.investigators i
     WHERE (i.resource_id IS NULL
            OR NOT EXISTS (SELECT 1 FROM public.resources r WHERE r.id = i.resource_id))
       AND EXISTS (SELECT 1 FROM public.grant_investigators gi WHERE gi.investigator_id = i.id)
     ORDER BY i.name, i.id
  LOOP
    INSERT INTO public.resources (resource_type, name, metadata)
    VALUES ('investigator', _i.name, jsonb_build_object('source_id', _i.id, 'source_table', 'investigators'))
    RETURNING id INTO _rid;
    UPDATE public.investigators SET resource_id = _rid WHERE id = _i.id;
    IF _i.resource_id IS NULL THEN
      RAISE NOTICE 'investigator %: spine row % created', _i.id, _rid;
    ELSE
      RAISE NOTICE 'investigator %: resource_id % named no resources row; spine row % created', _i.id, _i.resource_id, _rid;
    END IF;
    _n := _n + 1;
  END LOOP;
  RAISE NOTICE '% investigator(s) given a spine row', _n;
END
$spine$;

COMMIT;

-- -- Check (read-only) ----------------------------------------------------------------------
-- Expect no rows.
-- Verify: expect no rows (people on a roster with no spine row).
SELECT i.id, i.name, i.resource_id
  FROM public.investigators i
  LEFT JOIN public.resources r ON r.id = i.resource_id
 WHERE (i.resource_id IS NULL OR r.id IS NULL)
   AND EXISTS (SELECT 1 FROM public.grant_investigators gi WHERE gi.investigator_id = i.id);
