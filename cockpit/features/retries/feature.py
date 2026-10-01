from cockpit.features.orders.activities import ALL
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.registry import Feature

FEATURE = Feature(
    id="retries", title="Retries & timeouts", group="Basics", order=40,
    workflows=[OrderWorkflow], activities=ALL,
    knobs=["payment_failure_rate", "max_attempts", "activity_duration"], actions=["place_order"],
    hot_steps=["charge_payment"],
    story="Turn the payment failure rate up. The Activity has no retry loop; the RetryPolicy retries with backoff. Each attempt may run for up to 30 seconds (start_to_close_timeout).",
    highlight={"activities.py": ["fn:charge_payment"]},
)
