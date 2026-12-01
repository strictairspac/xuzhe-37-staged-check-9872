from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, ForeignKey, Identity, Index, Integer, MetaData, String, Table, Text,
    UniqueConstraint, func, literal, text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint


metadata = MetaData()
users = Table(
    "users", metadata,
    Column("email", String(160), primary_key=True),
    Column("role", String(16), nullable=False),
    Column("password_hash", String(256), nullable=False),
)
inputs = Table(
    "input_batches", metadata,
    Column("id", String(36), primary_key=True),
    Column("label", String(100), nullable=False),
    Column("owner", String(160), ForeignKey("users.email"), nullable=False),
    Column("checksum", String(64), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("is_demo", Boolean, nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    # constraint = historical CHECK exercise, trial = tray run, recheck = trial re-evaluated after amendments
    Column("kind", String(16), nullable=False, server_default="constraint"),
    # catalogue snapshot pinned when the order was accepted; replays reuse it verbatim
    Column("pinned_limits_seq", BigInteger),
    Column("origin_input_id", String(36)),
)
runs = Table(
    "runs", metadata,
    Column("id", String(36), primary_key=True),
    Column("input_id", String(36), ForeignKey("input_batches.id"), nullable=False),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Column("finished_at_ms", BigInteger),
    Column("attempts", Integer, nullable=False),
    Column("claim", String(36)),
    Column("lease_at_ms", BigInteger),
    Column("error", Text),
    Column("rerun_of", String(36)),
    Column("recheck_of", String(36)),
    # A recheck freezes the amended catalogue at submission so execution is deterministic.
    Column("target_limits_seq", BigInteger),
    Index("runs_claim_order", "status", "created_at_ms"),
)
results = Table(
    "run_evidence", metadata,
    Column("run_id", String(36), ForeignKey("runs.id"), primary_key=True),
    Column("checksum", String(64), nullable=False),
    Column("evidence", JSON, nullable=False),
)
audits = Table(
    "audit_events", metadata,
    Column("id", String(36), primary_key=True),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("action", String(24), nullable=False),
    Column("subject", String(36), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Index("audit_created", "created_at_ms"),
)


# Each publication freezes the whole effective catalogue at a new sequence number.
limit_versions = Table(
    "limit_versions", metadata,
    Column("seq", BigInteger, Identity(always=False), primary_key=True),
    Column("id", String(36), nullable=False, unique=True),
    Column("label", String(100), nullable=False),
    Column("publisher", String(160), ForeignKey("users.email"), nullable=False),
    Column("note", String(200)),
    Column("published_at_ms", BigInteger, nullable=False),
)
limit_segments = Table(
    "limit_segments", metadata,
    Column("id", String(36), primary_key=True),
    Column("version_seq", BigInteger, ForeignKey("limit_versions.seq"), nullable=False),
    Column("cultivar", String(40), nullable=False),
    Column("start_ms", BigInteger, nullable=False),
    Column("end_ms", BigInteger),
    Column("minimum_loss_per_mille", Integer, nullable=False),
    Column("maximum_loss_per_mille", Integer, nullable=False),
    Index("limit_segments_version", "version_seq", "cultivar", "start_ms"),
    # A tray resolves against exactly one segment: same cultivar may never overlap itself.
    ExcludeConstraint(
        ("version_seq", "="), ("cultivar", "="),
        (func.int8range(text("start_ms"), text("end_ms"), literal("[)")), "&&"),
        name="limit_segments_no_overlap",
    ),
)
handoffs = Table(
    "handoffs", metadata,
    Column("id", String(36), primary_key=True),
    Column("input_id", String(36), ForeignKey("input_batches.id"), nullable=False),
    Column("run_id", String(36), ForeignKey("runs.id"), nullable=False),
    # "original" for the accepted order, "recheck" for a re-evaluation result
    Column("basis", String(16), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Index("handoffs_created", "created_at_ms"),
    # Replays must never add a second original handoff for the same order.
    Index("handoffs_original", "input_id", unique=True,
          postgresql_where=text("basis = 'original'")),    # A recheck run files exactly one result of its own.
    UniqueConstraint("input_id", "basis", "run_id", name="handoffs_result"),
)
