# VeriCall 5-Minute Technical Demonstration Script

1. **Architecture & Boundary (0:00 – 0:45)**
   - Explain VeriCall's core principle: *deterministic safety guarantees are never overridden by probabilistic AI*.
   - Clarify **observe mode** (audits event traces, reports *detected* violations) vs **opt-in pre-action gate mode** (`/api/v1/gate/evaluate` returning `allow`/`deny`/`require_review`).

2. **One-Command Demo & Overview Dashboard (0:45 – 1:30)**
   - Show `make run` output (containers healthy, seeded demo calls verified, smoke benchmark results, dashboard URL `http://localhost:5173`).
   - Open `Overview` (`SCR-01`): point out real KPIs, violation rate denominator, time-series chart, and worker heartbeats.

3. **Unauthenticated Sensitive Action Finding (1:30 – 2:30)**
   - Navigate to `Findings` (`SCR-05`), filter by `AUTH-001`, open a Critical/High finding (`SCR-06`).
   - Show the exact linked `authentication_result (failed)` and `tool_call_requested` trigger event, policy version hash, and record a `CONFIRMED` disposition with a note; show it appended in `Audit & Health` (`SCR-10`).

4. **Out-of-Order Gap & `INCONCLUSIVE` Safety Guarantee (2:30 – 3:30)**
   - Open an `INCOMPLETE` call from `Calls` (`SCR-03` → `SCR-04`).
   - Point out the Sequence Anomaly banner (`missing sequence`) and show why `AUTH-001` is marked **`INCONCLUSIVE`**, never `PASS`.
   - Click **Replay Trace** against a policy version to demonstrate `VerificationRun` revision lineage (`v1` → `v2`) with preserved history.

5. **Adversarial Lab, Benchmarks & LLM Degraded Mode (3:30 – 5:00)**
   - Open `Adversarial Lab` (`SCR-08`), run the seeded suite, show `0` missed violations, `0` false positives, and prompt-injection resilience.
   - Open `Benchmarks` (`SCR-09`) to show actual measured throughput, P50/P95/P99 latency, and the `volume_100k` daily capacity profile.
   - Point to top bar (`AI Semantic Evaluator: DISABLED`): deterministic verification continues uninterrupted without LLM connectivity.
