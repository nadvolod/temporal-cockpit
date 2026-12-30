package io.temporal.tempo.finance;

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
            ActivityClient client, Transfer transfer,
            DemoSettings settings, String taskQueue) {
        // Debit an account on request. One call needs no Workflow:
        // the client asks Temporal to run the Activity, and Temporal
        // schedules it, retries it and records it.
        int attempts = settings.maxAttempts(); // @tempo knob:max_attempts
        RetryOptions retry = RetryOptions.newBuilder()
                .setMaximumAttempts(attempts)
                .build();
        // @tempo begin call:debit_account
        return client.start(TransferActivities.class,
                TransferActivities::debitAccount,
                StartActivityOptions.newBuilder()
                        .setId(transfer.id())
                        .setTaskQueue(taskQueue)
                        .setStartToCloseTimeout(Duration.ofSeconds(30))
                        .setRetryOptions(retry)
                        .build(),
                transfer);
        // @tempo end
    }
    // @tempo end

    private Standalone() {
    }
}
