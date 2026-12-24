import argparse
import hashlib
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

HOOK_BLOCK = """
# === Omniverse PQC Gate Audit & SHA-256 Guard (Surgical) ===
OMNIVERSE_ROOT="${OMNIVERSE_ROOT:-$HOME/Desktop/Pi_Omniverse}"
LEDGER_DB="${OMNIVERSE_LEDGER_DB:-$OMNIVERSE_ROOT/omniverse_tripoli_ledger.db}"
PQC_BACKUP_DIR="${OMNIVERSE_ROOT}/backups/pqc_gate"
MANIFEST_DIR="${OMNIVERSE_ROOT}/backups/manifests"
mkdir -p "$MANIFEST_DIR"

if [ -f "$LEDGER_DB" ]; then
  python - "$LEDGER_DB" <<'PYEOF'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
if "invites_pqc_gate" not in tables:
    raise SystemExit("MISSING_TABLE_invites_pqc_gate")
cnt = conn.execute("SELECT COUNT(*) FROM invites_pqc_gate").fetchone()[0]
pending = conn.execute("SELECT COUNT(*) FROM invites_pqc_gate WHERE status='PENDING_HUMAN_GATE'").fetchone()[0]
print(f"[AUDIT] invites_pqc_gate total={cnt} pending={pending}")
PYEOF
  STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
  sha256sum "$LEDGER_DB" > "$MANIFEST_DIR/omniverse_tripoli_ledger.db.${STAMP}.sha256"
  if [ -d "$PQC_BACKUP_DIR" ]; then
    find "$PQC_BACKUP_DIR" -type f ! -name '*.sha256' -exec sha256sum {} + > "$MANIFEST_DIR/pqc_gate_backups.${STAMP}.sha256"
  fi
fi
# === End Omniverse PQC Gate Audit ===
"""


def find_worker(root: Path, explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit)
        return p if p.exists() else None
    for candidate in (
        root / "sync_tripoli_worker.sh",
        root / "scripts" / "sync_tripoli_worker.sh",
        Path.home() / "sync_tripoli_worker.sh",
        Path.home() / "scripts" / "sync_tripoli_worker.sh",
    ):
        if candidate.exists():
            return candidate
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--worker", default=None)
    args = parser.parse_args()

    root = Path(args.root).resolve()
    worker = find_worker(root, args.worker)
    if not worker:
        print("[WARN] sync_tripoli_worker.sh not found in default paths. Pass --worker /path/to/sync_tripoli_worker.sh")
        return 1

    backup_dir = root / "backups" / "pqc_gate"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    shutil.copy2(worker, backup_dir / f"{worker.name}.{stamp}.bak")

    text = worker.read_text(encoding="utf-8", errors="ignore")
    if "Omniverse PQC Gate Audit & SHA-256 Guard" in text:
        print(f"[SKIP] Hook already present in {worker}")
        return 0

    worker.write_text(text + "\n" + HOOK_BLOCK, encoding="utf-8")
    print(f"[OK] Patched {worker} with PQC Gate audit & SHA-256 manifest generation.")

    ledger = root / "omniverse_tripoli_ledger.db"
    if ledger.exists():
        digest = hashlib.sha256(ledger.read_bytes()).hexdigest()
        manifest = root / "backups" / "manifests"
        manifest.mkdir(parents=True, exist_ok=True)
        (manifest / "omniverse_tripoli_ledger.db.latest.sha256").write_text(
            f"{digest}  {ledger.name}\n", encoding="utf-8"
        )
        with sqlite3.connect(ledger) as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='invites_pqc_gate'"
            ).fetchone()
        print(f"[OK] Ledger table invites_pqc_gate present={bool(exists)} | sha256={digest[:16]}...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
