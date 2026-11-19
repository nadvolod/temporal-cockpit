package io.temporal.tempo.travel;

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

@WorkflowInterface
interface BookingWorkflow {
    @WorkflowMethod
    String run(Booking booking, DemoSettings settings);

    @SignalMethod(name = "approve")
    void approve();

    @QueryMethod(name = "get_status")
    String getStatus();

    @UpdateMethod(name = "add_loyalty_number")
    int addLoyaltyNumber(String number);

    @UpdateValidatorMethod(updateName = "add_loyalty_number")
    void validateLoyaltyNumber(String number);
}

class BookingWorkflowImpl implements BookingWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3)) // notices a dead Worker in seconds
            .build();
    static final int MEMBER_DISCOUNT = 10; // percent off for a loyalty member

    private String status = "received";
    private boolean approved = false;
    private Booking booking;
    private String loyalty;

    // @tempo begin signal:approve
    @Override
    public void approve() {
        approved = true; // a manager signed off on the trip
    }
    // @tempo end

    // @tempo begin query:get_status
    @Override
    public String getStatus() {
        return status;
    }
    // @tempo end

    // @tempo begin update:add_loyalty_number
    @Override
    public int addLoyaltyNumber(String number) {
        loyalty = number;
        booking = booking.withTotal(booking.total() - booking.total() * MEMBER_DISCOUNT / 100);
        return booking.total();
    }
    // @tempo end

    // @tempo begin validator:add_loyalty_number
    @Override
    public void validateLoyaltyNumber(String number) {
        if (!number.matches("FF\\d{6}")) {
            throw new IllegalArgumentException(number + " is not a loyalty number like FF123456");
        }
        if (loyalty != null) {
            throw new IllegalArgumentException("a loyalty number is already on the booking");
        }
        if (!List.of("holding flight", "awaiting manager approval").contains(status)) {
            throw new IllegalArgumentException("too late, the card is already charged");
        }
    }
    // @tempo end

    // @tempo begin run
    @Override
    public String run(Booking booking, DemoSettings settings) { // @tempo run_head
        this.booking = booking;
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(settings.maxAttempts()) // @tempo knob:max_attempts
                .build();
        BookingActivities activities = Workflow.newActivityStub(BookingActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS).setRetryOptions(retry).build());
        BookingActivities undo = Workflow.newActivityStub(BookingActivities.class, TIMEOUTS);
        List<Runnable> compensations = new ArrayList<>();
        try {
            status = "holding flight";
            activities.holdFlight(booking); // @tempo call:hold_flight
            compensations.add(() -> undo.releaseFlight(booking)); // @tempo ref:release_flight

            if (booking.total() > settings.approvalThreshold()) { // @tempo knob:approval_threshold
                status = "awaiting manager approval";
                Workflow.await(() -> approved); // @tempo wait
            }

            status = "charging";
            activities.chargeCard(booking); // @tempo call:charge_card
            compensations.add(() -> undo.refundCard(booking)); // @tempo ref:refund_card

            status = "booking hotel";
            activities.bookHotel(booking); // @tempo call:book_hotel

            status = "sending itinerary";
            activities.sendItinerary(booking); // @tempo call:send_itinerary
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
