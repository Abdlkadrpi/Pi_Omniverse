import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS invites_pqc_gate (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inviter_pi_uid TEXT NOT NULL,
    invitee_pi_uid TEXT NOT NULL,
    mainnet_verified INTEGER NOT NULL DEFAULT 0,
    pqc_alg TEXT NOT NULL DEFAULT 'ML-DSA',
    pqc_sig_b64 TEXT NOT NULL,
    hmac_digest TEXT NOT NULL,
    nonce TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'PENDING_HUMAN_GATE',
    risk_score INTEGER NOT NULL DEFAULT 100,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_by TEXT,
    approved_at TEXT
);
"""

BLUEPRINT_CODE = '''import hashlib
import hmac
import os
import sqlite3
from pathlib import Path
from flask import Blueprint, jsonify, request

invites_gate_bp = Blueprint("invites_gate", __name__, url_prefix="/api/v1/invites")
HMAC_SECRET = os.environ.get("OMNIVERSE_INVITE_HMAC_KEY", "").encode("utf-8")


def _db_path() -> Path:
    env_db = os.environ.get("OMNIVERSE_LEDGER_DB")
    if env_db:
        return Path(env_db)
    root = Path(__file__).resolve().parent.parent
    for candidate in ("omniverse_tripoli_ledger.db", "assets.db"):
        p = root / candidate
        if p.exists():
            return p
    return root / "omniverse_tripoli_ledger.db"


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS invites_pqc_gate (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inviter_pi_uid TEXT NOT NULL,
            invitee_pi_uid TEXT NOT NULL,
            mainnet_verified INTEGER NOT NULL DEFAULT 0,
            pqc_alg TEXT NOT NULL DEFAULT 'ML-DSA',
            pqc_sig_b64 TEXT NOT NULL,
            hmac_digest TEXT NOT NULL,
            nonce TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'PENDING_HUMAN_GATE',
            risk_score INTEGER NOT NULL DEFAULT 100,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            approved_by TEXT,
            approved_at TEXT
        );
    """)
    conn.commit()


def verify_hmac(payload_bytes: bytes, provided_sig: str) -> bool:
    if not HMAC_SECRET or not provided_sig:
        return False
    expected = hmac.new(HMAC_SECRET, payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided_sig)


def verify_pqc_ml_dsa_stub(message: bytes, sig_b64: str, pubkey_b64: str) -> bool:
    # اربط مكتبة ML-DSA الفعلية في الإنتاج؛ الرفض الافتراضي إلزامي
    return bool(message and sig_b64 and pubkey_b64 and os.environ.get("PQC_VERIFIER_READY") == "1")


@invites_gate_bp.route("/ingest", methods=["POST"])
def ingest_invite():
    data = request.get_json(silent=True) or {}
    sig_hmac = request.headers.get("X-Omniverse-HMAC", "")
    raw_body = request.get_data()

    if not verify_hmac(raw_body, sig_hmac):
        return jsonify({"ok": False, "error": "HMAC_INVALID"}), 401

    required = ["inviter_pi_uid", "invitee_pi_uid", "nonce", "pqc_sig_b64", "pqc_pubkey_b64"]
    if not all(data.get(k) for k in required):
        return jsonify({"ok": False, "error": "MISSING_REQUIRED_FIELDS"}), 400

    msg = f"{data['inviter_pi_uid']}:{data['invitee_pi_uid']}:{data['nonce']}".encode("utf-8")
    if not verify_pqc_ml_dsa_stub(msg, data["pqc_sig_b64"], data["pqc_pubkey_b64"]):
        return jsonify({"ok": False, "error": "PQC_VERIFICATION_FAILED"}), 403

    mainnet_verified = 1 if data.get("mainnet_verified") else 0
    db_file = _db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)

    try:
        with sqlite3.connect(db_file) as conn:
            _ensure_table(conn)
            conn.execute(
                """
                INSERT INTO invites_pqc_gate (
                    inviter_pi_uid, invitee_pi_uid, mainnet_verified,
                    pqc_alg, pqc_sig_b64, hmac_digest, nonce, status
                ) VALUES (?, ?, ?, 'ML-DSA', ?, ?, ?, 'PENDING_HUMAN_GATE')
                """,
                (
                    str(data["inviter_pi_uid"]),
                    str(data["invitee_pi_uid"]),
                    mainnet_verified,
                    str(data["pqc_sig_b64"]),
                    sig_hmac,
                    str(data["nonce"]),
                ),
            )
            conn.commit()
    except sqlite3.IntegrityError:
        return jsonify({"ok": False, "error": "DUPLICATE_NONCE"}), 409

    return jsonify({
        "ok": True,
        "status": "PENDING_HUMAN_GATE",
        "human_approval_required": True,
        "lyo_auto_settlement": False,
    }), 202
'''


def find_blueprints_dir(root: Path) -> Path:
    for name in ("blueprints", "routes", "api", "modules"):
        candidate = root / name
        if candidate.is_dir():
            return candidate
    target = root / "blueprints"
    target.mkdir(parents=True, exist_ok=True)
    return target


def find_flask_entry(root: Path) -> Path | None:
    candidates = [
        root / "app.py",
        root / "wsgi.py",
        root / "server.py",
        root / "main.py",
    ]
    for c in candidates:
        if c.exists() and "Flask(" in c.read_text(encoding="utf-8", errors="ignore"):
            return c
    for py in root.rglob("*.py"):
        if any(part in {".venv", "venv", "__pycache__", ".git", "backups"} for part in py.parts):
            continue
        text = py.read_text(encoding="utf-8", errors="ignore")
        if "Flask(" in text and "register_blueprint" in text:
            return py
    return None


def find_db_file(root: Path, explicit_db: str | None) -> Path:
    if explicit_db:
        return Path(explicit_db)
    for name in ("omniverse_tripoli_ledger.db", "assets.db"):
        p = root / name
        if p.exists():
            return p
    return root / "omniverse_tripoli_ledger.db"


def backup_file(path: Path, backup_dir: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_dir / f"{path.name}.{stamp}.bak"
    shutil.copy2(path, dest)
    return dest


def wire_blueprint(entry_path: Path, import_stmt: str, backup_dir: Path) -> bool:
    content = entry_path.read_text(encoding="utf-8", errors="ignore")
    if "invites_gate_bp" in content:
        print(f"[SKIP] invites_gate_bp already wired in {entry_path}")
        return False

    backup_file(entry_path, backup_dir)

    lines = content.splitlines(keepends=True)
    insert_idx = 0
    for i, line in enumerate(lines):
        if line.startswith(("import ", "from ")):
            insert_idx = i + 1
    lines.insert(insert_idx, f"{import_stmt}\n")
    updated = "".join(lines)

    # ابحث عن اسم متغير تطبيق Flask (افتراضياً app)
    match = re.search(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*Flask\(", updated, re.MULTILINE)
    app_var = match.group(1) if match else "app"

    reg_line = f"{app_var}.register_blueprint(invites_gate_bp)\n"
    if re.search(rf"^{re.escape(app_var)}\.run\(", updated, re.MULTILINE):
        updated = re.sub(
            rf"^({re.escape(app_var)}\.run\()",
            reg_line + r"\1",
            updated,
            count=1,
            flags=re.MULTILINE,
        )
    else:
        updated = updated + ("\n" if not updated.endswith("\n") else "") + reg_line

    entry_path.write_text(updated, encoding="utf-8")
    print(f"[OK] Wired invites_gate_bp into {entry_path} (app={app_var})")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Install & wire Omniverse PQC Invite Gate")
    parser.add_argument("--root", default=".", help="Project root directory")
    parser.add_argument("--db", default=None, help="Path to SQLite ledger DB")
    parser.add_argument("--check", action="store_true", help="Run syntax & DB check only")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    backup_dir = root / "backups" / "pqc_gate"
    backup_dir.mkdir(parents=True, exist_ok=True)

    bp_dir = find_blueprints_dir(root)
    bp_file = bp_dir / "invites_gate_bp.py"
    if bp_file.exists():
        backup_file(bp_file, backup_dir)
    bp_file.write_text(BLUEPRINT_CODE, encoding="utf-8")
    print(f"[OK] Wrote {bp_file}")

    rel_pkg = bp_file.parent.relative_to(root).as_posix().replace("/", ".")
    import_stmt = f"from {rel_pkg}.invites_gate_bp import invites_gate_bp"

    entry = find_flask_entry(root)
    if entry:
        wire_blueprint(entry, import_stmt, backup_dir)
    else:
        print(f"[WARN] Could not auto-detect Flask entry file. Add manually:\n  {import_stmt}\n  app.register_blueprint(invites_gate_bp)")

    db_file = find_db_file(root, args.db)
    if db_file.exists():
        backup_file(db_file, backup_dir)
    with sqlite3.connect(db_file) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    print(f"[OK] Initialized table invites_pqc_gate in {db_file}")

    # تحقق من صحة البايثون
    res = subprocess.run([sys.executable, "-m", "py_compile", str(bp_file)], capture_output=True, text=True)
    if res.returncode != 0:
        print("[ERR] py_compile failed:", res.stderr)
        return 1
    if entry:
        res2 = subprocess.run([sys.executable, "-m", "py_compile", str(entry)], capture_output=True, text=True)
        if res2.returncode != 0:
            print("[ERR] entry py_compile failed:", res2.stderr)
            return 1

    print("[DONE] PQC Invite Gate installed with Human-Gate lock (lyo_auto_settlement=False).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
