"""Tests for the limit-catalogue and tray-order business rules."""

import pytest

from tests.conftest import bearer, run_all, tray


MINUTE = 60_000
DAY = 86_400_000


def publish(client, headers, base, segments, label="补订"):
    response = client.post("/api/limits", headers=headers, json={
        "label": label, "base_seq": base,
        "segments": [{"cultivar": cultivar, "start_ms": start, "end_ms": end,
                      "minimum_loss_per_mille": low, "maximum_loss_per_mille": high}
                     for cultivar, start, end, low, high in segments],
    })
    return response


def accept(client, headers, trays, label="托盘单"):
    return client.post("/api/batches", headers=headers, json={
        "label": label, "data": {"trays": trays},
    })


def original(client, headers, trays):
    accepted = accept(client, headers, trays)
    assert accepted.status_code == 201, accepted.json()
    submitted = client.post("/api/runs", headers=headers, json={"input_id": accepted.json()["id"]})
    assert submitted.status_code == 202
    run_all()
    return client.get(f"/api/runs/{submitted.json()['id']}", headers=headers).json()


@pytest.fixture
def seeded(client_factory, users):
    client = client_factory
    headers = bearer(client)
    # Bounded daytime windows so later amendments can fill past gaps without
    # overlapping the existing effective periods.
    opened = publish(client, headers, None, [
        ("紫苏", 60 * MINUTE, 120 * MINUTE, 100, 400),
        ("薄荷", 60 * MINUTE, 120 * MINUTE, 100, 400),
    ], label="初始界限")
    assert opened.status_code == 201
    assert opened.json()["base_seq"] is None
    return client, headers, opened.json()["seq"]


def test_tray_selects_limit_by_cultivar_and_time(seeded):
    client, headers, seq = seeded
    run = original(client, headers, [
        tray("T-1", "紫苏", 90 * MINUTE, 1000, 900),
        tray("T-2", "薄荷", 90 * MINUTE, 1000, 500),
    ])
    assert run["status"] == "succeeded"
    assert run["evidence"]["limits_version"] == seq
    rows = {row["code"]: row for row in run["evidence"]["trays"]}
    assert rows["T-1"]["limit"]["minimum_loss_per_mille"] == 100
    assert rows["T-1"]["compliant"] is True
    assert rows["T-2"]["compliant"] is False


def test_amendment_fills_a_past_window(seeded):
    client, headers, seq = seeded
    amended = publish(client, headers, seq, [
        ("紫苏", 0, 60 * MINUTE, 50, 200),
        ("薄荷", 0, 60 * MINUTE, 50, 200),
    ])
    assert amended.status_code == 201
    new_seq = amended.json()["seq"]
    run = original(client, headers, [
        tray("T-1", "紫苏", 10 * MINUTE, 1000, 900),   # 10% within [5%,20%]
        tray("T-2", "紫苏", 90 * MINUTE, 1000, 700),   # 30% within [10%,40%] daytime
    ])
    assert run["evidence"]["limits_version"] == new_seq
    rows = {row["code"]: row for row in run["evidence"]["trays"]}
    assert rows["T-1"]["limit"]["start_ms"] == 0
    assert rows["T-1"]["limit"]["end_ms"] == 60 * MINUTE
    assert rows["T-1"]["compliant"] is True
    assert rows["T-2"]["limit"]["start_ms"] == 60 * MINUTE


def test_overlap_rejects_whole_amendment(seeded):
    client, headers, seq = seeded
    # Multiple cultivars in one amendment; one overlap (薄荷) poisons the rest,
    # so 紫苏 keeps its old daytime window too.
    rejected = publish(client, headers, seq, [
        ("紫苏", 0, 60 * MINUTE, 50, 200),          # no overlap
        ("薄荷", 90 * MINUTE, 150 * MINUTE, 50, 200),  # overlaps existing daytime window
    ])
    assert rejected.status_code == 409
    body = rejected.json()["detail"]
    assert body["base_seq"] == seq
    assert any(item["cultivar"] == "薄荷" for item in body["conflicts"])
    # Catalogue version untouched and still in force.
    versions = client.get("/api/limits", headers=headers).json()["items"]
    assert [item["seq"] for item in versions] == [seq]
    current = client.get(f"/api/limits/{seq}", headers=headers).json()
    assert all(item["version_seq"] == seq for item in current["segments"])
    # The non-conflicting 紫苏 segment was not stored either.
    assert not any(item["start_ms"] == 0 for item in current["segments"])


def test_overlap_inside_amendment_rejected(seeded):
    client, headers, seq = seeded
    rejected = publish(client, headers, seq, [
        ("罗勒", 0, 60 * MINUTE, 100, 400),
        ("罗勒", 30 * MINUTE, 90 * MINUTE, 100, 400),
    ])
    assert rejected.status_code == 409
    assert any(item["kind"] == "overlaps_request" for item in rejected.json()["detail"]["conflicts"])


def test_missing_limit_rejects_whole_trial(seeded):
    client, headers, seq = seeded
    # The order is accepted against the frozen catalogue, but one tray has no
    # limit; the trial returns the whole batch and accepts nothing.
    accepted = accept(client, headers, [
        tray("T-1", "紫苏", 90 * MINUTE, 1000, 900),
        tray("T-2", "迷迭香", 90 * MINUTE, 1000, 900),
    ])
    assert accepted.status_code == 201
    assert accepted.json()["pinned_limits_seq"] == seq
    submitted = client.post("/api/runs", headers=headers, json={"input_id": accepted.json()["id"]})
    run_all()
    detail = client.get(f"/api/runs/{submitted.json()['id']}", headers=headers).json()
    assert detail["status"] == "failed"
    assert "rejected" in detail["error"].lower()
    # No evidence and no handoff were filed.
    assert detail["evidence"] is None
    from sqlalchemy import func, select
    from src.database import engine
    from src.models import handoffs
    with engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(handoffs)).scalar_one() == 0


def test_missing_limit_can_be_supplemented_then_rechecked(seeded):
    client, headers, seq = seeded
    accepted = accept(client, headers, [
        tray("T-1", "紫苏", 90 * MINUTE, 1000, 900),
        tray("T-2", "迷迭香", 90 * MINUTE, 1000, 900),
    ])
    assert accepted.status_code == 201
    submitted = client.post("/api/runs", headers=headers, json={"input_id": accepted.json()["id"]})
    run_all()
    rejected = client.get(f"/api/runs/{submitted.json()['id']}", headers=headers).json()
    assert rejected["status"] == "failed"
    # QC supplements the missing variety in a past window, then rechecks.
    amended = publish(client, headers, seq, [
        ("迷迭香", 60 * MINUTE, 120 * MINUTE, 100, 400),
    ])
    assert amended.status_code == 201
    rechecked = client.post(f"/api/runs/{submitted.json()['id']}/recheck", headers=headers)
    assert rechecked.status_code == 202
    run_all()
    detail = client.get(f"/api/runs/{rechecked.json()['id']}", headers=headers).json()
    assert detail["status"] == "succeeded"
    assert detail["evidence"]["limits_version"] == amended.json()["seq"]
    assert {row["code"] for row in detail["evidence"]["trays"]} == {"T-1", "T-2"}


def test_acceptance_pins_published_version(seeded):
    client, headers, seq = seeded
    batch = accept(client, headers, [tray("T-1", "紫苏", 90 * MINUTE, 1000, 900)])
    assert batch.status_code == 201
    pinned = batch.json()["pinned_limits_seq"]
    assert pinned == seq
    # A tighter past window published afterwards must not change the accepted
    # order; it still resolves against what was published at acceptance.
    amended = publish(client, headers, seq, [("紫苏", 0, 60 * MINUTE, 300, 400)])
    assert amended.status_code == 201
    run = client.post("/api/runs", headers=headers, json={"input_id": batch.json()["id"]})
    run_all()
    detail = client.get(f"/api/runs/{run.json()['id']}", headers=headers).json()
    assert detail["evidence"]["limits_version"] == pinned
    row = detail["evidence"]["trays"][0]
    assert row["limit"]["maximum_loss_per_mille"] == 400
    assert row["compliant"] is True


def test_rerun_reuses_original_limits_and_adds_no_handoff(seeded):
    client, headers, seq = seeded
    run = original(client, headers, [tray("T-1", "紫苏", 90 * MINUTE, 1000, 900)])
    assert run["evidence"]["limits_version"] == seq
    amended = publish(client, headers, seq, [("紫苏", 0, 60 * MINUTE, 300, 400)])
    assert amended.status_code == 201
    replay = client.post(f"/api/runs/{run['id']}/rerun", headers=headers)
    assert replay.status_code == 202
    run_all()
    detail = client.get(f"/api/runs/{replay.json()['id']}", headers=headers).json()
    assert detail["evidence"]["limits_version"] == seq
    assert detail["rerun_of"] == run["id"]
    from sqlalchemy import func, select
    from src.database import engine
    from src.models import handoffs, inputs
    with engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(handoffs)).scalar_one() == 1
        # No extra accepted order was created for the replay.
        assert connection.execute(select(func.count()).select_from(inputs)).scalar_one() == 1


def test_recheck_reports_its_own_result(seeded):
    client, headers, seq = seeded
    run = original(client, headers, [tray("T-1", "紫苏", 90 * MINUTE, 1000, 900)])
    assert run["evidence"]["trays"][0]["compliant"] is True
    amended = publish(client, headers, seq, [("紫苏", 120 * MINUTE, 180 * MINUTE, 250, 400)])
    assert amended.status_code == 201
    rechecked = client.post(f"/api/runs/{run['id']}/recheck", headers=headers)
    assert rechecked.status_code == 202
    run_all()
    detail = client.get(f"/api/runs/{rechecked.json()['id']}", headers=headers).json()
    assert detail["status"] == "succeeded"
    assert detail["recheck_of"] == run["id"]
    assert detail["evidence"]["limits_version"] == amended.json()["seq"]


def test_recheck_uses_amended_limits_and_files_own_handoff(seeded):
    client, headers, seq = seeded
    run = original(client, headers, [tray("T-1", "紫苏", 90 * MINUTE, 1000, 800)])
    assert run["evidence"]["trays"][0]["compliant"] is True
    amended = publish(client, headers, seq, [("紫苏", 0, 60 * MINUTE, 250, 400)])
    assert amended.status_code == 201
    rechecked = client.post(f"/api/runs/{run['id']}/recheck", headers=headers)
    assert rechecked.status_code == 202
    run_all()
    detail = client.get(f"/api/runs/{rechecked.json()['id']}", headers=headers).json()
    assert detail["recheck_of"] == run["id"]
    assert detail["evidence"]["limits_version"] == amended.json()["seq"]
    assert detail["evidence"]["trays"][0]["compliant"] is True  # 20% within daytime window
    # Original result is untouched.
    assert client.get(f"/api/runs/{run['id']}", headers=headers).json()["evidence"]["trays"][0]["compliant"] is True
    from sqlalchemy import select
    from src.database import engine
    from src.models import handoffs
    with engine.connect() as connection:
        bases = connection.execute(select(handoffs.c.basis)).scalars().all()
    assert sorted(bases) == ["original", "recheck"]


def test_boundary_matches_half_open_intervals(seeded):
    client, headers, seq = seeded
    publish(client, headers, seq, [
        ("紫苏", 120 * MINUTE, 180 * MINUTE, 200, 300),
    ])
    run = original(client, headers, [
        tray("T-1", "紫苏", 120 * MINUTE - 1, 1000, 800),
        tray("T-2", "紫苏", 120 * MINUTE, 1000, 600),
    ])
    rows = {row["code"]: row for row in run["evidence"]["trays"]}
    assert rows["T-1"]["limit"]["maximum_loss_per_mille"] == 400
    assert rows["T-1"]["compliant"] is True
    assert rows["T-2"]["limit"]["maximum_loss_per_mille"] == 300
    assert rows["T-2"]["compliant"] is False
