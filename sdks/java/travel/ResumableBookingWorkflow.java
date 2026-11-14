package io.temporal.cockpit.travel;

import io.temporal.activity.ActivityOptions;
import io.temporal.cockpit.DemoSettings;
import io.temporal.common.RetryOptions;
import io.temporal.failure.ActivityFailure;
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

    // @cockpit begin signal:retry_with_correction
    @Override
    public void retryWithCorrection(String passport) {
        if (passport.isBlank()) {
            return; // not a correction: keep waiting
        }
        this.passport = passport;
        corrected = true;
    }
    // @cockpit end

    // @cockpit begin query:get_status
    @Override
    public String getStatus() {
        return status;
    }
    // @cockpit end

    // @cockpit begin run
    @Override
    public String run(Booking booking, DemoSettings settings) { // @cockpit run_head
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(settings.maxAttempts()) // @cockpit knob:max_attempts
                .build();
        BookingActivities activities = Workflow.newActivityStub(BookingActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS).setRetryOptions(retry).build());
        passport = booking.passport();
        status = "holding flight";
        activities.holdFlight(booking); // @cockpit call:hold_flight

        status = "charging";
        activities.chargeCard(booking); // @cockpit call:charge_card

        while (true) {
            status = "ticketing";
            try {
                activities.issueTicket(booking, passport); // @cockpit call:issue_ticket
                break;
            // @cockpit begin handler
            } catch (ActivityFailure e) {
                // Retries are used up. Park here, durably, until an operator sends a fix.
                status = "awaiting correction";
                corrected = false;
                Workflow.await(() -> corrected); // @cockpit wait
            // @cockpit end
            }
        }

        status = "sending itinerary";
        activities.sendItinerary(booking); // @cockpit call:send_itinerary
        status = "completed";
        return status; // @cockpit return
    }
    // @cockpit end
}
