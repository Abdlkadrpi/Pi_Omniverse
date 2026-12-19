import hashlib
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

def _db_path() -> Path:
    raw = os.getenv("OMNIVERSE_REPLAY_DB_PATH")
    if raw:
        return Path(raw).resolve()
    if os.getenv("RENDER"):
        return Path("/tmp/omniverse_replay_guard.sqlite3")
    return Path("data/replay_guard.sqlite3").resolve()

def consume_approval_ref_once(approval_ref: str, sha256_hex: str) -> tuple[bool, str]:
    clean_ref = (approval_ref or "").strip()
    clean_sha = (sha256_hex or "").strip().lower()
    if not clean_ref or len(clean_ref) > 256:
        return False, "invalid_approval_ref"

    ref_hash = hashlib.sha256(clean_ref.encode("utf-8")).hexdigest()
    db_file = _db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(str(db_file), timeout=10.0) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS consumed_approvals (
                ref_hash TEXT PRIMARY KEY,
                sample_sha256 TEXT NOT NULL,
                consumed_at TEXT NOT NULL
            )
        """)
        try:
            conn.execute(
                "INSERT INTO consumed_approvals (ref_hash, sample_sha256, consumed_at) VALUES (?, ?, ?)",
                (ref_hash, clean_sha, now),
            )
            conn.commit()
            return True, "consumed"
        except sqlite3.IntegrityError:
            return False, "replay_approval_ref_already_used"
