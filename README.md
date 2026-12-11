# Tempo

A live demo for teaching Temporal. One screen shows an order storefront whose orders
are real Workflows, the code that is executing, and a control panel that changes
behaviour without touching Temporal code.

## Run it

    brew install temporal          # once
    temporal server start-dev      # terminal 1
    uv run tempo                 # terminal 2, then open http://127.0.0.1:8000

The Worker runs as a child process and talks to Temporal through a small proxy on
port 7234. The proxy is how Step and Slow motion pause execution without starting any
timeout.

## Run with Docker

One container runs both the Temporal dev server and Tempo; nothing else to install.

    docker build -t tempo .
    docker run --rm -it -p 8000:8000 -p 8233:8233 tempo

Open http://localhost:8000 from this machine. Other machines on the network can load the
page and watch it, but it refuses their writes, so only this machine can control it.
The Temporal UI is at http://localhost:8233. Press Ctrl+C
(or `docker stop` the container) to quit. Another host port works too, e.g.
`-p 9000:8000` and http://localhost:9000; the "Temporal UI" link assumes 8233.

State lives in memory: every `docker run` starts with an empty Temporal and no orders.

## Industries

The Industry picker at the top of the control panel tells every Lesson in another business. The Temporal
concept stays the same; the Workflows, code and wording change. `?industry=finance` in
the link opens the page in that Industry.

| Industry | One run | Approval Signal | Update | Saga undoes | Resumable fix | Nexus partner team |
|---|---|---|---|---|---|---|
| Ecommerce (default) | Order: reserve, charge, ship, notify | Manager approval | `apply_coupon` | Refund, release inventory | Address without a ZIP | shipping |
| Finance | Transfer: hold, debit, credit, receipt | Compliance review | `change_amount` | Reverse debit, release hold | Payee account number that doesn't exist | clearing |
| Travel | Booking: flight, charge, hotel, itinerary | Manager approval | `add_loyalty_number` | Refund card, release flight | Passport number a digit short | airline |

Switching takes the runs off the board; their Workflows still finish in Temporal. One
Worker runs every Industry. Only the shown Industry's partner Worker runs.

## SDKs

The SDK picker, next to Industry, shows the code in Python (the default) or Java. Each
browser picks its own, so the projector can show Python while someone on a laptop
follows along in Java. `?sdk=java` in the link opens the page in that SDK. Switching
only changes what's shown: the runs stay on the board and the highlight moves to the
same step in the new code. A Python Worker runs every SDK; why:
`docs/adr/0002-sdks-are-shown-not-run.md`.

## Instructor script

The script below uses Ecommerce's names; the other Industries' buttons say the same in their words.


| Teaching | Do this | Point at |
|---|---|---|
| Workflows | Place order | The code pane following `run` step by step |
| Activities | Place order, Slow motion | Each Activity body as it runs |
| Workers | Place order, Kill Worker mid-step, Restart | The order resumes; Worker traffic shows polls |
| Retries & timeouts | Failure rate 80%, Place order | Attempt counts, the raising line, backoff |
| Signals | Place large order, Send approve Signal | `wait_condition` and the Signal handler |
| Queries | Place order, Query get_status() | Answer comes from the Worker; nothing added to history |
| Saga | Shipping rejects address on, Place order | Refund then release, in reverse |
| Resumable Activity | Place order (address has no ZIP), Max attempts 2 | Retries run out, the order parks on `wait_condition`; Send retry_with_correction Signal and it ships again |
| Timers | Place order (cancellation window); then Place 1,000 orders, Kill Worker while they sleep, Restart | Each order calls an API (a stand-in Tempo serves, answering after API response time), then sleeps on `workflow.sleep`, a durable Timer with a countdown on the card. Under the Worker, the Worker's CPU and RAM during the 1,000 API calls sit beside the same numbers while all 1,000 sleep. Killed during the Timers, nothing is lost: every order ships after the restart |
| Timer modes | In the Timers Lesson set API response time above API time limit, then pick a Timer mode and Place order | **Cancel window only** waits as long as the API takes. **Activity timeout** gives each attempt API time limit (`start_to_close_timeout`); Temporal times out and retries each slow attempt, then the Workflow catches the `ActivityError` and uses a flat rate. **Timer deadline** starts the call and waits on `wait_condition(..., timeout=)`: a Timer races the API, and when it fires first the Workflow cancels the call and uses the flat rate. The cancellation window's Timer runs in every mode |
| Nexus | Place order (ships via Nexus), Step through it, Kill the shipping Worker mid-shipment, Restart | The call crossing into the shipping Namespace and back; the order waits durably and resumes, up to about 10s after the restart |

Step mode: choose Step, then press Next (or → / N) to hand the Worker one task at a time.

## Add a Lesson

A Lesson is one folder. Create `tempo/features/<id>/` with an empty `__init__.py`
and a `feature.py` defining `FEATURE = Feature(...)`. It appears in the Teaching menu,
its knobs in the control panel and its code in the code pane. Every Industry tells it,
so it names code by role rather than by name: `"fn:@charge"` is `charge_payment` in
Ecommerce, `workflow="resumable"` is the Industry's resumable Workflow, and `files`
lists code-pane tabs by role (`"partner"` is the partner team's file). Add the
Lesson's story to each Industry's `stories`.

## Add an Industry

An Industry is one package under `tempo/industries/<id>/` whose `industry.py`
defines `INDUSTRY = Industry(...)`, listed in `INDUSTRIES` in `tempo/registry.py`.
It supplies a main, a resumable, a Nexus and a Timer Workflow, a partner team for the Nexus
Lesson, and the names its code gives each role. `tempo/industries/ecommerce/` is
the model, and `tests/test_registry.py` checks the new one fills in every role. Why
every Industry has the same Lessons: `docs/adr/0001-industries-retheme-a-fixed-lesson-list.md`.

## Add an SDK

Translations live in `sdks/<sdk>/`: one folder per Industry with a file for every
code-pane tab, `shared/` for the Worker, and `support/` for code that compiles but is
never shown. Each file marks the lines the Lessons highlight with `// @tempo`
comments, keyed by the Python names (see `tempo/markers.py`), and registers its
Activities, Signals, Queries and Updates under the Python names. Add the SDK to
`tempo/sdks.py`, with its file names and the words its text uses. It joins the
picker once it has every file it lists, for every Industry. A tab it doesn't list yet
(Java has no Timers Workflow) shows the Python code with a "Not yet in Java" note.

`tests/test_sdks.py` checks that every highlight the Python has is marked, that the
translation compiles, and that it is locked to the Python it was written from. When a
Python Workflow or Activity changes, update each SDK's translation, then relock it:

    uv run python -m tempo.sdks lock java

## Tests

    uv run pytest
