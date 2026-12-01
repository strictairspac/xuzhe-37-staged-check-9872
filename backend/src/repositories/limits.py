from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from src.constants import Action
from src.database import engine
from src.domain.limits import LimitConflict, find_conflicts
from src.encoding import new_id, now_ms
from src.models import limit_segments, limit_versions
from src.repositories.audit import record


NO_OVERLAP = "limit_segments_no_overlap"
# Shared by publication and order acceptance: whichever acquires it first
# commits, so an accepted order always sees the catalogue published before it.
CATALOGUE_LOCK = 0x7E11_0001


class UnknownBase(Exception):
    """The requested base catalogue does not exist."""


def segments_for(connection, seq: int) -> list[dict]:
    rows = connection.execute(
        select(limit_segments).where(limit_segments.c.version_seq == seq)
    ).mappings().all()
    return [dict(row) for row in rows]


def latest_seq(connection=None) -> int | None:
    statement = select(func.max(limit_versions.c.seq))
    if connection is not None:
        return connection.execute(statement).scalar_one_or_none()
    with engine.connect() as conn:
        return conn.execute(statement).scalar_one_or_none()


def lock_catalogue(connection) -> None:
    connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CATALOGUE_LOCK})


def list_versions() -> list[dict]:
    with engine.connect() as connection:
        versions = connection.execute(
            select(limit_versions).order_by(limit_versions.c.seq.desc())
        ).mappings().all()
        values = [dict(version) for version in versions]
        for version in values:
            version["segments"] = segments_for(connection, version["seq"])
        return values


def read_version(seq: int) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            select(limit_versions).where(limit_versions.c.seq == seq)
        ).mappings().first()
        if row is None:
            return None
        value = dict(row)
        value["segments"] = segments_for(connection, seq)
        return value


def _snapshot_rows(base_rows: list[dict], incoming: list[dict], seq: int) -> list[dict]:
    return [{
        "id": new_id(), "version_seq": seq,
        "cultivar": segment["cultivar"],
        "start_ms": segment["start_ms"], "end_ms": segment["end_ms"],
        "minimum_loss_per_mille": segment["minimum_loss_per_mille"],
        "maximum_loss_per_mille": segment["maximum_loss_per_mille"],
    } for segment in base_rows + incoming]


def publish(label: str, note: str | None, base_seq: int | None, incoming: list[dict], publisher: str) -> dict:
    """Publish one atomic catalogue version.

    The new version freezes every segment of its base plus the amendment.  A
    single overlap anywhere in the amendment aborts the whole call; the base
    catalogue and the previously published version are left untouched and
    remain in force.
    """
    publication_id = new_id()
    with engine.begin() as connection:
        lock_catalogue(connection)
        if base_seq is None:
            effective_base = latest_seq(connection)
        else:
            if connection.execute(
                select(limit_versions.c.seq).where(limit_versions.c.seq == base_seq)
            ).scalar_one_or_none() is None:
                raise UnknownBase(base_seq)
            effective_base = base_seq
        base_rows = segments_for(connection, effective_base) if effective_base is not None else []

        conflicts = find_conflicts(incoming, base_rows)
        if conflicts:
            raise LimitConflict(conflicts, effective_base, upstream=False)

        published_at = now_ms()
        seq = connection.execute(limit_versions.insert().values(
            id=publication_id, label=label, publisher=publisher,
            note=note, published_at_ms=published_at,
        ).returning(limit_versions.c.seq)).scalar_one()

        snapshot = _snapshot_rows(base_rows, incoming, seq)
        try:
            connection.execute(limit_segments.insert(), snapshot)
        except IntegrityError as error:
            if error.orig.sqlstate != "23P01" or error.orig.diag.constraint_name != NO_OVERLAP:
                raise
            # The database exclusion constraint is the final authority; it also
            # catches amendments that only become illegal inside the snapshot.
            raise LimitConflict([{
                "kind": "overlaps_published",
                "cultivar": incoming[0]["cultivar"],
                "requested": {"start_ms": incoming[0]["start_ms"], "end_ms": incoming[0]["end_ms"]},
                "existing": {
                    "segment_id": None, "version_seq": effective_base,
                    "start_ms": None, "end_ms": None,
                },
            }], effective_base, upstream=True) from error

        record(connection, publisher, Action.PUBLISH, publication_id)
        return {
            "seq": seq, "id": publication_id, "label": label, "note": note,
            "publisher": publisher, "base_seq": effective_base,
            "published_at_ms": published_at,
            "segments": [{**segment, "id": segment["id"], "version_seq": seq} for segment in snapshot],
        }
