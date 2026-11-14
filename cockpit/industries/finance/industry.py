"""Finance: a bank transfer puts a hold on the funds, debits the payer, credits the payee and sends a receipt."""
import random

from cockpit.industries import Industry, Team
from cockpit.industries.demo import DemoSettings
from cockpit.industries.finance import activities as a
from cockpit.industries.finance.clearing import (ClearingServiceHandler, SettlementWorkflow, screen_sanctions,
                                                 settle_funds)
from cockpit.industries.finance.models import Transfer
from cockpit.industries.finance.nexus import NexusTransferWorkflow
from cockpit.industries.finance.resumable import ResumableTransferWorkflow
from cockpit.industries.finance.stepper import (COMPENSATES, NEXUS_STEPPER, RESUMABLE_STEPPER,
                                                SETTLEMENT_STEPPER, STEPPER)
from cockpit.industries.finance.workflows import TransferWorkflow

SMALL = [(250, "Northwind Traders"), (480, "Globex Corp"), (320, "Initech"), (210, "Umbrella Supply")]
BAD_ACCOUNT = "40011873"  # two digits transposed: the receiving bank has no such account
FIXED_ACCOUNT = "40011837"
LARGE_EXTRA = 1250  # a large transfer is this much over the compliance threshold


def sample(kind: str, run_id: str, demo: DemoSettings) -> Transfer:
    """kind is "small" (no review needed), "large" (over the threshold) or "resumable"."""
    if kind == "large":
        return Transfer(run_id, "Wayne Enterprises", demo.approval_threshold + LARGE_EXTRA)
    total, payee = random.choice([p for p in SMALL if p[0] <= demo.approval_threshold]
                                 or [(demo.approval_threshold, "Northwind Traders")])
    transfer = Transfer(run_id, payee, total)
    if kind == "resumable":
        transfer.payee_account = BAD_ACCOUNT
    return transfer


INDUSTRY = Industry(
    id="finance", label="Finance", noun="transfer", plural="transfers", pane="Bank transfers",
    workflows={"main": TransferWorkflow, "resumable": ResumableTransferWorkflow, "nexus": NexusTransferWorkflow},
    activities=[*a.ALL, a.credit_payee_account],
    modules={"workflows": "cockpit.industries.finance.workflows",
             "activities": "cockpit.industries.finance.activities",
             "resumable": "cockpit.industries.finance.resumable",
             "nexus": "cockpit.industries.finance.nexus",
             "service": "cockpit.industries.finance.service",
             "partner": "cockpit.industries.finance.clearing"},
    steppers={"main": STEPPER, "resumable": RESUMABLE_STEPPER, "nexus": NEXUS_STEPPER},
    compensates=COMPENSATES,
    names={"reserve": "hold_funds", "charge": "debit_account", "ship": "credit_account",
           "notify": "send_receipt", "fix": "credit_payee_account", "update": "change_amount",
           "operation": "settle", "service": "ClearingService", "handler": "ClearingServiceHandler"},
    team=Team(id="clearing", label="clearing", namespace="clearing", task_queue="clearing", endpoint="clearing",
              workflows=[SettlementWorkflow], activities=[screen_sanctions, settle_funds],
              handlers=[ClearingServiceHandler], steppers={"SettlementWorkflow": SETTLEMENT_STEPPER}),
    stories={
        "workflows": "One {lang} class describes the whole transfer. Place a transfer and watch the Workflow step "
                     "through it.",
        "activities": "Everything that touches a bank system is an Activity: the hold, the debit, the credit and "
                      "the receipt. The Workflow calls them; Temporal records every result.",
        "workers": "Kill the Worker in the middle of a transfer. No money goes missing. Restart it and the "
                   "transfer carries on from the last recorded step. The Worker traffic tab shows the Worker "
                   "pulling every task.",
        "retries": "Turn the debit failure rate up. {fn:debit_account} has no retry loop; the RetryPolicy retries "
                   "with backoff. Each attempt may run for up to 30 seconds ({timeout:start_to_close}).",
        "signals": "Large transfers wait for compliance. The Workflow waits on {wait} until the approve "
                   "Signal arrives.",
        "queries": "Ask a running transfer what it is doing. The Worker answers from {field:status}; nothing is "
                   "added to the history.",
        "messages": "Three ways to talk to a running Workflow. A Query reads {field:status} and leaves no trace. "
                    "A Signal (approve) is written to the history but returns nothing. An Update "
                    "({fn:change_amount}) is written to the history and returns the new amount, and its validator "
                    "can reject it first. Place a large transfer, lower the amount, then approve.",
        "saga": "When the receiving bank rejects the credit, the Workflow undoes what it already did, in "
                "reverse: reverse the debit, then release the hold.",
        "resumable": "The payee's account number has two digits swapped, and the receiving bank has no such "
                     "account, so retrying can't fix it. When retries run out the "
                     "Workflow doesn't fail: it parks on {wait} until an operator sends "
                     "{fn:retry_with_correction} with the right account number, then credits again. The debit is not undone. "
                     "Lower Max attempts to park sooner.",
        "nexus": "Settlement belongs to the clearing team, in another Namespace. The transfer calls it through "
                 "a Nexus Endpoint and waits durably, even while the clearing team's Worker is down.",
    },
    sample=sample, update_arg=lambda total: total - 100, fixed=FIXED_ACCOUNT,
    text={"place_large": "Place ${amount} transfer", "large_extra": str(LARGE_EXTRA),
          "place_resumable": "Place transfer (no such payee account)",
          "place_nexus": "Place transfer (settles via Nexus)",
          "approval": "compliance review", "correction": "correction"},
    knobs={"payment_failure_rate": ("Debit failure rate", "Read by {fn:debit_account} on every attempt"),
           "ship_fails": ("Receiving bank rejects credit", "Non-retryable error that triggers the Saga"),
           "max_attempts": ("Max attempts", "Passed into RetryPolicy for new transfers"),
           "approval_threshold": ("Compliance review above", "New transfers above this wait for the approve Signal")},
)
