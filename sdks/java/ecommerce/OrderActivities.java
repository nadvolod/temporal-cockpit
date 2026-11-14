package io.temporal.cockpit.ecommerce;

import static io.temporal.cockpit.ecommerce.Services.email;
import static io.temporal.cockpit.ecommerce.Services.inventory;
import static io.temporal.cockpit.ecommerce.Services.payments;
import static io.temporal.cockpit.ecommerce.Services.shipping;

import io.temporal.activity.ActivityInterface;
import io.temporal.activity.ActivityMethod;
import io.temporal.cockpit.Settings;
import io.temporal.failure.ApplicationFailure;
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
    // @cockpit begin fn:reserve_inventory
    @Override
    public void reserveInventory(Order order) {
        inventory.reserve(order.items());
    }
    // @cockpit end

    // @cockpit begin fn:charge_payment
    @Override
    public String chargePayment(Order order) {
        if (ThreadLocalRandom.current().nextDouble() < Settings.paymentFailureRate()) { // @cockpit knob:payment_failure_rate
            throw new PaymentGatewayError("gateway timeout"); // @cockpit fail:charge_payment
        }
        return payments.charge(order.id(), order.total());
    }
    // @cockpit end

    // @cockpit begin fn:ship_order
    @Override
    public String shipOrder(Order order) {
        if (Settings.shipFails()) { // @cockpit knob:ship_fails
            throw ApplicationFailure.newNonRetryableFailure("address rejected", "AddressRejected"); // @cockpit fail:ship_order
        }
        return shipping.createLabel(order);
    }
    // @cockpit end

    // @cockpit begin fn:ship_to_address
    @Override
    public String shipToAddress(Order order, String address) {
        if (!address.matches(".*\\d{5}$")) {
            throw new AddressNotFound("no ZIP code in '" + address + "'"); // @cockpit fail:ship_to_address
        }
        return shipping.createLabel(order);
    }
    // @cockpit end

    // @cockpit begin fn:send_confirmation
    @Override
    public void sendConfirmation(Order order) {
        email.send(order.customer(), "Your order is on its way");
    }
    // @cockpit end

    // @cockpit begin fn:release_inventory
    @Override
    public void releaseInventory(Order order) {
        inventory.release(order.items());
    }
    // @cockpit end

    // @cockpit begin fn:refund_payment
    @Override
    public void refundPayment(Order order) {
        payments.refund(order.id());
    }
    // @cockpit end
}
