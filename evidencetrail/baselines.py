"""Baselines evaluated on the same faults, telemetry and window as EvidenceTrail.

B0  single-prompt Gemini: the alert plus a tail of raw logs from every service, one call,
    no tools, no topology. This is "paste logs into a chat model".
B2  topology only (no AI): EvidenceTrail's suspect heuristic over health + call graph, no model.
B1  dashboard rule: blame the service whose error ratio rose most; if no error change,
    the service whose p95 latency rose most. This is what a dashboard-driven triage does.
"""
from __future__ import annotations

import json
import re
import time

from .gemini import Gemini, GeminiUnavailable
from .investigator import FAULT_TYPES, suspects
from .safety import SERVICES
from .telemetry import Window, make_telemetry


def b1_dashboard_rule(window_s: int = 120, window: Window | None = None) -> dict:
    t0 = time.time()
    tel = make_telemetry(window, window_s)
    h = tel.service_health()
    # a dashboard shows a service with no data as DOWN: blame it first
    # Prometheus marks a service it cannot scrape as up == 0: that is what a dashboard shows as DOWN
    down = sorted(s for s in SERVICES if s not in h or h[s].get("up", 1) == 0)

    def err_jump(s):
        return h[s]["error_ratio"] - h[s]["baseline_error_ratio"]

    def lat_jump(s):
        p, b = h[s].get("p95_ms") or 0, h[s].get("baseline_p95_ms") or 1
        return p / max(b, 1)

    ranked = sorted(h, key=lambda s: (-round(err_jump(s), 2), -lat_jump(s)))
    if not any(err_jump(s) > 0.05 for s in h):
        ranked = sorted(h, key=lambda s: -lat_jump(s))
    ranked = down + [s for s in ranked if s not in down]
    return {"method": "B1_dashboard_rule", "root_cause_service": ranked[0] if ranked else None, "fault_type": None,
            "ranked_candidates": ranked[:3], "verdict": "DIAGNOSIS", "elapsed_s": round(time.time() - t0, 1),
            "usage": {"total_tokens": 0, "calls": 0}}


def b2_topology_only(window_s: int = 120, window: Window | None = None) -> dict:
    """No-AI baseline: the same health scan and call graph EvidenceTrail uses, plus its suspect
    heuristic, but no model, no evidence gate. Isolates what the LLM adds on top of topology."""
    t0 = time.time()
    tel = make_telemetry(window, window_s)
    sus = suspects(tel.service_health(), tel.dependency_graph()["edges"])
    names = [s["service"] for s in sus]
    return {"method": "B2_topology_only", "root_cause_service": names[0] if names else None, "fault_type": None,
            "ranked_candidates": names[:3], "verdict": "DIAGNOSIS" if names else "INCONCLUSIVE",
            "elapsed_s": round(time.time() - t0, 1), "usage": {"total_tokens": 0, "calls": 0}}


B0_PROMPT = """You are helping an on-call engineer. An alert fired: {alert}
Below are recent log lines from all services of a microservices shop.
Identify the root-cause service and the fault type (one of: {types}).
Reply ONLY with JSON: {{"root_cause_service": str, "fault_type": str, "ranked_candidates": [3 services], "summary": str}}

LOGS:
{logs}"""


def b0_single_prompt(alert: str, window_s: int = 120, max_lines: int = 400, window: Window | None = None) -> dict:
    t0 = time.time()
    tel = make_telemetry(window, window_s)
    llm = Gemini()
    prompt = B0_PROMPT.format(alert=alert, types=", ".join(FAULT_TYPES), logs=tel.all_log_lines(max_lines))
    try:
        m = llm.chat([{"role": "user", "content": prompt}])
        txt = m.get("content") or ""
        js = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
        verdict = "DIAGNOSIS"
    except GeminiUnavailable as e:
        js, verdict = {"error": str(e)}, "FAILED"
    except (AttributeError, json.JSONDecodeError):
        js, verdict = {"error": "unparseable model output"}, "FAILED"
    return {"method": "B0_single_prompt", "root_cause_service": js.get("root_cause_service"),
            "fault_type": js.get("fault_type"), "ranked_candidates": js.get("ranked_candidates") or [],
            "summary": js.get("summary"), "verdict": verdict, "elapsed_s": round(time.time() - t0, 1),
            "usage": llm.usage.as_dict(), "model": ",".join(llm.used_models), "prompt_chars": len(prompt),
            "error": js.get("error")}
