"""Ecommerce, the default Industry: a storefront order is reserved, charged, shipped and confirmed."""
import random

from tempo.industries import Industry, Team
from tempo.industries.demo import DemoSettings
from tempo.industries.ecommerce import activities as a
from tempo.industries.ecommerce.models import Order
from tempo.industries.ecommerce.outside import SellerShipmentWorkflow
from tempo.industries.ecommerce.nexus import NexusOrderWorkflow
from tempo.industries.ecommerce.resumable import ResumableOrderWorkflow
from tempo.industries.ecommerce.api import quote_shipping
from tempo.industries.ecommerce.standalone import run_standalone
from tempo.industries.ecommerce.search import SEARCH_ATTRIBUTES, SearchableOrderWorkflow
from tempo.industries.ecommerce.timer import TimerOrderWorkflow
from tempo.industries.ecommerce.shipping import (ShipmentWorkflow, ShippingServiceHandler, create_label,
                                                   schedule_pickup)
from tempo.industries.ecommerce.heartbeat import HeartbeatOrderWorkflow
from tempo.industries.ecommerce.stepper import (HEARTBEAT_STEPPER, COMPENSATES, SEARCH_STEPPER, NEXUS_STEPPER, RESUMABLE_STEPPER, TIMER_STEPPER,
                                                  SHIPMENT_STEPPER, STEPPER, OUTSIDE_STEPPER)
from tempo.industries.ecommerce.workflows import OrderWorkflow

SMALL = [(129, ["keyboard"]), (188, ["lamp", "keyboard"]), (449, ["monitor"]), (247, ["keyboard", "2 lamps"])]
BAD_ADDRESS = "742 Evergreen Terrace, Springfield"  # no ZIP code: ship_to_address can't succeed
FIXED_ADDRESS = "742 Evergreen Terrace, Springfield 97403"
LARGE_EXTRA = 189  # a large order is this much over the approval threshold


def sample(kind: str, run_id: str, demo: DemoSettings) -> Order:
    """kind is "small" (no approval needed), "large" (over the threshold) or "resumable"."""
    if kind == "large":
        return Order(run_id, ["standing desk", "lamp"], demo.approval_threshold + LARGE_EXTRA)
    total, items = random.choice([p for p in SMALL if p[0] <= demo.approval_threshold]
                                 or [(demo.approval_threshold, ["keyboard"])])
    order = Order(run_id, items, total)
    if kind == "resumable":
        order.address = BAD_ADDRESS
    return order


INDUSTRY = Industry(
    id="ecommerce", label="Ecommerce", noun="order", plural="orders", pane="Storefront orders",
    workflows={"main": OrderWorkflow, "heartbeat": HeartbeatOrderWorkflow, "resumable": ResumableOrderWorkflow, "nexus": NexusOrderWorkflow, "timer": TimerOrderWorkflow, "search": SearchableOrderWorkflow},
    activities=[*a.ALL, a.pack_order, a.ship_to_address, quote_shipping],
    modules={"workflows": "tempo.industries.ecommerce.workflows",
             "heartbeat": "tempo.industries.ecommerce.heartbeat",
             "activities": "tempo.industries.ecommerce.activities",
             "resumable": "tempo.industries.ecommerce.resumable",
             "nexus": "tempo.industries.ecommerce.nexus",
             "outside": "tempo.industries.ecommerce.outside",
             "timer": "tempo.industries.ecommerce.timer",
             "search": "tempo.industries.ecommerce.search",
             "standalone": "tempo.industries.ecommerce.standalone",
             "api": "tempo.industries.ecommerce.api",
             "service": "tempo.industries.ecommerce.service",
             "partner": "tempo.industries.ecommerce.shipping"},
    steppers={"main": STEPPER, "heartbeat": HEARTBEAT_STEPPER, "resumable": RESUMABLE_STEPPER, "nexus": NEXUS_STEPPER, "timer": TIMER_STEPPER, "search": SEARCH_STEPPER},
    compensates=COMPENSATES,
    names={"pack": "pack_order", "api": "quote_shipping", "reserve": "reserve_inventory", "charge": "charge_payment", "ship": "ship_order",
           "notify": "send_confirmation", "fix": "ship_to_address", "update": "apply_coupon",
           "operation": "ship", "service": "ShippingService", "handler": "ShippingServiceHandler"},
    team=Team(id="shipping", label="shipping", namespace="shipping", task_queue="shipping", endpoint="tempo-shipping",
              workflows=[ShipmentWorkflow], activities=[create_label, schedule_pickup],
              handlers=[ShippingServiceHandler], steppers={"ShipmentWorkflow": SHIPMENT_STEPPER}),
    outside=Team(id="sellers", label="marketplace sellers", namespace="sellers", task_queue="sellers", endpoint="",
                 workflows=[SellerShipmentWorkflow], activities=[], handlers=[],
                 steppers={"SellerShipmentWorkflow": OUTSIDE_STEPPER}),
    stories={
        "heartbeats": "Packing takes a while: {fn:pack_order} packs eight items, one at a time. Cancel the order mid-pack. The Workflow hears the cancel at once and refunds, but the Activity only hears it at its next {heartbeat}: Temporal answers that heartbeat with the cancel, so the Activity puts the items back and stops. Turn Heartbeats off and cancel again: the order is still Canceled, but nothing told the Activity, so it keeps packing to the end. Kill the Worker mid-pack, then restart it: the retry reads the last heartbeat's details and carries on from there.",
        "access": "Who may call the shipping team's Endpoint? Place an order: the orders team calls it. Then call it from the marketplace sellers' Namespace. On the Dev server that call goes through, because nothing stops it. Switch the Temporal Service to Temporal Cloud and call again: the Endpoint has an allowlist of caller Namespaces, and the sellers are not on it. Allow the sellers, and the next call goes through. {op:ShippingService.ship} is the same in both Workflows, on both Services: only the Endpoint's policy changes.",
        "workflows": "One {lang} class describes the whole order. Place an order and watch the Workflow step "
                     "through it.",
        "activities": "Everything that touches the outside world is an Activity. The Workflow calls them; "
                      "Temporal records every result.",
        "workers": "Kill the Worker in the middle of an order. Nothing is lost. Restart it and the order carries "
                   "on. The Worker traffic tab shows the Worker pulling every task.",
        "retries": "Turn the payment failure rate up. The Activity has no retry loop; the RetryPolicy retries "
                   "with backoff. Each attempt may run for up to 30 seconds ({timeout:start_to_close}).",
        "signals": "Large orders wait for a manager. The Workflow waits on {wait} until the approve "
                   "Signal arrives.",
        "queries": "Ask a running Workflow what it is doing. The Worker answers from {field:status}; nothing is "
                   "added to the history.",
        "messages": "Three ways to talk to a running Workflow. A Query reads {field:status} and leaves no trace. "
                    "A Signal (approve) is written to the history but returns nothing. An Update ({fn:apply_coupon}) "
                    "is written to the history and returns the new total, and its validator can reject it "
                    "first. Place a large order, apply the coupon, then approve.",
        "saga": "When shipping fails for good, the Workflow undoes what it already did, in reverse: refund the "
                "payment, then release the inventory.",
        "resumable": "The address has no ZIP code, so retrying can't fix it. When retries run out the Workflow "
                     "doesn't fail: it parks on {wait} until an operator sends {fn:retry_with_correction} "
                     "with a fixed address, then ships again. Lower Max attempts to park sooner.",
        "nexus": "Shipping belongs to another team, in another Namespace. The order calls it through a Nexus "
                 "Endpoint and waits durably, even while the shipping team's Worker is down.",
        "search": "Every order indexes itself in two custom Search Attributes: OrderTotal once, and OrderStatus at every step, with {upsert}. The Temporal Service stores them, so Visibility finds orders by business data, across thousands of runs, without asking a Worker. Find orders in the Actions menu: the Temporal UI lists the matches. Place 1,000 orders, then search them.",
        "standalone": "Charge a saved card, with no Workflow. The client starts {fn:charge_payment} as a Standalone Activity: Temporal puts it on the Worker's task queue, retries it with its RetryPolicy and records the result, but there is no Workflow and no Event History. Turn the payment failure rate up to watch the retries, then list it with temporal activity list.",
        "timers": "The order first asks the carrier for a shipping quote, a real HTTP call the Worker holds open until {fn:quote_shipping} gets an answer. Then the customer may still cancel, so it waits out the window on {sleep}: a durable Timer that Temporal keeps, not the Worker. Place 1,000 orders and compare the Worker's CPU and RAM while 1,000 API calls are open with the same numbers while 1,000 Timers run. Kill the Worker during the Timers: they still fire, and the orders ship once it restarts.",
    },
    sample=sample, update_arg=lambda total: "SAVE20", fixed=FIXED_ADDRESS,
    search_attributes=SEARCH_ATTRIBUTES,
    standalone=run_standalone,
    finds=['OrderTotal > 200', 'OrderStatus = "shipping"', 'OrderStatus = "completed" AND OrderTotal < 200'],
    text={"place_heartbeat": 'Place order (slow packing)', "cancel": 'Cancel order', "call_outside": "Ship a sellers' parcel", "allow_outside": "Allow the sellers", "place_standalone": "Charge saved card", "place_timer": 'Place order (cancellation window)', "place_large": "Place ${amount} order", "large_extra": str(LARGE_EXTRA), "place_resumable": "Place order (address has no ZIP)",
          "place_nexus": "Place order (ships via Nexus)", "approval": "approval", "correction": "correction"},
)
