package io.temporal.tempo.finance;

import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.NexusServiceOptions;
import io.temporal.workflow.QueryMethod;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;

// The fintech partner team's code. It runs in its own Namespace, on its own Worker.
// It calls the clearing team through the same Endpoint the transfers team calls. Whether that call
// is let through is up to the Endpoint's allowlist, not to this code.
@WorkflowInterface
interface FintechSettlementWorkflow {
    @WorkflowMethod
    String run(Transfer transfer, DemoSettings settings);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class FintechSettlementWorkflowImpl implements FintechSettlementWorkflow {
    private String status = "received";

    // @tempo begin query:get_status
    @Override
    public String getStatus() {
        return status;
    }
    // @tempo end

    // @tempo begin run
    @Override
    public String run(Transfer transfer, DemoSettings settings) { // @tempo run_head
        // Another team, another Namespace: the clearing Endpoint is all it knows.
        status = "settling";
        ClearingService clearingService = Workflow.newNexusServiceStub(ClearingService.class,
                NexusServiceOptions.newBuilder().setEndpoint("tempo-clearing").build());
        clearingService.settle(transfer); // @tempo op:settle
        status = "completed";
        return status; // @tempo return
    }
    // @tempo end
}
