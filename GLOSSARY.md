# Tempo

A teaching app that runs a real business process on Temporal and shows each step as it happens, so an instructor can explain one Temporal concept at a time.

## Language

**Lesson**:
One Temporal concept Tempo teaches, such as Retries, Signals or Saga compensation. The list of Lessons is the same in every Industry.
_Avoid_: Feature (the code's name for it), module, demo

**Industry**:
The business setting the Lessons are told in: Ecommerce (the default), Finance or Travel. Changing the Industry changes the story, not the Temporal concept.
_Avoid_: Domain, theme, vertical, scenario

**SDK**:
The Temporal SDK whose code the code pane shows: Python (the default), TypeScript, Go or Java. Changing the SDK changes the code shown, not the Lesson or the Industry.
_Avoid_: Language, lang

**Temporal Service**:
What Tempo's runs execute on: the Dev server (the default) or Temporal Cloud. Changing the Temporal Service changes which Nexus guarantees hold, such as the Endpoint allowlist, not the Lesson or the Industry.
_Avoid_: Backend, target, environment, local

**Bulk run**:
1,000 runs of the current Lesson's Workflow started with one click and followed as one progress bar, to show how Temporal and the Worker behave at scale.
_Avoid_: Load test, batch, 1000 orders

**Partner team**:
Another team, in its own Namespace, that a run calls over Nexus: shipping for Ecommerce, clearing for Finance, the airline for Travel.
_Avoid_: Remote service, other Namespace

**Outside team**:
A third team, in its own Namespace, that calls a Partner team's Endpoint without being on its allowlist: marketplace sellers for Ecommerce, a fintech partner for Finance, a travel agency for Travel.
_Avoid_: Unlisted caller, stranger, third party

**Heartbeat**:
A long Activity's report to Temporal that it is still alive, and how far it got. Temporal's reply is how a running Activity learns its run was cancelled, and a retry starts from the last Heartbeat's progress.
_Avoid_: Ping, keepalive, progress update

**Cancel**:
The customer's request to stop a run that is still going. The Workflow hears it at once; a running Activity hears it only at its next Heartbeat, so one that never heartbeats keeps going.
_Avoid_: Abort, kill, terminate (Terminate ends a run without letting it clean up)

**Order**:
The thing one Ecommerce run creates: items are reserved, paid for, shipped and confirmed.
_Avoid_: Purchase, cart

**Transfer**:
The thing one Finance run creates: money moves from one account to another and both parties are notified.
_Avoid_: Payment, transaction

**Booking**:
The thing one Travel run creates: a flight and a hotel are held, paid for and confirmed as an itinerary.
_Avoid_: Trip, reservation
