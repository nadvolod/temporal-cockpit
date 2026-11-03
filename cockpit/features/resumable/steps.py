"""How a resumable order's events become steps in the code pane."""
from cockpit.features.resumable.stepper import RESUMABLE_STEP
from cockpit.steps import Ev, OrderView, Step, StepBuilder


class ResumableStepBuilder(StepBuilder):
    who = "ResumableOrderWorkflow"
    activity_step = RESUMABLE_STEP
    wait_step = "correct"

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        k = ev.kind
        signal = self.wf.signals.get("retry_with_correction")
        if k == "failed" and ev.activity == "ship_to_address":
            v.steps["ship"].status = "failed"
            head = [(h[0], h[0] + 1) for h in self.wf.handlers]
            return Step(v.id, "correct", "Retries are used up. except ActivityError parks the order "
                        "instead of failing it", "workflow", [self._wf_excerpt(self.wf.handlers, head)])
        if k == "waiting":
            v.status, v.awaiting = "waiting", "correction"
            v.steps["correct"].status = "waiting"
            v.steps["correct"].note = "Waiting for the retry_with_correction Signal."
            return Step(v.id, "correct", "Parked on wait_condition until an operator sends "
                        "retry_with_correction", "workflow",
                        [self._wf_excerpt(([signal] if signal else []) + self.wf.waits, self.wf.waits)])
        if k == "signaled":
            v.status = "running"
            v.steps["correct"].status, v.steps["correct"].note = "done", ""
            v.steps["ship"].status, v.steps["ship"].note = "pending", ""
            ranges = ([signal] if signal else []) + self.wf.waits
            return Step(v.id, "correct", "Correction received: the handler stores the new address, "
                        "wait_condition unblocks and the loop ships again", "workflow",
                        [self._wf_excerpt(ranges, ([signal] if signal else []))])
        return super().apply(v, ev)


def build(maps: dict) -> ResumableStepBuilder:
    return ResumableStepBuilder(maps["resumable/workflows.py"], maps["resumable/activities.py"])
