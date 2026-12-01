from fastapi import APIRouter, Depends, HTTPException

from src.domain.limits import LimitConflict
from src.repositories.limits import UnknownBase, list_versions, publish, read_version
from src.schemas.jobs import PublishCreate
from src.security.access import Actor, actor, can_write


router = APIRouter(prefix="/api/limits", tags=["limits"])


@router.get("", dependencies=[Depends(actor)])
def versions():
    return {"items": list_versions()}


@router.get("/{seq}", dependencies=[Depends(actor)])
def version(seq: int):
    value = read_version(seq)
    if value is None:
        raise HTTPException(404, "Limit catalogue version not found")
    return value


@router.post("", status_code=201)
def create(body: PublishCreate, current: Actor = Depends(can_write)):
    incoming = [segment.model_dump(mode="json") for segment in body.segments]
    try:
        return publish(body.label, body.note, body.base_seq, incoming, current.email)
    except UnknownBase as error:
        raise HTTPException(404, f"Base limit catalogue version {error.args[0]} not found") from error
    except LimitConflict as conflict:
        # One overlap anywhere rejects the whole amendment; the previously
        # published catalogue stays in force.
        raise HTTPException(409, {
            "detail": "Amendment rejected as a whole: limit segments overlap",
            "base_seq": conflict.base_seq,
            "conflicts": conflict.conflicts,
        })
