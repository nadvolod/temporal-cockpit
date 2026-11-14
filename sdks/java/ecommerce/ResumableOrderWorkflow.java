package io.temporal.cockpit.ecommerce;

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
interface ResumableOrderWorkflow {
    @WorkflowMethod
    String run(Order order, DemoSettings settings);

    @SignalMethod(name = "retry_with_correction")
    void retryWithCorrection(String address);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class ResumableOrderWorkflowImpl implements ResumableOrderWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    private String status = "received";
    private String address = "";
    private boolean corrected = false;

    // @cockpit begin signal:retry_with_correction
    @Override
    public void retryWithCorrection(String address) {
        if (address.isBlank()) {
            return; // not a correction: keep waiting
        }
        this.address = address;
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
    public String run(Order order, DemoSettings settings) { // @cockpit run_head
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(settings.maxAttempts()) // @cockpit knob:max_attempts
                .build();
        OrderActivities activities = Workflow.newActivityStub(OrderActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS).setRetryOptions(retry).build());
        address = order.address();
        status = "reserving";
        activities.reserveInventory(order); // @cockpit call:reserve_inventory

        status = "charging";
        activities.chargePayment(order); // @cockpit call:charge_payment

        while (true) {
            status = "shipping";
            try {
                activities.shipToAddress(order, address); // @cockpit call:ship_to_address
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
        activities.sendConfirmation(order); // @cockpit call:send_confirmation
        status = "completed";
        return status; // @cockpit return
    }
    // @cockpit end
}
