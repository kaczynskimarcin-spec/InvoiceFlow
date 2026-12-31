ALTER TABLE invoices
  -- uwagi z walidacji: [{code, message, fields, invoice_id}]
  ADD COLUMN issues jsonb NOT NULL DEFAULT '[]',
  ADD COLUMN checked_at timestamptz,
  -- VAT w walucie faktury; metadane KSeF podają go tylko w PLN, więc bez odczytu XML bywa nieznany
  ALTER COLUMN vat_amount DROP NOT NULL;
