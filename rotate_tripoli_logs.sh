#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="/c/Users/الريادة للحاسبات/Desktop/Omniverse_Agent_System"
LOG_DIR="$BASE_DIR/logs"
ARCHIVE_DIR="$LOG_DIR/archive"
LOCK_DIR="$LOG_DIR/.rotate_lock"
MAX_BYTES="${MAX_BYTES:-5242880}"   # 5 MB افتراضياً
KEEP_DAYS="${KEEP_DAYS:-14}"         # الاحتفاظ بالأرشيفات لـ 14 يوماً
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "$ARCHIVE_DIR"

# منع تشغيل نسختين من التدوير في نفس اللحظة
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "SKIP: rotation already running"
  exit 0
fi
trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT

# السجلات المستهدفة للتدوير (مع استثناء worker_sync.log صراحةً)
TARGETS=(
  "tripoli_node.log"
  "tripoli_node_audit.log"
  "omniverse_security.log"
  "app.log"
  "bat_debug.log"
  "log_rotate.log"
)

rotated=0
for name in "${TARGETS[@]}"; do
  src="$LOG_DIR/$name"
  [ -f "$src" ] || continue

  # حماية صريحة إضافية لـ worker_sync.log
  if [ "$name" = "worker_sync.log" ]; then
    continue
  fi

  size=$(wc -c < "$src" 2>/dev/null || echo 0)
  if [ "$size" -lt "$MAX_BYTES" ]; then
    continue
  fi

  base="${name%.log}"
  dst="$ARCHIVE_DIR/${base}_${STAMP}.log.gz"
  tmp_copy="$ARCHIVE_DIR/.${base}_${STAMP}.log"

  cp -f "$src" "$tmp_copy"
  : > "$src"
  gzip -9 -f "$tmp_copy"
  mv -f "${tmp_copy}.gz" "$dst"

  echo "ROTATED: $name (${size}B) -> $(basename "$dst")"
  rotated=$((rotated + 1))
done

# تنظيف الأرشيفات الأقدم من KEEP_DAYS (مع الإبقاء على worker_sync.log دون مساس)
find "$ARCHIVE_DIR" -maxdepth 1 -type f -name '*.log.gz' -mtime +"$KEEP_DAYS" -delete 2>/dev/null || true

echo "DONE: rotated=${rotated} keep_days=${KEEP_DAYS} worker_sync_preserved=yes"
