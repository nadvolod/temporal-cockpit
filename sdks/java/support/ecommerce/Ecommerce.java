package io.temporal.tempo.ecommerce;

import io.temporal.tempo.Industry;
import java.util.List;

/** Ecommerce's Workflows and Activities, for the Worker. */
public final class Ecommerce {
    public static final Industry INDUSTRY = new Industry("ecommerce",
            List.of(OrderWorkflowImpl.class, ResumableOrderWorkflowImpl.class, NexusOrderWorkflowImpl.class,
                    SearchableOrderWorkflowImpl.class, HeartbeatOrderWorkflowImpl.class),
            List.of(new OrderActivitiesImpl()));

    private Ecommerce() {
    }
}
