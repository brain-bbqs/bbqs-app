-- Two projects record no species, though both study people and have study_human = true. This only
-- proposes Homo sapiens for each, with a verbatim abstract quote; a curator confirms it over MCP
-- (confirm_species_candidate), which writes study_species. U01MH143789 is needs_choice because its
-- abstract says "participants" and never names the species.
-- Apply by hand in the SQL editor for vpexxhfpvghlejljwpvt, after 20261210120000.

SELECT public.set_actor('migration:20261222120000_human_species_candidates');

INSERT INTO public.species_candidates (grant_number, candidate, common_name, evidence, confidence, note) VALUES
  ('R61MH142354', 'Homo sapiens', 'human',
   'synchronized simultaneous single-neuron recordings in human epilepsy patients',
   'strong', 'Epilepsy patients and ambulatory control subjects.'),
  ('U01MH143789', 'Homo sapiens', 'human',
   'We will deploy the system in ambulatory participants with existing iEEG recording devices implanted in the amygdala and hippocampus',
   'needs_choice', 'The abstract says participants, not humans; study_human is true.')
ON CONFLICT DO NOTHING;

-- Verify: expect 2 rows, quote_in_abstract true for both
SELECT c.grant_number, c.candidate, c.confidence,
       strpos(regexp_replace(g.abstract, '\s+', ' ', 'g'), c.evidence) > 0 AS quote_in_abstract
  FROM public.species_candidates c JOIN public.grants g USING (grant_number)
 WHERE c.grant_number IN ('R61MH142354', 'U01MH143789') ORDER BY 1;
