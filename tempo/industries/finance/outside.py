"""The fintech partner team's code. It runs in its own Namespace, on its own Worker.

It calls the clearing team through the same Endpoint the transfers team calls. Whether that call
is let through is up to the Endpoint's allowlist, not to this code.
"""
from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.finance.models import Transfer
    from tempo.industries.finance.service import ClearingService


@workflow.defn
class FintechSettlementWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, transfer: Transfer, settings: DemoSettings) -> str:
        # Another team, another Namespace: the clearing Endpoint is all it knows.
        self.status = "settling"
        clearing = workflow.create_nexus_client(service=ClearingService, endpoint="tempo-clearing")
        await clearing.execute_operation(ClearingService.settle, transfer)
        self.status = "completed"
        return self.status
