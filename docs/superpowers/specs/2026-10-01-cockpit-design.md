# Temporal Cockpit: design

Date: 2026-10-01
Status: draft for review
Approved mockup: https://claude.ai/artifact/4LwAP9qFCszueWwWpN8vyJ (Layout A, version 15)

## 1. Purpose

A live demo app an instructor drives on stage to show Temporal's
Foundations concepts while they run. Every concept is shown three ways at
once:

1. **An app.** A small order-fulfillment storefront whose orders are real
   Temporal Workflows.
2. **The code that is running.** The source of the Workflow and Activities
   on screen, with the line being executed highlighted.
3. **A control panel.** Settings and actions that change behaviour without
   editing Temporal code: failure rates, durations, retry limits, Signals,
   Queries, killing the Worker, and stepping through execution one task at a
   time.

A button opens the selected Workflow in the Temporal UI.

**Audience.** The instructor operates it live; the room watches. Learners
don't use it hands-on.

**Extensibility.** An author adds a Temporal feature by dropping in one
self-contained folder. It shows up in the Teaching menu, the control panel and
the code pane without changes elsewhere.

### Success criteria

- Every v1 feature (§3) can be shown end to end against `temporal server
  start-dev`. The code on screen is the code executing, and the Temporal UI
  shows the same Workflow.
- Step mode can pause execution indefinitely without causing timeouts,
  retries or any other artefact that a real run wouldn't produce.
- Adding a feature takes one new folder and no edits to the app, the proxy,
  the Worker bootstrap or the UI.
- One command starts the whole demo on a laptop.

### House rules

- No customer names anywhere: code, UI, docs or commit messages.
- The UI never references a slide deck or deck sections.
- The demo is Python-only and never names other SDKs.

## 2. Experience (Cockpit layout)

As in the approved mockup:

- **Top right:** one **Temporal UI ↗** button. It opens the selected order's
  Workflow, or the Workflows list when no order is selected.
- **Left pane, orders:** Place order and Place large order buttons, then
  order cards. Each card shows a stepper (Reserve, Approval, Charge, Ship,
  Notify), its state, the attempt count, and a progress bar for the running
  step. A waiting order shows a prominent **Send approve Signal** strip. The
  order list scrolls on its own. **Event History** for the selected order is
  pinned at the bottom of the pane, with a tab for **Worker traffic** (§5.4).
- **Centre pane, code:**
  - **While following execution:** a header in plain words for the current
    step, then the Workflow excerpt and the Activity excerpt for that step.
    The executing lines are highlighted.
  - **Otherwise:** whole-file tabs, with the selected feature's lines
    highlighted.
  - **Both:** each control-panel value is shown as ghost text beside the line
    of code that reads it.
- **Right pane, the control panel**, collapsible to a thin rail that keeps
  the feature name, the run mode, the Worker status and a Next button
  visible. It contains, in order:
  - **Teaching:** the feature selector. That feature's steps are starred ★
    and linger for 1.5s in Auto mode.
  - **Execution:** Step / Auto / Slow motion · 5s, plus Next step. Choosing
    Step sets Activity duration to 1s; leaving Step restores the previous
    value unless it was changed.
  - **Worker:** status, Kill and Restart.
  - **Settings:** failure rate, Activity duration (0.3–10s), max attempts,
    approval threshold, and Shipping rejects address.
  - **Actions on orders:** approve Signal, which targets the waiting order,
    and Query `get_status()`.
- **Keyboard:** → or N advances in Step mode.

## 3. Scope

**v1 features:** Workflows, Activities, Workers, Retries & timeouts,
Signals, Queries, Saga compensation.

**Later, each as its own feature folder:** Child Workflows, Parallel
Activities, Continue-as-New, Heartbeats, Observability, Worker tuning. They
appear in the Teaching menu only once they exist.

**Non-goals:** multi-user or remote hosting, authentication, Temporal Cloud
in v1 (§13), learner exercises, and persisting orders across restarts beyond
what Temporal itself keeps.

## 4. Architecture

```
 Browser (Cockpit page)
     │  HTTP + Server-Sent Events
     ▼
 App server (FastAPI) ───── Temporal client ─────────────┐
     │  control channel (in-process)                     │
     ▼                                                    ▼
 Proxy (grpc.aio, :7234) ◀── Worker (child process) ── Temporal dev server (:7233, UI :8233)
     │                                                    ▲
     └──────────────── forwards all calls ───────────────┘
```

Four processes, three of them started by `uv run cockpit`:

| Process | What it does |
|---|---|
| App server | Serves the UI, starts Workflows, sends Signals and Queries, reads Event History, streams updates over SSE, owns run mode and settings, and supervises the Worker. |
| Proxy | gRPC pass-through between the Worker and Temporal. Holds the Worker's poll requests to pace execution and reports every call. Runs in the app server's event loop. |
| Worker | `worker.py` as a child process, connected to the proxy at `localhost:7234`. Kill sends SIGKILL; Restart spawns a new one. |
| Temporal | `temporal server start-dev`, started by the user. The app checks for it at startup and shows a clear error if it's missing. |

The app's own Temporal client connects **directly** to `:7233`, not through
the proxy. Starting Workflows, Signals, Queries and history reads must never
be paused.

## 5. The proxy

### 5.1 Pass-through

A `grpc.aio` server with a generic handler for `temporal.api.workflowservice.v1.WorkflowService`:

- It forwards every method as raw bytes over a channel to `:7233`, keeping
  metadata and deadlines.
- It decodes a message only where it needs to, using the protobuf classes that
  ship in `temporalio.api`:
  - poll requests, for the task queue name;
  - poll responses, for the task type, Workflow ID and Activity type;
  - respond calls, for the outcome.

Unknown methods pass through untouched, so SDK upgrades don't break it.

### 5.2 Lanes and what is held

There are two lanes:

- **workflow:** `PollWorkflowTaskQueue` on the normal *and* the sticky
  queue.
- **activity:** `PollActivityTaskQueue`.

The proxy holds the **poll request** before forwarding it, never the
response. While the poll is held, nothing has been handed to the Worker, so
no task timeout has started. A task waits in Temporal's queue, where
schedule-to-start time is unbounded by default.

Responses, `Respond*` calls and every other method are forwarded at once.

### 5.3 Run modes

- **Auto:** polls are forwarded immediately. The only extra time is the
  1.5s linger on the Teaching feature's steps, which the UI handles; the
  proxy doesn't pause anything in Auto.
- **Slow motion:** a held poll, on either lane, is forwarded no sooner than
  5s after the previous task was delivered on either lane. The UI shows a countdown.
- **Step:** polls are held until **Next**. On Next:
  1. The app works out which kind of task is waiting. It calls
     `DescribeWorkflowExecution` on running orders and checks for a pending
     Workflow task or a pending Activity in state `SCHEDULED`. It picks the
     oldest.
  2. It releases held polls on that lane, with a **short forward deadline
     (2s)**. One of them receives the task. Any poll that gets nothing
     returns an empty poll response, the SDK polls again, and the proxy
     holds the new poll. This stops a released poll from picking up a later
     task without a Next.
  3. If nothing is waiting, Next is disabled and the UI says why, for
     example "Waiting for a Signal".

  Switching from Step to Auto releases every held poll.

**Long-poll deadlines.** The SDK gives each poll a deadline of about 70s.
A held poll that reaches its deadline gets an empty response from the proxy,
and the SDK polls again. Nothing fails.

**One task, not one line.** A single Workflow task can run several lines,
for example finishing `reserve`, registering the undo, then scheduling
`charge`. Step releases one *task*. The individual steps inside that task
are shown from the Event History (§6).

### 5.4 Traffic feed

The proxy sends a compact event for every call: method, lane, held or
forwarded, task delivered (type, Workflow ID, Activity type), and outcome.
The app streams these over SSE. The **Worker traffic** tab shows them as a
running log: "Worker polls activity queue · held", "→ task:
charge_payment(order-1043) attempt 2", "Worker reports: failed
PaymentGatewayError". The Workers feature uses this tab to show that Workers
pull work and the server never pushes it.

### 5.5 Worker settings this requires

Shown on screen in `worker.py`:

- `disable_eager_activity_execution=True`. Without it, the SDK can start an
  Activity straight from the Workflow task's response with no poll, which
  would get around Step mode.
- Sticky queues stay enabled, at the default cache size. The proxy treats
  sticky polls as part of the workflow lane.

## 6. Code view: from execution to lines

**Sources.** A feature's code comes from `inspect.getsource` /
`inspect.getsourcelines` on the Workflow class and Activity functions it
registers, so what's shown is exactly what was imported and is running.
Line numbers are real file line numbers.

**Line maps** are built automatically at startup by parsing each Workflow's
source with `ast`:

- For every Activity the feature registers: the
  `workflow.execute_activity(<fn>, …)` call sites, and any other line that
  references `<fn>`, such as `compensations.append(release_inventory)`.
- For every `@workflow.signal`, `@workflow.query` and
  `workflow.wait_condition`: the decorated method and the waiting line.
- The Activity body range: the function's own source lines.

**Step builder.** The app turns real events into the steps the UI shows.
Each step names the file excerpts and the lines to highlight:

| Event | Step shown |
|---|---|
| `WorkflowExecutionStarted` | the `run` signature |
| `ActivityTaskScheduled(fn)` | the Workflow's call site for `fn` |
| proxy: activity task delivered (attempt n) | the `fn` body, "attempt n" |
| `ActivityTaskCompleted(fn)` | the next line in the Workflow that references `fn`, if any (registering an undo) |
| `ActivityTaskFailed` / a failed attempt seen by the proxy | the line in the failure's stack trace that is inside `fn`; else the body |
| waiting on `wait_condition` (Workflow status from Query, no pending tasks) | the `wait_condition` line |
| `WorkflowExecutionSignaled(name)` | the signal handler, plus the `wait_condition` line |
| `WorkflowExecutionCompleted` / `Failed` | the `return` / `raise` lines |

Retry attempts don't appear in Event History until the last one. The proxy
supplies them instead: each delivered Activity task carries its `attempt`
number, and each failed `RespondActivityTaskFailed` carries the failure.

**Overrides.** A feature may supply an explicit `beats` mapping when the
automatic map is ambiguous. v1 should need none.

## 7. Feature modules

```
cockpit/features/<id>/
  feature.py      FEATURE = Feature(...)
  workflows.py    the Workflow(s) shown on screen
  activities.py   the Activities shown on screen
```

```python
FEATURE = Feature(
    id="retries",
    title="Retries & timeouts",
    group="Basics",
    workflows=[OrderWorkflow],
    activities=[reserve_inventory, charge_payment, ...],
    knobs=["payment_failure_rate", "max_attempts", "activity_duration"],
    actions=["place_order"],
    hot_steps=["charge_payment"],     # starred and lingered on in Auto
    story="Turn the payment failure rate up...",
)
```

- **Discovery.** The registry imports `cockpit.features.*` at startup. The
  Worker registers the union of all features' Workflows and Activities on
  one task queue, `orders`. The UI gets the feature list and its knobs from
  `GET /api/features`.
- **Shared order code.** v1's seven features all teach through one
  `OrderWorkflow` and its Activities, which live in `features/orders/` and
  are referenced by the others. A later feature, such as Heartbeats, can
  bring its own Workflow.
- **Knobs** are declared once, in a central `knobs.py`, with id, label,
  range, default and scope (§8). Features refer to them by id. A new feature
  can declare its own knobs.
- **Actions** are named handlers the app exposes: `place_order`,
  `place_large_order`, `approve`, `query_status`, `kill_worker`,
  `restart_worker`. A feature can add its own actions as async functions
  that take the Temporal client.

## 8. Settings without code changes

Each knob has one of two scopes:

- **workflow-input:** `max_attempts`, `approval_threshold`. Captured when
  the order starts and passed into `OrderWorkflow.run(order, settings)` as a
  `DemoSettings` dataclass. They're deterministic and appear in the Workflow's
  input in the Temporal UI. A change applies to new orders.
- **runtime:** `payment_failure_rate`, `activity_duration`, `ship_fails`.
  Activities read them through a small `settings` module that asks the app
  (`GET /api/settings`, cached for 250ms). A change applies to the next
  Activity attempt, which is how the failure-rate slider affects an order
  that is already retrying.

`start_to_close_timeout` is 30s, so a 10s Activity duration never times out
by accident. The Retries feature's story mentions it.

## 9. App server API

| Route | Purpose |
|---|---|
| `GET /` | the Cockpit page (static HTML/CSS/JS ported from the mockup) |
| `GET /api/features` | features, knobs, actions and source excerpts with line maps |
| `GET/PUT /api/settings` | knob values |
| `PUT /api/mode` | `{"mode": "auto"\|"slow"\|"step"}` |
| `POST /api/next` | release the next task (Step mode) |
| `POST /api/actions/{name}` | run a feature action (place order, approve, query…) |
| `POST /api/worker/{kill\|restart}` | supervise the Worker |
| `GET /api/events` | SSE stream: orders, steps, history events, traffic, Worker status, hold countdown |

The browser holds no Temporal state. It renders what the SSE stream
reports.

## 10. Error handling

- **Dev server not running:** the app starts. The UI shows a full-width
  notice with `temporal server start-dev` and retries every 2s.
- **Worker crashes on its own:** it shows as stopped, the same as Kill. It
  doesn't restart automatically, because the instructor decides.
- **Proxy upstream errors:** passed through to the Worker unchanged. The
  SDK's own retry behaviour is part of what the demo shows.
- **A step can't be mapped to a line:** the header still shows the step, and
  the code pane shows the whole file without a highlight. It's logged once
  per mapping gap, so authors can fix it.
- **Step mode with nothing waiting:** Next is disabled, with the reason.

## 11. Testing

- **Workflows and Activities:** `pytest` with
  `WorkflowEnvironment.start_time_skipping()`. Cover the happy path, retries
  up to `max_attempts`, the approval Signal, the `get_status` Query, and the
  Saga unwinding in reverse order when shipping fails.
- **Proxy:** integration tests against `WorkflowEnvironment.start_local()`,
  the SDK-managed dev server. Cover:
  - pass-through in Auto;
  - a poll held for longer than the Activity's `start_to_close_timeout`
    produces **no** timeout or retry (the main correctness claim);
  - Next releases exactly one task;
  - Slow motion spacing;
  - eager execution is disabled.
- **Line maps:** unit tests on the `ast` mapper against the order feature,
  checking each step's expected lines.
- **App:** `httpx` tests for the routes, with the Temporal client faked.
- **Manual pass** before calling v1 done: run the instructor script for
  every v1 feature against `start-dev` in a browser, including Kill and
  Restart in the middle of an order, and Step through a Saga.

## 12. Repository layout

```
temporal-cockpit/
  pyproject.toml          Python 3.12, uv; temporalio, fastapi, uvicorn, grpcio
  README.md               run instructions + instructor script per feature
  cockpit/
    __main__.py           `uv run cockpit`: app + proxy + Worker supervisor
    app.py                FastAPI routes, SSE
    proxy.py              gRPC pass-through, lanes, modes
    worker.py             the Worker shown on screen
    supervisor.py         spawn / kill / restart the Worker process
    steps.py              history + proxy events -> steps
    linemap.py            ast-based line maps
    settings.py           runtime knob client used by Activities
    knobs.py              knob definitions
    registry.py           feature discovery
    features/
      orders/             OrderWorkflow + Activities (shared)
      workflows/ activities/ workers/ retries/ signals/ queries/ saga/
    static/               index.html, cockpit.css, cockpit.js
  tests/
  docs/superpowers/specs/
```

## 13. Decisions and their reasons

- **Proxy rather than a Worker interceptor.** An interceptor runs after the
  Worker has received the task, so pausing there uses up
  `start_to_close_timeout` and produces retries Temporal never needed. The
  proxy holds work before it is handed out, so no timeout starts. It also
  pauses Workflow tasks, needs no demo hooks in the code on screen, and
  supplies the Worker-traffic view.
- **Plain HTML/JS, no frontend build.** The mockup already works this way.
  It keeps the repo to a single toolchain and is easy for authors to edit.
- **Real Worker process.** Kill and Restart demonstrate durability for real.
  Simulating them would weaken the point.
- **Temporal Cloud deferred.** It needs mTLS or API-key pass-through in the
  proxy. That's straightforward but not needed for local demos.

## 14. Risks to check first (implementation spike)

1. Releasing a poll with a 2s forward deadline returns either a task or a
   clean empty response, with no error surfaced in the SDK's logs, on the
   current dev server.
2. Sticky-queue polls behave as expected when held. The fallback is
   `max_cached_workflows=0` on the Worker, shown on screen with a comment.
3. The Python SDK's Rust core accepts a plain-text gRPC endpoint on
   `localhost:7234` and the proxy's handling of metadata.
4. Retry attempts can be correlated to Workflow and Activity from poll
   responses alone (`workflow_execution`, `activity_type`, `attempt`).

If item 1 or 2 fails, Step mode falls back to holding only the activity
lane and showing Workflow-task steps from history. The plan should leave
room for that.
