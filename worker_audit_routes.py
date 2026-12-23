import hmac
import os
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from worker_audit_reader import read_latest_worker_sync_summary

worker_audit_bp = Blueprint("worker_audit_bp", __name__)


def _default_audit_dir() -> Path:
    desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
    return (desktop / "Omniverse_Backups" / "Audit_Reports").resolve()


def _is_authorized_read() -> bool:
    expected = os.environ.get("OMNIVERSE_AUDIT_READ_TOKEN", "").strip()
    if not expected:
        return False

    auth_header = request.headers.get("Authorization", "")
    provided = ""
    if auth_header.startswith("Bearer "):
        provided = auth_header[7:].strip()
    else:
        provided = request.headers.get("X-Audit-Read-Token", "").strip()

    if not provided:
        return False
    return hmac.compare_digest(provided, expected)


@worker_audit_bp.get("/api/v1/worker/sync-audit/latest")
def get_latest_worker_sync_audit():
    if not _is_authorized_read():
        return jsonify({"ok": False, "error": "unauthorized_read_only_audit"}), 401

    audit_dir = _default_audit_dir()
    expected_parent = (
        Path(os.environ.get("USERPROFILE", str(Path.home())))
        / "Desktop"
        / "Omniverse_Backups"
    ).resolve()

    if expected_parent not in audit_dir.parents:
        return jsonify({"ok": False, "error": "invalid_audit_scope"}), 403

    try:
        summary = read_latest_worker_sync_summary(audit_dir)
    except FileNotFoundError:
        return jsonify({"ok": False, "error": "sync_audit_not_found"}), 404
    except Exception:
        current_app.logger.exception("Failed to read worker sync audit log")
        return jsonify({"ok": False, "error": "audit_read_error"}), 500

    return jsonify(
        {
            "ok": True,
            "mode": "READ_ONLY",
            "governance": summary.get("Governance", "HUMAN_IN_THE_LOOP"),
            "audit": summary,
        }
    ), 200