package io.temporal.tempo;

import io.temporal.client.WorkflowClient;
import io.temporal.serviceclient.WorkflowServiceStubs;
import io.temporal.serviceclient.WorkflowServiceStubsOptions;
import io.temporal.worker.Worker;
import io.temporal.worker.WorkerFactory;
import io.temporal.worker.WorkerFactoryOptions;
import io.temporal.worker.WorkerOptions;
import java.time.Duration;

public class TempoWorker {
    static final String TASK_QUEUE = "tempo";

    // @tempo begin fn:main
    public static void main(String[] args) {
        // The Worker talks to Temporal through Tempo proxy, which paces its polls,
        // and publishes its metrics (slots in use, Workflows cached) for Tempo to read
        WorkflowServiceStubs service = WorkflowServiceStubs.newServiceStubs(
                WorkflowServiceStubsOptions.newBuilder()
                        .setTarget(System.getenv().getOrDefault("TEMPO_PROXY", "127.0.0.1:7234"))
                        .setMetricsScope(Metrics.serve(System.getenv().getOrDefault("TEMPO_WORKER_METRICS", "127.0.0.1:7235")))
                        .build());
        WorkflowClient client = WorkflowClient.newInstance(service);
        String settingsUrl = System.getenv().getOrDefault("TEMPO_SETTINGS_URL", "http://127.0.0.1:8000/api/settings");
        Settings.load(settingsUrl);
        WorkerFactory factory = WorkerFactory.newInstance(client, WorkerFactoryOptions.newBuilder()
                // how many Workflows stay in memory between tasks; a sleeping one is evicted when the cache is full
                .setWorkflowCacheSize(Settings.workflowCacheSize()) // @tempo knob:workflow_cache_size
                .build());
        Worker worker = factory.newWorker(TASK_QUEUE, WorkerOptions.newBuilder()
                // every Activity must arrive by polling, so Step mode can pace it
                .setDisableEagerExecution(true)
                // Step mode may hold a Workflow task for minutes
                .setStickyQueueScheduleToStartTimeout(Duration.ofMinutes(30))
                // a bulk run opens 1,000 API calls at once; the default would run 200 and queue the rest
                .setMaxConcurrentActivityExecutionSize(1000) // @tempo arg:max_concurrent_activities
                .build());
        // one Worker runs every Industry, so switching needs no restart
        for (Industry industry : Industries.load()) {
            worker.registerWorkflowImplementationTypes(industry.workflows().toArray(Class<?>[]::new));
            worker.registerActivitiesImplementations(industry.activities().toArray());
        }
        Settings.follow(settingsUrl);
        factory.start();
    }
    // @tempo end
}
