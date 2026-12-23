import re
from pathlib import Path

LOG_NAME_RE = re.compile(r"^sync_worker_\d{8}_\d{6}\.log$")
FIELD_RE = re.compile(
    r"^(TimestampUtc|WorkerHost|RemoteDir|FilesCount|DiskAlert|Governance|Status)\s*:\s*(.+)$"
)
HEALTH_RE = re.compile(r"^Host=\S+.*C_FreePct=\S+$")


def read_latest_worker_sync_summary(audit_dir: Path) -> dict:
    base_dir = audit_dir.resolve()
    candidates = [
        p for p in base_dir.iterdir()
        if p.is_file() and LOG_NAME_RE.match(p.name)
    ]
    if not candidates:
        raise FileNotFoundError("No valid sync_worker log files found.")

    latest = max(candidates, key=lambda p: p.stat().st_mtime)
    content = latest.read_text(encoding="utf-8", errors="replace")

    summary = {"log_file": latest.name}
    for line in content.splitlines():
        line = line.strip()
        m = FIELD_RE.match(line)
        if m:
            summary[m.group(1)] = m.group(2).strip()
        elif HEALTH_RE.match(line):
            summary["WorkerHealth"] = line

    return summary
