"""Repeatable evaluation: inject each scenario, let it run, investigate with every
method on the same window, score against the known cause, and write a report.

  python -m eval.run_eval                 # all scenarios
  python -m eval.run_eval --only S01,S05  # subset
  python -m eval.run_eval --report-only   # rebuild report from saved runs

Every scenario is reported, including misses and failures.
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import statistics
import time

import yaml

from evidencetrail import faults
from evidencetrail.baselines import b0_single_prompt, b1_dashboard_rule, b2_topology_only
from evidencetrail.investigator import investigate
from evidencetrail.telemetry import Window

HERE = os.path.dirname(__file__)
RUNS = os.path.join(HERE, "..", "results", "runs")
SET = "standard"
WARMUP_S, SOAK_S, WINDOW_S = 75, 60, 120
# set -> (scenario file, runs folder, scorecard). "otel" runs against the OpenTelemetry Demo (TARGET=oteldemo).
SETS = {"standard": ("scenarios.yaml", "runs", "SCORECARD.md"),
        "hard": ("scenarios_hard.yaml", "runs_hard", "SCORECARD_HARD.md"),
        "otel": ("scenarios_otel.yaml", "runs_otel", "SCORECARD_OTEL.md")}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def score(res: dict, truth_svc: str, truth_type: str) -> dict:
    ranked = [s for s in (res.get("ranked_candidates") or []) if s]
    top1 = res.get("root_cause_service") == truth_svc and res.get("verdict") == "DIAGNOSIS"
    return {"top1": top1, "top3": truth_svc in ranked[:3] or top1,
            # methods that name a fault type are scored on it; a failed or empty answer counts as a miss
            "type_ok": (res.get("fault_type") == truth_type) if res.get("method") not in ("B1_dashboard_rule", "B2_topology_only") else None,
            "inconclusive": res.get("verdict") == "INCONCLUSIVE", "failed": res.get("verdict") == "FAILED"}


def run_one(sc: dict) -> dict:
    faults.clear_all()
    time.sleep(WARMUP_S)
    for ex in sc.get("noise") or []:  # red herrings present before and during the incident
        faults.inject(ex, "noise")
    if sc.get("noise"):
        time.sleep(30)
    faults.inject(sc["service"], sc["kind"], **{k: str(v) for k, v in (sc.get("params") or {}).items()})
    injected_at = time.time()
    time.sleep(SOAK_S)
    truth_type = faults.KINDS[sc["kind"]]
    out = {"scenario": sc, "truth": {"service": sc["service"], "fault_type": truth_type}, "injected_at": injected_at, "methods": {}}
    win = Window.last(WINDOW_S)  # frozen: every method sees exactly the same telemetry window
    out["window"] = [win.start, win.end]
    for name, fn in (("B1_dashboard_rule", lambda: b1_dashboard_rule(window=win)),
                     ("B2_topology_only", lambda: b2_topology_only(window=win)),
                     ("B0_single_prompt", lambda: b0_single_prompt(sc["alert"], window=win)),
                     ("EvidenceTrail", lambda: investigate(sc["alert"], window=win)),
                     ("EvidenceTrail_ADK", lambda: investigate(sc["alert"], window=win, engine="adk"))):
        try:
            r = fn()
        except Exception as e:  # recorded, never hidden
            r = {"verdict": "FAILED", "error": f"{type(e).__name__}: {e}"}
        r["score"] = score(r, sc["service"], truth_type)
        out["methods"][name] = r
        print(f"  {sc['id']} {name:18s} -> {r.get('root_cause_service')}/{r.get('fault_type')} "
              f"[{r.get('verdict')}] top1={r['score']['top1']} ({r.get('elapsed_s')}s)", flush=True)
    faults.clear_all()
    return out


def report(runs: list[dict]) -> str:
    methods = [m for m in ["B1_dashboard_rule", "B2_topology_only", "B0_single_prompt", "EvidenceTrail", "EvidenceTrail_ADK"]
               if any(m in r["methods"] for r in runs)]
    n = len(runs)
    lines = [f"# EvidenceTrail evaluation scorecard ({SET} set)", "",
             f"- Scenarios: **{n}** injected faults across **{len({r['truth']['fault_type'] for r in runs})}** fault types "
             f"and **{len({r['truth']['service'] for r in runs})}** services (see `eval/{SETS[SET][0]}`).",
             f"- Each method investigates the same {WINDOW_S}s telemetry window, {SOAK_S}s after injection.",
             "- 95% Wilson confidence intervals in brackets. Small n: treat as indicative, not definitive.",
             "- Medians: with an even number of runs, the upper of the two middle values is reported.", "",
             "| Method | Top-1 service | Top-3 service | Fault type correct | Inconclusive | Failed | Median time (s) | Median tokens |",
             "|---|---|---|---|---|---|---|---|"]
    for m in methods:
        rs = [r["methods"].get(m, {}) for r in runs]
        sc = [x.get("score", {}) for x in rs]
        k1, k3 = sum(bool(s.get("top1")) for s in sc), sum(bool(s.get("top3")) for s in sc)
        typed = [s for s in sc if s.get("type_ok") is not None]
        kt = sum(bool(s["type_ok"]) for s in typed)
        inc, fail = sum(bool(s.get("inconclusive")) for s in sc), sum(bool(s.get("failed")) for s in sc)
        times = sorted(x.get("elapsed_s") or 0 for x in rs)
        toks = sorted((x.get("usage") or {}).get("total_tokens", 0) for x in rs)
        ci = lambda k, nn: f"{k}/{nn} = {k/nn:.0%} [{wilson(k, nn)[0]:.0%}–{wilson(k, nn)[1]:.0%}]" if nn else "n/a"
        lines.append(f"| {m} | {ci(k1, n)} | {ci(k3, n)} | {ci(kt, len(typed)) if m not in ('B1_dashboard_rule', 'B2_topology_only') else 'n/a (no type)'} "
                     f"| {inc} | {fail} | {times[len(times)//2] if times else '-'} | {toks[len(toks)//2] if toks else '-'} |")
    et = [r["methods"].get("EvidenceTrail", {}) for r in runs]
    precs = [x["evidence_precision"] for x in et if x.get("evidence_precision") is not None]
    kept = sum(len(x.get("claims") or []) for x in et)
    dropped = sum(len(x.get("dropped_claims") or []) for x in et)
    lines += ["", "## EvidenceTrail evidence gate", "",
              f"- Claims kept: **{kept}**, dropped by the gate: **{dropped}** (cited evidence never fetched, or quote not found).",
              f"- Mean evidence precision per investigation: **{sum(precs)/len(precs):.0%}**" if precs else "- Evidence precision: n/a",
              f"- Every suggested action labelled by policy; none executed during evaluation.", "",
              "## Every scenario (misses included)", "",
              "| ID | Truth | B1 | B0 | EvidenceTrail | ET verdict | ET conf | ET time (s) |", "|---|---|---|---|---|---|---|---|"]
    for r in runs:
        t = r["truth"]
        cell = lambda m: ("✅ " if r["methods"].get(m, {}).get("score", {}).get("top1") else "❌ ") + \
            f"{r['methods'].get(m, {}).get('root_cause_service')}/{r['methods'].get(m, {}).get('fault_type') or '-'}"
        e = r["methods"].get("EvidenceTrail", {})
        lines.append(f"| {r['scenario']['id']} | {t['service']}/{t['fault_type']} | {cell('B1_dashboard_rule')} | {cell('B0_single_prompt')} "
                     f"| {cell('EvidenceTrail')} | {e.get('verdict')} | {e.get('confidence', '-')} | {e.get('elapsed_s')} |")
    usage = [x.get("usage") or {} for x in et]
    tot = sum(u.get("total_tokens", 0) for u in usage)
    costs = [u["est_cost_usd"] for u in usage if u.get("est_cost_usd") is not None]
    lines += ["", "## Cost and reliability", "",
              f"- EvidenceTrail total tokens: {tot:,} over {n} investigations. Per investigation: median "
              f"{statistics.median_high(u.get('total_tokens', 0) for u in usage):,.0f} tokens (mean {tot/max(n,1):,.0f}).",
              f"- Gemini calls per investigation: median {statistics.median_high(u.get('calls', 0) for u in usage):g} "
              f"(range {min(u.get('calls', 0) for u in usage)}–{max(u.get('calls', 0) for u in usage)}).",
              f"- Gemini retries (429/5xx with backoff): {sum(u.get('retries', 0) for u in usage)}; "
              f"hard failures: {sum(u.get('failures', 0) for u in usage)}. Models used: "
              f"{sorted({m for x in et for m in (x.get('model') or '').split(',') if m})}.",
              *([f"- Estimated cost per investigation (from GEMINI_PRICE_IN_PER_M / GEMINI_PRICE_OUT_PER_M): median "
                 f"${statistics.median_high(costs):.4f} (total ${sum(costs):.4f} over {len(costs)} investigations)."] if costs else []),
              "- Free-tier Gemini latency varies a lot with demand; elapsed time includes retry back-off.",
              (f"- Median EvidenceTrail time excluding provider back-off/overload waits: "
               f"{sorted(max(0, (x.get('elapsed_s') or 0) - (x.get('usage') or {}).get('wait_s', 0)) for x in et)[len(et)//2]:.1f}s"
               if any("wait_s" in (x.get("usage") or {}) for x in et) else "- (back-off time not separately recorded in this run)"), "",
              "## Known limitations", "",
              "- Injected faults are single-cause and cleaner than real incidents.",
              "- Small scenario set (n per method is small); intervals are wide.",
              ("- The OpenTelemetry Demo (Apache-2.0) runs with only the local overrides in `otel/`; faults are its own "
               "flagd feature flags; load comes from its own load generator, far below production volume."
               if SET == "otel" else "- The shop is a simplified 9-service app; telemetry volume is far below production.")]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--set", default="standard", choices=sorted(SETS))
    a = ap.parse_args()
    global RUNS, SET, SOAK_S, WARMUP_S
    SET = a.set
    if (SET == "otel") != faults.OTEL:
        raise SystemExit("--set otel needs TARGET=oteldemo, and the other sets need the default TARGET=shopsim")
    if SET == "otel":
        SOAK_S = 120  # some demo faults take 60-90s to show (adHighCpu); keep the whole 120s window under the fault
        WARMUP_S = 120  # so the baseline's 1-minute rates no longer include the previous fault
    RUNS = os.path.join(HERE, "..", "results", SETS[SET][1])
    os.makedirs(RUNS, exist_ok=True)
    if not a.report_only:
        scs = yaml.safe_load(open(os.path.join(HERE, SETS[SET][0])))
        if a.only:
            scs = [s for s in scs if s["id"] in a.only.split(",")]
        for sc in scs:
            print(f"== {sc['id']}: {sc['kind']} on {sc['service']}", flush=True)
            res = run_one(sc)
            json.dump(res, open(os.path.join(RUNS, f"{sc['id']}.json"), "w"), indent=1, default=str)
    runs = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(RUNS, "*.json")))]
    md = report(runs)
    open(os.path.join(HERE, "..", "results", SETS[SET][2]), "w").write(md)
    print(md)


if __name__ == "__main__":
    main()
