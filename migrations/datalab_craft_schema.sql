CREATE TABLE IF NOT EXISTS craft_task_sessions (
    session_id TEXT PRIMARY KEY,
    pi_user_hash TEXT NOT NULL,
    kyc_verified INTEGER NOT NULL CHECK (kyc_verified = 1),
    consent_granted INTEGER NOT NULL CHECK (consent_granted = 1),
    category TEXT NOT NULL CHECK (category IN (
        'locksmithing',
        'floral_arrangement',
        'engraving_signage',
        'optical_fitting',
        'specialty_coffee',
        'culinary_skills',
        'lab_protocols'
    )),
    payload_sha3_256 TEXT NOT NULL,
    hmac_signature TEXT NOT NULL,
    pqc_alg TEXT NOT NULL DEFAULT 'ML-DSA-65-PENDING',
    prev_ledger_hash TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'PENDING_HUMAN_REVIEW'
        CHECK (review_status IN ('PENDING_HUMAN_REVIEW', 'APPROVED_BY_FOUNDER', 'REJECTED')),
    lyo_settlement_eligible INTEGER NOT NULL DEFAULT 0 CHECK (lyo_settlement_eligible IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_craft_status ON craft_task_sessions(review_status);
CREATE INDEX IF NOT EXISTS idx_craft_category ON craft_task_sessions(category);
