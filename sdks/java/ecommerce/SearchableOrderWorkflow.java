package io.temporal.tempo.ecommerce;

import io.temporal.activity.ActivityOptions;
import io.temporal.common.RetryOptions;
import io.temporal.common.SearchAttributeKey;
import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;

@WorkflowInterface
interface SearchableOrderWorkflow {
    @WorkflowMethod
    String run(Order order, DemoSettings settings);
}

class SearchableOrderWorkflowImpl
        implements SearchableOrderWorkflow {
    // Custom Search Attributes: registered on the Namespace,
    // set by Workflows.
    // @tempo begin searchkey
    static final SearchAttributeKey<String> STATUS =
            SearchAttributeKey.forKeyword("OrderStatus");
    // @tempo end
    // @tempo begin searchkey
    static final SearchAttributeKey<Long> TOTAL =
            SearchAttributeKey.forLong("OrderTotal");
    // @tempo end
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    // @tempo begin run
    @Override
    public String run(Order order, DemoSettings settings) { // @tempo run_head
        int attempts = settings.maxAttempts(); // @tempo knob:max_attempts
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(attempts)
                .build();
        OrderActivities activities = Workflow.newActivityStub(
                OrderActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS)
                        .setRetryOptions(retry)
                        .build());
        // Index the order by its total once,
        // and its status at each step.
        // @tempo begin upsert
        Workflow.upsertTypedSearchAttributes(
                TOTAL.valueSet((long) order.total()));
        // @tempo end
        setStatus("reserving"); // @tempo upsert:reserving
        activities.reserveInventory(order); // @tempo call:reserve_inventory

        setStatus("charging"); // @tempo upsert:charging
        activities.chargePayment(order); // @tempo call:charge_payment

        setStatus("shipping"); // @tempo upsert:shipping
        activities.shipOrder(order); // @tempo call:ship_order

        setStatus("notifying"); // @tempo upsert:notifying
        activities.sendConfirmation(order); // @tempo call:send_confirmation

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
