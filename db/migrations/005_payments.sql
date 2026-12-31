CREATE TABLE payments (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  invoice_id   bigint NOT NULL REFERENCES invoices (id) ON DELETE CASCADE,
  amount       numeric(18, 2) NOT NULL CHECK (amount <> 0),
  paid_on      date NOT NULL,
  -- zapłata częściowa wykazana przez sprzedawcę na fakturze
  from_invoice boolean NOT NULL DEFAULT false,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX payments_invoice_idx ON payments (invoice_id);

-- Zapłatę oznaczoną ręcznie zamieniamy na wpis w historii
INSERT INTO payments (invoice_id, amount, paid_on)
SELECT id, gross_amount, current_date FROM invoices
WHERE paid AND gross_amount <> 0 AND convert_from(xml, 'UTF8') !~ '<([A-Za-z0-9_]+:)?Zaplacono>\s*1\s*<';

UPDATE invoices SET paid = false WHERE id IN (SELECT invoice_id FROM payments);
ALTER TABLE invoices RENAME COLUMN paid TO paid_at_issue;

-- Do zapłaty według faktury: brutto po obciążeniach i odliczeniach
ALTER TABLE invoices ADD COLUMN amount_due numeric(18, 2);
UPDATE invoices SET amount_due = gross_amount;
ALTER TABLE invoices ALTER COLUMN amount_due SET NOT NULL;
