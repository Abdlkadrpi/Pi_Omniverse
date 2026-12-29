#!/usr/bin/env bash
set -euo pipefail

# === AUDIT CHAIN INTEGRITY GUARD (SHA3-256) ===
LEDGER_DB="${OMNIVERSE_LEDGER_DB:-omniverse_tripoli_ledger.db}"
ALERT_LOG="${AUDIT_ALERT_LOG:-logs/audit_guard_alerts.log}"
ALERT_MAX_BYTES="${AUDIT_ALERT_MAX_BYTES:-5242880}"
ALERT_KEEP_COUNT="${AUDIT_ALERT_KEEP_COUNT:-5}"
PYTHON_BIN="${PYTHON_BIN:-python}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN="python3"
fi

rotate_alert_log() {
  local log_file="$1"
  local max_bytes="$2"
  local keep_count="${3:-5}"
  [ -f "$log_file" ] || return 0

  local size_bytes=0
  size_bytes="$(wc -c < "$log_file" 2>/dev/null || echo 0)"
  if [ "$size_bytes" -gt "$max_bytes" ]; then
    local stamp
    stamp="$(date -u '+%Y%m%dT%H%M%SZ')"
    mv "$log_file" "${log_file}.${stamp}"

    "$PYTHON_BIN" - "$log_file" "$keep_count" <<'PY'
from pathlib import Path
import sys

log_path = Path(sys.argv[1])
keep = int(sys.argv[2])
prefix = log_path.name + "."
rotated = [
    f for f in log_path.parent.iterdir()
    if f.is_file() and f.name.startswith(prefix)
]
rotated.sort(key=lambda f: (f.stat().st_mtime, f.name), reverse=True)
removed = 0
for old in rotated[keep:]:
    try:
        old.unlink()
        removed += 1
    except OSError as e:
        print(f"[ROTATE_WARN] failed to remove {old}: {e}", file=sys.stderr)
print(f"[ROTATE_PRUNE] total={len(rotated)} kept={min(len(rotated), keep)} removed={removed}")
PY
  fi
}

if [ -f "$LEDGER_DB" ]; then
  echo "[AUDIT_GUARD] Verifying SHA3-256 audit chain for $LEDGER_DB..."
  AUDIT_OUT="$("$PYTHON_BIN" - <<'PY' 2>&1 || true
import os, sys
from security.agent_execution_gate import SovereignExecutionGate

db_path = os.environ.get("OMNIVERSE_LEDGER_DB", "omniverse_tripoli_ledger.db")
gate = SovereignExecutionGate(db_path=db_path)
ok, count, reason = gate.verify_audit_chain()
print(f"AUDIT_CHAIN -> ok={ok} entries={count} reason={reason}")
sys.exit(0 if ok else 2)
PY
)"
  echo "$AUDIT_OUT"
  if ! printf '%s
' "$AUDIT_OUT" | grep -q "ok=True"; then
    mkdir -p "$(dirname "$ALERT_LOG")"
    rotate_alert_log "$ALERT_LOG" "$ALERT_MAX_BYTES" "$ALERT_KEEP_COUNT"
    TS_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    HOST_NAME="$(hostname 2>/dev/null || echo 'DESKTOP-78JJBVM')"
    printf '[%s] ALERT host=%s target=DESKTOP-96H7JO5 db=%s detail="%s"
'       "$TS_UTC" "$HOST_NAME" "$LEDGER_DB" "$(printf '%s' "$AUDIT_OUT" | tr '
' '; ')" >> "$ALERT_LOG"
    echo "[ERROR] Audit chain verification FAILED. Alert logged to $ALERT_LOG. Aborting sync to DESKTOP-96H7JO5." >&2
    exit 2
  fi
fi
# === END AUDIT CHAIN INTEGRITY GUARD ===

NODE_SHORT="/c/Users/677B~1/Desktop/OMNIVE~1"
SNAP_DIR="$NODE_SHORT/backups_snap"
LOG_FILE="$NODE_SHORT/logs/worker_sync.log"
CFG="/c/Users/677B~1/.ssh/config"
REMOTE_HOST="DESKTOP-96H7JO5"
REMOTE_DIR="C:/Omniverse_Worker"
REMOTE_WIN_DIR="C:\\Omniverse_Worker"
KEEP_LOCAL=7
KEEP_REMOTE=7

mkdir -p "$SNAP_DIR" "$(dirname "$LOG_FILE")"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
STAGE_DIR="$SNAP_DIR/$STAMP"
ARCHIVE_NAME="tripoli_db_${STAMP}.tar.gz"
ARCHIVE_PATH="$SNAP_DIR/$ARCHIVE_NAME"
CURRENT_STEP="init"

log() {
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$LOG_FILE"
}

on_error() {
  local rc=$?
  local line=${BASH_LINENO[0]:-0}
  log "SYNC_FAIL step=${CURRENT_STEP} line=${line} rc=${rc} file=${ARCHIVE_NAME}"
}

cleanup_stage() {
  rm -rf "$STAGE_DIR"
}
trap on_error ERR
trap cleanup_stage EXIT

run_remote_ps() {
  local ps_script="$1"
  local enc
  enc="$(printf '%s' "$ps_script" | iconv -f UTF-8 -t UTF-16LE | base64 -w0 2>/dev/null || printf '%s' "$ps_script" | iconv -f UTF-8 -t UTF-16LE | base64 | tr -d '\n')"


  ssh -F "$CFG" -o BatchMode=yes -o ConnectTimeout=8 "$REMOTE_HOST" "powershell -NoProfile -EncodedCommand $enc"
}

mkdir -p "$STAGE_DIR"

# 1) التحقق من سلامة قواعد البيانات وأخذ لقطة متسقة عبر backup API
CURRENT_STEP="sqlite_snapshot"
for db_name in "assets.db" "omniverse_tripoli_ledger.db"; do
  src_posix="$NODE_SHORT/$db_name"
  if [ ! -f "$src_posix" ]; then
    log "ERROR missing db: $src_posix"
    exit 1
  fi
  src_win="$(cygpath -w "$src_posix")"
  dst_win="$(cygpath -w "$STAGE_DIR/$db_name")"

  python -c '
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
ok = src.execute("PRAGMA integrity_check;").fetchall()
if ok != [("ok",)]:
    raise RuntimeError(f"integrity_check failed: {ok}")
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
' "$src_win" "$dst_win"
done

# 2) ضغط اللقطة وحساب SHA-256 محلياً
CURRENT_STEP="archive_hash"
tar -czf "$ARCHIVE_PATH" -C "$SNAP_DIR" "$STAMP"
LOCAL_HASH="$(sha256sum "$ARCHIVE_PATH" | awk '{print toupper($1)}')"
log "SNAP_READY file=$ARCHIVE_NAME sha256=$LOCAL_HASH"

# 3) نقل الأرشيف عبر مفتاح ED25519 بدون كلمة مرور
CURRENT_STEP="scp_upload"
scp -F "$CFG" -o BatchMode=yes -o ConnectTimeout=8 "$ARCHIVE_PATH" "${REMOTE_HOST}:${REMOTE_DIR}/"

# 4) مطابقة SHA-256 على DESKTOP-96H7JO5
CURRENT_STEP="remote_sha256"
REMOTE_HASH="$(run_remote_ps "\$p = '${REMOTE_DIR}/${ARCHIVE_NAME}'; if (Test-Path -LiteralPath \$p) { (Get-FileHash -LiteralPath \$p -Algorithm SHA256).Hash } else { 'MISSING' }" | tr -d '\r\n ' | grep -oE '[A-F0-9]{64}' | head -n 1 || true)"

if [ -z "$REMOTE_HASH" ] || [ "$REMOTE_HASH" != "$LOCAL_HASH" ]; then
  CURRENT_STEP="hash_mismatch"
  log "FAIL hash_mismatch local=$LOCAL_HASH remote=${REMOTE_HASH:-NONE}"
  exit 2
fi

log "SYNC_OK file=$ARCHIVE_NAME sha256=$REMOTE_HASH"

# 5) تدوير النسخ القديمة على DESKTOP-96H7JO5 (الإبقاء على أحدث KEEP_REMOTE أرشيفات)
CURRENT_STEP="remote_rotate"
ROTATE_SUMMARY="$(run_remote_ps "\$files = Get-ChildItem -LiteralPath '${REMOTE_WIN_DIR}' -Filter 'tripoli_db_*.tar.gz' -File | Sort-Object LastWriteTime -Descending; \$old = \$files | Select-Object -Skip ${KEEP_REMOTE}; \$removed = 0; foreach (\$f in \$old) { Remove-Item -LiteralPath \$f.FullName -Force; \$removed++ }; 'kept=' + (@(\$files | Select-Object -First ${KEEP_REMOTE})).Count + ' removed=' + \$removed" | tr -d '\r\n' | grep -oE 'kept=[0-9]+ removed=[0-9]+' | head -n 1 || true)"
log "REMOTE_ROTATE ${ROTATE_SUMMARY:-checked}"

# 6) تدوير النسخ المحلية القديمة مع الإبقاء على أحدث KEEP_LOCAL أرشيفات
CURRENT_STEP="local_rotate"
ls -1t "$SNAP_DIR"/tripoli_db_*.tar.gz 2>/dev/null | tail -n +$((KEEP_LOCAL + 1)) | xargs -r rm -f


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
