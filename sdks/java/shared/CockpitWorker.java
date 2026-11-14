package io.temporal.cockpit;

import io.temporal.client.WorkflowClient;
import io.temporal.serviceclient.WorkflowServiceStubs;
import io.temporal.serviceclient.WorkflowServiceStubsOptions;
import io.temporal.worker.Worker;
import io.temporal.worker.WorkerFactory;
import io.temporal.worker.WorkerOptions;
import java.time.Duration;

public class CockpitWorker {
    static final String TASK_QUEUE = "cockpit";

    // @cockpit begin fn:main
    public static void main(String[] args) {
        // The Worker talks to Temporal through the Cockpit proxy, which paces its polls
        WorkflowServiceStubs service = WorkflowServiceStubs.newServiceStubs(
                WorkflowServiceStubsOptions.newBuilder()
                        .setTarget(System.getenv().getOrDefault("COCKPIT_PROXY", "127.0.0.1:7234"))
                        .build());
        WorkflowClient client = WorkflowClient.newInstance(service);
        WorkerFactory factory = WorkerFactory.newInstance(client);
        Worker worker = factory.newWorker(TASK_QUEUE, WorkerOptions.newBuilder()
                // every Activity must arrive by polling, so Step mode can pace it
                .setDisableEagerExecution(true)
                // Step mode may hold a Workflow task for minutes
                .setStickyQueueScheduleToStartTimeout(Duration.ofMinutes(30))
                .build());
        // one Worker runs every Industry, so switching needs no restart
        for (Industry industry : Industries.load()) {
            worker.registerWorkflowImplementationTypes(industry.workflows().toArray(Class<?>[]::new));
            worker.registerActivitiesImplementations(industry.activities().toArray());
        }
        Settings.follow(System.getenv().getOrDefault(
                "COCKPIT_SETTINGS_URL", "http://127.0.0.1:8000/api/settings"));
        factory.start();
    }
    // @cockpit end
}
