package io.temporal.tempo.travel;

import io.temporal.activity.ActivityOptions;
import io.temporal.common.RetryOptions;
import io.temporal.common.SearchAttributeKey;
import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;

@WorkflowInterface
interface SearchableBookingWorkflow {
    @WorkflowMethod
    String run(Booking booking, DemoSettings settings);
}

class SearchableBookingWorkflowImpl
        implements SearchableBookingWorkflow {
    // Custom Search Attributes: registered on the Namespace,
    // set by Workflows.
    // @tempo begin searchkey
    static final SearchAttributeKey<String> STATUS =
            SearchAttributeKey.forKeyword("BookingStatus");
    // @tempo end
    // @tempo begin searchkey
    static final SearchAttributeKey<Long> TOTAL =
            SearchAttributeKey.forLong("BookingTotal");
    // @tempo end
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    // @tempo begin run
    @Override
    public String run(Booking booking, DemoSettings settings) { // @tempo run_head
        int attempts = settings.maxAttempts(); // @tempo knob:max_attempts
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(attempts)
                .build();
        BookingActivities activities = Workflow.newActivityStub(
                BookingActivities.class,
                ActivityOptions.newBuilder(TIMEOUTS)
                        .setRetryOptions(retry)
                        .build());
        // Index the booking by its total once,
        // and its status at each step.
        // @tempo begin upsert
        Workflow.upsertTypedSearchAttributes(
                TOTAL.valueSet((long) booking.total()));
        // @tempo end
        setStatus("holding flight"); // @tempo upsert:"holding flight"
        activities.holdFlight(booking); // @tempo call:hold_flight

        setStatus("charging"); // @tempo upsert:charging
        activities.chargeCard(booking); // @tempo call:charge_card

        setStatus("booking hotel"); // @tempo upsert:"booking hotel"
        activities.bookHotel(booking); // @tempo call:book_hotel

        setStatus("sending itinerary"); // @tempo upsert:"sending itinerary"
        activities.sendItinerary(booking); // @tempo call:send_itinerary

        setStatus("completed"); // @tempo upsert:completed
        return "completed"; // @tempo return
    }
    // @tempo end

    // @tempo begin upserter:set_status
    void setStatus(String status) {
        // The Temporal Service stores and indexes the value with the
        // run, so Visibility can find it by status, even while no
        // Worker runs.
        Workflow.upsertTypedSearchAttributes(STATUS.valueSet(status)); // @tempo upsert
    }
    // @tempo end
}
