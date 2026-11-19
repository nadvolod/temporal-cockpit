package io.temporal.tempo.ecommerce;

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
import java.util.Map;

@WorkflowInterface
interface OrderWorkflow {
    @WorkflowMethod
    String run(Order order, DemoSettings settings);

    @SignalMethod(name = "approve")
    void approve();

    @QueryMethod(name = "get_status")
    String getStatus();

    @UpdateMethod(name = "apply_coupon")
    int applyCoupon(String code);

    @UpdateValidatorMethod(updateName = "apply_coupon")
    void validateCoupon(String code);
}

class OrderWorkflowImpl implements OrderWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3)) // notices a dead Worker in seconds
            .build();
    static final Map<String, Integer> COUPONS = Map.of("SAVE20", 20); // code -> percent off

    private String status = "received";
    private boolean approved = false;
    private Order order;
    private String coupon;

    // @tempo begin signal:approve
    @Override
    public void approve() {
        approved = true;
    }
    // @tempo end

    // @tempo begin query:get_status
    @Override
    public String getStatus() {
        return status;
    }
    // @tempo end

    // @tempo begin update:apply_coupon
    @Override
    public int applyCoupon(String code) {
        coupon = code;
        order = order.withTotal(order.total() - order.total() * COUPONS.get(code) / 100);
        return order.total();
    }
    // @tempo end

    // @tempo begin validator:apply_coupon
    @Override
    public void validateCoupon(String code) {
        if (!COUPONS.containsKey(code)) {
            throw new IllegalArgumentException("unknown coupon " + code);
        }
        if (coupon != null) {
            throw new IllegalArgumentException("a coupon is already applied");
        }
        if (!List.of("reserving", "awaiting approval").contains(status)) {
            throw new IllegalArgumentException("too late, payment is already charged");
        }
    }
    // @tempo end

    // @tempo begin run
    @Override
    public String run(Order order, DemoSettings settings) { // @tempo run_head
        this.order = order;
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

            if (order.total() > settings.approvalThreshold()) { // @tempo knob:approval_threshold
                status = "awaiting approval";
                Workflow.await(() -> approved); // @tempo wait
            }

            status = "charging";
            activities.chargePayment(order); // @tempo call:charge_payment
            compensations.add(() -> undo.refundPayment(order)); // @tempo ref:refund_payment

            status = "shipping";
            activities.shipOrder(order); // @tempo call:ship_order

            status = "notifying";
            activities.sendConfirmation(order); // @tempo call:send_confirmation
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
