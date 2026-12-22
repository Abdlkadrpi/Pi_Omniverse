#!/usr/bin/env bash
set -euo pipefail
SCRIPT="$HOME/Desktop/Omniverse_Agent_System/scripts/monitor_node_health.sh"

python3 - "$SCRIPT" <<'PY' 2>/dev/null || python - "$SCRIPT" <<'PY'
import sys
p = sys.argv[1]
txt = open(p, encoding="utf-8").read()
old = '''# 2) فحص SHA-256 لأحدث أرشيف على DESKTOP-96H7JO5 عبر stdin
PS_PAYLOAD=$(cat <<'PS'
$dir = 'C:\\Omniverse_Worker'
$latest = Get-ChildItem -LiteralPath $dir -Filter 'tripoli_db_*.tar.gz' -ErrorAction SilentlyContinue |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $latest) { 'ARCHIVE=MISSING'; exit 2 }
$hash = (Get-FileHash -LiteralPath $latest.FullName -Algorithm SHA256).Hash.ToUpper()
'ARCHIVE=' + $latest.Name + ' SHA256=' + $hash
PS
)

REMOTE_OUT="$(printf '%s\\n' "$PS_PAYLOAD" | ssh -o BatchMode=yes -o ConnectTimeout=5 "$REMOTE_HOST" \\
  'powershell.exe -NoProfile -ExecutionPolicy Bypass -Command -' 2>/dev/null | tr -d '\\r')"'''

new = '''# 2) فحص SHA-256 لأحدث أرشيف على DESKTOP-96H7JO5 عبر EncodedCommand (UTF-16LE)
PS_CMD='$dir = "C:\\Omniverse_Worker"; $latest = Get-ChildItem -LiteralPath $dir -Filter "tripoli_db_*.tar.gz" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if (-not $latest) { "ARCHIVE=MISSING"; exit 2 }; $h = (Get-FileHash -LiteralPath $latest.FullName -Algorithm SHA256).Hash.ToUpper(); "ARCHIVE=" + $latest.Name + " SHA256=" + $h'
B64_CMD="$(printf '%s' "$PS_CMD" | iconv -f UTF-8 -t UTF-16LE | base64 -w 0 2>/dev/null || true)"
if [[ -n "$B64_CMD" ]]; then
  REMOTE_OUT="$(ssh -o BatchMode=yes -o ConnectTimeout=5 "$REMOTE_HOST" \
    "powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand $B64_CMD" 2>/dev/null | tr -d '\\r')"
else
  REMOTE_OUT="$(ssh -o BatchMode=yes -o ConnectTimeout=5 "$REMOTE_HOST" \
    "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"\\$latest = Get-ChildItem -LiteralPath 'C:\\Omniverse_Worker' -Filter 'tripoli_db_*.tar.gz' | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if (-not \\$latest) { 'ARCHIVE=MISSING'; exit 2 }; \\$h = (Get-FileHash -LiteralPath \\$latest.FullName -Algorithm SHA256).Hash.ToUpper(); 'ARCHIVE=' + \\$latest.Name + ' SHA256=' + \\$h\"" 2>/dev/null | tr -d '\\r')"
fi'''

assert old in txt, "Block not found"
open(p, "w", encoding="utf-8").write(txt.replace(old, new, 1))
print("PATCHED_OK")
PY
