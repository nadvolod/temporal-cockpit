package io.temporal.tempo.finance;

import io.temporal.activity.ActivityOptions;
import io.temporal.common.RetryOptions;
import io.temporal.failure.ActivityFailure;
import io.temporal.failure.CanceledFailure;
import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.QueryMethod;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

@WorkflowInterface
interface HeartbeatTransferWorkflow {
    @WorkflowMethod
    String run(Transfer transfer, DemoSettings settings);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class HeartbeatTransferWorkflowImpl implements HeartbeatTransferWorkflow {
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
        TransferActivities undo = Workflow.newActivityStub(TransferActivities.class, TIMEOUTS);
        List<Runnable> compensations = new ArrayList<>();
        try {
            status = "holding funds";
            activities.holdFunds(transfer); // @tempo call:hold_funds
            compensations.add(() -> undo.releaseHold(transfer)); // @tempo ref:release_hold

            status = "debiting";
            activities.debitAccount(transfer); // @tempo call:debit_account
            compensations.add(() -> undo.reverseDebit(transfer)); // @tempo ref:reverse_debit

            // Posting the entries takes a while. A cancel reaches postLedgerEntries only through a heartbeat.
            status = "posting entries";
            ActivityOptions.Builder slow = ActivityOptions.newBuilder()
                    .setStartToCloseTimeout(Duration.ofMinutes(2)).setRetryOptions(retry);
            if (settings.heartbeats()) { // @tempo knob:heartbeats
                slow.setHeartbeatTimeout(Duration.ofSeconds(3)); // @tempo arg:heartbeat_timeout
            }
            Workflow.newActivityStub(TransferActivities.class, slow.build())
                    .postLedgerEntries(transfer, settings.heartbeats()); // @tempo call:post_ledger_entries knob:heartbeats

            status = "notifying";
            activities.sendReceipt(transfer); // @tempo call:send_receipt
            status = "completed";
            return status; // @tempo return
        // @tempo begin handler
        } catch (ActivityFailure e) {
            if (!(e.getCause() instanceof CanceledFailure)) {
                throw e; // @tempo raise
            }
            // The customer cancelled: undo what was done, in reverse, then end as Canceled
            status = "cancelling";
            Collections.reverse(compensations);
            Workflow.newDetachedCancellationScope(() -> compensations.forEach(Runnable::run)).run();
            status = "cancelled";
            throw e; // @tempo raise
        // @tempo end
        }
    }
    // @tempo end
}
