from sqlalchemy import and_, or_, select

from src.constants import Action, Basis, LEASE_MS, MAX_ATTEMPTS, Status
from src.database import engine
from src.encoding import checksum, new_id, now_ms
from src.models import handoffs, inputs, results, runs
from src.repositories.audit import record


public = [column for column in runs.c if column.name not in {"claim", "lease_at_ms"}]


def enqueue(batch_id: str, actor: str, *, rerun_of: str | None = None, recheck_of: str | None = None,
            target_limits_seq: int | None = None):
    row = {
        "id": new_id(), "input_id": batch_id, "actor": actor,
        "status": Status.QUEUED, "attempts": 0, "created_at_ms": now_ms(),
        "rerun_of": rerun_of, "recheck_of": recheck_of, "target_limits_seq": target_limits_seq,
    }
    with engine.begin() as connection:
        connection.execute(runs.insert().values(**row))
        record(connection, actor, Action.QUEUE, row["id"])
    return row


def claim_next():
    with engine.begin() as connection:
        now = now_ms()
        claimable = or_(
            runs.c.status == Status.QUEUED,
            and_(runs.c.status == Status.RUNNING, runs.c.lease_at_ms <= now),
        )
        query = select(runs).where(claimable).order_by(runs.c.created_at_ms, runs.c.id)
        row = connection.execute(query.limit(1).with_for_update(skip_locked=True)).mappings().first()
        if row is None:
            return None
        if row["attempts"] >= MAX_ATTEMPTS:
            connection.execute(runs.update().where(runs.c.id == row["id"]).values(
                status=Status.FAILED, finished_at_ms=now, claim=None, lease_at_ms=None,
                error="Execution lease expired repeatedly",
            ))
            record(connection, row["actor"], Action.COMPLETE, row["id"])
            return None
        claim = new_id()
        connection.execute(runs.update().where(runs.c.id == row["id"]).values(
            status=Status.RUNNING, attempts=row["attempts"] + 1, claim=claim, lease_at_ms=now + LEASE_MS,
        ))
        batch = connection.execute(
            select(inputs.c.payload, inputs.c.kind, inputs.c.pinned_limits_seq)
            .where(inputs.c.id == row["input_id"])
        ).mappings().one()
        return {**row, **batch}, claim, batch["payload"]


def finish(run: dict, claim: str, evidence=None, error=None) -> bool:
    """Complete a run and, on success, file its handoff record.

    A succeeded order produces one original handoff.  Replays (``rerun_of``)
    add nothing, rechecks add their own result basis.  Filing is idempotent so
    a replayed run never inserts a second handoff.
    """
    with engine.begin() as connection:
        statement = runs.update().where(
            runs.c.id == run["id"], runs.c.claim == claim, runs.c.status == Status.RUNNING,
        ).values(
            status=Status.FAILED if error else Status.SUCCEEDED, finished_at_ms=now_ms(),
            claim=None, lease_at_ms=None, error=error,
        )
        if connection.execute(statement).rowcount != 1:
            return False
        if error is None:
            connection.execute(results.insert().values(
                run_id=run["id"], checksum=checksum(evidence), evidence=evidence,
            ))
            if run["recheck_of"] is None:
                # original order, including replays: the handoff already on file wins
                if connection.execute(
                    select(handoffs.c.id).where(
                        handoffs.c.input_id == run["input_id"], handoffs.c.basis == Basis.ORIGINAL,
                    )
                ).first() is None:
                    connection.execute(handoffs.insert().values(
                        id=new_id(), input_id=run["input_id"], run_id=run["id"],
                        basis=Basis.ORIGINAL, created_at_ms=now_ms(),
                    ))
            else:
                # A recheck produces its own result and its own handoff.
                connection.execute(handoffs.insert().values(
                    id=new_id(), input_id=run["input_id"], run_id=run["id"],
                    basis=Basis.RECHECK, created_at_ms=now_ms(),
                ))
        record(connection, run["actor"], Action.COMPLETE, run["id"])
        return True


def get_run(run_id: str):
    query = select(*public, results.c.evidence, results.c.checksum).select_from(
        runs.outerjoin(results, runs.c.id == results.c.run_id)
    ).where(runs.c.id == run_id)
    with engine.connect() as connection:
        row = connection.execute(query).mappings().first()
        return dict(row) if row else None


def list_runs(limit: int, offset: int):
    results_query = select(*public).order_by(runs.c.created_at_ms.desc(), runs.c.id.desc())
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(results_query.limit(limit).offset(offset)).mappings()]
