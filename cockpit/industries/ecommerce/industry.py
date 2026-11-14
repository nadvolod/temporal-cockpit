"""Ecommerce, the default Industry: a storefront order is reserved, charged, shipped and confirmed."""
import random

from cockpit.industries import Industry, Team
from cockpit.industries.demo import DemoSettings
from cockpit.industries.ecommerce import activities as a
from cockpit.industries.ecommerce.models import Order
from cockpit.industries.ecommerce.nexus import NexusOrderWorkflow
from cockpit.industries.ecommerce.resumable import ResumableOrderWorkflow
from cockpit.industries.ecommerce.shipping import (ShipmentWorkflow, ShippingServiceHandler, create_label,
                                                   schedule_pickup)
from cockpit.industries.ecommerce.stepper import (COMPENSATES, NEXUS_STEPPER, RESUMABLE_STEPPER,
                                                  SHIPMENT_STEPPER, STEPPER)
from cockpit.industries.ecommerce.workflows import OrderWorkflow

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
    workflows={"main": OrderWorkflow, "resumable": ResumableOrderWorkflow, "nexus": NexusOrderWorkflow},
    activities=[*a.ALL, a.ship_to_address],
    modules={"workflows": "cockpit.industries.ecommerce.workflows",
             "activities": "cockpit.industries.ecommerce.activities",
             "resumable": "cockpit.industries.ecommerce.resumable",
             "nexus": "cockpit.industries.ecommerce.nexus",
             "service": "cockpit.industries.ecommerce.service",
             "partner": "cockpit.industries.ecommerce.shipping"},
    steppers={"main": STEPPER, "resumable": RESUMABLE_STEPPER, "nexus": NEXUS_STEPPER},
    compensates=COMPENSATES,
    names={"reserve": "reserve_inventory", "charge": "charge_payment", "ship": "ship_order",
           "notify": "send_confirmation", "fix": "ship_to_address", "update": "apply_coupon",
           "operation": "ship", "service": "ShippingService", "handler": "ShippingServiceHandler"},
    team=Team(id="shipping", label="shipping", namespace="shipping", task_queue="shipping", endpoint="shipping",
              workflows=[ShipmentWorkflow], activities=[create_label, schedule_pickup],
              handlers=[ShippingServiceHandler], steppers={"ShipmentWorkflow": SHIPMENT_STEPPER}),
    stories={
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
    },
    sample=sample, update_arg=lambda total: "SAVE20", fixed=FIXED_ADDRESS,
    text={"place_large": "Place ${amount} order", "large_extra": str(LARGE_EXTRA), "place_resumable": "Place order (address has no ZIP)",
          "place_nexus": "Place order (ships via Nexus)", "approval": "approval", "correction": "correction"},
)
