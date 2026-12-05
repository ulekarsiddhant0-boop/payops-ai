import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4


class WorkflowError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def append_audit(conn, merchant, event, entity_type, entity_id, actor, details=None, *, stamp=None):
    conn.execute(
        """INSERT INTO audit_events
           (id, merchant_id, event, entity_type, entity_id, actor, details_json, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            f"AUD-{uuid4().hex}",
            merchant,
            event,
            entity_type,
            entity_id,
            actor,
            encode(details or {}),
            stamp or now_utc(),
        ),
    )


def list_audit(db, merchant, limit=100, offset=0):
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT id, event, entity_type, entity_id, actor, details_json, created_at
               FROM audit_events WHERE merchant_id = ? ORDER BY created_at DESC, id DESC
               LIMIT ? OFFSET ?""",
            (merchant, min(max(limit, 1), 250), max(offset, 0)),
        ).fetchall()
    result = []
    for row in rows:
        event = dict(row)
        event["details"] = json.loads(event.pop("details_json"))
        result.append(event)
    return result
