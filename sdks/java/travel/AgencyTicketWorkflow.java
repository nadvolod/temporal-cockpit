package io.temporal.tempo.travel;

import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.NexusServiceOptions;
import io.temporal.workflow.QueryMethod;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;

// The travel agency team's code. It runs in its own Namespace, on its own Worker.
// It calls the airline team through the same Endpoint the bookings team calls. Whether that call
// is let through is up to the Endpoint's allowlist, not to this code.
@WorkflowInterface
interface AgencyTicketWorkflow {
    @WorkflowMethod
    String run(Booking booking, DemoSettings settings);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class AgencyTicketWorkflowImpl implements AgencyTicketWorkflow {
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
        // Another team, another Namespace: the airline Endpoint is all it knows.
        status = "ticketing";
        TicketingService ticketingService = Workflow.newNexusServiceStub(TicketingService.class,
                NexusServiceOptions.newBuilder().setEndpoint("tempo-airline").build());
        ticketingService.ticket(booking); // @tempo op:ticket
        status = "completed";
        return status; // @tempo return
    }
    // @tempo end
}
