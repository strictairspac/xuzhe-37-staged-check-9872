from sqlalchemy import select

from src.constants import Action
from src.database import engine
from src.domain.limits import MissingLimits
from src.encoding import checksum, new_id, now_ms
from src.models import inputs
from src.repositories.audit import record
from src.repositories.limits import latest_seq, lock_catalogue


def _insert_batch(connection, label, payload, owner, *, kind, pinned_limits_seq, origin_input_id):
    row = {
        "id": new_id(), "label": label, "owner": owner, "payload": payload,
        "checksum": checksum(payload), "is_demo": False, "created_at_ms": now_ms(),
        "kind": kind, "pinned_limits_seq": pinned_limits_seq,
        "origin_input_id": origin_input_id,
    }
    connection.execute(inputs.insert().values(**row))
    record(connection, owner, Action.NEW_INPUT, row["id"])
    return row


def create_batch(label: str, payload: dict, owner: str, *, kind: str = "constraint",
                 pinned_limits_seq: int | None = None, origin_input_id: str | None = None):
    """Store a legacy constraint batch unchanged."""
    with engine.begin() as connection:
        return _insert_batch(
            connection, label, payload, owner, kind=kind,
            pinned_limits_seq=pinned_limits_seq, origin_input_id=origin_input_id,
        )


def accept_trial(label: str, payload: dict, owner: str, *, kind: str = "trial",
                 origin_input_id: str | None = None):
    """Accept a tray order and freeze the catalogue in force right now.

    Acceptance and publication share one advisory lock, so an order accepted
    concurrently with a publication sees exactly the version committed before
    it acquired the lock - never a half-visible or later one.  The order is
    always stored against that frozen sequence; whether every tray can find a
    limit is decided when the trial runs, because a later supplement may fill
    the gap and a recheck then produces its own result.
    """
    with engine.begin() as connection:
        lock_catalogue(connection)
        pinned = latest_seq(connection)
        if pinned is None:
            raise MissingLimits([
                {"code": tray["code"], "cultivar": tray["cultivar"], "weighed_at_ms": tray["weighed_at_ms"]}
                for tray in payload["trays"]
            ], None)
        return _insert_batch(
            connection, label, payload, owner, kind=kind,
            pinned_limits_seq=pinned, origin_input_id=origin_input_id,
        )


def read_batch(batch_id: str):
    with engine.connect() as connection:
        row = connection.execute(select(inputs).where(inputs.c.id == batch_id)).mappings().first()
        return dict(row) if row else None


def list_batches(limit: int, offset: int):
    columns = [column for column in inputs.c if column.name != "payload"]
    query = select(*columns).order_by(inputs.c.created_at_ms.desc(), inputs.c.id.desc())
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(query.limit(limit).offset(offset)).mappings()]
