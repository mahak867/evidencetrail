# EvidenceTrail evaluation scorecard (otel set)

- Scenarios: **8** injected faults across **4** fault types and **6** services (see `eval/scenarios_otel.yaml`).
- Each method investigates the same 120s telemetry window, 120s after injection.
- 95% Wilson confidence intervals in brackets. Small n: treat as indicative, not definitive.
- Medians: with an even number of runs, the upper of the two middle values is reported.

| Method | Top-1 service | Top-3 service | Fault type correct | Inconclusive | Failed | Median time (s) | Median tokens |
|---|---|---|---|---|---|---|---|
| B1_dashboard_rule | 5/8 = 62% [31%–86%] | 8/8 = 100% [68%–100%] | n/a (no type) | 0 | 0 | 0.1 | 0 |
| B2_topology_only | 8/8 = 100% [68%–100%] | 8/8 = 100% [68%–100%] | n/a (no type) | 0 | 0 | 0.4 | 0 |
| B0_single_prompt | 4/8 = 50% [22%–78%] | 4/8 = 50% [22%–78%] | 3/8 = 38% [14%–69%] | 0 | 0 | 2.3 | 19333 |
| EvidenceTrail | 8/8 = 100% [68%–100%] | 8/8 = 100% [68%–100%] | 6/8 = 75% [41%–93%] | 0 | 0 | 7.3 | 14027 |
| EvidenceTrail_ADK | 7/8 = 88% [53%–98%] | 8/8 = 100% [68%–100%] | 7/8 = 88% [53%–98%] | 1 | 0 | 14.2 | 22858 |

## EvidenceTrail evidence gate

- Claims kept: **15**, dropped by the gate: **0** (cited evidence never fetched, or quote not found).
- Mean evidence precision per investigation: **100%**
- Every suggested action labelled by policy; none executed during evaluation.

## Every scenario (misses included)

| ID | Truth | B1 | B0 | EvidenceTrail | ET verdict | ET conf | ET time (s) |
|---|---|---|---|---|---|---|---|
| O01 | payment/code_error | ✅ payment/- | ✅ payment/code_error | ✅ payment/code_error | DIAGNOSIS | 1.0 | 7.3 |
| O02 | payment/crash_or_unreachable | ✅ payment/- | ❌ paymentservice/crash_or_unreachable | ✅ payment/crash_or_unreachable | DIAGNOSIS | 1.0 | 2.6 |
| O03 | cart/code_error | ❌ email/- | ✅ cart/crash_or_unreachable | ✅ cart/crash_or_unreachable | DIAGNOSIS | 1.0 | 4.8 |
| O04 | product-catalog/code_error | ❌ checkout/- | ✅ product-catalog/resource_exhaustion | ✅ product-catalog/code_error | DIAGNOSIS | 1.0 | 1.5 |
| O05 | ad/code_error | ✅ ad/- | ✅ ad/crash_or_unreachable | ✅ ad/crash_or_unreachable | DIAGNOSIS | 0.9 | 3.0 |
| O06 | ad/resource_exhaustion | ✅ ad/- | ❌ quote/latency | ✅ ad/resource_exhaustion | DIAGNOSIS | 1.0 | 9.5 |
| O07 | shipping/latency | ❌ checkout/- | ❌ checkout/latency | ✅ shipping/latency | DIAGNOSIS | 0.9 | 17.8 |
| O08 | recommendation/resource_exhaustion | ✅ recommendation/- | ❌ checkout/latency | ✅ recommendation/resource_exhaustion | DIAGNOSIS | 0.9 | 141.1 |

## Cost and reliability

- EvidenceTrail total tokens: 106,665 over 8 investigations. Per investigation: median 14,027 tokens (mean 13,333).
- Gemini calls per investigation: median 2 (range 1–4).
- Gemini retries (429/5xx with backoff): 0; hard failures: 3. Models used: ['gemini-3-flash-preview', 'gemini-3.1-flash-lite'].
- Free-tier Gemini latency varies a lot with demand; elapsed time includes retry back-off.
- Median EvidenceTrail time excluding provider back-off/overload waits: 6.5s

## Known limitations

- Injected faults are single-cause and cleaner than real incidents.
- Small scenario set (n per method is small); intervals are wide.
- The OpenTelemetry Demo (Apache-2.0) runs with only the local overrides in `otel/`; faults are its own flagd feature flags; load comes from its own load generator, far below production volume.
