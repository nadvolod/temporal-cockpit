package io.temporal.tempo.travel;

import io.temporal.tempo.Industry;
import java.util.List;

/** Travel's Workflows and Activities, for the Worker. */
public final class Travel {
    public static final Industry INDUSTRY = new Industry("travel",
            List.of(BookingWorkflowImpl.class, ResumableBookingWorkflowImpl.class, NexusBookingWorkflowImpl.class,
                    SearchableBookingWorkflowImpl.class, HeartbeatBookingWorkflowImpl.class),
            List.of(new BookingActivitiesImpl()));

    private Travel() {
    }
}
