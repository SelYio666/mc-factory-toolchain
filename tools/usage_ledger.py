"""Usage ledger (P0-11). Unknown usage stays NULL and is reported as coverage, never counted as zero."""
from __future__ import annotations

import sqlite3

_SCHEMA = """CREATE TABLE IF NOT EXISTS usage(
    job_id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL, attempt INTEGER NOT NULL,
    agent TEXT NOT NULL, model TEXT, status TEXT NOT NULL, duration_ms INTEGER,
    credits REAL, source TEXT NOT NULL)"""


class UsageLedger:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, isolation_level=None, timeout=10.0)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(_SCHEMA)

    def close(self):
        self._db.close()

    def record(self, ticket_id: str, attempt: int, receipt: dict, source: str = "foreman") -> bool:
        """Insert once per external job. Returns False if this job was already recorded with the same facts."""
        credits = receipt.get("credits")
        dur = receipt.get("duration_ms")
        if isinstance(dur, bool) or not isinstance(dur, int) or dur < 0:
            dur = None
        row = (receipt["job_id"], ticket_id, attempt, receipt["agent"], receipt.get("model"),
               receipt["status"], dur, credits, source)
        old = self._db.execute("SELECT * FROM usage WHERE job_id=?", (receipt["job_id"],)).fetchone()
        if old is not None:
            if tuple(old) != row:
                raise ValueError(f"usage for {receipt['job_id']} already recorded with different values")
            return False
        self._db.execute("INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?)", row)
        return True

    def summary(self) -> dict:
        rows = self._db.execute("SELECT agent, credits, duration_ms, status FROM usage").fetchall()
        by_agent: dict[str, dict] = {}
        for agent, credits, dur, status in rows:
            a = by_agent.setdefault(agent, {"jobs": 0, "known_credits": 0.0, "unknown_credits": 0,
                                            "duration_ms": 0, "failed": 0})
            a["jobs"] += 1
            if credits is None:
                a["unknown_credits"] += 1
            else:
                a["known_credits"] = round(a["known_credits"] + credits, 4)
            a["duration_ms"] += dur or 0
            a["failed"] += status != "done"
        known = sum(1 for r in rows if r[1] is not None)
        return {"jobs": len(rows), "known_credits": round(sum(r[1] for r in rows if r[1] is not None), 4),
                "credit_coverage": f"{known}/{len(rows)}", "by_agent": by_agent}
