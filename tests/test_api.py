"""HTTP API tests with FastAPI's TestClient. No Docker, Prometheus or Gemini needed."""
import json

import pytest
from fastapi.testclient import TestClient

from evidencetrail import server


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "AUDIT", str(tmp_path / "audit.log"))
    monkeypatch.setattr(server, "JOBS", {})
    monkeypatch.setattr(server, "INVS", {})
    return TestClient(server.app)


def test_meta_lists_services_and_policy(client):
    m = client.get("/api/meta").json()
    assert "payment" in m["services"] and m["policy"]["scale_up"] == "risky"
    assert "crash" in m["fault_kinds"]


def test_unknown_investigation_is_404(client):
    assert client.get("/api/investigations/nope").status_code == 404
    assert client.post("/api/investigations/nope/feedback", json={"decision": "confirm"}).status_code == 404
    assert client.post("/api/investigations/nope/action", json={"approved_by": "a"}).status_code == 404


def test_feedback_is_stored_and_audited(client):
    server.JOBS["j1"] = {"id": "j1", "status": "done", "started": 0}
    r = client.post("/api/investigations/j1/feedback", json={"decision": "correct", "corrected_service": "cart"})
    assert r.json() == {"ok": True}
    assert server.JOBS["j1"]["feedback"]["corrected_service"] == "cart"
    log = client.get("/api/audit").json()
    assert log[0]["event"] == "diagnosis_feedback" and log[0]["id"] == "j1"


def test_human_can_block_suggested_action(client, monkeypatch):
    monkeypatch.setattr(server.safety, "execute", lambda *a, **k: pytest.fail("must not execute"))
    server.JOBS["j2"] = {"id": "j2", "result": {"suggested_action": {"action": "restart_service", "service": "cart"}}}
    r = client.post("/api/investigations/j2/action", json={"approved_by": "alice", "approve": False}).json()
    assert r["executed"] is False and "alice" in r["reason"]
    assert client.get("/api/audit").json()[0]["event"] == "action_blocked_by_human"


def test_blocked_action_is_not_executed_even_if_approved(client):
    server.JOBS["j3"] = {"id": "j3", "result": {"suggested_action": {"action": "rm -rf /", "service": "cart"}}}
    r = client.post("/api/investigations/j3/action", json={"approved_by": "alice"}).json()
    assert r["executed"] is False
    assert client.get("/api/audit").json()[0]["event"] == "action_not_executed"


def test_fault_injection_rejects_unknown_service_or_kind(client):
    assert client.post("/api/faults", json={"service": "prod-db", "kind": "crash"}).status_code == 400
    assert client.post("/api/faults", json={"service": "cart", "kind": "meteor"}).status_code == 400


def test_audit_limit_returns_newest_first(client):
    for i in range(5):
        server.audit("e", n=i)
    out = client.get("/api/audit?limit=2").json()
    assert [x["n"] for x in out] == [4, 3]


def test_wilson_interval():
    assert server._wilson(0, 0) == [0, 0]
    lo, hi = server._wilson(8, 10)
    assert 0 <= lo < 0.8 < hi <= 1
    lo, hi = server._wilson(10, 10)
    assert hi == 1.0 and lo > 0.6


def test_scorecard_json_from_recorded_runs(client, tmp_path, monkeypatch):
    runs = tmp_path / "results" / "runs"
    runs.mkdir(parents=True)
    for i, ok in enumerate([True, False]):
        (runs / f"s{i}.json").write_text(json.dumps({
            "scenario": {"id": f"s{i}", "alert": "a"}, "truth": {"service": "payment"},
            "methods": {"EvidenceTrail": {"root_cause_service": "payment", "elapsed_s": 3 + i,
                                          "score": {"top1": ok, "top3": True, "type_ok": ok},
                                          "claims": [{}], "dropped_claims": [], "usage": {"total_tokens": 100}}}}))
    monkeypatch.setattr(server, "ROOT", str(tmp_path))
    sc = client.get("/api/scorecard.json").json()
    et = sc["standard"]["methods"]["EvidenceTrail"]
    assert sc["standard"]["n"] == 2 and et["top1"] == 1 and et["top3"] == 2 and et["typed"] == 2
    assert sc["standard"]["claims_kept"] == 2 and "hard" not in sc
    rec = client.get("/api/recorded").json()
    assert [r["id"] for r in rec] == ["s0", "s1"]
