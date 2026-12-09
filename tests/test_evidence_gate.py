"""Evidence store, quote matching and the claim gate (offline)."""
from evidencetrail.evidence import EvidenceStore, gate, quote_supported


def test_ids_are_deterministic_and_prefixed_by_kind():
    a, b = EvidenceStore(), EvidenceStore()
    ida = a.add("metric", "payment.error_ratio", "0.98")
    idb = b.add("metric", "payment.error_ratio", "0.98")
    assert ida == idb and ida.startswith("M-") and len(ida) == 8
    assert a.add("trace", "trace:1", "x").startswith("T-")
    assert a.get("L-000000") is None


def test_quote_supported_rules():
    assert quote_supported("", "anything")  # empty quote never blocks
    assert not quote_supported("out of memory", "connection refused")  # short quote must match exactly
    # long quote with one word missing still passes (>= 85% words in order)
    text = "payment gateway rejected the request with status 502 after retry budget exhausted"
    assert quote_supported("payment gateway rejected the request with status 502 after retry budget", text)
    # words present but out of order do not count
    assert not quote_supported("exhausted budget retry after 502 status with request", text)


def test_gate_claim_with_one_real_and_one_fake_id_is_dropped():
    s = EvidenceStore()
    eid = s.add("log", "cart.log:1", "redis timeout")
    g = gate([{"text": "cart slow", "evidence_ids": [eid, "L-abcdef"]}], s)
    assert not g.kept and "L-abcdef" in g.dropped[0]["rejected_because"][0]


def test_gate_quote_may_match_any_cited_item():
    s = EvidenceStore()
    e1 = s.add("log", "a.log:1", "nothing interesting")
    e2 = s.add("log", "b.log:2", "heap usage 1900MB GC overhead limit exceeded")
    g = gate([{"text": "leak", "evidence_ids": [e1, e2], "quote": "GC overhead limit exceeded"}], s)
    assert len(g.kept) == 1
    assert [e["id"] for e in g.kept[0]["evidence"]] == [e1, e2]


def test_gate_precision_mixed_and_empty():
    s = EvidenceStore()
    eid = s.add("log", "x", "y")
    g = gate([{"text": "ok", "evidence_ids": [eid]}, {"text": "bad", "evidence_ids": []},
              {"text": "bad2", "evidence_ids": None}], s)
    assert len(g.kept) == 1 and len(g.dropped) == 2
    assert abs(g.precision - 1 / 3) < 1e-9
    assert gate([], s).precision == 0.0


def test_gate_does_not_mutate_input_claims():
    s = EvidenceStore()
    claim = {"text": "t", "evidence_ids": []}
    gate([claim], s)
    assert "rejected_because" not in claim
