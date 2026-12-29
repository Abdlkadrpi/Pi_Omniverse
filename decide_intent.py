from __future__ import annotations

import argparse
import os
import sqlite3
import sys

from security.agent_execution_gate import SovereignExecutionGate


def list_by_status(db_path: str, status: str) -> None:
    conn = sqlite3.connect(db_path, timeout=10.0)
    try:
        rows = conn.execute(
            """
            SELECT intent_id, agent_id, pi_uid, tier, action, lyo_fee_estimate, created_at
            FROM agent_approval_queue
            WHERE status = ?
            ORDER BY created_at DESC;
            """,
            (status,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        print(f"NO_{status}_INTENTS")
        return
    for r in rows:
        print(f"{r[0]} | agent={r[1]} | pi={r[2]} | tier={r[3]} | action={r[4]} | lyo={r[5]} | ts={r[6]}")


def show_audit(db_path: str, limit: int = 20) -> None:
    conn = sqlite3.connect(db_path, timeout=10.0)
    try:
        rows = conn.execute(
            """
            SELECT id, intent_id, from_status, to_status, actor, detail, created_at, entry_hash
            FROM agent_audit_log
            ORDER BY id DESC
            LIMIT ?;
            """,
            (limit,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        print("NO_AUDIT_ENTRIES")
        return
    for r in reversed(rows):
        print(f"#{r[0]} | {r[1]} | {r[2] or 'NONE'}->{r[3]} | actor={r[4]} | {r[5]} | sha3={r[7][:16]}...")


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage Omniverse agent approval queue and audit log.")
    parser.add_argument("--db", default=os.environ.get("OMNIVERSE_LEDGER_DB", "omniverse_tripoli_ledger.db"))
    parser.add_argument("--list", action="store_true", help="List PENDING intents")
    parser.add_argument("--list-approved", action="store_true", help="List APPROVED intents ready for execution")
    parser.add_argument("--audit", action="store_true", help="Show recent SHA3-256 audit entries")
    parser.add_argument("--verify-audit", action="store_true", help="Verify full SHA3-256 audit chain integrity")
    parser.add_argument("--limit", type=int, default=20, help="Audit rows limit")
    parser.add_argument("--intent-id", help="Target intent_id")
    parser.add_argument("--decision", choices=["approve", "reject"], help="Human gate decision")
    parser.add_argument("--approver", default="founder_tripoli_node", help="Approver identifier")
    parser.add_argument("--mark-executed", action="store_true", help="Transition APPROVED intent to EXECUTED")
    parser.add_argument("--exec-ref", help="Execution reference (e.g. tx hash or worker run ID)")
    args = parser.parse_args()

    if args.list:
        list_by_status(args.db, "PENDING")
        return 0
    if args.list_approved:
        list_by_status(args.db, "APPROVED")
        return 0
    if args.audit:
        show_audit(args.db, limit=args.limit)
        return 0

    gate = SovereignExecutionGate(db_path=args.db)

    if args.verify_audit:
        ok, count, reason = gate.verify_audit_chain()
        print(f"AUDIT_CHAIN -> ok={ok} entries={count} reason={reason}")
        return 0 if ok else 1

    if args.mark_executed:
        if not args.intent_id or not args.exec_ref:
            parser.error("Provide both --intent-id and --exec-ref with --mark-executed.")
        status = gate.mark_executed(intent_id=args.intent_id, execution_ref=args.exec_ref)
        print(f"{args.intent_id} -> {status} (ref={args.exec_ref})")
        return 0 if status == "EXECUTED" else 1

    if not args.intent_id or not args.decision:
        parser.error("Provide a valid flag or both --intent-id and --decision.")

    status = gate.decide_human_approval(
        intent_id=args.intent_id,
        approve=(args.decision == "approve"),
        approver_id=args.approver,
    )
    print(f"{args.intent_id} -> {status}")
    return 0 if status in {"APPROVED", "REJECTED"} else 1


if __name__ == "__main__":
    sys.exit(main())
