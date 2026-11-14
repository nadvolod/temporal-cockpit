package io.temporal.cockpit.ecommerce;

import io.temporal.cockpit.Industry;
import java.util.List;

/** Ecommerce's Workflows and Activities, for the Worker. */
public final class Ecommerce {
    public static final Industry INDUSTRY = new Industry("ecommerce",
            List.of(OrderWorkflowImpl.class, ResumableOrderWorkflowImpl.class, NexusOrderWorkflowImpl.class),
            List.of(new OrderActivitiesImpl()));

    private Ecommerce() {
    }
}
