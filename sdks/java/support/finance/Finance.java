package io.temporal.tempo.finance;

import io.temporal.tempo.Industry;
import java.util.List;

/** Finance's Workflows and Activities, for the Worker. */
public final class Finance {
    public static final Industry INDUSTRY = new Industry("finance",
            List.of(TransferWorkflowImpl.class, ResumableTransferWorkflowImpl.class,
                    NexusTransferWorkflowImpl.class,
                    SearchableTransferWorkflowImpl.class, HeartbeatTransferWorkflowImpl.class),
            List.of(new TransferActivitiesImpl()));

    private Finance() {
    }
}
