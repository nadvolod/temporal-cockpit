package io.temporal.tempo.travel;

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
interface HeartbeatBookingWorkflow {
    @WorkflowMethod
    String run(Booking booking, DemoSettings settings);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class HeartbeatBookingWorkflowImpl implements HeartbeatBookingWorkflow {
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
    public String run(Booking booking, DemoSettings settings) { // @tempo run_head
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

            status = "charging";
            activities.chargeCard(booking); // @tempo call:charge_card
            compensations.add(() -> undo.refundCard(booking)); // @tempo ref:refund_card

            // Seating the group takes a while. A cancel reaches assignGroupSeats only through a heartbeat.
            status = "seating group";
            ActivityOptions.Builder slow = ActivityOptions.newBuilder()
                    .setStartToCloseTimeout(Duration.ofMinutes(2)).setRetryOptions(retry);
            if (settings.heartbeats()) { // @tempo knob:heartbeats
                slow.setHeartbeatTimeout(Duration.ofSeconds(3)); // @tempo arg:heartbeat_timeout
            }
            Workflow.newActivityStub(BookingActivities.class, slow.build())
                    .assignGroupSeats(booking, settings.heartbeats()); // @tempo call:assign_group_seats knob:heartbeats

            status = "sending itinerary";
            activities.sendItinerary(booking); // @tempo call:send_itinerary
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
