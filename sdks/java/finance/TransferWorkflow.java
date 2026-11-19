package io.temporal.tempo.finance;

import io.temporal.activity.ActivityOptions;
import io.temporal.common.RetryOptions;
import io.temporal.failure.ActivityFailure;
import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.QueryMethod;
import io.temporal.workflow.SignalMethod;
import io.temporal.workflow.UpdateMethod;
import io.temporal.workflow.UpdateValidatorMethod;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

@WorkflowInterface
interface TransferWorkflow {
    @WorkflowMethod
    String run(Transfer transfer, DemoSettings settings);

    @SignalMethod(name = "approve")
    void approve();

    @QueryMethod(name = "get_status")
    String getStatus();

    @UpdateMethod(name = "change_amount")
    int changeAmount(int amount);

    @UpdateValidatorMethod(updateName = "change_amount")
    void validateAmount(int amount);
}

class TransferWorkflowImpl implements TransferWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3)) // notices a dead Worker in seconds
            .build();

    private String status = "received";
    private boolean approved = false;
    private Transfer transfer;

    // @tempo begin signal:approve
    @Override
    public void approve() {
        approved = true; // compliance has reviewed the transfer
    }
    // @tempo end

    // @tempo begin query:get_status
    @Override
    public String getStatus() {
        return status;
    }
    // @tempo end

    // @tempo begin update:change_amount
    @Override
    public int changeAmount(int amount) {
        transfer = transfer.withTotal(amount);
        return transfer.total();
    }
    // @tempo end

    // @tempo begin validator:change_amount
    @Override
    public void validateAmount(int amount) {
        if (amount <= 0) {
            throw new IllegalArgumentException("the amount must be positive");
        }
        if (amount > transfer.total()) {
            throw new IllegalArgumentException("can't raise the amount above the funds on hold");
        }
        if (!List.of("holding", "awaiting compliance review").contains(status)) {
            throw new IllegalArgumentException("too late, the debit already went through");
        }
    }
    // @tempo end

    // @tempo begin run
    @Override
    public String run(Transfer transfer, DemoSettings settings) { // @tempo run_head
        this.transfer = transfer;
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(settings.maxAttempts()) // @tempo knob:max_attempts
                .build();
        TransferActivities activities = Workflow.newActivityStub(TransferActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS).setRetryOptions(retry).build());
        TransferActivities undo = Workflow.newActivityStub(TransferActivities.class, TIMEOUTS);
        List<Runnable> compensations = new ArrayList<>();
        try {
            status = "holding";
            activities.holdFunds(transfer); // @tempo call:hold_funds
            compensations.add(() -> undo.releaseHold(transfer)); // @tempo ref:release_hold

            if (transfer.total() > settings.approvalThreshold()) { // @tempo knob:approval_threshold
                status = "awaiting compliance review";
                Workflow.await(() -> approved); // @tempo wait
            }

            status = "debiting";
            activities.debitAccount(transfer); // @tempo call:debit_account
            compensations.add(() -> undo.reverseDebit(transfer)); // @tempo ref:reverse_debit

            status = "crediting";
            activities.creditAccount(transfer); // @tempo call:credit_account

            status = "notifying";
            activities.sendReceipt(transfer); // @tempo call:send_receipt
            status = "completed";
            return status; // @tempo return
        // @tempo begin handler
        } catch (ActivityFailure e) {
            status = "compensating";
            Collections.reverse(compensations);
            for (Runnable compensation : compensations) {
                compensation.run();
            }
            status = "compensated";
            throw e; // @tempo raise
        // @tempo end
        }
    }
    // @tempo end
}
