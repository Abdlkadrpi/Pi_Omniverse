CREATE TABLE IF NOT EXISTS hitl_approvals (
    ticket_id TEXT PRIMARY KEY,
    pi_uid TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    severity TEXT NOT NULL,
    lyo_cost REAL NOT NULL DEFAULT 0.0,
    payload_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING_OWNER_APPROVAL',
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    decided_at INTEGER,
    decided_by TEXT,
    decision_reason TEXT,
    consumed_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_hitl_status_expires
    ON hitl_approvals (status, expires_at);
