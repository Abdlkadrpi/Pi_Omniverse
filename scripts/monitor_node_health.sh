#!/usr/bin/env bash
set -u

REPO_DIR="${REPO_DIR:-$HOME/Desktop/Omniverse_Agent_System}"
LOG_FILE="${LOG_FILE:-$REPO_DIR/logs/worker_sync.log}"
REMOTE_HOST="${REMOTE_HOST:-DESKTOP-96H7JO5}"
SSH_CONFIG="${SSH_CONFIG:-/c/Users/677B~1/.ssh/config}"
MIN_FREE_GB="${MIN_FREE_GB:-15}"
MAX_USED_PCT="${MAX_USED_PCT:-88}"
FALLBACK_SHA="${EXPECTED_SHA:-5D2715376BB9718B03B4D7C1ABC51DE6C064D5B90872DEE582BC63E104E39F29}"

mkdir -p "$(dirname "$LOG_FILE")"
TS="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"

# قراءة أحدث بصمة معتمدة من SYNC_OK في worker_sync.log
EXPECTED_SHA=""
if [[ -f "$LOG_FILE" ]]; then
  EXPECTED_SHA="$(awk -F'sha256=' '/SYNC_OK /{v=$2} END{gsub(/[^0-9A-Fa-f]/,"",v); print toupper(v)}' "$LOG_FILE")"
fi
EXPECTED_SHA="${EXPECTED_SHA:-$FALLBACK_SHA}"

# 1) فحص القرص C:
read -r USED_GB FREE_GB USED_PCT < <(df -BG /c 2>/dev/null | awk 'NR==2{gsub(/G/,"",$3);gsub(/G/,"",$4);gsub(/%/,"",$5);print $3,$4,$5}')
DISK_WARN=0
if [[ -z "${FREE_GB:-}" || -z "${USED_PCT:-}" ]]; then
  DISK_MSG="C_DISK_READ_FAILED"; DISK_WARN=1
else
  DISK_MSG="C_FREE=${FREE_GB}G C_USED=${USED_GB}G (${USED_PCT}%)"
  (( FREE_GB < MIN_FREE_GB || USED_PCT >= MAX_USED_PCT )) && { DISK_MSG="$DISK_MSG THRESHOLD_BREACH"; DISK_WARN=1; }
fi

# 2) فحص SHA-256 لأحدث أرشيف على DESKTOP-96H7JO5
PS_LINE='$d="C:\Omniverse_Worker";$f=Get-ChildItem -LiteralPath $d -Filter "tripoli_db_*.tar.gz"|Sort LastWriteTime -Desc|Select -First 1;if(!$f){"ARCHIVE=MISSING";exit 2};$h=(Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToUpper();"ARCHIVE="+$f.Name+" SHA256="+$h'
OUT="$(printf '%s\n' "$PS_LINE" | ssh -F "$SSH_CONFIG" -o BatchMode=yes -o ConnectTimeout=5 "$REMOTE_HOST" 'powershell.exe -NoProfile -ExecutionPolicy Bypass -Command -' 2>/dev/null | tr -d '\r')"
RC=$?

SHA_WARN=0
if (( RC == 0 )); then
  ARCH="$(echo "$OUT" | sed -n 's/.*ARCHIVE=\([^ ]*\).*/\1/p')"
  SHA="$(echo "$OUT" | sed -n 's/.*SHA256=\([0-9A-F]*\).*/\1/p')"
  if [[ -n "$SHA" && "$SHA" == "$EXPECTED_SHA" ]]; then
    SHA_MSG="ARCHIVE=${ARCH} SHA_MATCH=TRUE"
  else
    SHA_MSG="ARCHIVE=${ARCH:-NONE} SHA_MATCH=FALSE ACTUAL=${SHA:-EMPTY}"; SHA_WARN=1
  fi
else
  SHA_MSG="SSH_FAILED(rc=${RC})"; SHA_WARN=1
fi

LVL="INFO"; (( DISK_WARN || SHA_WARN )) && LVL="WARN"
LINE="${TS} [${LVL}] HEALTH_CHECK ${DISK_MSG} | ${SHA_MSG}"
printf '%s\n' "$LINE" >> "$LOG_FILE"
printf '%s\n' "$LINE"
