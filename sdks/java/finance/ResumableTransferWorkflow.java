package io.temporal.tempo.finance;

import io.temporal.activity.ActivityOptions;
import io.temporal.common.RetryOptions;
import io.temporal.failure.ActivityFailure;
import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.QueryMethod;
import io.temporal.workflow.SignalMethod;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;

@WorkflowInterface
interface ResumableTransferWorkflow {
    @WorkflowMethod
    String run(Transfer transfer, DemoSettings settings);

    @SignalMethod(name = "retry_with_correction")
    void retryWithCorrection(String account);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class ResumableTransferWorkflowImpl implements ResumableTransferWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    private String status = "received";
    private String account = "";
    private boolean corrected = false;

    // @tempo begin signal:retry_with_correction
    @Override
    public void retryWithCorrection(String account) {
        if (account.isBlank()) {
            return; // not a correction: keep waiting
        }
        this.account = account;
        corrected = true;
    }
    // @tempo end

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
        account = transfer.payeeAccount();
        status = "holding";
        activities.holdFunds(transfer); // @tempo call:hold_funds

        status = "debiting";
        activities.debitAccount(transfer); // @tempo call:debit_account

        while (true) {
            status = "crediting";
            try {
                activities.creditPayeeAccount(transfer, account); // @tempo call:credit_payee_account
                break;
            // @tempo begin handler
            } catch (ActivityFailure e) {
                // Retries are used up. Park here, durably, until an operator sends a fix.
                status = "awaiting correction";
                corrected = false;
                Workflow.await(() -> corrected); // @tempo wait
            // @tempo end
            }
        }

        status = "notifying";
        activities.sendReceipt(transfer); // @tempo call:send_receipt
        status = "completed";
        return status; // @tempo return
    }
    // @tempo end
}
