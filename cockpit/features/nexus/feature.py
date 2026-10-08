from cockpit.features.nexus import setup
from cockpit.features.nexus.shipping import ShipmentWorkflow, create_label, schedule_pickup
from cockpit.features.nexus.stepper import NEXUS_STEPPER, SHIPMENT_STEPPER
from cockpit.features.nexus.steps import build
from cockpit.features.nexus.workflows import NexusOrderWorkflow
from cockpit.features.orders.activities import charge_payment, reserve_inventory, send_confirmation
from cockpit.registry import Feature, Team

SHIPPING = Team(
    id="shipping", label="shipping", namespace=setup.NAMESPACE, task_queue=setup.TASK_QUEUE,
    endpoint=setup.ENDPOINT, worker_module="cockpit.features.nexus.worker",
    workflows=[ShipmentWorkflow], activities=[create_label, schedule_pickup],
    steppers={"ShipmentWorkflow": SHIPMENT_STEPPER}, setup=setup.ensure,
)

FEATURE = Feature(
    id="nexus", title="Nexus", group="Teams", order=80,
    workflows=[NexusOrderWorkflow], activities=[reserve_inventory, charge_payment, send_confirmation],
    knobs=["activity_duration"], actions=["place_nexus_order"], hot_steps=["ship"],
    story="Shipping belongs to another team, in another Namespace. The order calls it through a Nexus "
          "Endpoint and waits durably, even while the shipping team's Worker is down.",
    highlight={"workflows.py": ["op:ship"], "shipping.py": ["fn:ship"]},
    files={"workflows.py": "cockpit.features.nexus.workflows",
           "service.py": "cockpit.features.nexus.service",
           "shipping.py": "cockpit.features.nexus.shipping"},
    workflow=NexusOrderWorkflow, stepper=NEXUS_STEPPER, team=SHIPPING, step_builder=build,
)
