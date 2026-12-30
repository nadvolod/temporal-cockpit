# Follow-ups after v1

Open items recorded during the v1 build (reviewed, not blocking). Grouped by area.

## Stage experience
- Slow motion with several orders: proxy.forward calls gate.finished before handling the poll response, so a narrow window can admit an extra Workflow poll. Fix: handle the response (sibling cancel + delivered) before finished.
- Auto burst pace on Workflows/Activities/Workers features (~0.4s per step) needs a projector check.
- Order cards stay "running" after an in-memory dev server restart; history streams aren't resumed after an outage.
- Layout: empty space under the code pane; the stepper wraps Notify at 1600px; stale Query output stays on screen.
- Two harmless gRPC fork notices print when the Worker starts.

## Extensibility
- Approve and Query actions still assume OrderWorkflow's handler names; next_lane's "Waiting for a Signal" reason is still the orders-only fallback.

## Robustness
- (T1) [project.scripts] tempo entry point dangling until Task 11 (plan-mandated, resolves itself)
- (T1) shutil.which("temporal") None silently falls back to SDK download
- (T2) settings.follow catches only httpx.HTTPError; JSON/AttributeError would kill the follower silently
- (T2) knobs.validate accepts NaN and truthy strings for bools
- (T2) settings.update doesn't validate values (relies on API validate)
- (T2) run() param `settings` shadows module name tempo.settings (readability)
- (T2) a failing compensation masks the original error
- (T4) no `method` field / no events for non-poll calls (spec §5.4 "every call")
- (T4) `released` inferred from >50ms admit timing
- (T4) proxied test Client never closed
- (T3) gate tests depend on wall-clock timing; injectable clock unused
- (T4) RespondQueryTaskCompleted not handled (bounded by eviction)
- (T6) whitespace-anchored line_of in tests is fragile; membership asserts on returns/raises
- (T6) FileMap.functions keyed by bare name (collisions overwrite); variable-arg execute_activity (undo) not in calls — StepBuilder uses handler range
- (T7) _resolve silently returns [] for unknown highlight items (no warning)
- (T7) ghosts map line->single knob (collision overwrite)
- (T7) tests don't cover wait/handler highlight kinds or file_order/knobs payload keys
- (T8) max_attempts 0/missing treated as last attempt; compensation attempt_failed compares to order max_attempts
- (T8) unguarded lookups (run_head None, functions[a] in compensation scheduled, h[0]+2); dead COMPENSATES.get in attempt
- (T8) test gaps — non_retryable path, wf_completed, started, compensation completed→None, wf_failed uncompensated
- (T5) test_one_release_delivers_exactly_one_activity lacks a precondition that 2 Activities are scheduled
- (T5) slow-motion spike test runtime variance 12–68s (3.0s deadline should shrink it)
- (T9) lifecycle test doesn't prove Worker polls (covered by Task 10 integration + manual pass)
- (T9) no shutdown hook for orphaned Worker (Task 11 __main__ kills it in finally)
- (T10) waiting heuristic tied to OrderWorkflow (comment only); step-mode connect_loop publishes every 0.5s even if unchanged; _scheduled not evicted; unused import re; history_text signature vs brief interface line
- (T11) RPCError from actions surfaces as bare 500; no port pre-check
- (T10) no test for Worker start failure inside connect_loop; CANCELLED query mapped to "No Worker answered"
- (T11) proxy not stopped if create_app/_Server raises; signal mid-spawn could orphan a Worker; SSE leak fix has no regression test
- (T13) _reset_sticky fire-and-forget catches only RPCError; health check no hysteresis; health test cleanup; history streams not resumed after outage; linger cap may drop starred step
- A 30-minute sticky timeout means Workflows left on a dead sticky queue by an earlier unclean run can wait up to 30 minutes.

## Nexus lesson
- Team setup (Namespace and Endpoint) runs once, so it isn't re-run if the dev server restarts mid-session.
- The orders and team sticky resets share one `_sticky_reset` slot, so one can replace the other.
- An empty `?team=` acts on the orders Worker.
- Nexus tasks that aren't StartOperation are attributed to the empty order id "".
- Remote-tracking startup race can skip the "running" sub-step in Auto.
- The supervisor module test is POSIX-only (it uses `ps`).

## Nexus access lesson
- Not yet run against a real Cloud Account: confirm what the unauthorized failure looks like in the caller's Event History, how long an allowlist change takes to apply after its async operation completes, and that the env-config profiles work with the Workers. Record it in `docs/spike-findings.md`.
- Step and Slow motion on Cloud would need Tempo's proxy to carry TLS and an API key upstream (ADR 0003).
- The Endpoint card's Project comes from `Endpoint.project_id`, which this SDK's Cloud Ops API version doesn't have yet; it says so until the SDK does.
- The Cloud Workers start on the first switch and keep running until Tempo stops.
