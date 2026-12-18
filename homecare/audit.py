"""Trilha de auditoria: toda mudança em plantão, presença e pagamento deixa registro."""
from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb


def _clean(value: Any) -> Any:
    from .http import to_json
    return None if value is None else Jsonb(to_json(dict(value)))


def audit(cur: Any, agency_id: int | None, actor_id: int | None, action: str, entity: str,
          entity_id: int | None, before: dict | None = None, after: dict | None = None) -> None:
    cur.execute(
        "INSERT INTO audit_log (agency_id, actor_id, action, entity, entity_id, before, after) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (agency_id, actor_id, action, entity, entity_id, _clean(before), _clean(after)),
    )
