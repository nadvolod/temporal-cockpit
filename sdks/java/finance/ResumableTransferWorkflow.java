package io.temporal.cockpit.finance;

import io.temporal.activity.ActivityOptions;
import io.temporal.cockpit.DemoSettings;
import io.temporal.common.RetryOptions;
import io.temporal.failure.ActivityFailure;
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

    // @cockpit begin signal:retry_with_correction
    @Override
    public void retryWithCorrection(String account) {
        if (account.isBlank()) {
            return; // not a correction: keep waiting
        }
        this.account = account;
        corrected = true;
    }
    // @cockpit end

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
        account = transfer.payeeAccount();
        status = "holding";
        activities.holdFunds(transfer); // @cockpit call:hold_funds

        status = "debiting";
        activities.debitAccount(transfer); // @cockpit call:debit_account

        while (true) {
            status = "crediting";
            try {
                activities.creditPayeeAccount(transfer, account); // @cockpit call:credit_payee_account
                break;
            // @cockpit begin handler
            } catch (ActivityFailure e) {
                // Retries are used up. Park here, durably, until an operator sends a fix.
                status = "awaiting correction";
                corrected = false;
                Workflow.await(() -> corrected); // @cockpit wait
            // @cockpit end
            }
        }

        status = "notifying";
        activities.sendReceipt(transfer); // @cockpit call:send_receipt
        status = "completed";
        return status; // @cockpit return
    }
    // @cockpit end
}
