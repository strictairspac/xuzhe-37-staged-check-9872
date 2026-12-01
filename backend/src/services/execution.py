import logging

from src.database import engine
from src.domain.engine import compute as compute_constraint
from src.domain.inputs import Payload
from src.domain.trials import UnresolvableBatch, compute_trial
from src.encoding import canonical
from src.repositories.runs import claim_next, finish


logger = logging.getLogger(__name__)


def _evaluate(run: dict, payload: dict) -> dict:
    if run["kind"] == "constraint":
        return compute_constraint(Payload.model_validate(payload), engine)
    recheck = run["recheck_of"] is not None
    target = run["target_limits_seq"] if recheck else None
    with engine.connect() as connection:
        return compute_trial(payload, run["pinned_limits_seq"], connection,
                             recheck=recheck, target_seq=target)


def execute_next() -> bool:
    claimed = claim_next()
    if claimed is None:
        return False
    run, claim, payload = claimed
    run_id = run["id"]
    try:
        evidence = _evaluate(run, payload)
        canonical(evidence)
    except UnresolvableBatch as rejection:
        logger.warning("Run %s rejected: trays without limits %s", run_id, rejection.missing)
        finish(run, claim, error=f"Batch rejected: {len(rejection.missing)} tray(s) have no effective limit segment.")
    except Exception:
        logger.exception("Domain calculation failed for run %s", run_id)
        finish(run, claim, error="Business calculation failed. See worker logs.")
    else:
        if not finish(run, claim, evidence=evidence):
            logger.warning("Ignoring result for expired claim on %s", run_id)
    return True
