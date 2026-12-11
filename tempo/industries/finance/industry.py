"""Finance: a bank transfer puts a hold on the funds, debits the payer, credits the payee and sends a receipt."""
import random

from tempo.industries import Industry, Team
from tempo.industries.demo import DemoSettings
from tempo.industries.finance import activities as a
from tempo.industries.finance.clearing import (ClearingServiceHandler, SettlementWorkflow, screen_sanctions,
                                                 settle_funds)
from tempo.industries.finance.models import Transfer
from tempo.industries.finance.nexus import NexusTransferWorkflow
from tempo.industries.finance.resumable import ResumableTransferWorkflow
from tempo.industries.finance.api import score_fraud_risk
from tempo.industries.finance.timer import TimerTransferWorkflow
from tempo.industries.finance.stepper import (COMPENSATES, NEXUS_STEPPER, RESUMABLE_STEPPER, TIMER_STEPPER,
                                                SETTLEMENT_STEPPER, STEPPER)
from tempo.industries.finance.workflows import TransferWorkflow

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
    workflows={"main": TransferWorkflow, "resumable": ResumableTransferWorkflow, "nexus": NexusTransferWorkflow, "timer": TimerTransferWorkflow},
    activities=[*a.ALL, a.credit_payee_account, score_fraud_risk],
    modules={"workflows": "tempo.industries.finance.workflows",
             "activities": "tempo.industries.finance.activities",
             "resumable": "tempo.industries.finance.resumable",
             "nexus": "tempo.industries.finance.nexus",
             "timer": "tempo.industries.finance.timer",
             "api": "tempo.industries.finance.api",
             "service": "tempo.industries.finance.service",
             "partner": "tempo.industries.finance.clearing"},
    steppers={"main": STEPPER, "resumable": RESUMABLE_STEPPER, "nexus": NEXUS_STEPPER, "timer": TIMER_STEPPER},
    compensates=COMPENSATES,
    names={"api": "score_fraud_risk", "reserve": "hold_funds", "charge": "debit_account", "ship": "credit_account",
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
        "timers": "The transfer first asks the fraud service for a score, a real HTTP call the Worker holds open until {fn:score_fraud_risk} gets an answer. Then fraud review may still stop it, so the money is held on {sleep}: a durable Timer that Temporal keeps, not the Worker. Place 1,000 transfers and compare the Worker's CPU and RAM while 1,000 API calls are open with the same numbers while 1,000 Timers run. Kill the Worker during the Timers: they still fire, and the money moves once it restarts. Pick a Timer mode to bound the API call: with Activity timeout each attempt gets API time limit ({timeout:start_to_close}) and Temporal retries the slow ones; with Timer deadline the Workflow waits on {wait} for the answer or a Timer, whichever comes first. Set API response time above the limit to see the fallback.",
    },
    sample=sample, update_arg=lambda total: total - 100, fixed=FIXED_ACCOUNT,
    text={"place_timer": 'Place transfer (fraud hold)', "place_large": "Place ${amount} transfer", "large_extra": str(LARGE_EXTRA),
          "place_resumable": "Place transfer (no such payee account)",
          "place_nexus": "Place transfer (settles via Nexus)",
          "approval": "compliance review", "correction": "correction"},
    knobs={"payment_failure_rate": ("Debit failure rate", "Read by {fn:debit_account} on every attempt"),
           "ship_fails": ("Receiving bank rejects credit", "Non-retryable error that triggers the Saga"),
           "max_attempts": ("Max attempts", "Passed into RetryPolicy for new transfers"),
           "approval_threshold": ("Compliance review above", "New transfers above this wait for the approve Signal")},
)
