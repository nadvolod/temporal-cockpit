package io.temporal.tempo.travel;

import io.temporal.client.ActivityClient;
import io.temporal.client.ActivityHandle;
import io.temporal.client.StartActivityOptions;
import io.temporal.common.RetryOptions;
import io.temporal.tempo.DemoSettings;
import java.time.Duration;

/**
 * A Standalone Activity: one Activity a client starts, with no Workflow
 * around it.
 */
final class Standalone {
    // @tempo begin fn:run_standalone
    static ActivityHandle<String> runStandalone(
            ActivityClient client, Booking booking,
            DemoSettings settings, String taskQueue) {
        // Charge the card on file. One call needs no Workflow:
        // the client asks Temporal to run the Activity, and Temporal
        // schedules it, retries it and records it.
        int attempts = settings.maxAttempts(); // @tempo knob:max_attempts
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(attempts)
                .build();
        // @tempo begin call:charge_card
        return client.start(BookingActivities.class,
                BookingActivities::chargeCard,
                StartActivityOptions.newBuilder()
                        .setId(booking.id())
                        .setTaskQueue(taskQueue)
                        .setStartToCloseTimeout(Duration.ofSeconds(30))
                        .setRetryOptions(retry)
                        .build(),
                booking);
        // @tempo end
    }
    // @tempo end

    private Standalone() {
    }
}
