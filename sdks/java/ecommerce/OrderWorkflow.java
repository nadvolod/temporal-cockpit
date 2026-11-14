package io.temporal.cockpit.ecommerce;

import io.temporal.activity.ActivityOptions;
import io.temporal.cockpit.DemoSettings;
import io.temporal.common.RetryOptions;
import io.temporal.failure.ActivityFailure;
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

    // @cockpit begin signal:approve
    @Override
    public void approve() {
        approved = true;
    }
    // @cockpit end

    // @cockpit begin query:get_status
    @Override
    public String getStatus() {
        return status;
    }
    // @cockpit end

    // @cockpit begin update:apply_coupon
    @Override
    public int applyCoupon(String code) {
        coupon = code;
        order = order.withTotal(order.total() - order.total() * COUPONS.get(code) / 100);
        return order.total();
    }
    // @cockpit end

    // @cockpit begin validator:apply_coupon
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
    // @cockpit end

    // @cockpit begin run
    @Override
    public String run(Order order, DemoSettings settings) { // @cockpit run_head
        this.order = order;
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(settings.maxAttempts()) // @cockpit knob:max_attempts
                .build();
        OrderActivities activities = Workflow.newActivityStub(OrderActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS).setRetryOptions(retry).build());
        OrderActivities undo = Workflow.newActivityStub(OrderActivities.class, TIMEOUTS);
        List<Runnable> compensations = new ArrayList<>();
        try {
            status = "reserving";
            activities.reserveInventory(order); // @cockpit call:reserve_inventory
            compensations.add(() -> undo.releaseInventory(order)); // @cockpit ref:release_inventory

            if (order.total() > settings.approvalThreshold()) { // @cockpit knob:approval_threshold
                status = "awaiting approval";
                Workflow.await(() -> approved); // @cockpit wait
            }

            status = "charging";
            activities.chargePayment(order); // @cockpit call:charge_payment
            compensations.add(() -> undo.refundPayment(order)); // @cockpit ref:refund_payment

            status = "shipping";
            activities.shipOrder(order); // @cockpit call:ship_order

            status = "notifying";
            activities.sendConfirmation(order); // @cockpit call:send_confirmation
            status = "completed";
            return status; // @cockpit return
        // @cockpit begin handler
        } catch (ActivityFailure e) {
            status = "compensating";
            Collections.reverse(compensations);
            for (Runnable compensation : compensations) {
                compensation.run();
            }
            status = "compensated";
            throw e; // @cockpit raise
        // @cockpit end
        }
    }
    // @cockpit end
}
