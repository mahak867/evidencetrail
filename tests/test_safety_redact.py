"""Action policy and redaction (offline; external calls are mocked)."""
import pytest

from evidencetrail import safety
from evidencetrail.redact import redact


def test_unknown_action_and_service_are_blocked():
    assert safety.classify({"action": "drop_table", "service": "cart"})["risk"] == "blocked"
    assert "unknown service" in safety.classify({"action": "restart_service", "service": None})["reason"]


def test_scale_up_is_always_blocked():
    assert safety.classify({"action": "scale_up", "service": "cart"})["risk"] == "blocked"
    assert safety.execute({"action": "scale_up", "service": "cart"}, approved_by="alice")["executed"] is False


def test_classify_adds_dry_run_for_every_allowed_action():
    for name in safety.POLICY:
        out = safety.classify({"action": name, "service": "payment"})
        assert out["dry_run"] and "description" in out


def test_execute_safe_action_runs_without_approval(monkeypatch):
    monkeypatch.setattr(safety.subprocess, "run", lambda *a, **k: pytest.fail("must not shell out"))
    r = safety.execute({"action": "collect_diagnostics", "service": "cart"}, approved_by=None)
    assert r["executed"] is True and r["note"] == "read-only"


def test_execute_approved_restart_calls_compose(monkeypatch):
    calls = []

    class P:
        returncode, stdout, stderr = 0, "ok", ""

    monkeypatch.setattr(safety.subprocess, "run", lambda cmd, **k: calls.append(cmd) or P())
    r = safety.execute({"action": "restart_service", "service": "cart"}, approved_by="alice")
    assert calls == [["docker", "compose", "restart", "cart"]]
    assert r["executed"] and r["approved_by"] == "alice"


def test_execute_approved_rollback_hits_only_local_admin(monkeypatch):
    urls = []

    class R:
        status_code = 200

    monkeypatch.setattr(safety.httpx, "delete", lambda url, **k: urls.append(url) or R())
    r = safety.execute({"action": "rollback_config", "service": "payment"}, approved_by="bob")
    assert r["executed"] and urls == [f"http://localhost:{safety.PORTS['payment']}/admin/fault"]


@pytest.mark.parametrize("text,secret", [
    ("key sk_live_abcdefgh12345678", "sk_live_abcdefgh12345678"),
    ("GEMINI AIza" + "x" * 35, "AIza" + "x" * 35),
    ("auth eyJhbGciOi.eyJzdWIiOjF9.c2lnbmF0dXJl", "eyJhbGciOi.eyJzdWIiOjF9.c2lnbmF0dXJl"),
    ("password: hunter2", "hunter2"),
    ("Authorization=Bearer-abc", "Bearer-abc"),
])
def test_redact_patterns(text, secret):
    assert secret not in redact(text)


def test_redact_leaves_normal_log_lines_alone():
    line = "GET /cart 200 in 12ms (trace 4bf92f35)"
    assert redact(line) == line
