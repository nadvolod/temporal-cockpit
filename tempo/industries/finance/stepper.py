"""How a transfer card's rows map onto each transfer Workflow."""

# (key, label, Activity that does this step or None)
STEPPER = [
    ("reserve", "Hold", "hold_funds"),
    ("approve", "Review", None),
    ("charge", "Debit", "debit_account"),
    ("ship", "Credit", "credit_account"),
    ("notify", "Notify", "send_receipt"),
]
RESUMABLE_STEPPER = [
    ("reserve", "Hold", "hold_funds"),
    ("charge", "Debit", "debit_account"),
    ("ship", "Credit", "credit_payee_account"),
    ("correct", "Correction", None),
    ("notify", "Notify", "send_receipt"),
]
NEXUS_STEPPER = [
    ("reserve", "Hold", "hold_funds"),
    ("charge", "Debit", "debit_account"),
    ("ship", "Settle", None),  # a Nexus Operation, not an Activity
    ("notify", "Notify", "send_receipt"),
]
SEARCH_STEPPER = [  # no approval: every run indexes itself and finishes
    ("reserve", "Hold", "hold_funds"),
    ("charge", "Debit", "debit_account"),
    ("ship", "Credit", "credit_account"),
    ("notify", "Notify", "send_receipt"),
]
TIMER_STEPPER = [
    ("api", "Score", "score_fraud_risk"),  # a real HTTP call
    ("timer", "Fraud hold", None),  # a durable Timer, not an Activity
    ("ship", "Credit", "credit_account"),
    ("notify", "Notify", "send_receipt"),
]
SETTLEMENT_STEPPER = [
    ("screen", "Screen", "screen_sanctions"),
    ("settle", "Settle", "settle_funds"),
]
OUTSIDE_STEPPER = [  # the Outside team's run: one call through the Partner team's Endpoint
    ("ship", "Settle", None),
]
HEARTBEAT_STEPPER = [  # a long Activity that heartbeats, and a row for the customer's cancel
    ("reserve", "Hold", "hold_funds"),
    ("charge", "Debit", "debit_account"),
    ("pack", "Post entries", "post_ledger_entries"),
    ("cancel", "Cancellation", None),
    ("notify", "Notify", "send_receipt"),
]
# compensation Activity -> the step it undoes
COMPENSATES = {"release_hold": "reserve", "reverse_debit": "charge"}
