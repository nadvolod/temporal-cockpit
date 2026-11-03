# Temporal Cockpit

A live demo for teaching Temporal. One screen shows an order storefront whose orders
are real Workflows, the code that is executing, and a control panel that changes
behaviour without touching Temporal code.

## Run it

    brew install temporal          # once
    temporal server start-dev      # terminal 1
    uv run cockpit                 # terminal 2, then open http://127.0.0.1:8000

The Worker runs as a child process and talks to Temporal through a small proxy on
port 7234. The proxy is how Step and Slow motion pause execution without starting any
timeout.

## Run with Docker

One container runs both the Temporal dev server and the Cockpit; nothing else to install.

    docker build -t temporal-cockpit .
    docker run --rm -it -p 8000:8000 -p 8233:8233 temporal-cockpit

Open http://localhost:8000 from this machine. Other machines on the network can load the
page and watch it, but it refuses their writes, so only this machine can control it.
The Temporal UI is at http://localhost:8233. Press Ctrl+C
(or `docker stop` the container) to quit. Another host port works too, e.g.
`-p 9000:8000` and http://localhost:9000; the "Temporal UI" link assumes 8233.

State lives in memory: every `docker run` starts with an empty Temporal and no orders.

## Instructor script

| Teaching | Do this | Point at |
|---|---|---|
| Workflows | Place order | The code pane following `run` step by step |
| Activities | Place order, Slow motion | Each Activity body as it runs |
| Workers | Place order, Kill Worker mid-step, Restart | The order resumes; Worker traffic shows polls |
| Retries & timeouts | Failure rate 80%, Place order | Attempt counts, the raising line, backoff |
| Signals | Place large order, Send approve Signal | `wait_condition` and the Signal handler |
| Queries | Place order, Query get_status() | Answer comes from the Worker; nothing added to history |
| Saga | Shipping rejects address on, Place order | Refund then release, in reverse |

Step mode: choose Step, then press Next (or → / N) to hand the Worker one task at a time.

## Add a feature

A feature that teaches through the shared `OrderWorkflow` is one folder. Create
`cockpit/features/<id>/` with an empty `__init__.py` and a `feature.py` defining
`FEATURE = Feature(...)`. It appears in the Teaching menu, its knobs in the control
panel and its code in the code pane.

A feature with its own Workflow is not one folder yet. It also needs its files added
to `FILES` in `cockpit/registry.py`, the step builder (`cockpit/steps.py`) taught its
steps, and the controller's actions (`cockpit/control.py`) extended to start and drive
it. Making this one folder too is a planned follow-up.

## Tests

    uv run pytest
