package io.temporal.cockpit.travel;

import static io.temporal.cockpit.travel.Services.flights;

import io.nexusrpc.handler.OperationHandler;
import io.nexusrpc.handler.OperationImpl;
import io.nexusrpc.handler.ServiceImpl;
import io.temporal.activity.ActivityInterface;
import io.temporal.activity.ActivityMethod;
import io.temporal.activity.ActivityOptions;
import io.temporal.client.WorkflowOptions;
import io.temporal.nexus.Nexus;
import io.temporal.nexus.WorkflowRunOperation;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;

// The airline team's code. It runs in the airline Namespace, on the airline team's Worker.

@ActivityInterface
interface AirlineActivities {
    @ActivityMethod(name = "confirm_seat")
    String confirmSeat(Booking booking);

    @ActivityMethod(name = "issue_eticket")
    String issueEticket(Booking booking);
}

class AirlineActivitiesImpl implements AirlineActivities {
    // @cockpit begin fn:confirm_seat
    @Override
    public String confirmSeat(Booking booking) {
        return flights.confirmSeat(booking);
    }
    // @cockpit end

    // @cockpit begin fn:issue_eticket
    @Override
    public String issueEticket(Booking booking) {
        return flights.ticket(booking.id(), booking.passport());
    }
    // @cockpit end
}

@WorkflowInterface
interface TicketWorkflow {
    @WorkflowMethod
    String run(Booking booking);
}

class TicketWorkflowImpl implements TicketWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    // @cockpit begin run
    @Override
    public String run(Booking booking) { // @cockpit run_head
        AirlineActivities activities = Workflow.newActivityStub(AirlineActivities.class, TIMEOUTS);
        activities.confirmSeat(booking); // @cockpit call:confirm_seat
        return activities.issueEticket(booking); // @cockpit call:issue_eticket return
    }
    // @cockpit end
}

@ServiceImpl(service = TicketingService.class)
class TicketingServiceImpl {
    // @cockpit begin fn:ticket
    @OperationImpl
    public OperationHandler<Booking, String> ticket() {
        return WorkflowRunOperation.fromWorkflowMethod((ctx, details, booking) ->
                Nexus.getOperationContext().getWorkflowClient().newWorkflowStub(TicketWorkflow.class,
                        WorkflowOptions.newBuilder().setWorkflowId("ticket-" + booking.id()).build())::run);
    }
    // @cockpit end
}
