package io.temporal.cockpit.travel;

import io.temporal.cockpit.Industry;
import java.util.List;

/** Travel's Workflows and Activities, for the Worker. */
public final class Travel {
    public static final Industry INDUSTRY = new Industry("travel",
            List.of(BookingWorkflowImpl.class, ResumableBookingWorkflowImpl.class, NexusBookingWorkflowImpl.class),
            List.of(new BookingActivitiesImpl()));

    private Travel() {
    }
}
