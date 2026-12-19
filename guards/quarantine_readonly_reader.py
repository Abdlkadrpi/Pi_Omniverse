import hashlib
import json
import os
import re
from pathlib import Path

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ALLOWED_BUCKETS = ("pending", "audited", "rejected")

def _quarantine_root() -> Path:
    # على Render يُفضّل استخدام /tmp/omniverse_quarantine أو مسار مضبوط صراحة في البيئة
    raw = os.getenv("OMNIVERSE_QUARANTINE_DIR", "./quarantine")
    return Path(raw).resolve()

def list_quarantine_summary(limit_per_bucket: int = 25) -> dict:
    root = _quarantine_root()
    summary = {
        "mode": "read_only",
        "auto_apply_allowed": False,
        "requires_sovereign_human_gate": True,
        "buckets": {},
    }
    for bucket in ALLOWED_BUCKETS:
        folder = (root / bucket).resolve()
        if not folder.exists() or not str(folder).startswith(str(root)):
            summary["buckets"][bucket] = {"count": 0, "items": []}
            continue

        entries = []
        for p in sorted(folder.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            digest = p.stem.lower()
            if not SHA256_RE.match(digest):
                continue
            meta = {"sha256": digest, "requires_human_gate": True}
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    meta["accepted_for_review"] = bool(data.get("accepted_for_review", False))
                    meta["reasons"] = data.get("reasons", [])[:10]
            except Exception:
                meta["parse_error"] = True
            entries.append(meta)
            if len(entries) >= limit_per_bucket:
                break

        summary["buckets"][bucket] = {
            "count": sum(1 for _ in folder.glob("*.json")),
            "items": entries,
        }
    return summary

def get_audited_digest_manifest(sha256_hex: str) -> dict | None:
    clean = (sha256_hex or "").strip().lower()
    if not SHA256_RE.match(clean):
        return None
    root = _quarantine_root()
    target = (root / "audited" / f"{clean}.json").resolve()
    if not str(target).startswith(str((root / "audited").resolve())) or not target.is_file():
        return None

    raw_bytes = target.read_bytes()
    data = json.loads(raw_bytes.decode("utf-8"))
    payload = data.get("payload") if isinstance(data, dict) else {}
    return {
        "sha256": clean,
        "file_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "accepted_for_review": bool(data.get("accepted_for_review", False)),
        "requires_sovereign_human_gate": True,
        "auto_apply_allowed": False,
        "task_id": payload.get("task_id") if isinstance(payload, dict) else None,
        "domain": payload.get("domain") if isinstance(payload, dict) else None,
    }
