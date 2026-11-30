"""Round 2: JSON-tolerant quote matching, topology baseline, cost estimate, tamper-evident evidence."""
import json

import pytest

from evidencetrail import baselines
from evidencetrail.evidence import EvidenceStore, gate, quote_supported
from evidencetrail.gemini import Usage

HEALTH = json.dumps({
    "currency": {"rps": 0.4, "error_ratio": 0.0, "baseline_error_ratio": 0.0, "p95_ms": 1950.0,
                 "baseline_p95_ms": 23.9, "up": 1.0},
    "payment": {"rps": 1.2, "error_ratio": 0.0, "baseline_error_ratio": 0.0, "p95_ms": 40.0,
                "baseline_p95_ms": 38.0, "up": 1.0}})
H01_QUOTE = "currency: p95_ms: 1950.0, baseline_p95_ms: 23.9"


def test_h01_quote_now_supported():
    # Root cause of the original rejection: the evidence is JSON, so after normalisation it reads
    # "currency : rps : 0.4 ..." (space before the colon, other keys in between). The quote has
    # "currency:" glued and skips fields, so the substring test failed and the fuzzy fallback matched
    # only 4/5 words (80% < 85%).
    assert quote_supported(H01_QUOTE, HEALTH)


@pytest.mark.parametrize("q", [
    '"currency": {"p95_ms": 1950.0, "baseline_p95_ms": 23.9}',
    "currency p95_ms 1950 baseline_p95_ms 23.90",
    "p95_ms: 1950.0, baseline_p95_ms: 23.9",
    "rps: 0.4, error_ratio: 0.0",
])
def test_json_format_variants_accepted(q):
    assert quote_supported(q, HEALTH)


@pytest.mark.parametrize("q", [
    "currency: p95_ms: 1590.0, baseline_p95_ms: 23.9",   # digits swapped
    "currency: p95_ms: 1950.0, baseline_p95_ms: 32.9",
    "checkout: p95_ms: 1950.0, baseline_p95_ms: 23.9",   # wrong service
    "currency: p95_ms: 195.0, baseline_p95_ms: 23.9",
    "p95_ms: 19500",
])
def test_changed_numbers_or_names_rejected(q):
    assert not quote_supported(q, HEALTH)


def test_number_in_long_quote_still_rejected():
    q = "currency rps 0.4 error_ratio 0.0 baseline_error_ratio 0.0 p95_ms 1951.0 baseline_p95_ms 23.9 up 1.0"
    assert not quote_supported(q, HEALTH)


def test_gate_accepts_h01_claim():
    s = EvidenceStore()
    eid = s.add("metric", "service_health_scan", HEALTH)
    g = gate([{"text": "currency slow", "evidence_ids": [eid], "quote": H01_QUOTE}], s)
    assert len(g.kept) == 1 and not g.dropped


def test_gate_rejects_tampered_evidence():
    s = EvidenceStore()
    eid = s.add("log", "x.log:1", "PaymentGatewayError: upstream rejected")
    claim = {"text": "payment failing", "evidence_ids": [eid], "quote": "upstream rejected"}
    assert len(gate([claim], s).kept) == 1
    s.items[eid].text = "PaymentGatewayError: upstream rejected, all fine really"
    g = gate([claim], s)
    assert not g.kept and "evidence changed after it was fetched" in g.dropped[0]["rejected_because"][0]


def test_store_hashes_each_item():
    s = EvidenceStore()
    eid = s.add("log", "r", "abc")
    assert s.hashes[eid] and s.intact(eid)


class FakeTel:
    def __init__(self, health, edges):
        self.h, self.e = health, edges

    def service_health(self):
        return self.h

    def dependency_graph(self):
        return {"edges": self.e}


def _healthy():
    from evidencetrail.safety import SERVICES
    return {x: {"error_ratio": 0.0, "baseline_error_ratio": 0.0, "p95_ms": 40, "baseline_p95_ms": 38, "up": 1.0} for x in SERVICES}


def test_b2_topology_only(monkeypatch):
    health = _healthy()
    health |= {"payment": {"error_ratio": 0.9, "baseline_error_ratio": 0.0, "p95_ms": 50, "baseline_p95_ms": 40, "up": 1.0},
              "checkout": {"error_ratio": 0.5, "baseline_error_ratio": 0.0, "p95_ms": 50, "baseline_p95_ms": 40, "up": 1.0}}
    edges = [{"caller": "checkout", "callee": "payment", "calls": 5}]
    monkeypatch.setattr(baselines, "make_telemetry", lambda w, s: FakeTel(health, edges))
    r = baselines.b2_topology_only()
    assert r["method"] == "B2_topology_only" and r["root_cause_service"] == "payment"
    assert r["ranked_candidates"][:2] == ["payment", "checkout"] and r["fault_type"] is None
    assert r["verdict"] == "DIAGNOSIS" and r["usage"] == {"total_tokens": 0, "calls": 0}


def test_b2_inconclusive_without_suspects(monkeypatch):
    ok = _healthy()
    monkeypatch.setattr(baselines, "make_telemetry", lambda w, s: FakeTel(ok, []))
    r = baselines.b2_topology_only()
    assert r["root_cause_service"] is None and r["verdict"] == "INCONCLUSIVE" and r["ranked_candidates"] == []


def test_cost_only_when_prices_set(monkeypatch):
    monkeypatch.delenv("GEMINI_PRICE_IN_PER_M", raising=False)
    monkeypatch.delenv("GEMINI_PRICE_OUT_PER_M", raising=False)
    u = Usage(prompt_tokens=1_000_000, completion_tokens=500_000)
    assert "est_cost_usd" not in u.as_dict()
    monkeypatch.setenv("GEMINI_PRICE_IN_PER_M", "2")
    monkeypatch.setenv("GEMINI_PRICE_OUT_PER_M", "10")
    assert u.as_dict()["est_cost_usd"] == pytest.approx(7.0)


def test_report_lists_only_present_methods_and_cost():
    from eval import run_eval
    def run(with_b2, cost):
        m = {"EvidenceTrail": {"verdict": "DIAGNOSIS", "root_cause_service": "a", "elapsed_s": 1,
                               "usage": {"total_tokens": 10, "calls": 1, **({"est_cost_usd": cost} if cost else {})},
                               "score": {"top1": True, "top3": True, "type_ok": True}}}
        if with_b2:
            m["B2_topology_only"] = {"verdict": "DIAGNOSIS", "root_cause_service": "a", "elapsed_s": 0,
                                     "usage": {"total_tokens": 0, "calls": 0}, "score": {"top1": True, "top3": True, "type_ok": None}}
        return {"scenario": {"id": "X", "service": "a"}, "truth": {"service": "a", "fault_type": "t"}, "methods": m}
    old = run_eval.report([run(False, None)])
    assert "B2_topology_only" not in old and "Estimated cost" not in old
    new = run_eval.report([run(True, 0.01)])
    assert "| B2_topology_only |" in new and "Estimated cost per investigation" in new
