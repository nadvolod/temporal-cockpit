package io.temporal.cockpit.finance;

import io.temporal.activity.ActivityOptions;
import io.temporal.cockpit.DemoSettings;
import io.temporal.common.RetryOptions;
import io.temporal.workflow.NexusServiceOptions;
import io.temporal.workflow.QueryMethod;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;

@WorkflowInterface
interface NexusTransferWorkflow {
    @WorkflowMethod
    String run(Transfer transfer, DemoSettings settings);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class NexusTransferWorkflowImpl implements NexusTransferWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    private String status = "received";

    // @cockpit begin query:get_status
    @Override
    public String getStatus() {
        return status;
    }
    // @cockpit end

    // @cockpit begin run
    @Override
    public String run(Transfer transfer, DemoSettings settings) { // @cockpit run_head
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(settings.maxAttempts()) // @cockpit knob:max_attempts
                .build();
        TransferActivities activities = Workflow.newActivityStub(TransferActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS).setRetryOptions(retry).build());
        status = "holding";
        activities.holdFunds(transfer); // @cockpit call:hold_funds

        status = "debiting";
        activities.debitAccount(transfer); // @cockpit call:debit_account

        // Settlement belongs to the clearing team, in another Namespace. Call it through its Endpoint.
        status = "settling";
        ClearingService clearingService = Workflow.newNexusServiceStub(ClearingService.class,
                NexusServiceOptions.newBuilder().setEndpoint("clearing").build());
        clearingService.settle(transfer); // @cockpit op:settle

        status = "notifying";
        activities.sendReceipt(transfer); // @cockpit call:send_receipt
        status = "completed";
        return status; // @cockpit return
    }
    // @cockpit end
}
