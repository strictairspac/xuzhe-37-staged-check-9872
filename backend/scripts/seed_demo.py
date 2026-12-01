import json
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, select

from src.config import DEMO_PASSWORD, PROJECT
from src.constants import Role
from src.database import engine
from src.domain.fixtures import SAMPLE
from src.domain.inputs import Payload
from src.encoding import checksum, new_id, now_ms
from src.models import inputs, limit_segments, limit_versions, users
from src.repositories.seed import insert_if_missing
from src.security.passwords import hash_password


# A starting catalogue: one open-ended window per herb variety.
DEMO_SEGMENTS = (
    {"cultivar": "紫苏", "start_ms": 0, "end_ms": None, "minimum_loss_per_mille": 100, "maximum_loss_per_mille": 400},
    {"cultivar": "薄荷", "start_ms": 0, "end_ms": None, "minimum_loss_per_mille": 100, "maximum_loss_per_mille": 400},
    {"cultivar": "迷迭香", "start_ms": 0, "end_ms": None, "minimum_loss_per_mille": 100, "maximum_loss_per_mille": 400},
)


def _seed_catalogue() -> None:
    """Install one open-ended demo publication if no catalogue exists yet."""
    with engine.begin() as connection:
        if connection.execute(select(func.max(limit_versions.c.seq))).scalar_one_or_none() is not None:
            return
        seq = connection.execute(limit_versions.insert().values(
            id=new_id(), label="交班初始界限", publisher="admin@demo.local",
            note="演示用初始失水界限", published_at_ms=now_ms(),
        ).returning(limit_versions.c.seq)).scalar_one()
        connection.execute(limit_segments.insert(), [
            {**segment, "id": new_id(), "version_seq": seq} for segment in DEMO_SEGMENTS
        ])


def seed() -> dict:
    parsed = Payload.model_validate(SAMPLE).model_dump(mode="json")
    with engine.begin() as connection:
        for role in Role:
            email = f"{role}@demo.local"
            if connection.execute(select(users.c.email).where(users.c.email == email)).first() is None:
                insert_if_missing(connection, users, {
                    "email": email, "role": role, "password_hash": hash_password(DEMO_PASSWORD),
                }, "email")
        demo_id = str(uuid5(NAMESPACE_URL, f"{PROJECT}/demo"))
        insert_if_missing(connection, inputs, {
            "id": demo_id, "label": "交班样本", "owner": "admin@demo.local",
            "checksum": checksum(parsed), "payload": parsed, "is_demo": True, "created_at_ms": now_ms(),
            "kind": "constraint", "pinned_limits_seq": None,
        }, "id")
        batches = connection.scalar(select(func.count()).select_from(inputs))
    _seed_catalogue()
    with engine.connect() as connection:
        versions = connection.scalar(select(func.count()).select_from(limit_versions))
    return {"users": len(list(Role)), "batches": batches, "limits_versions": versions, "sample_id": demo_id}


if __name__ == "__main__":
    print(json.dumps(seed(), ensure_ascii=False))
