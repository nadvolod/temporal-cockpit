"""How a Nexus order's events become steps in the code pane."""
import time

from cockpit.features.nexus.stepper import SHIPMENT_STEP
from cockpit.linemap import FileMap
from cockpit.steps import Ev, Excerpt, OrderView, Step, StepBuilder


class NexusStepBuilder(StepBuilder):
    who = "NexusOrderWorkflow"

    def __init__(self, wf: FileMap, act: FileMap, shipping: FileMap):
        super().__init__(wf, act)
        self.shipping = shipping

    def _ship(self, who: str, ranges, highlight, active=True) -> Excerpt:
        return Excerpt(self.shipping.name, f"{who} · shipping Namespace", ranges, highlight, active)

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        k = ev.kind
        call = self.wf.operations.get("ship", [])
        handler = [self.shipping.functions["ship"]] if "ship" in self.shipping.functions else []
        ship = v.steps["ship"]
        if k == "nexus_scheduled":
            ship.status, ship.note = "running", "Calling the shipping team through its Endpoint."
            return Step(v.id, "ship", "The Workflow calls execute_operation(ShippingService.ship) "
                        "through the shipping Endpoint", "workflow",
                        [self._wf_excerpt(call, call), self._ship("ShippingServiceHandler", handler, [], False)])
        if k == "nexus_task":
            return Step(v.id, "ship", "The shipping Worker's handler runs ship and starts ShipmentWorkflow",
                        "handler", [self._wf_excerpt(call, [], active=False),
                                    self._ship("ShippingServiceHandler", handler, handler)], team="shipping")
        if k == "nexus_started":
            ship.note = "ShipmentWorkflow is running in the shipping Namespace."
            return Step(v.id, "ship", "Operation started. The order waits on execute_operation "
                        "while ShipmentWorkflow runs", "workflow", [self._wf_excerpt(call, call)])
        if k == "waiting":
            return None  # parked on the Operation, not on a Signal
        if k == "nexus_completed":
            ship.status, ship.note = "done", ""
            return Step(v.id, "ship", "The Operation completed. execute_operation returns the shipping "
                        "team's result", "workflow", [self._wf_excerpt(call, call)])
        if k == "nexus_failed":
            ship.status, ship.note = "failed", ev.message
            return Step(v.id, "ship", f"The Operation failed: {ev.message}", "workflow",
                        [self._wf_excerpt(call, call)])
        if k.startswith("remote_"):
            return self._remote(v, ev)
        return super().apply(v, ev)

    def _remote(self, v: OrderView, ev: Ev) -> Step | None:
        r = v.remote
        if r is None:
            return None
        a = ev.activity or ""
        st = r.steps.get(SHIPMENT_STEP.get(a, ""))
        calls = self.shipping.calls.get(a, [])
        body = [self.shipping.functions[a]] if a in self.shipping.functions else []
        if ev.kind == "remote_started":
            r.step = "ship"
            return None
        if ev.kind == "remote_scheduled":
            return Step(v.id, "ship", f"ShipmentWorkflow calls execute_activity({a})", "workflow",
                        [self._ship("ShipmentWorkflow", calls, calls)], team="shipping")
        if ev.kind == "remote_attempt":
            if st:
                st.status, st.attempt, st.note, st.started_at = "running", ev.attempt, "", time.time()
            return Step(v.id, "ship", f"{a} runs on the shipping Worker · attempt {ev.attempt}", "activity",
                        [self._ship("ShipmentWorkflow", calls, [], False), self._ship(a, body, body)],
                        team="shipping")
        if ev.kind == "remote_completed" and st:
            st.status, st.note = "done", ""
        elif ev.kind == "remote_failed" and st:
            st.status, st.note = "retry", f"{ev.message}. Temporal will retry it."
        return None


def build(maps: dict) -> NexusStepBuilder:
    return NexusStepBuilder(maps["nexus/workflows.py"], maps["activities.py"], maps["nexus/shipping.py"])
