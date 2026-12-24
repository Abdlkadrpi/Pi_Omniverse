import hashlib
import hmac
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BP_CODE = '''import hashlib
import hmac
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from flask import Blueprint, jsonify, request

human_gate_invites_bp = Blueprint(
    "human_gate_invites", __name__, url_prefix="/api/v1/human-gate/invites"
)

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


def _valid_hmac(raw_body: bytes, sig: str) -> bool:
    if not HMAC_SECRET or not sig:
        return False
    expected = hmac.new(HMAC_SECRET, raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


@human_gate_invites_bp.route("/pending", methods=["GET"])
def list_pending_invites():
    sig = request.headers.get("X-Omniverse-HMAC", "")
    if not _valid_hmac(b"", sig):
        return jsonify({"ok": False, "error": "HMAC_INVALID"}), 401

    db_file = _db_path()
    if not db_file.exists():
        return jsonify({"ok": True, "items": []}), 200

    with sqlite3.connect(db_file) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT id, inviter_pi_uid, invitee_pi_uid, mainnet_verified,
                   pqc_alg, nonce, status, risk_score, created_at
            FROM invites_pqc_gate
            WHERE status = 'PENDING_HUMAN_GATE'
            ORDER BY id DESC
            LIMIT 100
            """
        ).fetchall()

    return jsonify({"ok": True, "items": [dict(r) for r in rows]}), 200


@human_gate_invites_bp.route("/<int:invite_id>/decide", methods=["POST"])
def decide_invite(invite_id: int):
    raw_body = request.get_data()
    sig = request.headers.get("X-Omniverse-HMAC", "")
    if not _valid_hmac(raw_body, sig):
        return jsonify({"ok": False, "error": "HMAC_INVALID"}), 401

    data = request.get_json(silent=True) or {}
    decision = str(data.get("decision", "")).upper().strip()
    approver = str(request.headers.get("X-Operator-Id") or data.get("approver_id") or "").strip()

    if decision not in {"APPROVED", "REJECTED"}:
        return jsonify({"ok": False, "error": "INVALID_DECISION"}), 400
    if not approver:
        return jsonify({"ok": False, "error": "APPROVER_REQUIRED"}), 400

    db_file = _db_path()
    now_iso = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(db_file) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, status, mainnet_verified FROM invites_pqc_gate WHERE id = ?",
            (invite_id,),
        ).fetchone()
        if not row:
            return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
        if row["status"] != "PENDING_HUMAN_GATE":
            return jsonify({"ok": False, "error": "ALREADY_FINALIZED", "status": row["status"]}), 409
        if decision == "APPROVED" and int(row["mainnet_verified"] or 0) != 1:
            return jsonify({"ok": False, "error": "MAINNET_NOT_VERIFIED"}), 412

        conn.execute(
            """
            UPDATE invites_pqc_gate
            SET status = ?, approved_by = ?, approved_at = ?
            WHERE id = ?
            """,
            (decision, approver, now_iso, invite_id),
        )
        conn.commit()

    return jsonify({
        "ok": True,
        "id": invite_id,
        "status": decision,
        "approved_by": approver,
        "approved_at": now_iso,
        "lyo_auto_settlement": False,
    }), 200
'''

JS_SNIPPET = '''
// === Omniverse Human-Gate Invites Console (Surgical) ===
async function loadPendingInviteGates(hmacHex, operatorId) {
  const container = document.getElementById("human-gate-invites-panel");
  if (!container) return;

  const res = await fetch("/api/v1/human-gate/invites/pending", {
    headers: {
      "X-Omniverse-HMAC": hmacHex || "",
      "X-Operator-Id": operatorId || "",
    },
  });
  const payload = await res.json().catch(() => ({}));
  container.textContent = "";

  if (!res.ok || !payload.ok) {
    const err = document.createElement("div");
    err.textContent = "تعذر تحميل طلبات الاعتماد: " + (payload.error || res.status);
    container.appendChild(err);
    return;
  }

  for (const item of payload.items || []) {
    const row = document.createElement("div");
    row.className = "gate-invite-row";

    const meta = document.createElement("span");
    meta.textContent = `#${item.id} | ${item.inviter_pi_uid} -> ${item.invitee_pi_uid} | Mainnet=${item.mainnet_verified} | Risk=${item.risk_score}`;

    const approveBtn = document.createElement("button");
    approveBtn.type = "button";
    approveBtn.textContent = "اعتماد";
    approveBtn.disabled = Number(item.mainnet_verified) !== 1;
    approveBtn.addEventListener("click", () => decideInviteGate(item.id, "APPROVED", hmacHex, operatorId));

    const rejectBtn = document.createElement("button");
    rejectBtn.type = "button";
    rejectBtn.textContent = "رفض";
    rejectBtn.addEventListener("click", () => decideInviteGate(item.id, "REJECTED", hmacHex, operatorId));

    row.append(meta, approveBtn, rejectBtn);
    container.appendChild(row);
  }
}

async function decideInviteGate(inviteId, decision, hmacHex, operatorId) {
  const body = JSON.stringify({ decision, approver_id: operatorId });
  const res = await fetch(`/api/v1/human-gate/invites/${inviteId}/decide`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Omniverse-HMAC": hmacHex || "",
      "X-Operator-Id": operatorId || "",
    },
    body,
  });
  const payload = await res.json().catch(() => ({}));
  if (!res.ok || !payload.ok) {
    alert("فشل تسجيل القرار: " + (payload.error || res.status));
    return;
  }
  await loadPendingInviteGates(hmacHex, operatorId);
}
'''


def backup(path: Path, backup_dir: Path) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    shutil.copy2(path, backup_dir / f"{path.name}.{stamp}.bak")


def main() -> int:
    root = Path(".").resolve()
    backup_dir = root / "backups" / "pqc_gate"
    backup_dir.mkdir(parents=True, exist_ok=True)

    bp_path = root / "blueprints" / "human_gate_invites_bp.py"
    bp_path.parent.mkdir(parents=True, exist_ok=True)
    if bp_path.exists():
        backup(bp_path, backup_dir)
    bp_path.write_text(BP_CODE, encoding="utf-8")
    print(f"[OK] Wrote {bp_path}")

    app_path = root / "app.py"
    if app_path.exists():
        app_text = app_path.read_text(encoding="utf-8")
        if "human_gate_invites_bp" not in app_text:
            backup(app_path, backup_dir)
            anchor = "app.register_blueprint(invites_gate_bp)\n"
            imp = "from blueprints.human_gate_invites_bp import human_gate_invites_bp\n"
            reg = "app.register_blueprint(human_gate_invites_bp)\n"
            if anchor in app_text:
                app_text = app_text.replace(anchor, anchor + imp + reg, 1)
            else:
                app_text += "\n" + imp + reg
            app_path.write_text(app_text, encoding="utf-8")
            print("[OK] Wired human_gate_invites_bp into app.py")

    js_path = root / "static" / "js" / "dashboard.js"
    if js_path.exists():
        js_text = js_path.read_text(encoding="utf-8")
        if "loadPendingInviteGates" not in js_text:
            backup(js_path, backup_dir)
            js_path.write_text(js_text + "\n" + JS_SNIPPET, encoding="utf-8")
            print("[OK] Appended Human-Gate UI handlers to static/js/dashboard.js")

    html_path = root / "templates" / "index.html"
    if html_path.exists():
        html_text = html_path.read_text(encoding="utf-8")
        if 'id="human-gate-invites-panel"' not in html_text:
            backup(html_path, backup_dir)
            panel = '\n<section id="human-gate-invites-section"><h3>اعتماد الدعوات (Human-Gate)</h3><div id="human-gate-invites-panel"></div></section>\n'
            if "</body>" in html_text:
                html_text = html_text.replace("</body>", panel + "</body>", 1)
            else:
                html_text += panel
            html_path.write_text(html_text, encoding="utf-8")
            print("[OK] Added panel container to templates/index.html")

    db_path = root / "omniverse_tripoli_ledger.db"
    if db_path.exists():
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_invites_pqc_status ON invites_pqc_gate(status)"
            )
            conn.commit()
        print("[OK] Verified index idx_invites_pqc_status")

    res = subprocess.run([sys.executable, "-m", "py_compile", str(bp_path)], capture_output=True, text=True)
    if res.returncode != 0:
        print("[ERR] py_compile:", res.stderr)
        return 1
    print("[DONE] Human-Gate Invites wired cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
