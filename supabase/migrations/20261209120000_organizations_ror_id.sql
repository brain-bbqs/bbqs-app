-- organizations.ror_id: each organization's ROR ID (https://ror.org/...), one row per ID, so a
-- name variant ("JHU APL", "Johns Hopkins Applied Physics Laboratory") cannot become a second row.
-- The KG schema already declares ror_id on ResearchOrganization. Schema only: the IDs are filled
-- after the review in "BBQS organizations: ROR review".
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt. A second run changes nothing.

SELECT public.set_actor('migration:organizations_ror_id');

ALTER TABLE public.organizations ADD COLUMN IF NOT EXISTS ror_id text;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conname = 'organizations_ror_id_format' AND conrelid = 'public.organizations'::regclass) THEN
    ALTER TABLE public.organizations ADD CONSTRAINT organizations_ror_id_format
      CHECK (ror_id IS NULL OR ror_id ~ '^https://ror\.org/0[0-9a-hj-km-np-tv-z]{6}[0-9]{2}$');
  END IF;
END
$$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_organizations_ror_id ON public.organizations (ror_id);

COMMENT ON COLUMN public.organizations.ror_id IS
  'ROR ID as an IRI, e.g. https://ror.org/046rm7j60. Unique: one organization per ROR record.';

SELECT count(*) AS organizations, count(ror_id) AS with_ror_id FROM public.organizations;
