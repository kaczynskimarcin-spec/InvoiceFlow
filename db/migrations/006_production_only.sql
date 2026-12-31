-- Program łączy się tylko z produkcyjnym KSeF, a obok tego ma przykładowe dane do obejrzenia
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM ksef_sync WHERE environment <> 'prod') THEN
    RAISE EXCEPTION 'Baza zawiera faktury spoza produkcyjnego KSeF. Załóż nową: docker compose down -v';
  END IF;
END $$;

ALTER TABLE ksef_sync DROP COLUMN environment;
ALTER TABLE ksef_sync ADD COLUMN sample boolean NOT NULL DEFAULT false;
