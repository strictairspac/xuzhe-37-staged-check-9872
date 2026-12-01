from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from src.domain.inputs import Payload
from src.domain.limits import MissingLimits
from src.repositories.batches import accept_trial, create_batch, list_batches, read_batch
from src.schemas.jobs import BatchCreate
from src.security.access import Actor, actor, can_write


router = APIRouter(prefix="/api/batches", tags=["inputs"])


@router.get("", dependencies=[Depends(actor)])
def batches(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {"items": list_batches(limit, offset), "limit": limit, "offset": offset}


@router.get("/{batch_id}", dependencies=[Depends(actor)])
def batch(batch_id: UUID):
    value = read_batch(str(batch_id))
    if value is None:
        raise HTTPException(404, "Input batch not found")
    return value


@router.post("", status_code=201)
def create(body: BatchCreate, current: Actor = Depends(can_write)):
    """Accept an order.

    Tray orders freeze the catalogue in force at this instant; the trial run
    later selects a limit for each tray from that frozen version.  A tray with
    no limit rejects the whole trial (nothing usable is accepted), but the
    order itself is kept so a later supplement can be rechecked.  Legacy
    payloads keep the old CHECK-exercise behaviour.
    """
    if isinstance(body.data, Payload):
        return create_batch(body.label, body.data.model_dump(mode="json"), current.email, kind="constraint")
    payload = body.data.model_dump(mode="json")
    try:
        return accept_trial(body.label, payload, current.email, kind="trial")
    except MissingLimits as missing:
        raise HTTPException(409, {
            "detail": "No limit catalogue has been published; the order cannot be accepted",
            "limits_version": missing.version_seq,
            "trays_without_limits": missing.missing,
        })
