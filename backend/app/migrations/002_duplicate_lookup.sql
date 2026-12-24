-- The duplicate check asks for the earliest record with the same number, or of the same sale.
DROP INDEX records_invoice_key_idx;
CREATE INDEX records_invoice_key_idx ON records (invoice_key, ord) WHERE invoice_key IS NOT NULL;
DROP INDEX records_same_sale_idx;
CREATE INDEX records_same_sale_idx ON records (supplier_key, invoice_date, total, ord);
