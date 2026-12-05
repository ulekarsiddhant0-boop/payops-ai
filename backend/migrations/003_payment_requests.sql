CREATE TABLE payment_requests (
    merchant_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    PRIMARY KEY (merchant_id, idempotency_key),
    FOREIGN KEY (merchant_id, payment_id) REFERENCES payments(merchant_id, id)
);

ALTER TABLE payment_events ADD COLUMN applied INTEGER NOT NULL DEFAULT 1 CHECK (applied IN (0, 1));
