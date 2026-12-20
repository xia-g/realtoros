-- 125_payment_order_source.sql — платёжное поручение как источник платежа.
--
-- 124_payment_domain.sql ограничил source_type значениями bank_statement и manual.
-- Документ «платёжное поручение» проводится через PaymentRecordingService с
-- собственным источником payment_order, чтобы повторное применение того же
-- документа было идемпотентным по (source_document_id, source_line_id).

ALTER TABLE app.deal_payments
    DROP CONSTRAINT IF EXISTS deal_payments_source_type_check;

ALTER TABLE app.deal_payments
    ADD CONSTRAINT deal_payments_source_type_check
    CHECK (source_type IN ('bank_statement', 'manual', 'payment_order'));
