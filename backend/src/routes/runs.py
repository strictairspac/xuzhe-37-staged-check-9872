from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from src.constants import Status
from src.repositories.batches import read_batch
from src.repositories.limits import latest_seq
from src.repositories.runs import enqueue, get_run, list_runs
from src.schemas.jobs import RunCreate
from src.security.access import Actor, actor, can_write
from src.services.evidence import make_export
from src.services.profile import describe


router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.get("", dependencies=[Depends(actor)])
def index(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {"items": list_runs(limit, offset), "limit": limit, "offset": offset}


def require_batch(input_id: str) -> dict:
    batch = read_batch(input_id)
    if batch is None:
        raise HTTPException(404, "Input batch not found")
    return batch


@router.post("", status_code=202)
def submit(body: RunCreate, current: Actor = Depends(can_write)):
    require_batch(str(body.input_id))
    return enqueue(str(body.input_id), current.email)


def require_run(run_id: UUID):
    row = get_run(str(run_id))
    if row is None:
        raise HTTPException(404, "Run not found")
    return row


def _source_run(run_id: UUID) -> dict:
    source = require_run(run_id)
    if source["status"] == Status.QUEUED or source["status"] == Status.RUNNING:
        raise HTTPException(409, "The source run has not finished")
    return source


def _succeeded(source: dict) -> None:
    if source["status"] != Status.SUCCEEDED:
        raise HTTPException(409, "Only a succeeded run can be replayed")


@router.post("/{run_id}/rerun", status_code=202)
def rerun(run_id: UUID, current: Actor = Depends(can_write)):
    """Replay the original order with the limits it was accepted under.

    A replay reuses the source batch's pinned catalogue and adds no new input
    batch and no new handoff.
    """
    source = _source_run(run_id)
    _succeeded(source)
    return enqueue(source["input_id"], current.email, rerun_of=str(run_id))


@router.post("/{run_id}/recheck", status_code=202)
def recheck(run_id: UUID, current: Actor = Depends(can_write)):
    """Re-evaluate the same tray batch against the current, amended catalogue.

    A recheck produces its own result and its own handoff; the original
    result stays untouched.  A previously rejected trial (a tray had no limit)
    may be rechecked once a supplement fills the gap.
    """
    source = _source_run(run_id)
    batch = require_batch(source["input_id"])
    if batch.get("pinned_limits_seq") is None:
        raise HTTPException(409, "Only tray orders can be rechecked")
    target = latest_seq()
    if target is None:
        raise HTTPException(409, "No limit catalogue has been published")
    # Reuse the accepted batch as-is, but freeze the amended catalogue for this
    # recheck so its result is deterministic and separate from the original.
    return enqueue(
        source["input_id"], current.email,
        recheck_of=str(run_id), target_limits_seq=target,
    )


@router.get("/{run_id}", dependencies=[Depends(actor)])
def detail(run_id: UUID):
    return require_run(run_id)


@router.get("/{run_id}/export", dependencies=[Depends(actor)])
def export(run_id: UUID):
    run = require_run(run_id)
    if run["status"] != Status.SUCCEEDED:
        raise HTTPException(409, "Evidence is available after successful execution")
    return Response(
        make_export(describe(), run), media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{run_id}.json"'},
    )
