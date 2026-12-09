"""Gemini client behaviour without a key or network (httpx is mocked)."""
import pytest

from evidencetrail import gemini
from evidencetrail.gemini import Gemini, GeminiUnavailable, parse_args


def test_missing_key_raises(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(gemini, "PASSES", 1)
    with pytest.raises(GeminiUnavailable, match="GEMINI_API_KEY"):
        Gemini().chat([{"role": "user", "content": "hi"}])


def test_parse_args_tolerates_bad_json():
    assert parse_args({"function": {"arguments": '{"service": "cart"}'}}) == {"service": "cart"}
    assert parse_args({"function": {"arguments": "{not json"}}) == {}
    assert parse_args({"function": {"arguments": None}}) == {}


class Resp:
    def __init__(self, code, data=None, text=""):
        self.status_code, self._d, self.text = code, data, text

    def json(self):
        return self._d


def test_success_records_usage(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    monkeypatch.setattr(gemini.httpx, "post", lambda *a, **k: Resp(200, {
        "choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}))
    g = Gemini()
    assert g.chat([{"role": "user", "content": "x"}])["content"] == "ok"
    assert g.usage.as_dict()["total_tokens"] == 10 and g.used_models == [g.model]


def test_client_error_is_not_retried(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    calls = []
    monkeypatch.setattr(gemini.httpx, "post", lambda *a, **k: calls.append(1) or Resp(400, text="bad request"))
    monkeypatch.setattr(gemini, "PASSES", 1)
    with pytest.raises(GeminiUnavailable, match="HTTP 400"):
        Gemini().chat([{"role": "user", "content": "x"}])
    assert len(calls) == 1  # no retry, no fallback model


def test_overloaded_model_falls_back(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    seen = []

    def post(url, json, **k):
        seen.append(json["model"])
        if len(seen) == 1:
            return Resp(503, text="model under high demand")
        return Resp(200, {"choices": [{"message": {"content": "fb"}}]})

    monkeypatch.setattr(gemini.httpx, "post", post)
    g = Gemini(model="primary")
    assert g.chat([{"role": "user", "content": "x"}])["content"] == "fb"
    assert seen[0] == "primary" and g.used_models == [seen[1]] and seen[1] != "primary"
