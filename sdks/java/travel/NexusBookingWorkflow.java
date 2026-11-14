package io.temporal.cockpit.travel;

import io.temporal.activity.ActivityOptions;
import io.temporal.cockpit.DemoSettings;
import io.temporal.common.RetryOptions;
import io.temporal.workflow.NexusServiceOptions;
import io.temporal.workflow.QueryMethod;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;

@WorkflowInterface
interface NexusBookingWorkflow {
    @WorkflowMethod
    String run(Booking booking, DemoSettings settings);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class NexusBookingWorkflowImpl implements NexusBookingWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    private String status = "received";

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
        status = "holding flight";
        activities.holdFlight(booking); // @cockpit call:hold_flight

        status = "charging";
        activities.chargeCard(booking); // @cockpit call:charge_card

        // Ticketing belongs to the airline team, in another Namespace. Call it through its Endpoint.
        status = "ticketing";
        TicketingService ticketingService = Workflow.newNexusServiceStub(TicketingService.class,
                NexusServiceOptions.newBuilder().setEndpoint("airline").build());
        ticketingService.ticket(booking); // @cockpit op:ticket

        status = "sending itinerary";
        activities.sendItinerary(booking); // @cockpit call:send_itinerary
        status = "completed";
        return status; // @cockpit return
    }
    // @cockpit end
}
