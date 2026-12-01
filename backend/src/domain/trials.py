from src.domain.limits import resolve_segments, tray_report
from src.domain.trays import TrayPayload
from src.repositories.limits import segments_for


class UnresolvableBatch(Exception):
    """A tray has no limit segment in the chosen catalogue.

    Such a batch is returned as a whole; nothing is accepted.
    """

    def __init__(self, missing: list[dict], seq: int | None):
        super().__init__("Trays without an effective limit segment")
        self.missing = missing
        self.seq = seq


def compute_trial(payload: dict, pinned_seq: int | None, connection, *, recheck: bool = False,
                  target_seq: int | None = None) -> dict:
    """Evaluate a tray order against the catalogue selected for this run.

    An original (or replayed) order uses the sequence pinned when it was
    accepted, so a later publication cannot change its result.  A recheck uses
    the amended catalogue frozen when the recheck was submitted, so it
    re-evaluates the same trays against different limits and produces a
    separate result.
    """
    TrayPayload.model_validate(payload)
    if recheck:
        seq = target_seq
    else:
        seq = pinned_seq
    if seq is None:
        raise UnresolvableBatch([
            {"code": tray["code"], "cultivar": tray["cultivar"], "weighed_at_ms": tray["weighed_at_ms"]}
            for tray in payload["trays"]
        ], None)
    segments = segments_for(connection, seq)
    resolved, missing = resolve_segments(payload["trays"], segments)
    if missing:
        raise UnresolvableBatch(missing, seq)
    report = tray_report(payload["trays"], resolved, seq)
    report["basis"] = "recheck" if recheck else "original"
    return report
