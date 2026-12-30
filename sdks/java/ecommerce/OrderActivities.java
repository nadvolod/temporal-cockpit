package io.temporal.tempo.ecommerce;

import static io.temporal.tempo.ecommerce.Services.email;
import static io.temporal.tempo.ecommerce.Services.inventory;
import static io.temporal.tempo.ecommerce.Services.payments;
import static io.temporal.tempo.ecommerce.Services.shipping;
import static io.temporal.tempo.ecommerce.Services.warehouse;

import io.temporal.activity.Activity;
import io.temporal.activity.ActivityExecutionContext;
import io.temporal.client.ActivityCompletionException;
import io.temporal.activity.ActivityInterface;
import io.temporal.activity.ActivityMethod;
import io.temporal.failure.ApplicationFailure;
import io.temporal.tempo.Settings;
import java.util.concurrent.ThreadLocalRandom;

@ActivityInterface
interface OrderActivities {
    @ActivityMethod(name = "reserve_inventory")
    void reserveInventory(Order order);

    @ActivityMethod(name = "charge_payment")
    String chargePayment(Order order);

    @ActivityMethod(name = "ship_order")
    String shipOrder(Order order);

    @ActivityMethod(name = "ship_to_address")
    String shipToAddress(Order order, String address);

    @ActivityMethod(name = "send_confirmation")
    void sendConfirmation(Order order);

    @ActivityMethod(name = "release_inventory")
    void releaseInventory(Order order);

    @ActivityMethod(name = "refund_payment")
    void refundPayment(Order order);

    @ActivityMethod(name = "pack_order")
    int packOrder(Order order, boolean heartbeats);
}

class PaymentGatewayError extends RuntimeException {
    PaymentGatewayError(String message) {
        super(message);
    }
}

class AddressNotFound extends RuntimeException {
    AddressNotFound(String message) {
        super(message);
    }
}

class OrderActivitiesImpl implements OrderActivities {
    // @tempo begin fn:reserve_inventory
    @Override
    public void reserveInventory(Order order) {
        inventory.reserve(order.items());
    }
    // @tempo end

    // @tempo begin fn:charge_payment
    @Override
    public String chargePayment(Order order) {
        if (ThreadLocalRandom.current().nextDouble() < Settings.paymentFailureRate()) { // @tempo knob:payment_failure_rate
            throw new PaymentGatewayError("gateway timeout"); // @tempo fail:charge_payment
        }
        return payments.charge(order.id(), order.total());
    }
    // @tempo end

    // @tempo begin fn:ship_order
    @Override
    public String shipOrder(Order order) {
        if (Settings.shipFails()) { // @tempo knob:ship_fails
            throw ApplicationFailure.newNonRetryableFailure("address rejected", "AddressRejected"); // @tempo fail:ship_order
        }
        return shipping.createLabel(order);
    }
    // @tempo end

    // @tempo begin fn:ship_to_address
    @Override
    public String shipToAddress(Order order, String address) {
        if (!address.matches(".*\\d{5}$")) {
            throw new AddressNotFound("no ZIP code in '" + address + "'"); // @tempo fail:ship_to_address
        }
        return shipping.createLabel(order);
    }
    // @tempo end

    // @tempo begin fn:send_confirmation
    @Override
    public void sendConfirmation(Order order) {
        email.send(order.customer(), "Your order is on its way");
    }
    // @tempo end

    // @tempo begin fn:release_inventory
    @Override
    public void releaseInventory(Order order) {
        inventory.release(order.items());
    }
    // @tempo end

    // @tempo begin fn:refund_payment
    @Override
    public void refundPayment(Order order) {
        payments.refund(order.id());
    }
    // @tempo end

    static final int UNITS = 8; // long enough to cancel, or kill the Worker, part-way

    // @tempo begin fn:pack_order
    /** Pack the items one at a time. A retry resumes from the last heartbeat's details. */
    @Override
    public int packOrder(Order order, boolean heartbeats) {
        ActivityExecutionContext context = Activity.getExecutionContext();
        int packed = context.getHeartbeatDetails(Integer.class).orElse(0);
        try {
            while (packed < UNITS) {
                warehouse.packItem(order, packed + 1);
                packed++;
                if (heartbeats) {
                    context.heartbeat(packed); // @tempo heartbeat
                }
            }
            return packed;
        // @tempo begin cancelled
        } catch (ActivityCompletionException e) {
            warehouse.unpack(order, packed); // only reached through a heartbeat
            throw e; // @tempo fail:pack_order
        // @tempo end
        }
    }
    // @tempo end
}
