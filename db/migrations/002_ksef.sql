-- Źródłem faktur jest KSeF zamiast poczty. Tabele z 001 nie były jeszcze używane,
-- a gdyby jednak zawierały dane, migracja ma się zatrzymać zamiast je skasować.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM invoices) THEN
    RAISE EXCEPTION 'Tabela invoices zawiera dane, migracja 002 wymaga ich przeniesienia';
  END IF;
END $$;

DROP TABLE invoice_items;
DROP TABLE invoices;

CREATE TABLE invoices (
  id                     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  status                 text NOT NULL DEFAULT 'new'
                         CHECK (status IN ('new', 'needs_review', 'approved')),
  processing_note        text,

  ksef_number            text NOT NULL UNIQUE,
  permanent_storage_date timestamptz NOT NULL,
  form_code              text NOT NULL,
  xml                    bytea NOT NULL,

  invoice_type           text NOT NULL,
  invoice_number         text NOT NULL,
  issue_date             date NOT NULL,
  due_date               date,
  paid                   boolean NOT NULL DEFAULT false,
  bank_account           text,

  seller_nip             text NOT NULL,
  seller_name            text,
  seller_address         text,
  buyer_id               text,
  buyer_name             text,
  buyer_address          text,

  currency               text NOT NULL,
  net_amount             numeric(18, 2) NOT NULL,
  vat_amount             numeric(18, 2) NOT NULL,
  gross_amount           numeric(18, 2) NOT NULL,

  created_at             timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX invoices_issue_date_idx ON invoices (issue_date);
-- ta sama faktura wystawiona w KSeF dwa razy ma różne numery KSeF
CREATE INDEX invoices_seller_number_idx ON invoices (seller_nip, invoice_number);

CREATE TABLE invoice_items (
  id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  invoice_id          bigint NOT NULL REFERENCES invoices (id) ON DELETE CASCADE,
  position            integer NOT NULL CHECK (position > 0),
  description         text,
  unit                text,
  quantity            numeric,
  unit_price          numeric,
  amount              numeric(18, 2),
  amounts_include_vat boolean NOT NULL DEFAULT false,
  vat_rate            text,
  -- korekta podaje wiersze sprzed zmiany i po zmianie
  before_correction   boolean NOT NULL DEFAULT false,
  UNIQUE (invoice_id, position)
);

-- Punkt, do którego faktury z KSeF są już kompletne. Jedna baza obsługuje jedną firmę.
CREATE TABLE ksef_sync (
  only_row    boolean PRIMARY KEY DEFAULT true CHECK (only_row),
  environment text NOT NULL,
  nip         text NOT NULL,
  synced_to   timestamptz NOT NULL,
  finished_at timestamptz
);
