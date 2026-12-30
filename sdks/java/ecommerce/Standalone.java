package io.temporal.tempo.ecommerce;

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
            ActivityClient client, Order order,
            DemoSettings settings, String taskQueue) {
        // Charge a saved card. One call needs no Workflow:
        // the client asks Temporal to run the Activity, and Temporal
        // schedules it, retries it and records it.
        int attempts = settings.maxAttempts(); // @tempo knob:max_attempts
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(attempts)
                .build();
        // @tempo begin call:charge_payment
        return client.start(OrderActivities.class,
                OrderActivities::chargePayment,
                StartActivityOptions.newBuilder()
                        .setId(order.id())
                        .setTaskQueue(taskQueue)
                        .setStartToCloseTimeout(Duration.ofSeconds(30))
                        .setRetryOptions(retry)
                        .build(),
                order);
        // @tempo end
    }
    // @tempo end

    private Standalone() {
    }
}
