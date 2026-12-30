package io.temporal.tempo.finance;

import io.temporal.activity.ActivityOptions;
import io.temporal.common.RetryOptions;
import io.temporal.common.SearchAttributeKey;
import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;

@WorkflowInterface
interface SearchableTransferWorkflow {
    @WorkflowMethod
    String run(Transfer transfer, DemoSettings settings);
}

class SearchableTransferWorkflowImpl
        implements SearchableTransferWorkflow {
    // Custom Search Attributes: registered on the Namespace,
    // set by Workflows.
    // @tempo begin searchkey
    static final SearchAttributeKey<String> STATUS =
            SearchAttributeKey.forKeyword("TransferStatus");
    // @tempo end
    // @tempo begin searchkey
    static final SearchAttributeKey<Long> TOTAL =
            SearchAttributeKey.forLong("TransferAmount");
    // @tempo end
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    // @tempo begin run
    @Override
    public String run(Transfer transfer, DemoSettings settings) { // @tempo run_head
        int attempts = settings.maxAttempts(); // @tempo knob:max_attempts
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(attempts)
                .build();
        TransferActivities activities = Workflow.newActivityStub(
                TransferActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS)
                        .setRetryOptions(retry)
                        .build());
        // Index the transfer by its total once,
        // and its status at each step.
        // @tempo begin upsert
        Workflow.upsertTypedSearchAttributes(
                TOTAL.valueSet((long) transfer.total()));
        // @tempo end
        setStatus("holding"); // @tempo upsert:holding
        activities.holdFunds(transfer); // @tempo call:hold_funds

        setStatus("debiting"); // @tempo upsert:debiting
        activities.debitAccount(transfer); // @tempo call:debit_account

        setStatus("crediting"); // @tempo upsert:crediting
        activities.creditAccount(transfer); // @tempo call:credit_account

        setStatus("notifying"); // @tempo upsert:notifying
        activities.sendReceipt(transfer); // @tempo call:send_receipt

        setStatus("completed"); // @tempo upsert:completed
        return "completed"; // @tempo return
    }
    // @tempo end

    // @tempo begin upserter:set_status
    void setStatus(String status) {
        // The Temporal Service stores and indexes the value with the
        // run, so Visibility can find it by status, even while no
        // Worker runs.
        Workflow.upsertTypedSearchAttributes(STATUS.valueSet(status)); // @tempo upsert
    }
    // @tempo end
}
