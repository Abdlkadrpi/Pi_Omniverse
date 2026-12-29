from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import sqlite3
import sys
from pathlib import Path

GATE_CODE = '''from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any


class ActionTier(str, Enum):
    READ_ONLY = "read_only"
    DRAFT_PREPARATION = "draft_preparation"
    SETTLEMENT_OR_RWA = "settlement_or_rwa"


class GateDecision(str, Enum):
    ALLOW_DIRECT = "allow_direct"
    REQUIRE_HUMAN_APPROVAL = "require_human_approval"
    DENY = "deny"


@dataclass(frozen=True)
class ExecutionIntent:
    intent_id: str
    agent_id: str
    pi_uid: str
    kyc_verified: bool
    tier: ActionTier
    action: str
    payload: dict[str, Any]
    timestamp: int
    nonce: str
    lyo_fee_estimate: float = 0.0


class SovereignExecutionGate:
    MAX_CLOCK_SKEW_SECONDS = 120

    def __init__(
        self,
        db_path: str = "omniverse_tripoli_ledger.db",
        hmac_env_var: str = "TRIPOLI_NODE_HMAC_SECRET",
        pqc_shared_secret_env_var: str = "TRIPOLI_PQC_HYBRID_SECRET",
    ) -> None:
        self.db_path = db_path
        raw_secret = os.environ.get(hmac_env_var, "").encode("utf-8")
        if len(raw_secret) < 32:
            raise RuntimeError(f"{hmac_env_var} must be set and at least 32 bytes.")

        pqc_secret = os.environ.get(pqc_shared_secret_env_var, "").encode("utf-8")
        self._signing_key = self._derive_hybrid_key(
            classical_ikm=raw_secret,
            pqc_ikm=pqc_secret,
            info=b"omniverse-tripoli-agent-gate-v1",
        )
        self._init_db()

    @staticmethod
    def _hkdf_sha3_512(ikm: bytes, salt: bytes, info: bytes, length: int = 64) -> bytes:
        prk = hmac.new(salt, ikm, hashlib.sha3_512).digest()
        okm = bytearray()
        prev = b""
        counter = 1
        while len(okm) < length:
            block = hmac.new(prk, prev + info + bytes([counter]), hashlib.sha3_512).digest()
            okm.extend(block)
            prev = block
            counter += 1
        return bytes(okm[:length])

    @classmethod
    def _derive_hybrid_key(cls, classical_ikm: bytes, pqc_ikm: bytes, info: bytes) -> bytes:
        combined_ikm = classical_ikm + b"||" + pqc_ikm
        salt = hashlib.sha3_512(b"pi-omniverse-tripoli-hybrid-salt").digest()
        return cls._hkdf_sha3_512(ikm=combined_ikm, salt=salt, info=info, length=64)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_used_nonces (
                    nonce TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_approval_queue (
                    intent_id TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    pi_uid TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    lyo_fee_estimate REAL NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXECUTED')),
                    created_at INTEGER NOT NULL,
                    decided_at INTEGER,
                    decided_by TEXT
                );
                """
            )

    @staticmethod
    def canonical_payload_hash(payload: dict[str, Any]) -> str:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha3_256(canonical.encode("utf-8")).hexdigest()

    def sign_intent(self, intent: ExecutionIntent) -> str:
        payload_hash = self.canonical_payload_hash(intent.payload)
        message = "|".join(
            [
                intent.intent_id,
                intent.agent_id,
                intent.pi_uid,
                intent.tier.value,
                intent.action,
                payload_hash,
                str(intent.timestamp),
                intent.nonce,
                f"{intent.lyo_fee_estimate:.8f}",
            ]
        ).encode("utf-8")
        return hmac.new(self._signing_key, message, hashlib.sha3_512).hexdigest()

    def verify_signature(self, intent: ExecutionIntent, signature_hex: str) -> bool:
        expected = self.sign_intent(intent)
        return hmac.compare_digest(expected, signature_hex)

    def _consume_nonce_atomic(self, agent_id: str, nonce: str, now: int) -> bool:
        expires_at = now + self.MAX_CLOCK_SKEW_SECONDS * 2
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("DELETE FROM agent_used_nonces WHERE expires_at < ?;", (now,))
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO agent_used_nonces (nonce, agent_id, expires_at)
                VALUES (?, ?, ?);
                """,
                (nonce, agent_id, expires_at),
            )
            conn.execute("COMMIT;")
            return cur.rowcount == 1

    def evaluate_and_route(
        self,
        intent: ExecutionIntent,
        signature_hex: str,
        now: int | None = None,
    ) -> tuple[GateDecision, str]:
        current_ts = int(time.time()) if now is None else now

        if abs(current_ts - intent.timestamp) > self.MAX_CLOCK_SKEW_SECONDS:
            return GateDecision.DENY, "stale_or_future_timestamp"

        if not self.verify_signature(intent, signature_hex):
            return GateDecision.DENY, "invalid_hybrid_signature"

        if not intent.nonce or not self._consume_nonce_atomic(intent.agent_id, intent.nonce, current_ts):
            return GateDecision.DENY, "nonce_replay_or_missing"

        if not intent.pi_uid.strip():
            return GateDecision.DENY, "missing_pi_uid"
        if intent.tier != ActionTier.READ_ONLY and not intent.kyc_verified:
            return GateDecision.DENY, "pi_kyc_required"

        if intent.lyo_fee_estimate < 0:
            return GateDecision.DENY, "invalid_lyo_fee"

        if intent.tier == ActionTier.READ_ONLY:
            return GateDecision.ALLOW_DIRECT, "read_only_permitted"

        payload_hash = self.canonical_payload_hash(intent.payload)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO agent_approval_queue (
                    intent_id, agent_id, pi_uid, tier, action, payload_hash,
                    lyo_fee_estimate, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', ?);
                """,
                (
                    intent.intent_id,
                    intent.agent_id,
                    intent.pi_uid,
                    intent.tier.value,
                    intent.action,
                    payload_hash,
                    intent.lyo_fee_estimate,
                    current_ts,
                ),
            )

        return GateDecision.REQUIRE_HUMAN_APPROVAL, "queued_for_sovereign_human_gate"

    def decide_human_approval(
        self,
        intent_id: str,
        approve: bool,
        approver_id: str,
        now: int | None = None,
    ) -> str:
        if not approver_id.strip():
            raise ValueError("approver_id is required")
        current_ts = int(time.time()) if now is None else now
        new_status = "APPROVED" if approve else "REJECTED"

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.execute(
                """
                UPDATE agent_approval_queue
                SET status = ?, decided_at = ?, decided_by = ?
                WHERE intent_id = ? AND status = 'PENDING';
                """,
                (new_status, current_ts, approver_id, intent_id),
            )
            conn.execute("COMMIT;")
            if cur.rowcount == 0:
                return "not_found_or_already_decided"
        return new_status


def build_intent_id() -> str:
    return f"intent_{uuid.uuid4().hex}"
'''

BLUEPRINT_CODE = '''from __future__ import annotations

import os
from flask import Blueprint, jsonify, request
from .agent_execution_gate import ActionTier, ExecutionIntent, GateDecision, SovereignExecutionGate

agent_gate_bp = Blueprint("agent_gate", __name__, url_prefix="/api/v1/agent-gate")
_db_path = os.environ.get("OMNIVERSE_LEDGER_DB", "omniverse_tripoli_ledger.db")
_gate = SovereignExecutionGate(db_path=_db_path)


@agent_gate_bp.post("/submit")
def submit_agent_intent():
    data = request.get_json(silent=True) or {}
    try:
        intent = ExecutionIntent(
            intent_id=str(data["intent_id"]),
            agent_id=str(data["agent_id"]),
            pi_uid=str(data["pi_uid"]),
            kyc_verified=bool(data.get("kyc_verified", False)),
            tier=ActionTier(str(data["tier"])),
            action=str(data["action"]),
            payload=dict(data.get("payload") or {}),
            timestamp=int(data["timestamp"]),
            nonce=str(data["nonce"]),
            lyo_fee_estimate=float(data.get("lyo_fee_estimate", 0.0)),
        )
        signature = str(data["signature"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"ok": False, "error": "malformed_intent_schema"}), 400

    decision, reason = _gate.evaluate_and_route(intent, signature)
    status_code = (
        200
        if decision == GateDecision.ALLOW_DIRECT
        else (202 if decision == GateDecision.REQUIRE_HUMAN_APPROVAL else 403)
    )
    return jsonify({"ok": decision != GateDecision.DENY, "decision": decision.value, "reason": reason}), status_code
'''

APP_SNIPPET = """
# --- OMNIVERSE SOVEREIGN AGENT GATE (AUTO-WIRED) ---
try:
    from security.agent_gate_blueprint import agent_gate_bp
    if "agent_gate" not in app.blueprints:
        app.register_blueprint(agent_gate_bp)
except Exception as _gate_err:
    app.logger.warning("Agent gate blueprint skipped: %s", _gate_err)
# --- END OMNIVERSE SOVEREIGN AGENT GATE ---
"""


def backup_file(path: Path, backup_dir: Path) -> None:
    if path.exists():
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup_dir / path.name)


def init_ledger_tables(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_used_nonces (
                nonce TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_approval_queue (
                intent_id TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                pi_uid TEXT NOT NULL,
                tier TEXT NOT NULL,
                action TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                lyo_fee_estimate REAL NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXECUTED')),
                created_at INTEGER NOT NULL,
                decided_at INTEGER,
                decided_by TEXT
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def wire_app_py(app_path: Path, backup_dir: Path) -> str:
    if not app_path.exists():
        return "app.py not found (skipped wiring)"
    content = app_path.read_text(encoding="utf-8")
    marker = "OMNIVERSE SOVEREIGN AGENT GATE (AUTO-WIRED)"
    if marker in content:
        return "app.py already wired"
    backup_file(app_path, backup_dir)
    app_path.write_text(content + "\n" + APP_SNIPPET.strip() + "\n", encoding="utf-8")
    return "app.py updated with backup"


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Omniverse Sovereign Agent Gate safely.")
    parser.add_argument("--project-dir", default=".", help="Path to Pi_Omniverse app directory")
    parser.add_argument("--db-name", default="omniverse_tripoli_ledger.db", help="Ledger SQLite filename")
    args = parser.parse_args()

    project_dir = Path(args.project_dir).resolve()
    security_dir = project_dir / "security"
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = project_dir / ".gate_backups" / stamp

    security_dir.mkdir(parents=True, exist_ok=True)
    init_file = security_dir / "__init__.py"
    if not init_file.exists():
        init_file.write_text("", encoding="utf-8")

    gate_file = security_dir / "agent_execution_gate.py"
    bp_file = security_dir / "agent_gate_blueprint.py"

    backup_file(gate_file, backup_dir)
    backup_file(bp_file, backup_dir)

    gate_file.write_text(GATE_CODE, encoding="utf-8")
    bp_file.write_text(BLUEPRINT_CODE, encoding="utf-8")

    db_path = project_dir / args.db_name
    init_ledger_tables(db_path)

    app_status = wire_app_py(project_dir / "app.py", backup_dir)

    secret_ok = len(os.environ.get("TRIPOLI_NODE_HMAC_SECRET", "").encode("utf-8")) >= 32
    print(f"[OK] security/agent_execution_gate.py written -> {gate_file}")
    print(f"[OK] security/agent_gate_blueprint.py written -> {bp_file}")
    print(f"[OK] SQLite ledger ready -> {db_path}")
    print(f"[INFO] {app_status}")
    print(f"[CHECK] TRIPOLI_NODE_HMAC_SECRET (>=32 bytes): {'OK' if secret_ok else 'MISSING'}")
    print("[NOTE] Keep Tripoli Node focused on env vars, health monitors, and SHA-256 backups.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
