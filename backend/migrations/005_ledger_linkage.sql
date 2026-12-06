CREATE TABLE ledger_link_intents (
    merchant_id TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    intent_id TEXT NOT NULL UNIQUE,
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    status TEXT NOT NULL CHECK (status IN ('pending', 'linked')),
    upstream_reference TEXT,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error TEXT,
    created_at TEXT NOT NULL,
    attempted_at TEXT,
    linked_at TEXT,
    PRIMARY KEY (merchant_id, payment_id),
    CHECK (status <> 'linked' OR (upstream_reference IS NOT NULL AND linked_at IS NOT NULL)),
    FOREIGN KEY (merchant_id, payment_id) REFERENCES payments(merchant_id, id) ON DELETE CASCADE
);

CREATE INDEX ledger_linkage_work ON ledger_link_intents(merchant_id, status, attempts, payment_id);
