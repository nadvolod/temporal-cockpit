package io.temporal.tempo.ecommerce;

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
interface NexusOrderWorkflow {
    @WorkflowMethod
    String run(Order order, DemoSettings settings);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class NexusOrderWorkflowImpl implements NexusOrderWorkflow {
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
        status = "reserving";
        activities.reserveInventory(order); // @tempo call:reserve_inventory

        status = "charging";
        activities.chargePayment(order); // @tempo call:charge_payment

        // Shipping belongs to another team, in another Namespace. Call it through its Endpoint.
        status = "shipping";
        ShippingService shippingService = Workflow.newNexusServiceStub(ShippingService.class,
                NexusServiceOptions.newBuilder().setEndpoint("tempo-shipping").build());
        shippingService.ship(order); // @tempo op:ship

        status = "notifying";
        activities.sendConfirmation(order); // @tempo call:send_confirmation
        status = "completed";
        return status; // @tempo return
    }
    // @tempo end
}
