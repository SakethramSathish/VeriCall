"""End-to-end API workflow tests (simulation -> overview -> findings -> review -> replay -> audit)."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_e2e_simulation_investigation_review_and_replay(client: TestClient) -> None:
    # 1. Start synthetic simulation with fixed seed
    sim_resp = client.post(
        "/api/v1/simulations",
        json={"call_count": 20, "events_per_call": 8, "seed": 42, "process_immediately": True},
    )
    assert sim_resp.status_code == 202
    sim_id = sim_resp.json()["data"]["simulation_id"]

    # 2. Verify simulation completed
    st = client.get(f"/api/v1/simulations/{sim_id}")
    assert st.status_code == 200
    assert st.json()["data"]["status"] == "completed"
    assert st.json()["data"]["generated_calls"] == 20

    # 3. Check dashboard overview reports real counts
    ov = client.get("/api/v1/dashboard/overview")
    assert ov.status_code == 200
    kpis = ov.json()["data"]["kpis"]
    assert kpis["total_calls_received"] == 20
    assert kpis["total_calls_verified"] == 20
    assert kpis["open_findings"] > 0

    # 4. Inspect findings, review one, and verify audit history
    f_list = client.get("/api/v1/findings?page=1&page_size=10")
    assert f_list.status_code == 200
    findings = f_list.json()["data"]["items"]
    assert len(findings) > 0
    first_finding = findings[0]

    detail = client.get(f"/api/v1/findings/{first_finding['finding_id']}")
    assert detail.status_code == 200
    assert detail.json()["data"]["policy_version"]["version"] == "1.0.0"

    rev = client.patch(
        f"/api/v1/findings/{first_finding['finding_id']}/review",
        json={"status": "CONFIRMED", "note": "Verified deterministic evidence in E2E test."},
    )
    assert rev.status_code == 200
    assert rev.json()["data"]["status"] == "CONFIRMED"

    # 5. Replay a call and verify new revision
    call_id = first_finding["call_id"]
    rep = client.post(f"/api/v1/calls/{call_id}/replays", json={})
    assert rep.status_code == 202
    assert rep.json()["data"]["revision"] == 2

    # 6. Export CSV findings
    exp = client.get("/api/v1/findings/export?format=csv")
    assert exp.status_code == 200
    assert "finding_id" in exp.text

    # 7. Audit endpoint records review & replay
    audit = client.get("/api/v1/audit")
    assert audit.status_code == 200
    actions = {a["action"] for a in audit.json()["data"]["audit_log"]}
    assert "finding.reviewed" in actions
    assert "call.replayed" in actions
