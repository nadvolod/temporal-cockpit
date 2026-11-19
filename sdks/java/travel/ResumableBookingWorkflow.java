package io.temporal.tempo.travel;

import io.temporal.activity.ActivityOptions;
import io.temporal.common.RetryOptions;
import io.temporal.failure.ActivityFailure;
import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.QueryMethod;
import io.temporal.workflow.SignalMethod;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;

@WorkflowInterface
interface ResumableBookingWorkflow {
    @WorkflowMethod
    String run(Booking booking, DemoSettings settings);

    @SignalMethod(name = "retry_with_correction")
    void retryWithCorrection(String passport);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class ResumableBookingWorkflowImpl implements ResumableBookingWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    private String status = "received";
    private String passport = "";
    private boolean corrected = false;

    // @tempo begin signal:retry_with_correction
    @Override
    public void retryWithCorrection(String passport) {
        if (passport.isBlank()) {
            return; // not a correction: keep waiting
        }
        this.passport = passport;
        corrected = true;
    }
    // @tempo end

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
        passport = booking.passport();
        status = "holding flight";
        activities.holdFlight(booking); // @tempo call:hold_flight

        status = "charging";
        activities.chargeCard(booking); // @tempo call:charge_card

        while (true) {
            status = "ticketing";
            try {
                activities.issueTicket(booking, passport); // @tempo call:issue_ticket
                break;
            // @tempo begin handler
            } catch (ActivityFailure e) {
                // Retries are used up. Park here, durably, until an operator sends a fix.
                status = "awaiting correction";
                corrected = false;
                Workflow.await(() -> corrected); // @tempo wait
            // @tempo end
            }
        }

        status = "sending itinerary";
        activities.sendItinerary(booking); // @tempo call:send_itinerary
        status = "completed";
        return status; // @tempo return
    }
    // @tempo end
}
