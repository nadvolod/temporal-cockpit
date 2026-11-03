# Nexus feature: design

Date: 2026-10-08
Status: approved; spike done (§8)
Builds on: `docs/superpowers/specs/2026-10-01-cockpit-design.md`

## 1. Purpose

A Cockpit lesson on **Nexus as a cross-team call**. The orders team's
Workflow ships an order by calling a service that the **shipping team** owns
in another Namespace. The call goes through a Nexus Endpoint. The orders
team never registers the shipping team's Workflows or Activities, and never
talks to its Namespace directly.

### Success criteria

- The instructor can place a Nexus order and show the whole trip across the
  boundary in Auto, Slow motion and Step. In Step, each hop is one Next,
  including the tasks inside the shipping team's Workflow.
- The page makes both Namespaces and the Endpoint between them visible. Both
  Workflows open in the Temporal UI in their own Namespace.
- The instructor can kill and restart the shipping team's Worker on its own,
  mid-shipment. The order stays Running and finishes once the shipping
  Worker is back.
- The seven existing features look and behave exactly as before. All
  existing tests pass unchanged.
- `uv run cockpit` against a plain `temporal server start-dev`, and the
  Docker image, both work with no extra setup steps.

### Out of scope

- Failure across the boundary (Saga compensation for a failed Nexus
  Operation, or "Shipping rejects address").
- An approval wait in the Nexus order Workflow.
- Sync Nexus Operations.

### House rules

As in the main design. No customer names, no slide-deck references, Python
only, and no other SDKs named.

## 2. Topology

| | orders team (existing) | shipping team (new) |
|---|---|---|
| Namespace | `default` | `shipping` |
| Task queue | `orders` | `shipping` |
| Worker | existing child process | new child process |

A Nexus Endpoint named `shipping` targets Namespace `shipping`, task queue
`shipping`.

At startup the Cockpit makes sure the Namespace and the Endpoint exist, and
treats "already exists" as success. `Controller.connect_loop` calls
`ensure(client)` before it starts any Worker.

## 3. The code on stage

New folder `cockpit/features/nexus/`:

| File | Owner | Contents |
|---|---|---|
| `service.py` | both teams | The contract: `@nexusrpc.service class ShippingService` with one Operation, `ship: nexusrpc.Operation[Order, str]` |
| `shipping.py` | shipping | `ShipmentWorkflow` (Activities `create_label`, then `schedule_pickup`), the two Activities, and `ShippingServiceHandler`, whose `ship` is a `@workflow_run_operation` starting `ShipmentWorkflow` with id `ship-<order-id>` |
| `workflows.py` | orders | `NexusOrderWorkflow`: reserve → charge → ship through Nexus → notify |
| `worker.py` | shipping | The shipping Worker: connects through the proxy with `namespace="shipping"`, task queue `shipping`, and registers the Workflow, the Activities and `nexus_service_handlers=[ShippingServiceHandler()]` |
| `setup.py` | Cockpit | `ensure(client)`: registers the Namespace, treating `ALREADY_EXISTS` as success. It creates the Endpoint only if `list_nexus_endpoints(name="shipping")` doesn't return it, because a duplicate create logs an ERROR on the server |
| `feature.py` | Cockpit | `FEATURE` (id `nexus`, title "Nexus", order 80, action `place_nexus_order`) |

The ship step in `NexusOrderWorkflow` is:

```python
shipping = workflow.create_nexus_client(service=ShippingService, endpoint="shipping")
tracking = await shipping.execute_operation(ShippingService.ship, order)
```

- `NexusOrderWorkflow` reuses `reserve_inventory`, `charge_payment` and
  `send_confirmation` from `cockpit/features/orders/activities.py`. Its
  retry policy and timeouts are the same as `OrderWorkflow`'s.
- It has no approval wait and no compensation, so the stage code is about
  one idea.
- The orders Worker registers `NexusOrderWorkflow` through feature discovery,
  as today.
- **Code pane tabs** for this feature: `workflows.py`, `service.py` and
  `shipping.py`.
- **Order card stepper:** Reserve · Charge · Ship · Notify. Ship opens into
  the sub-steps Label and Pickup, which carry a "shipping" badge.

## 4. Step and Slow motion across the boundary

### 4.1 One trip

Each line is one Next in Step mode, except line 9. The spike (§8) confirmed
this sequence against the dev server. Lines 3 and 4 are scheduled at about the
same moment and may come in either order. `next_lane` delivers the older one
first.

1. orders Workflow task: reserve and charge already done, emits `ScheduleNexusOperation`
2. **Nexus task**: the shipping Worker's handler runs `ship` and starts `ShipmentWorkflow`
3. orders Workflow task: the Operation started
4. shipping Workflow task: emits `create_label`
5. shipping Activity task: `create_label`
6. shipping Workflow task: emits `schedule_pickup`
7. shipping Activity task: `schedule_pickup`
8. shipping Workflow task: completes
9. *(the server delivers the completion callback. It is not a Worker poll, so it is not gated)*
10. orders Workflow task: the Operation completed, emits `send_confirmation`
11. … as today

### 4.2 Proxy (`cockpit/proxy.py`)

- `Proxy` takes a map of gated queues instead of a single queue name:
  `{("default", "orders"): "", ("shipping", "shipping"): "shipping:"}`.
  `_kind()` reads the poll request's `namespace` as well as its task queue.
- The orders queue keeps today's kinds (`wf`, `wf-sticky`, `act`). The
  shipping queue adds `shipping:wf`, `shipping:wf-sticky`, `shipping:act` and `shipping:nexus`.
- New: `POLL_NEXUS = SERVICE + "PollNexusTaskQueue"`. A poll on the shipping
  queue has kind `shipping:nexus`.
  - Its response gives the task token, the Operation
    (`request.start_operation.service` / `.operation`) and the calling order.
    The order's id comes from parsing the Workflow id out of
    `request.start_operation.links[0].url`
    (`temporal:///namespaces/default/workflows/<order-id>/...`).
  - The proxy remembers each handed-out Nexus task until the Worker responds,
    as it already does for Workflow and Activity tasks. `outstanding_nexus()`
    returns the order ids whose Nexus task the shipping Worker holds now.
  - When the shipping Worker dies, the proxy moves those to
    `abandoned_nexus()` (order id → time). An entry clears when that order's
    Nexus task is handed out again or its Operation completes.
  - `RespondNexusTaskCompleted` and `RespondNexusTaskFailed` are parsed into
    `reported` Traffic.
- `Traffic` gains a `team` field (`orders` or `shipping`).

### 4.3 Gate (`cockpit/gate.py`)

- `KINDS`, `LANES` and `LANE_OF` become constructor data, with today's values
  as the default. The Cockpit passes five lanes:

  | Lane | Kinds |
  |---|---|
  | `workflow` | `wf`, `wf-sticky` |
  | `activity` | `act` |
  | `shipping:nexus` | `shipping:nexus` |
  | `shipping:workflow` | `shipping:wf`, `shipping:wf-sticky` |
  | `shipping:activity` | `shipping:act` |

- Slow motion already allows only one lane in flight across all lanes, so
  that rule is unchanged.

### 4.4 Which lane is next (`cockpit/control.py: next_lane`)

- `next_lane` also describes running `ShipmentWorkflow`s. It finds them with
  a Visibility query on `TaskQueue="shipping"` in Namespace `shipping`, plus
  the `ship-<id>` of every active Nexus order the tracker knows. It uses a
  second client on the same connection: `Client(client.service_client,
  namespace="shipping")`.
- An order's `pending_nexus_operations` map as follows:

  | State | Result |
  |---|---|
  | SCHEDULED | a candidate on the `shipping:nexus` lane (the team whose Endpoint it names), at its scheduled time |
  | STARTED | reason "Waiting for the shipping team." |
  | BACKING_OFF | reason "Nexus is retrying the call." |

- A SCHEDULED Operation looks the same (attempt 0, no failure) whether it is
  waiting for a poll or already held by the handler (spike risk 4). So before
  it counts as a candidate, `next_lane` checks the proxy:
  - the order is in `outstanding_nexus()` → reason "The shipping team's
    handler is running."
  - the order is in `abandoned_nexus()` → reason "The shipping Worker stopped
    while holding the Nexus task. Temporal hands it out again after its
    request timeout (about 10s)."
- A shipment's pending Workflow task and Activities become candidates on
  `shipping:workflow` and `shipping:activity`, by the same rules as orders.
- The oldest scheduled candidate across both Namespaces wins.
- New reasons:
  - "The shipping team's Worker is running a task."
  - "Waiting for the shipping team's Worker." (shown when a shipping
    candidate exists but no shipping Worker is running)

### 4.5 Killing the shipping Worker

- `Controller.on_worker` receives which team's Worker changed.
- For the shipping team, `_reset_sticky` resets running `ShipmentWorkflow`s in
  Namespace `shipping`.
- Held polls end with the process, as today.
- If the Worker dies while it holds a Nexus task, the server hands the task out
  again only after the Nexus request timeout (about 10s on the dev server). The
  order therefore resumes up to about 10s after the restart, and the page shows
  the abandoned-task reason meanwhile.
- The order stays Running and shows "Waiting for the shipping team's Worker".

## 5. Feature hooks

These pay down part of the "Extensibility" follow-up (`docs/follow-ups.md`),
as far as this feature needs. Every new field is optional, and its default
reproduces today's behaviour.

- **`cockpit/registry.py`:** `Feature` gains these fields.

  | Field | Meaning | Default |
  |---|---|---|
  | `files` | code-pane tabs: display name → module | `FILES` |
  | `workflow` | the Workflow class its place action starts | `OrderWorkflow` |
  | `stepper` | the order card rows | `STEPPER` |
  | `team` | `Team(id, namespace, task_queue, worker_module, label)` | `None` |

- **`cockpit/catalog.py`:** builds one `FileMap` per module rather than per
  display name. Each feature's payload carries its own file tabs and its
  stepper, so two features can each show a `workflows.py`.
- **`cockpit/control.py: action`:**
  - `place_nexus_order` starts the Workflow the registry names for it.
  - `approve` and `query_status` keep using `OrderWorkflow`.
  - `Tracker.place` takes the Workflow to start.
- **`cockpit/supervisor.py`:** takes the Worker module as a parameter.
  `__main__` builds one `Supervisor` per team (`orders` plus each feature
  `team`) and gives them all the same proxy.

## 6. Tracker, steps and code view

- **`cockpit/linemap.py`:** learns `execute_operation(...)` calls, keyed by
  Operation name, the same way it learns `execute_activity` calls.
- **`cockpit/tracker.py`:**
  - Order history: `NexusOperationScheduled`, `Started`, `Completed`,
    `Failed`, `TimedOut` and `Canceled` become new `Ev` kinds, with history
    text (e.g. `NexusOperationScheduled  shipping/ShippingService.ship`).
  - On `NexusOperationStarted` it also follows `ship-<order>`'s history in
    Namespace `shipping`. Those Activity events drive the Label and Pickup
    sub-steps and their own History tab.
  - A Nexus Traffic `task` becomes the step "the shipping Worker's handler
    runs `ship` and starts ShipmentWorkflow".
- **`cockpit/steps.py`:** `StepBuilder` holds file maps per Workflow type and
  picks them from the order's Workflow, so `OrderWorkflow` steps are
  unchanged. The new steps highlight:
  - the `execute_operation` line in `workflows.py` when the Operation is
    scheduled, started or completed;
  - the `ship` handler in `shipping.py` when the Nexus task runs;
  - `ShipmentWorkflow`'s Activity calls and the Activity bodies in
    `shipping.py`. These excerpts are labelled "ShipmentWorkflow · shipping
    Namespace".

## 7. App and page

- **API:**
  - `POST /api/worker/{kill|restart}?team=shipping`. Without `team` the
    endpoint acts on the orders Worker, as today. The loopback-only write
    rule applies unchanged.
  - The snapshot adds `workers: {orders: bool, shipping: bool}` and keeps
    `worker_running`.
  - Each order carries `workflow`, `namespace` and, for Nexus orders, a
    `shipment` with its own id, sub-steps and history.
- **Page** (`cockpit/static/cockpit.js`, `cockpit.css`):
  - **Boundary strip** on the Nexus feature: `orders · default ⟶ Endpoint
    shipping ⟶ shipping · shipping`, with the side that has the current step
    lit.
  - **Order card:** Ship with its Label and Pickup sub-steps and the
    "shipping" badge.
  - **History:** *Order* and *Shipment* tabs. Each opens the Temporal UI in
    its own Namespace.
  - **Traffic rows:** carry a team tag.
  - **Workers:** on the Nexus feature, kill and restart controls for both the
    orders Worker and the shipping Worker.

## 8. Risks checked (spike)

All four passed against `WorkflowEnvironment.start_local` with no extra
dev-server flags. Details are in `docs/spike-findings.md` (Nexus section).

| Risk | Result | Design change |
|---|---|---|
| 1. Callbacks on the dev server | Delivered with no flags; both setup calls are idempotent | `ensure()` lists Endpoints before creating one |
| 2. Trip sequence | Confirmed; `NexusOperationStarted` schedules an orders WF task | §4.1 lines 3 and 4 may swap |
| 3. Holding Nexus polls | Same 3s deadline floor as other polls | none |
| 4. Kill mid-task | Order stays Running; it completes about 10s after the restart | Proxy tracks outstanding and abandoned Nexus tasks (§4.2, §4.4) |

## 9. Testing

pytest against a real local server, one test file per module, as today.

| Test file | Covers |
|---|---|
| `test_nexus.py` | `ensure()` is idempotent; `NexusOrderWorkflow` completes end to end with both Workers in process; shipment id is `ship-<order>` |
| `test_proxy.py` | namespace-qualified kinds, the `shipping:nexus` kind, Nexus Traffic for task and response, order id from the link, outstanding and abandoned Nexus tasks |
| `test_gate.py` | configurable lanes; Slow motion keeps one lane in flight across five lanes |
| `test_control.py` | through the proxy in Step mode, repeated Next walks one Nexus order through exactly the §4.1 lane sequence; a killed shipping Worker gives the right reason |
| `test_linemap.py`, `test_steps.py` | `execute_operation` mapping, Nexus events to steps, shipment sub-steps |
| `test_registry.py`, `test_app.py`, `test_supervisor.py` | the defaults leave the existing features unchanged; `?team=`; the loopback rule |

All existing tests pass unchanged.

**Manual stage pass**, with `uv run cockpit` plus `temporal server start-dev`,
and again in Docker:

- Run a Nexus order in Auto, Slow motion and Step.
- Kill the shipping Worker mid-shipment, then restart it.
- Open both Workflows in the Temporal UI.
- Spot-check the seven existing features.

## 10. Decisions and their reasons

- **Cross-Namespace, not same-Namespace.** The lesson is team isolation. A
  second Namespace and an Endpoint are what make the boundary real.
- **Shipping goes behind the boundary.** It is naturally long-running, which
  shows an async Operation backed by a Workflow. It also doesn't touch the
  retries or Saga lessons.
- **A separate `NexusOrderWorkflow`.** Every other lesson's code pane stays
  exactly as it is.
- **Core hooks rather than "teams everywhere".** The hooks give the feature
  its own files, Workflow, stepper and Worker, and make the proxy and Gate
  gate a list of queues. This reaches the goal without reworking tested code
  for a single feature.
- **Step through ShipmentWorkflow's own tasks.** The stage moment is watching
  execution cross into the other team's Namespace and back.
- **The Cockpit creates the Namespace and Endpoint.** One command still
  starts the whole demo, as the main design's success criteria require.
