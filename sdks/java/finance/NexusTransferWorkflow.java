package io.temporal.tempo.finance;

import io.temporal.activity.ActivityOptions;
import io.temporal.common.RetryOptions;
import io.temporal.tempo.DemoSettings;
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

    // @tempo begin query:get_status
    @Override
    public String getStatus() {
        return status;
    }
    // @tempo end

    // @tempo begin run
    @Override
    public String run(Transfer transfer, DemoSettings settings) { // @tempo run_head
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(settings.maxAttempts()) // @tempo knob:max_attempts
                .build();
        TransferActivities activities = Workflow.newActivityStub(TransferActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS).setRetryOptions(retry).build());
        status = "holding";
        activities.holdFunds(transfer); // @tempo call:hold_funds

        status = "debiting";
        activities.debitAccount(transfer); // @tempo call:debit_account

        // Settlement belongs to the clearing team, in another Namespace. Call it through its Endpoint.
        status = "settling";
        ClearingService clearingService = Workflow.newNexusServiceStub(ClearingService.class,
                NexusServiceOptions.newBuilder().setEndpoint("tempo-clearing").build());
        clearingService.settle(transfer); // @tempo op:settle

        status = "notifying";
        activities.sendReceipt(transfer); // @tempo call:send_receipt
        status = "completed";
        return status; // @tempo return
    }
    // @tempo end
}
