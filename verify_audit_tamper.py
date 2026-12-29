from __future__ import annotations

import gc
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

from security.agent_execution_gate import SovereignExecutionGate


def check_chain(db_path: Path) -> tuple[bool, int, str]:
    gate = SovereignExecutionGate(db_path=str(db_path))
    try:
        return gate.verify_audit_chain()
    finally:
        del gate
        gc.collect()


def main() -> int:
    src_db = Path(os.environ.get("OMNIVERSE_LEDGER_DB", "omniverse_tripoli_ledger.db")).resolve()
    if not src_db.exists():
        print(f"MISSING_DB: {src_db}")
        return 1

    tmp_dir = Path(tempfile.mkdtemp(prefix="omniverse_audit_check_"))
    try:
        tmp_db = tmp_dir / "ledger_copy.db"
        shutil.copy2(src_db, tmp_db)

        ok, count, reason = check_chain(tmp_db)
        print(f"[BASELINE] ok={ok} entries={count} reason={reason}")
        if not ok or count == 0:
            print("[SKIP_TAMPER] Need at least 1 valid audit row to simulate tampering.")
            return 0 if ok else 1

        # 1) اختبار تعديل محتوى صف (actor)
        conn = sqlite3.connect(tmp_db)
        try:
            first_id = conn.execute("SELECT id FROM agent_audit_log ORDER BY id ASC LIMIT 1;").fetchone()[0]
            conn.execute("UPDATE agent_audit_log SET actor = 'tampered_actor' WHERE id = ?;", (first_id,))
            conn.commit()
        finally:
            conn.close()

        ok_mod, _, reason_mod = check_chain(tmp_db)
        print(f"[MODIFIED_ROW] ok={ok_mod} reason={reason_mod}")

        # 2) استعادة النسخة ثم اختبار كسر prev_hash
        shutil.copy2(src_db, tmp_db)
        conn = sqlite3.connect(tmp_db)
        try:
            last_id = conn.execute("SELECT id FROM agent_audit_log ORDER BY id DESC LIMIT 1;").fetchone()[0]
            conn.execute("UPDATE agent_audit_log SET prev_hash = ? WHERE id = ?;", ("f" * 64, last_id))
            conn.commit()
        finally:
            conn.close()

        ok_chain, _, reason_chain = check_chain(tmp_db)
        print(f"[BROKEN_CHAIN] ok={ok_chain} reason={reason_chain}")

        passed = (not ok_mod) and (not ok_chain)
        print(f"[RESULT] TAMPER_DETECTION={'PASS' if passed else 'FAIL'}")
        return 0 if passed else 1
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
