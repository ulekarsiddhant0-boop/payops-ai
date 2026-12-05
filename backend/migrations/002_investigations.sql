CREATE TABLE investigations (
    id TEXT PRIMARY KEY,
    merchant_id TEXT NOT NULL REFERENCES merchants(id),
    actor TEXT NOT NULL,
    question TEXT NOT NULL,
    payment_id TEXT,
    prior_id TEXT,
    objective TEXT NOT NULL,
    provider TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
    report_json TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE (merchant_id, id),
    FOREIGN KEY (merchant_id, prior_id) REFERENCES investigations(merchant_id, id)
);
CREATE INDEX investigations_merchant_created ON investigations(merchant_id, created_at DESC);

CREATE TABLE approval_requests (
    id TEXT PRIMARY KEY,
    merchant_id TEXT NOT NULL REFERENCES merchants(id),
    investigation_id TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('retry_settlement', 'flag_payment')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'executed', 'failed')),
    reason TEXT NOT NULL,
    impact_minor BIGINT NOT NULL CHECK (impact_minor >= 0),
    currency TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    risks_json TEXT NOT NULL,
    preconditions_json TEXT NOT NULL,
    target_snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT,
    executed_at TEXT,
    executed_by TEXT,
    result_json TEXT,
    failure_code TEXT,
    UNIQUE (merchant_id, investigation_id, action),
    FOREIGN KEY (merchant_id, investigation_id) REFERENCES investigations(merchant_id, id)
);
CREATE INDEX approvals_merchant_created ON approval_requests(merchant_id, created_at DESC);

CREATE TABLE audit_events (
    id TEXT PRIMARY KEY,
    merchant_id TEXT NOT NULL REFERENCES merchants(id),
    event TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX audit_merchant_created ON audit_events(merchant_id, created_at DESC);
