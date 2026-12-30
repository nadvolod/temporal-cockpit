package io.temporal.tempo.ecommerce;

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
interface HeartbeatOrderWorkflow {
    @WorkflowMethod
    String run(Order order, DemoSettings settings);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class HeartbeatOrderWorkflowImpl implements HeartbeatOrderWorkflow {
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
    public String run(Order order, DemoSettings settings) { // @tempo run_head
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(settings.maxAttempts()) // @tempo knob:max_attempts
                .build();
        OrderActivities activities = Workflow.newActivityStub(OrderActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS).setRetryOptions(retry).build());
        OrderActivities undo = Workflow.newActivityStub(OrderActivities.class, TIMEOUTS);
        List<Runnable> compensations = new ArrayList<>();
        try {
            status = "reserving";
            activities.reserveInventory(order); // @tempo call:reserve_inventory
            compensations.add(() -> undo.releaseInventory(order)); // @tempo ref:release_inventory

            status = "charging";
            activities.chargePayment(order); // @tempo call:charge_payment
            compensations.add(() -> undo.refundPayment(order)); // @tempo ref:refund_payment

            // Packing takes a while. A cancel reaches packOrder only through a heartbeat.
            status = "packing";
            ActivityOptions.Builder slow = ActivityOptions.newBuilder()
                    .setStartToCloseTimeout(Duration.ofMinutes(2)).setRetryOptions(retry);
            if (settings.heartbeats()) { // @tempo knob:heartbeats
                slow.setHeartbeatTimeout(Duration.ofSeconds(3)); // @tempo arg:heartbeat_timeout
            }
            Workflow.newActivityStub(OrderActivities.class, slow.build())
                    .packOrder(order, settings.heartbeats()); // @tempo call:pack_order knob:heartbeats

            status = "notifying";
            activities.sendConfirmation(order); // @tempo call:send_confirmation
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
