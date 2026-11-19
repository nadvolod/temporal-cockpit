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
TIMER_STEPPER = [
    ("reserve", "Hold", "hold_funds"),
    ("charge", "Debit", "debit_account"),
    ("timer", "Fraud hold", None),  # a durable Timer, not an Activity
    ("ship", "Credit", "credit_account"),
    ("notify", "Notify", "send_receipt"),
]
SETTLEMENT_STEPPER = [
    ("screen", "Screen", "screen_sanctions"),
    ("settle", "Settle", "settle_funds"),
]
# compensation Activity -> the step it undoes
COMPENSATES = {"release_hold": "reserve", "reverse_debit": "charge"}
