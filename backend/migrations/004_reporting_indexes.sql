CREATE INDEX settlements_by_due ON settlements(merchant_id, due_at);
CREATE INDEX duplicate_events_by_date ON payment_events(merchant_id, occurred_at) WHERE received_count > 1;
