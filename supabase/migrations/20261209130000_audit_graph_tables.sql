-- Audit the six tables that feed the knowledge graph and logged no edits: species_aliases,
-- species_candidates, grant_methods_evidence, harvester_relations, source_classes and
-- publication_fulltext_body (#522, provenance decision of 2026-12-09: every edit is recorded with who,
-- when and what changed).
--
-- log_data_change() keys an entry by the row's `id`, so the three tables keyed by something else get
-- one (uuid, filled for existing rows). A uuid `id` also puts species_aliases and species_candidates
-- under the field-provenance triggers, like every other such table (provenance_guardable_tables);
-- source_classes stays excluded from those (provenance_excluded_tables).
--
-- publication_fulltext_body is admin-only while its licences are unknown (#444), and data_audit_log is
-- readable by curators, so its entries record who, when and which fields changed, never the text.
--
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt. A second run changes nothing. The last
-- statement lists each table with its audit trigger.

SELECT public.set_actor('migration:audit_graph_tables');

DO $do$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['species_aliases', 'species_candidates', 'source_classes'] LOOP
    IF to_regclass('public.' || t) IS NULL THEN
      RAISE NOTICE '% does not exist; skipped', t;
      CONTINUE;
    END IF;
    EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS id uuid NOT NULL DEFAULT gen_random_uuid()', t);
    EXECUTE format('CREATE UNIQUE INDEX IF NOT EXISTS %I ON public.%I (id)', t || '_id_key', t);
  END LOOP;

  FOREACH t IN ARRAY ARRAY['species_aliases', 'species_candidates', 'source_classes',
                           'grant_methods_evidence', 'harvester_relations'] LOOP
    IF to_regclass('public.' || t) IS NULL THEN
      CONTINUE;
    END IF;
    EXECUTE format('DROP TRIGGER IF EXISTS trg_audit_%s ON public.%I', t, t);
    EXECUTE format('CREATE TRIGGER trg_audit_%s AFTER INSERT OR UPDATE OR DELETE ON public.%I '
                   'FOR EACH ROW EXECUTE FUNCTION public.log_data_change()', t, t);
  END LOOP;
END
$do$;

CREATE OR REPLACE FUNCTION public.log_fulltext_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $fn$
DECLARE
  _changed jsonb;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    SELECT jsonb_object_agg(o.key, true) INTO _changed
      FROM jsonb_each(to_jsonb(OLD)) o
      JOIN jsonb_each(to_jsonb(NEW)) n ON n.key = o.key
     WHERE o.value IS DISTINCT FROM n.value AND o.key <> 'updated_at';
    IF _changed IS NULL THEN
      RETURN NEW;
    END IF;
  END IF;
  INSERT INTO public.data_audit_log(table_name, record_id, operation, actor_id, actor_role, client_source,
                                    actor_label, changed_fields)
  VALUES (TG_TABLE_NAME,
          coalesce(to_jsonb(NEW), to_jsonb(OLD)) ->> 'fulltext_id',
          TG_OP,
          auth.uid(),
          coalesce(current_setting('request.jwt.claims', true)::jsonb ->> 'role', 'unknown'),
          coalesce(nullif(current_setting('request.headers', true)::jsonb ->> 'x-bbqs-client', ''),
                   nullif(current_setting('app.client_source', true), ''), 'unknown'),
          public.current_actor_via(),
          _changed);
  RETURN coalesce(NEW, OLD);
END;
$fn$;

REVOKE ALL ON FUNCTION public.log_fulltext_change() FROM PUBLIC, anon, authenticated;

DO $do$
BEGIN
  IF to_regclass('public.publication_fulltext_body') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_audit_publication_fulltext_body ON public.publication_fulltext_body;
    CREATE TRIGGER trg_audit_publication_fulltext_body AFTER INSERT OR UPDATE OR DELETE
      ON public.publication_fulltext_body FOR EACH ROW EXECUTE FUNCTION public.log_fulltext_change();
  END IF;
END
$do$;

SELECT public.provenance_attach_all() AS provenance_triggers_added;

SELECT c.relname AS table_name, t.tgname AS audit_trigger
  FROM pg_class c
  LEFT JOIN pg_trigger t ON t.tgrelid = c.oid AND t.tgname LIKE 'trg_audit_%' AND NOT t.tgisinternal
 WHERE c.relnamespace = 'public'::regnamespace
   AND c.relname IN ('species_aliases', 'species_candidates', 'source_classes', 'grant_methods_evidence',
                     'harvester_relations', 'publication_fulltext_body')
 ORDER BY 1;
