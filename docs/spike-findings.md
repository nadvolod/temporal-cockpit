# Spike findings: holding polls against a real server

Spec §14 lists four risks to check before anything is built on the proxy and the
gate. Covered by `tests/test_spike_hold.py`, run against the local dev server that
the tests start themselves.

Versions:

- `temporal --version`: `temporal version 1.7.2 (Server 1.31.1, UI 2.49.1)`
- `uv pip show temporalio`: `Version: 1.34.0`

## Settings chosen

| Setting | Value | Why |
| --- | --- | --- |
| `Gate.release_deadline` | `3.0` (`2.0` before, `5.0` during the spike) | The server rejects a poll deadline of 2s or less (risk 1). See Follow-up (Task 5b). |
| `max_cached_workflows` | SDK default (unchanged) | Sticky polls hold and release cleanly (risk 2). |
| `Gate.hold_kinds` | `("wf", "wf-sticky", "act")` (unchanged) | Both lanes can be held; the Activity-only fallback is not needed. |

## 1. A released poll returns a task or a clean empty response

Tests: `test_release_with_nothing_waiting_returns_clean_empty`,
`test_held_longer_than_start_to_close_causes_no_timeout`,
`test_one_release_delivers_exactly_one_activity`.

**FAIL at 2.0s, PASS at 5.0s.**

With `release_deadline=2.0` all five tests passed on the first run, but repeat runs
failed about one in two, each time a different test. The server log shows why:

```
level=ERROR msg="Context timeout is too short for long poll API." service=frontend
  wf-handler-name=PollActivityTaskQueue error="Context timeout is too short."
  wf-poll-context-timeout=1.999897375s
```

The frontend refuses any long poll whose deadline is 2s or less with
`FAILED_PRECONDITION` (code 9). A direct probe confirmed the boundary:

| Poll deadline | Result |
| --- | --- |
| 1.0s, 1.9s, 2.0s | `RPCError 9 Context timeout is too short.`, at once |
| 2.5s | clean empty response after 1.5s |
| 5.0s | clean empty response after 4.0s |

A 2.0s deadline from the proxy arrives at the server as a few milliseconds either
side of 2s, so it passes or fails by chance. When it fails, the proxy passes the error
back to the Worker, the released poll delivers nothing, and the Next is lost.

The server also returns an empty response about 1s before the deadline. At 5.0s an
empty release therefore takes about 4s.

With `release_deadline=5.0`, eight consecutive runs of the spike passed with no
"too short" errors. Every run still logs this server warning for each paced poll; it
is informational and the poll succeeds:

```
level=WARN msg="Context timeout is lower than critical value for long poll API."
  service=frontend wf-handler-name=PollWorkflowTaskQueue wf-poll-context-timeout=4.99...s
```

One run also logged a single server-side `level=ERROR msg="unable to add metrics
baggage to gRPC trailer" error="... SendHeader called multiple times"` during a test
teardown. No test failed. It matches a poll being cancelled while the proxy shut down.

**Holding causes no timeout.** `test_held_longer_than_start_to_close_causes_no_timeout`
holds the Activity poll for 4s, twice the Activity's 2s `start_to_close_timeout`.
The Workflow completes, history has no `ACTIVITY_TASK_TIMED_OUT`, and every Activity
task arrives on attempt 1. This is the main correctness claim, and it holds.

## 2. Sticky-queue polls behave when held

Test: `test_sticky_workflow_tasks_are_held_and_released`. **PASS.**

The Worker polls the sticky queue from start-up. After the first Workflow task, later
Workflow tasks arrive as `sticky=True` tasks and are held and released like the rest.
`max_cached_workflows=0` is not needed, so `tests/helpers.py` and the Worker are unchanged.

## 3. Plain-text endpoint and metadata through the proxy

Covered by every test in the file: the Worker's client connects to
`127.0.0.1:<proxy port>` with no TLS, and the proxy forwards all calls with their
metadata. **PASS.**

## 4. Correlating retries from poll responses alone

The spike tests never retry an Activity, so they do not prove this. The evidence is
`tests/test_proxy.py::test_retry_attempts_and_failures_are_visible`. With every
payment failing, the `task` events for `charge_payment` carry attempts `[1, 2, 3]`,
read from the poll responses. The three `reported` events with outcome `failed`, joined to those tasks by
task token from the respond calls, carry the failure message (`gateway timeout`), the
stack trace and the non-retryable flag. **PASS.**

## Other findings

**A mode switch does not recall polls already at the server.** A poll forwarded in
auto mode waits at the server for up to the Worker's long-poll deadline (about 60s).
Switching to Step or Slow motion does not hold it, so the next tasks go straight
through. In a probe, switching to Step and then starting a Workflow let the first
Workflow task and first Activity run with no Next. The `rig` fixture therefore sets
the mode before the Worker starts polling. The proxy cannot recall a poll that is
already forwarded, so the control panel must deal with this before a live demo. One
option is restarting the Worker on entering Step mode. That is not decided here.
Resolved by `Proxy.recall()`; see Follow-up (Task 5b).

**Slow motion wastes a slot on a poll with nothing to do.** Slow motion admits one poll
of any kind at a time. When that poll's queue has no task, for example a non-sticky
Workflow poll once the Workflow is on its sticky queue, it holds the only slot until
the server returns empty, about 4s at the 5s deadline (about 2s at 3s, the value now
used). `test_slow_mode_spaces_task_delivery`
took between 12s and 68s for five tasks at a 1s interval. The gaps between tasks were
always at least 1s, so the test passes, but on screen the pace is uneven.

## Test harness changes

Neither change weakens an assertion.

- The test-only imports (`cockpit.gate`, `cockpit.proxy`, `tests.helpers`) are wrapped
  in `workflow.unsafe.imports_passed_through()`. `TwoSteps` is defined in the test
  module, so the Workflow sandbox re-imports the module. Without this,
  `tests.helpers` imports `cockpit.settings` and then `httpx`, and the sandbox raises
  `RestrictedWorkflowAccessError: Cannot access urllib.request.Request.__mro_entries__`.
- The `rig` fixture takes a `mode` fixture (default `"auto"`). Each test sets it with
  `@pytest.mark.parametrize("mode", [...])`, and the fixture applies it before the
  Worker starts. In Step mode the fixture then waits for held Workflow and Activity
  polls. Without this, the Worker's first polls went upstream in auto mode and escaped
  the gate (see above). Also, `release()` only gives a Next to a poll that is already
  held, so a release made before the first poll arrived did nothing.

## Follow-up (Task 5b)

**`Gate.release_deadline` is 3.0.** 2.0s sits on the server's limit and passes or
fails by chance. 2.5s worked in the probes. 5.0s wastes about 4s of Slow motion's
single slot on every empty release. 3.0 keeps a margin above the limit, and an empty
release now takes about 2s.

**`Proxy.recall()` closes the gap from Auto to Step or Slow motion.** It cancels every
ungated poll that the proxy has forwarded for our task queue and that is still waiting
upstream, on all three kinds (Workflow, sticky Workflow, Activity). Each recalled poll
gets an empty response, the Worker polls again, and the Gate holds the new poll under
the new mode. Each one emits a `recalled` Traffic event and no `task` event. Gated
polls are not recalled; they already use the short deadline. The control panel calls
`recall()` when the mode changes from auto to slow or step.

A poll whose response has already arrived is never cancelled, so a task the proxy
has received still reaches the Worker. One narrow window remains: a task the server
sends at the same moment as the cancel, before the proxy has read it, is lost. The
server recovers it by timeout, after 10s for a Workflow task or 30s for an Activity
(attempt 2). Any cancel of a long poll has this window, and it needs a task to be
dispatched in the same instant as the mode switch.

`tests/test_proxy.py::test_recall_stops_auto_polls_from_taking_tasks` covers this.
With the recall removed, nine tasks ran in Step mode with no Next.
