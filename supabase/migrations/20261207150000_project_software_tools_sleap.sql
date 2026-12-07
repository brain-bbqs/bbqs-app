-- U01DA063581 -> SLEAP, the link 20261103140000 left out. That migration said the evidence "did not
-- name SLEAP in the visible text", but the project's questionnaire answer `behavioral_brands` reads
-- "... Software: SLEAP, DAS, Roboflow, Kilosort, Yolo" (20260417215633). The PI named the tool, so
-- this is the 22nd evidenced link. Found in review of #512.
--
-- The project is selected by its normalized grant number (20260810170000) rather than a pasted
-- uuid, and the tool by the id 20261103140000 already uses for SLEAP, checked against its name.
-- Exactly one row is expected; anything else stops the migration before it writes. Safe to run twice.
-- The table is audited since 20261106120000, so the row reaches data_audit_log under this actor.
SELECT public.set_actor('migration:project_software_tools_sleap');
SELECT public.set_source_class('curator_fill');

DO $do$
DECLARE n int;
BEGIN
  SELECT count(*) INTO n
  FROM public.projects p
  JOIN public.software_tools t
    ON t.id = '2af8739b-6276-4d1c-bf7d-fc914e6e8982'::uuid AND t.name = 'SLEAP'
  WHERE p.grant_number = 'U01DA063581';
  IF n <> 1 THEN
    RAISE EXCEPTION 'expected one U01DA063581 project and the SLEAP tool, found % pairs', n;
  END IF;
END
$do$;

INSERT INTO public.project_software_tools (project_id, software_tool_id, relation)
SELECT p.id, t.id, 'uses'
FROM public.projects p
JOIN public.software_tools t
  ON t.id = '2af8739b-6276-4d1c-bf7d-fc914e6e8982'::uuid AND t.name = 'SLEAP'
WHERE p.grant_number = 'U01DA063581'
ON CONFLICT DO NOTHING;

-- Verify: expect 22 links in all, and one row for U01DA063581.
SELECT count(*) AS links FROM public.project_software_tools;
SELECT p.grant_number, t.name AS tool, pst.relation
FROM public.project_software_tools pst
JOIN public.projects p ON p.id = pst.project_id
JOIN public.software_tools t ON t.id = pst.software_tool_id
WHERE p.grant_number = 'U01DA063581';
