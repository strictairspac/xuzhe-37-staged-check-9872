"""Limit catalogue rules for herb trays.

A tray is judged against the limit segment whose cultivar matches the tray's
herb variety and whose effective interval contains the tray's weighing time.
Segments use half-open intervals ``[start, end)``; an open ``end`` means the
segment stays effective indefinitely.  Inside one published catalogue a
cultivar may therefore never have two overlapping effective intervals.
"""

from __future__ import annotations


class LimitConflict(Exception):
    """Raised when an amendment would overlap existing limits.

    A single amendment may touch several cultivars; one overlapping segment
    rejects the whole amendment and the previously published catalogue stays
    untouched.
    """

    def __init__(self, conflicts: list[dict], base_seq: int | None, upstream: bool = False):
        super().__init__("Limit segments overlap")
        self.conflicts = conflicts
        self.base_seq = base_seq
        self.upstream = upstream


class MissingLimits(Exception):
    """Raised when at least one tray has no segment in the chosen catalogue.

    The whole batch is returned; no subset is accepted.
    """

    def __init__(self, missing: list[dict], version_seq: int | None):
        super().__init__("Trays without an effective limit segment")
        self.missing = missing
        self.version_seq = version_seq


def interval_contains(segment: dict, moment_ms: int) -> bool:
    return segment["start_ms"] <= moment_ms and (
        segment["end_ms"] is None or moment_ms < segment["end_ms"]
    )


def intervals_overlap(first: dict, second: dict) -> bool:
    """Half-open interval intersection, with ``None`` meaning +infinity."""
    if first["end_ms"] is not None and second["start_ms"] >= first["end_ms"]:
        return False
    if second["end_ms"] is not None and first["start_ms"] >= second["end_ms"]:
        return False
    return True


def select_segment(segments: list[dict], cultivar: str, moment_ms: int) -> dict | None:
    matches = [
        segment for segment in segments
        if segment["cultivar"] == cultivar and interval_contains(segment, moment_ms)
    ]
    if len(matches) > 1:
        raise LimitConflict([_conflict("within_request", matches[0], matches[1])], None)
    return matches[0] if matches else None


def _conflict(kind: str, incoming: dict, existing: dict) -> dict:
    return {
        "kind": kind,
        "cultivar": incoming["cultivar"],
        "requested": {"start_ms": incoming["start_ms"], "end_ms": incoming["end_ms"]},
        "existing": {
            "segment_id": existing.get("id"),
            "version_seq": existing.get("version_seq"),
            "start_ms": existing["start_ms"],
            "end_ms": existing["end_ms"],
        },
    }


def find_conflicts(incoming: list[dict], base: list[dict]) -> list[dict]:
    """Return every overlap between the amendment and the base catalogue.

    Overlaps inside the amendment itself count as conflicts as well; the
    amendment is validated as one unit before anything is stored.
    """
    conflicts: list[dict] = []
    for index, segment in enumerate(incoming):
        for existing in base:
            if segment["cultivar"] == existing["cultivar"] and intervals_overlap(segment, existing):
                conflicts.append(_conflict("overlaps_published", segment, existing))
        for later in incoming[index + 1:]:
            if segment["cultivar"] == later["cultivar"] and intervals_overlap(segment, later):
                conflicts.append(_conflict("overlaps_request", segment, later))
                conflicts.append(_conflict("overlaps_request", later, segment))
    conflicts.sort(key=lambda item: (
        item["cultivar"], item["requested"]["start_ms"],
        item["existing"].get("start_ms") if item["existing"].get("start_ms") is not None else -1,
        item["kind"],
    ))
    return conflicts


def missing_trays(trays: list[dict], segments: list[dict]) -> list[dict]:
    missing = []
    for tray in trays:
        if select_segment(segments, tray["cultivar"], tray["weighed_at_ms"]) is None:
            missing.append({
                "code": tray["code"],
                "cultivar": tray["cultivar"],
                "weighed_at_ms": tray["weighed_at_ms"],
            })
    return missing


def resolve_segments(trays: list[dict], segments: list[dict]) -> tuple[list[dict], list[dict]]:
    """Resolve all trays against one frozen catalogue."""
    missing = missing_trays(trays, segments)
    if missing:
        return [], missing
    resolved = []
    for tray in trays:
        segment = select_segment(segments, tray["cultivar"], tray["weighed_at_ms"])
        assert segment is not None
        resolved.append({
            "code": tray["code"],
            "segment_id": segment["id"],
            "start_ms": segment["start_ms"],
            "end_ms": segment["end_ms"],
            "minimum_loss_per_mille": segment["minimum_loss_per_mille"],
            "maximum_loss_per_mille": segment["maximum_loss_per_mille"],
        })
    return resolved, []


def compliant(in_grams: int, out_grams: int, minimum: int, maximum: int) -> bool:
    """Exact integer comparison, loss measured in thousandths of the input."""
    loss = (in_grams - out_grams) * 1000
    return in_grams * minimum <= loss <= in_grams * maximum


def tray_report(trays: list[dict], resolved: list[dict], limits_seq: int) -> dict:
    """Build the roster of every tray against its selected limit segment."""
    catalog = {entry["code"]: entry for entry in resolved}
    rows = []
    violations = []
    for tray in sorted(trays, key=lambda row: row["code"]):
        entry = catalog[tray["code"]]
        ok = compliant(
            tray["in_grams"], tray["out_grams"],
            entry["minimum_loss_per_mille"], entry["maximum_loss_per_mille"],
        )
        rows.append({
            "code": tray["code"],
            "cultivar": tray["cultivar"],
            "weighed_at_ms": tray["weighed_at_ms"],
            "in_grams": tray["in_grams"],
            "out_grams": tray["out_grams"],
            "loss_numerator": tray["in_grams"] - tray["out_grams"],
            "loss_denominator": tray["in_grams"],
            "limit": {
                "version_seq": limits_seq,
                "segment_id": entry["segment_id"],
                "start_ms": entry["start_ms"],
                "end_ms": entry["end_ms"],
                "minimum_loss_per_mille": entry["minimum_loss_per_mille"],
                "maximum_loss_per_mille": entry["maximum_loss_per_mille"],
            },
            "compliant": ok,
        })
        if not ok:
            violations.append(tray["code"])
    return {
        "eligible_to_enforce": not violations,
        "limits_version": limits_seq,
        "trays": rows,
        "violations": sorted(violations),
    }
