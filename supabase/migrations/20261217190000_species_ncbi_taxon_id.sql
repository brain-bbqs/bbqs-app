-- species.ncbi_taxon_id: each species row names its NCBI Taxonomy id (#593, q14 and q17).
--
-- The KG schema already has the slot (kg/bbqs.linkml.yaml: ncbi_taxon_id, slot_uri schema:identifier,
-- range uriorcurie, on Species), but the table had nowhere to keep the value. The column holds a CURIE,
-- NCBITaxon:<positive integer>, and at most one species row may name a given taxon (one node per taxon).
--
-- The 12 ids below were checked on 2026-12-17 against NCBI's BLAST taxdb (taxdb.bti/.btd, folder
-- 2026-10-22-01-05-01): each id resolves to the scientific name in its line. Each row is found by its
-- spine resource_id AND its current name or common name (read with the public key on 2026-12-17); a row
-- that matches neither stops the file, and nothing is applied.
--
-- Two rows stay NULL on purpose (q17 asks for one species each; the projects' evidence names none):
--   Cichlid  - R34DA059510's abstract says "Lake Malawi cichlids", a radiation of hundreds of species.
--   Cricket  - R34DA059512's abstract says "prey (cricket)"; no species is named.
-- Recording a family id would assert a taxon the projects never stated. They stay NULL until the
-- projects say which species they study.
--
-- Anon reads species through a table-level grant, which covers the new column; no GRANT is needed.
-- trg_audit_species records each change.
--
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt. A second run changes nothing.
BEGIN;
SELECT public.set_actor('migration:20261217190000_species_ncbi_taxon_id');

ALTER TABLE public.species ADD COLUMN IF NOT EXISTS ncbi_taxon_id text;

DO $check$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conrelid = 'public.species'::regclass
                    AND conname = 'species_ncbi_taxon_id_check') THEN
    ALTER TABLE public.species ADD CONSTRAINT species_ncbi_taxon_id_check
      CHECK (ncbi_taxon_id ~ '^NCBITaxon:[1-9][0-9]*$');
  END IF;
END
$check$;

CREATE UNIQUE INDEX IF NOT EXISTS species_ncbi_taxon_id_key
  ON public.species (ncbi_taxon_id) WHERE ncbi_taxon_id IS NOT NULL;

COMMENT ON COLUMN public.species.ncbi_taxon_id IS
  'NCBI Taxonomy id of this species as a CURIE, NCBITaxon:<id> (KG slot ncbi_taxon_id). At most one row per id. NULL when the projects name no single species (20261217190000: Cichlid, Cricket).';

DO $fill$
DECLARE
  _r record;
  _cur text;
  _n int := 0;
BEGIN
  FOR _r IN
    SELECT * FROM (VALUES
      ('63464d21-4ef2-4405-a192-4b60e344ff40'::uuid, 'Human',            'Human',                'NCBITaxon:9606'),    -- Homo sapiens
      ('9f227f88-53ba-4c7c-91e7-334641e4b759'::uuid, 'Mouse',            'House Mouse',          'NCBITaxon:10090'),   -- Mus musculus
      ('5a248695-86a9-44ac-b923-a3050572afba'::uuid, 'Rat',              'Brown Rat',            'NCBITaxon:10116'),   -- Rattus norvegicus
      ('8e40951f-ace0-4470-ab0f-3dd6bc366c8b'::uuid, 'Zebrafish',        'Zebrafish',            'NCBITaxon:7955'),    -- Danio rerio
      ('436525a6-acbf-4066-ac75-82845a8db8cc'::uuid, 'Drosophila',       'Fruit Fly',            'NCBITaxon:7227'),    -- Drosophila melanogaster
      ('bef479f9-d7a4-472b-8ff7-eb0b098beb7c'::uuid, 'Marmoset',         'Common Marmoset',      'NCBITaxon:9483'),    -- Callithrix jacchus
      ('311017ec-9209-4d63-95fb-1967bc8a81b7'::uuid, 'Ferret',           'Domestic Ferret',      'NCBITaxon:9669'),    -- Mustela putorius furo
      ('ec95cd91-709c-41ac-8bfb-bfdf3e2ea89c'::uuid, 'Sheep',            'Domestic Sheep',       'NCBITaxon:9940'),    -- Ovis aries
      ('7f92ea75-530c-40bf-83a4-3e1eba4d4179'::uuid, 'Gerbil',           'Mongolian Gerbil',     'NCBITaxon:10047'),   -- Meriones unguiculatus
      ('d6fbdcc7-30d7-48ba-9c46-b70e227c59cf'::uuid, 'Hofstenia miamia', 'panther worm',         'NCBITaxon:442651'),  -- Hofstenia miamia
      ('77f3b242-4db9-4080-843c-d868a6d4f465'::uuid, 'Cowbird',          'Brown-headed Cowbird', 'NCBITaxon:84834'),   -- Molothrus ater
      -- Cebus imitator (R34DA061925: "white-faced capuchin monkeys (Cebus imitator)"), not C. capucinus 9516.
      ('491ac537-b3f6-45b9-93f3-1249fd809ebc'::uuid, 'Capuchin Monkey',  'White-faced Capuchin', 'NCBITaxon:2715852')
      -- Cichlid 7b2f0bde-f010-4315-b856-c217e8ca7788 and Cricket 34318c67-9a08-4465-8859-5ded31edb62e:
      -- left NULL, see the header.
    ) AS v(resource_id, name, common_name, taxon)
  LOOP
    SELECT s.ncbi_taxon_id INTO _cur
      FROM public.species s
     WHERE s.resource_id = _r.resource_id
       AND (lower(btrim(s.name)) = lower(_r.name) OR lower(btrim(s.common_name)) = lower(_r.common_name));
    IF NOT FOUND THEN
      RAISE EXCEPTION 'No species row with resource_id % named % or %; nothing applied', _r.resource_id, _r.name, _r.common_name;
    END IF;
    IF _cur IS NULL THEN
      UPDATE public.species s SET ncbi_taxon_id = _r.taxon
       WHERE s.resource_id = _r.resource_id AND s.ncbi_taxon_id IS NULL
         AND (lower(btrim(s.name)) = lower(_r.name) OR lower(btrim(s.common_name)) = lower(_r.common_name));
      _n := _n + 1;
    ELSIF _cur <> _r.taxon THEN
      -- Someone set a different id since: theirs stands; a curator decides.
      RAISE NOTICE '% (%) already has %, not %: left as it is', _r.common_name, _r.resource_id, _cur, _r.taxon;
    END IF;
  END LOOP;
  RAISE NOTICE 'species.ncbi_taxon_id filled on % row(s)', _n;
END
$fill$;

COMMIT;

-- -- Check (read-only) ----------------------------------------------------------------------
-- Rows still without an id. Expect two: Cichlid and Cricket, until the projects name a species.
SELECT s.resource_id, s.name, s.common_name, s.taxonomy_class
  FROM public.species s
 WHERE s.ncbi_taxon_id IS NULL
 ORDER BY s.common_name;
