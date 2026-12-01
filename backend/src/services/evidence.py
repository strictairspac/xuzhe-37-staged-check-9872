from src.encoding import canonical


def make_export(profile: dict, run: dict) -> str:
    return canonical({
        "project": profile["project"], "direction": profile["direction"],
        "run_id": run["id"], "input_id": run["input_id"], "checksum": run["checksum"],
        "rerun_of": run.get("rerun_of"), "recheck_of": run.get("recheck_of"),
        "evidence": run["evidence"],
    })
