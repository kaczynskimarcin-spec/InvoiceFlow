-- Dane z faktury są opcjonalne: rekord powstaje w chwili odebrania pliku,
-- a pola uzupełnia dopiero ekstrakcja.
CREATE TABLE invoices (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  status           text NOT NULL DEFAULT 'received'
                   CHECK (status IN ('received', 'extracted', 'needs_review', 'approved', 'duplicate', 'failed')),

  -- źródło
  gmail_message_id text NOT NULL,
  sender_email     text,
  received_at      timestamptz NOT NULL,
  file_name        text NOT NULL,
  file_sha256      text NOT NULL CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),

  -- dane z dokumentu
  invoice_number   text,
  issue_date       date,
  due_date         date,
  seller_name      text,
  seller_tax_id    text,
  seller_address   text,
  buyer_name       text,
  buyer_tax_id     text,
  buyer_address    text,
  currency         text CHECK (currency ~ '^[A-Z]{3}$'),
  net_amount       numeric(14, 2),
  tax_amount       numeric(14, 2),
  gross_amount     numeric(14, 2),

  created_at       timestamptz NOT NULL DEFAULT now(),

  -- ponowne przetworzenie tej samej wiadomości nie tworzy drugiego rekordu
  UNIQUE (gmail_message_id, file_sha256)
);

-- wyszukiwanie duplikatów: ten sam plik lub ten sam numer u sprzedawcy
CREATE INDEX invoices_file_sha256_idx ON invoices (file_sha256);
CREATE INDEX invoices_seller_number_idx ON invoices (seller_tax_id, invoice_number);

CREATE TABLE invoice_items (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  invoice_id  bigint NOT NULL REFERENCES invoices (id) ON DELETE CASCADE,
  position    integer NOT NULL CHECK (position > 0),
  description text NOT NULL,
  quantity    numeric(14, 3),
  unit_price  numeric(14, 4),
  net_amount  numeric(14, 2),
  UNIQUE (invoice_id, position)
);
