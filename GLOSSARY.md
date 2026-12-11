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

**Bulk run**:
1,000 runs of the current Lesson's Workflow started with one click and followed as one progress bar, to show how Temporal and the Worker behave at scale.
_Avoid_: Load test, batch, 1000 orders

**Timer mode**:
How a Timers Lesson run bounds its API call before the cancellation window. Cancel window only (wait as long as the API takes), Activity timeout (Temporal times out and retries each slow attempt), or Timer deadline (a Timer races the call and the run stops waiting when it fires). A slow call ends in the fallback: a flat rate, manual review or the rack rate.
_Avoid_: Timeout mode, deadline mode

**Partner team**:
Another team, in its own Namespace, that a run calls over Nexus: shipping for Ecommerce, clearing for Finance, the airline for Travel.
_Avoid_: Remote service, other Namespace

**Order**:
The thing one Ecommerce run creates: items are reserved, paid for, shipped and confirmed.
_Avoid_: Purchase, cart

**Transfer**:
The thing one Finance run creates: money moves from one account to another and both parties are notified.
_Avoid_: Payment, transaction

**Booking**:
The thing one Travel run creates: a flight and a hotel are held, paid for and confirmed as an itinerary.
_Avoid_: Trip, reservation
