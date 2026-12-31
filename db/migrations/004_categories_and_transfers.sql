ALTER TABLE invoices
  ADD COLUMN category text CHECK (category IN ('fuel', 'equipment', 'services', 'materials', 'other')),
  -- wybór użytkownika, z którego korzystają następne faktury tego sprzedawcy
  ADD COLUMN category_manual boolean NOT NULL DEFAULT false,
  -- obowiązkowy mechanizm podzielonej płatności (P_18A)
  ADD COLUMN split_payment boolean NOT NULL DEFAULT false;

UPDATE invoices
SET split_payment = convert_from(xml, 'UTF8') ~ '<([A-Za-z0-9_]+:)?P_18A>\s*1\s*<'
WHERE form_code LIKE 'FA (%';
