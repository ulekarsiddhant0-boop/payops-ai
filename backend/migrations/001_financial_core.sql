CREATE TABLE merchants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    created_at TEXT NOT NULL
);

CREATE TABLE customers (
    merchant_id TEXT NOT NULL REFERENCES merchants(id),
    id TEXT NOT NULL,
    PRIMARY KEY (merchant_id, id)
);

CREATE TABLE orders (
    merchant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    created_at TEXT NOT NULL,
    PRIMARY KEY (merchant_id, id),
    FOREIGN KEY (merchant_id, customer_id) REFERENCES customers(merchant_id, id)
);

CREATE TABLE payments (
    merchant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    status TEXT NOT NULL CHECK (status IN ('created', 'authorized', 'captured', 'failed', 'refunded', 'partially_refunded')),
    method TEXT NOT NULL,
    gateway TEXT NOT NULL,
    ledger_ref TEXT,
    refunded_minor BIGINT NOT NULL DEFAULT 0 CHECK (refunded_minor >= 0 AND refunded_minor <= amount_minor),
    flagged INTEGER NOT NULL DEFAULT 0 CHECK (flagged IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (merchant_id, id),
    FOREIGN KEY (merchant_id, order_id) REFERENCES orders(merchant_id, id),
    FOREIGN KEY (merchant_id, customer_id) REFERENCES customers(merchant_id, id)
);

CREATE INDEX payments_by_date ON payments(merchant_id, created_at DESC, id DESC);
CREATE INDEX payments_by_status ON payments(merchant_id, status, created_at DESC);

CREATE TABLE provider_payments (
    merchant_id TEXT NOT NULL REFERENCES merchants(id),
    id TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    refunded_minor BIGINT NOT NULL DEFAULT 0 CHECK (refunded_minor >= 0 AND refunded_minor <= amount_minor),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    status TEXT NOT NULL CHECK (status IN ('created', 'authorized', 'captured', 'failed', 'refunded', 'partially_refunded')),
    occurred_at TEXT NOT NULL,
    PRIMARY KEY (merchant_id, id)
);

CREATE INDEX provider_payments_lookup ON provider_payments(merchant_id, payment_id, occurred_at);

CREATE TABLE payment_attempts (
    merchant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK (attempt_no > 0),
    status TEXT NOT NULL,
    error_code TEXT,
    occurred_at TEXT NOT NULL,
    PRIMARY KEY (merchant_id, id),
    UNIQUE (merchant_id, payment_id, attempt_no),
    FOREIGN KEY (merchant_id, payment_id) REFERENCES payments(merchant_id, id)
);

CREATE TABLE payment_events (
    merchant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    provider_event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    status TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    reason TEXT,
    received_count INTEGER NOT NULL DEFAULT 1 CHECK (received_count > 0),
    metadata TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (merchant_id, id),
    UNIQUE (merchant_id, provider_event_id),
    FOREIGN KEY (merchant_id, payment_id) REFERENCES payments(merchant_id, id)
);

CREATE INDEX payment_events_lookup ON payment_events(merchant_id, payment_id, occurred_at);

CREATE TABLE refunds (
    merchant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    status TEXT NOT NULL CHECK (status IN ('processed', 'rejected')),
    idempotency_key TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    PRIMARY KEY (merchant_id, id),
    UNIQUE (merchant_id, idempotency_key),
    FOREIGN KEY (merchant_id, payment_id) REFERENCES payments(merchant_id, id)
);

CREATE INDEX refunds_by_date ON refunds(merchant_id, occurred_at);

CREATE TABLE settlement_batches (
    merchant_id TEXT NOT NULL REFERENCES merchants(id),
    id TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    created_at TEXT NOT NULL,
    PRIMARY KEY (merchant_id, id)
);

CREATE TABLE settlements (
    merchant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    amount_minor BIGINT NOT NULL CHECK (amount_minor >= 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    status TEXT NOT NULL CHECK (status IN ('pending', 'processing', 'settled', 'delayed', 'failed')),
    due_at TEXT NOT NULL,
    settled_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK ((status = 'settled' AND settled_at IS NOT NULL) OR (status <> 'settled' AND settled_at IS NULL)),
    PRIMARY KEY (merchant_id, id),
    FOREIGN KEY (merchant_id, batch_id) REFERENCES settlement_batches(merchant_id, id),
    FOREIGN KEY (merchant_id, payment_id) REFERENCES payments(merchant_id, id)
);

CREATE INDEX settlements_lookup ON settlements(merchant_id, payment_id, batch_id);
CREATE INDEX settlements_by_date ON settlements(merchant_id, created_at DESC);

CREATE TABLE ledger_observations (
    merchant_id TEXT NOT NULL,
    reference TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    transaction_id TEXT,
    source TEXT NOT NULL CHECK (source IN ('simulation', 'ledger_engine')),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    debit_minor BIGINT NOT NULL CHECK (debit_minor >= 0),
    credit_minor BIGINT NOT NULL CHECK (credit_minor >= 0),
    observed_at TEXT NOT NULL,
    PRIMARY KEY (merchant_id, reference),
    FOREIGN KEY (merchant_id, payment_id) REFERENCES payments(merchant_id, id)
);

CREATE TABLE reconciliation_runs (
    merchant_id TEXT NOT NULL REFERENCES merchants(id),
    id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    filters TEXT NOT NULL,
    scanned INTEGER NOT NULL CHECK (scanned >= 0),
    matched INTEGER NOT NULL CHECK (matched >= 0 AND matched <= scanned),
    discrepancy_count INTEGER NOT NULL CHECK (discrepancy_count >= 0),
    impact_by_currency TEXT NOT NULL,
    PRIMARY KEY (merchant_id, id)
);

CREATE INDEX reconciliation_runs_by_date ON reconciliation_runs(merchant_id, created_at DESC, id DESC);

CREATE TABLE discrepancies (
    merchant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    settlement_id TEXT,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    impact_minor BIGINT NOT NULL CHECK (impact_minor >= 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    expected TEXT NOT NULL,
    actual TEXT NOT NULL,
    summary TEXT NOT NULL,
    PRIMARY KEY (merchant_id, id),
    FOREIGN KEY (merchant_id, run_id) REFERENCES reconciliation_runs(merchant_id, id)
);

CREATE INDEX discrepancies_for_run ON discrepancies(merchant_id, run_id);
CREATE INDEX discrepancies_payment ON discrepancies(merchant_id, payment_id, run_id);
