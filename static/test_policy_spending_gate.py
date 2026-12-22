import hashlib
import hmac
import importlib
import inspect
import json
from pathlib import Path
import pytest


def _load_gate_module():
    return importlib.import_module("services.policy_spending_gate")


def _configure_env(monkeypatch, db_path: Path, secret: str = "test-hmac-secret-32-chars-minimum-ok"):
    monkeypatch.setenv("OMNIVERSE_GATE_HMAC_SECRET", secret)
    monkeypatch.setenv("OMNIVERSE_LEDGER_DB", str(db_path))
    monkeypatch.setenv("POLICY_ALLOWLIST", "dest_treasury_main,dest_rwa_escrow")
    monkeypatch.setenv("POLICY_MAX_TX_AMOUNT", "50.0")
    monkeypatch.setenv("POLICY_DAILY_LIMIT", "250.0")
    monkeypatch.setenv("POLICY_LYO_PER_UNIT", "0.01")
    monkeypatch.setenv("POLICY_REQUIRE_KYC", "true")


def _evaluate_tx(mod, payload: dict):
    """يدعم كلا الأسلوبين: PolicySpendingGate.evaluate(...) أو دالة evaluate_policy(...)."""
    if hasattr(mod, "PolicySpendingGate"):
        gate_cls = mod.PolicySpendingGate
        sig = inspect.signature(gate_cls.__init__)
        params = list(sig.parameters.keys())[1:]
        if "db_path" in params:
            gate = gate_cls(db_path=payload.get("db_path"))
        else:
            gate = gate_cls()
        clean_payload = {k: v for k, v in payload.items() if k != "db_path"}
        if hasattr(gate, "evaluate"):
            return gate.evaluate(clean_payload)
        if hasattr(gate, "evaluate_transaction"):
            return gate.evaluate_transaction(clean_payload)

    for fn_name in ("evaluate_policy", "evaluate_spending_policy", "evaluate"):
        if hasattr(mod, fn_name):
            return getattr(mod, fn_name)(payload)

    raise AttributeError("No compatible evaluate entrypoint found in services.policy_spending_gate")


def _extract_decision(result: dict) -> str:
    if "policy" in result and isinstance(result["policy"], dict):
        return result["policy"].get("decision", "")
    return result.get("decision", "")


def _extract_reason(result: dict) -> str:
    if "policy" in result and isinstance(result["policy"], dict):
        return result["policy"].get("reason", "")
    return result.get("reason", "")


def test_fail_closed_when_hmac_secret_missing(monkeypatch, tmp_path):
    db_path = tmp_path / "ledger.db"
    _configure_env(monkeypatch, db_path, secret="")
    monkeypatch.delenv("OMNIVERSE_GATE_HMAC_SECRET", raising=False)

    mod = _load_gate_module()
    payload = {
        "db_path": str(db_path),
        "idempotency_key": "idem-missing-secret",
        "agent_id": "tripoli-node-01",
        "actor_pi_uid": "pi_user_1",
        "kyc_verified": True,
        "destination": "dest_treasury_main",
        "amount": 10.0,
    }

    try:
        res = _evaluate_tx(mod, payload)
        assert _extract_decision(res) in {"DENIED", "ERROR", "FAIL_CLOSED"}
    except RuntimeError as exc:
        assert "OMNIVERSE_GATE_HMAC_SECRET" in str(exc) or "SECRET" in str(exc).upper()


def test_denies_unverified_kyc(monkeypatch, tmp_path):
    db_path = tmp_path / "ledger.db"
    _configure_env(monkeypatch, db_path)
    mod = _load_gate_module()

    res = _evaluate_tx(
        mod,
        {
            "db_path": str(db_path),
            "idempotency_key": "idem-kyc-01",
            "agent_id": "tripoli-node-01",
            "actor_pi_uid": "pi_user_2",
            "kyc_verified": False,
            "destination": "dest_treasury_main",
            "amount": 10.0,
        },
    )
    assert _extract_decision(res) == "DENIED"
    assert "KYC" in _extract_reason(res).upper()


def test_denies_destination_not_in_allowlist(monkeypatch, tmp_path):
    db_path = tmp_path / "ledger.db"
    _configure_env(monkeypatch, db_path)
    mod = _load_gate_module()

    res = _evaluate_tx(
        mod,
        {
            "db_path": str(db_path),
            "idempotency_key": "idem-allowlist-01",
            "agent_id": "tripoli-node-01",
            "actor_pi_uid": "pi_user_3",
            "kyc_verified": True,
            "destination": "dest_untrusted_wallet",
            "amount": 10.0,
        },
    )
    assert _extract_decision(res) == "DENIED"


def test_pending_human_approval_above_per_tx_cap(monkeypatch, tmp_path):
    db_path = tmp_path / "ledger.db"
    _configure_env(monkeypatch, db_path)
    mod = _load_gate_module()

    res = _evaluate_tx(
        mod,
        {
            "db_path": str(db_path),
            "idempotency_key": "idem-cap-01",
            "agent_id": "tripoli-node-01",
            "actor_pi_uid": "pi_user_4",
            "kyc_verified": True,
            "destination": "dest_treasury_main",
            "amount": 75.0,  # أعلى من POLICY_MAX_TX_AMOUNT=50.0
        },
    )
    assert _extract_decision(res) == "PENDING_HUMAN_APPROVAL"


def test_daily_limit_enforcement_across_transactions(monkeypatch, tmp_path):
    db_path = tmp_path / "ledger.db"
    _configure_env(monkeypatch, db_path)
    monkeypatch.setenv("POLICY_MAX_TX_AMOUNT", "100.0")
    monkeypatch.setenv("POLICY_DAILY_LIMIT", "150.0")
    mod = _load_gate_module()

    first = _evaluate_tx(
        mod,
        {
            "db_path": str(db_path),
            "idempotency_key": "idem-daily-1",
            "agent_id": "tripoli-node-01",
            "actor_pi_uid": "pi_user_5",
            "kyc_verified": True,
            "destination": "dest_rwa_escrow",
            "amount": 90.0,
        },
    )
    assert _extract_decision(first) in {"APPROVED", "ALLOW", "PENDING_HUMAN_APPROVAL"}

    second = _evaluate_tx(
        mod,
        {
            "db_path": str(db_path),
            "idempotency_key": "idem-daily-2",
            "agent_id": "tripoli-node-01",
            "actor_pi_uid": "pi_user_5",
            "kyc_verified": True,
            "destination": "dest_rwa_escrow",
            "amount": 90.0,  # المجموع 180 > 150
        },
    )
    assert _extract_decision(second) in {"DENIED", "PENDING_HUMAN_APPROVAL"}


def test_idempotent_replay_and_hmac_receipt_verification(monkeypatch, tmp_path):
    secret = "super-strong-test-secret-for-hmac-2026-xyz"
    db_path = tmp_path / "ledger.db"
    _configure_env(monkeypatch, db_path, secret=secret)
    mod = _load_gate_module()

    payload = {
        "db_path": str(db_path),
        "idempotency_key": "idem-replay-01",
        "agent_id": "tripoli-node-01",
        "actor_pi_uid": "pi_user_6",
        "kyc_verified": True,
        "destination": "dest_treasury_main",
        "amount": 25.0,
    }

    r1 = _evaluate_tx(mod, payload)
    r2 = _evaluate_tx(mod, payload)

    assert _extract_decision(r1) == _extract_decision(r2)
    if "idempotent_replay" in r2:
        assert r2["idempotent_replay"] is True

    receipt = r1.get("receipt") or r1.get("signature")
    if isinstance(receipt, dict) and "payload" in receipt and "hmac" in receipt:
        canonical = json.dumps(receipt["payload"], sort_keys=True, separators=(",", ":")).encode()
        expected = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()
        assert hmac.compare_digest(expected, receipt["hmac"])
