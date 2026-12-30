# Tempo

**See durable execution happen, live, in front of a room.**

Tempo is a teaching tool for [Temporal](https://temporal.io). One screen shows the real
Temporal UI beside a storefront whose orders are real Workflows, the code that is running
right now, and a dock of controls to kill Workers, fail payments, cancel orders and step
through execution one task at a time.

<a href="docs/media/tour.mp4"><img src="docs/media/tour.gif" alt="A tour of Tempo: pick an Industry and SDK, place an order, and watch the code pane and Temporal UI follow it" width="100%"></a>

<sub>▶ The previews are silent and sped up. Click one to watch the narrated video.</sub>

## Why Tempo exists

Temporal's promise is that your code keeps running when the machines under it don't. That
is easy to say and hard to believe until you watch it. Slides show boxes and arrows. A
terminal shows logs scrolling past. Neither lets a class *see* a Worker die mid-order and
the order carry on as if nothing happened.

Tempo puts every moving part on one screen, so each idea becomes something you can point at:

- **The code and the history, side by side.** The code pane highlights the line that is
  executing, while the Temporal UI beside it records the same step in the Event History.
- **Failure on demand.** Kill the Worker, turn up the payment failure rate, reject an
  address, or cancel an order halfway through, then watch Temporal recover.
- **Your audience's world.** Every Lesson is told as an Ecommerce order, a Finance
  transfer or a Travel booking. The Temporal concept stays the same; only the story changes.
- **Your audience's language.** Show the code in Python or Java. Each browser picks its
  own, so the projector can show Python while a laptop follows along in Java.
- **Nothing staged.** Every order is a real Workflow on a real Temporal Service, run by a
  real Worker. What the class sees is what Temporal does.

## Walkthroughs

### The Worker dies, the order doesn't

Kill the Worker in the middle of an order. The order waits, because Temporal holds its
state. Restart the Worker, and the order carries on from exactly where it stopped.

<a href="docs/media/durability.mp4"><img src="docs/media/durability.gif" alt="Killing the Worker mid-order, then restarting it: the order resumes where it stopped" width="100%"></a>

### Heartbeats: cancel a long Activity mid-way

The order packs eight items, one at a time, and each Heartbeat reports how far it got. When
the customer cancels, the Activity hears it at its next Heartbeat and puts the items back,
and the Workflow refunds the payment. Turn Heartbeats off and the cancel never reaches it.

<a href="docs/media/heartbeats.mp4"><img src="docs/media/heartbeats.gif" alt="Cancelling an order while it packs: the Activity hears the cancel at its next Heartbeat and undoes its work" width="100%"></a>

### Lessons

Pick a Lesson from the **Teaching** menu in the dock:

| Group | Lessons |
|---|---|
| Basics | Workflows, Activities, Standalone Activity, Workers, Retries & timeouts, Signals, Queries, Signal, Query, Update, Search Attributes |
| Resilience | Saga compensation, Resumable Activity, Heartbeats, Timers |
| Teams | Nexus, Nexus access (Dev server vs Temporal Cloud) |

The [Instructor script](#instructor-script) below says what to click and what to point at
in each one.

## Run it

    brew install temporal          # once
    temporal server start-dev      # terminal 1
    uv run tempo                 # terminal 2, then open http://127.0.0.1:8000

The page opens on a start screen: pick an Industry and an SDK, then Start opens the panel.
A link with `?industry=` or `?sdk=` skips it, and ← Home in the panel brings it back.

The left half of the page is the real Temporal UI, following the selected order. The
Temporal UI refuses to be shown inside another page, so Tempo serves it again on port 8234
without that refusal (`TEMPO_UI_PORT` changes the port, `TEMPORAL_UI` where it comes from).
If 8234 is taken, the page links to the Temporal UI instead.

The Worker runs as a child process and talks to Temporal through a small proxy on
port 7234. The proxy is how Step and Slow motion pause execution without starting any
timeout.

On connecting, Tempo sets Temporal up for the Lessons. It creates each Industry's partner
Namespace and Nexus Endpoint, and adds the custom Search Attributes the Search Attributes
Lesson sets (`OrderStatus`, `OrderTotal` and their Finance and Travel twins) to the
`default` Namespace. It only adds what is missing, so it is safe on every start.

## Run with Docker

One container runs both the Temporal dev server and Tempo; nothing else to install.

    docker build -t tempo .
    docker run --rm -it -p 8000:8000 -p 8233:8233 -p 8234:8234 tempo

Open http://localhost:8000 from this machine. Other machines on the network can load the
page and watch it, but it refuses their writes, so only this machine can control it.
The Temporal UI is at http://localhost:8233, and inside the page through port 8234, which
anyone who can reach that port can use, as they can 8233. Press Ctrl+C
(or `docker stop` the container) to quit. Another host port works too, e.g.
`-p 9000:8000` and http://localhost:9000; the "Temporal UI" link assumes 8233 and the
page's Temporal UI assumes 8234.

State lives in memory: every `docker run` starts with an empty Temporal and no orders.

## Industries

The Industry picker (the Lesson button in the dock) tells every Lesson in another business. The Temporal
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
| Standalone Activity | Charge saved card, Failure rate 80%, Step | The client starts `charge_payment` with `client.start_activity`: no Workflow and no Event History, yet Temporal retries it with its RetryPolicy, one attempt per Next. The Temporal UI shows the Activity's own page, its attempts and last failure; `temporal activity list` finds it |
| Workers | Place order, Kill Worker mid-step, Restart | The order resumes; the Temporal UI's Workers tab shows the Worker polling |
| Retries & timeouts | Failure rate 80%, Place order | Attempt counts, the raising line, backoff |
| Signals | Place large order, Send approve Signal | `wait_condition` and the Signal handler |
| Queries | Place order, Query get_status() | Answer comes from the Worker; nothing added to history |
| Search Attributes | Place order a few times (or Place 1,000 orders), then Actions › Find orders | Each order sets `OrderTotal` once and `OrderStatus` at every step with `upsert_search_attributes`. Find runs a Visibility query, such as `OrderTotal > 200`, and the Temporal UI lists the matches; Actions shows the `temporal workflow list --query` to run it yourself. Visibility answers with no Worker involved, so it works with the Worker killed |
| Saga | Shipping rejects address on, Place order | Refund then release, in reverse |
| Resumable Activity | Place order (address has no ZIP), Max attempts 2 | Retries run out, the order parks on `wait_condition`; Send retry_with_correction Signal and it ships again |
| Heartbeats | Place order (slow packing), then Cancel order mid-pack; turn Heartbeats off and do it again; then Place order, Kill Worker mid-pack, Restart | The card counts the packed items from each heartbeat. On cancel the Workflow refunds at once, and the Activity hears the cancel at its next `activity.heartbeat`, puts the items back and stops. With Heartbeats off the order is still Canceled, but the Activity packs all 8 items: nothing told it. After a Worker crash the retry resumes from the last heartbeat's details |
| Timers | Place order (cancellation window); then Place 1,000 orders, Kill Worker while they sleep, Restart | Each order calls an API (a stand-in Tempo serves, answering after API response time), then sleeps on `workflow.sleep`, a durable Timer with a countdown on the card. Under the Worker, the Worker's CPU and RAM during the 1,000 API calls sit beside the same numbers while all 1,000 sleep. Killed during the Timers, nothing is lost: every order ships after the restart |
| Nexus | Place order (ships via Nexus), Step through it, Kill the shipping Worker mid-shipment, Restart | The call crossing into the shipping Namespace and back; the order waits durably and resumes, up to about 10s after the restart |
| Nexus access | Place order (ships via Nexus); Ship a sellers' parcel; switch the Temporal Service to Temporal Cloud; Ship a sellers' parcel again; Allow the sellers; once more | On the Dev server the marketplace sellers' call goes through: no allowlist. On Cloud it is refused until the sellers' Namespace is on the Endpoint's allowlist. The Endpoint card shows the allowlist and Project; the boundary shows mTLS on Cloud. Dev server vs Temporal Cloud compares the rest. The Workflow code is the same on both |

Step mode: choose Step, then press Next (or → / N) to hand the Worker one task at a time.

## Temporal Cloud (Nexus access only)

The Nexus access Lesson can switch to Temporal Cloud; nothing else in Tempo uses it
(`docs/adr/0003-temporal-cloud-only-in-nexus-access.md`). It needs three Namespaces you
already have, one profile each in `temporal.toml` (`~/Library/Application Support/temporalio/`
on macOS, `~/.config/temporalio/` on Linux, or `TEMPORAL_CONFIG_FILE`):

    [profile.tempo-orders]
    address = "<region>.<cloud>.api.temporal.io:7233"
    namespace = "<orders-namespace>.<account>"
    api_key = "<key>"            # or tls; left out, the key below is used
    [profile.tempo-partner]      # the Partner team: the Endpoints target it
    ...
    [profile.tempo-outside]      # the Outside team
    ...

plus `TEMPORAL_CLOUD_API_KEY` (else `TEMPORAL_API_KEY`) for the Cloud Ops API and keyless profiles, with
Developer access and Namespace Admin on the partner Namespace. Tempo creates the
`tempo-shipping`, `tempo-clearing` and `tempo-airline` Endpoints there, and resets each one's allowlist
to the orders Namespace the first time it switches. On Cloud the Lesson runs in Auto.

## Add a Lesson

A Lesson is one folder. Create `tempo/features/<id>/` with an empty `__init__.py`
and a `feature.py` defining `FEATURE = Feature(...)`. It appears in the Teaching menu,
its knobs in the dock's Settings and its code in the code pane. Every Industry tells it,
so it names code by role rather than by name: `"fn:@charge"` is `charge_payment` in
Ecommerce, `workflow="resumable"` is the Industry's resumable Workflow, and `files`
lists code-pane tabs by role (`"partner"` is the partner team's file). Add the
Lesson's story to each Industry's `stories`.

## Add an Industry

An Industry is one package under `tempo/industries/<id>/` whose `industry.py`
defines `INDUSTRY = Industry(...)`, listed in `INDUSTRIES` in `tempo/registry.py`.
It supplies a main, a resumable, a Nexus, a Timer and a Search Attributes Workflow, the client code that
starts its Standalone Activity (`run_standalone`), a partner team for the Nexus
Lesson, an Outside team for the Nexus access Lesson, and the names its code gives each role. `tempo/industries/ecommerce/` is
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
