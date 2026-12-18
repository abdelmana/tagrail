"""The daily retention purge drops discarded value imports past the retention and drafts left untouched for
DRAFT_IDLE_DAYS; applied / reverted imports and the latest discarded import of each connector stay."""
import uuid
from datetime import datetime, timedelta, timezone


def test_purge_drops_old_discarded_imports_and_abandoned_drafts(client, auth_headers):
    from app.database import SessionLocal
    from app.models.taxonomy import ValueImport
    from app.services import scanner
    from app.services.value_import import service as vi

    dim = client.post("/api/taxonomy/dimensions", headers=auth_headers,
                      json={"key": f"ret-{uuid.uuid4().hex[:6]}", "value_type": "enum"}).json()
    now = datetime.now(timezone.utc)
    old, idle, recent = now - timedelta(days=400), now - timedelta(days=vi.DRAFT_IDLE_DAYS + 1), now - timedelta(days=2)
    conn = str(uuid.uuid4())
    rows = {
        "old_discarded": ("discarded", None, old),
        "recent_discarded": ("discarded", None, recent),
        "conn_older_refusal": ("discarded", conn, old - timedelta(days=1)),
        "conn_latest_refusal": ("discarded", conn, old),  # its sha still blocks the refused source
        "idle_draft": ("draft", None, idle),
        "active_draft": ("draft", None, recent),
        "old_applied": ("applied", None, old),
        "old_reverted": ("reverted", None, old),
    }
    ids = {name: str(uuid.uuid4()) for name in rows}
    db = SessionLocal()
    try:
        for name, (status, connector_id, at) in rows.items():
            db.add(ValueImport(id=ids[name], dimension_id=dim["id"], status=status, connector_id=connector_id,
                               source_kind="connector" if connector_id else "paste", sha256=uuid.uuid4().hex,
                               items_json='[{"value": "x"}]', created_at=at, updated_at=at))
        db.commit()
        stats = scanner.purge_old_data(db)
        left = {name for name, iid in ids.items() if db.get(ValueImport, iid) is not None}
    finally:
        db.close()

    assert stats["value_imports"]["discarded"] >= 2 and stats["value_imports"]["drafts"] >= 1
    assert left == {"recent_discarded", "conn_latest_refusal", "active_draft", "old_applied", "old_reverted"}
