package io.temporal.tempo.finance;

import static io.temporal.tempo.finance.Services.clearing;

import io.nexusrpc.handler.OperationHandler;
import io.nexusrpc.handler.OperationImpl;
import io.nexusrpc.handler.ServiceImpl;
import io.temporal.activity.ActivityInterface;
import io.temporal.activity.ActivityMethod;
import io.temporal.activity.ActivityOptions;
import io.temporal.client.WorkflowOptions;
import io.temporal.nexus.Nexus;
import io.temporal.nexus.WorkflowRunOperation;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;
import java.time.Duration;

// The clearing team's code. It runs in the clearing Namespace, on the clearing team's Worker.

@ActivityInterface
interface ClearingActivities {
    @ActivityMethod(name = "screen_sanctions")
    void screenSanctions(Transfer transfer);

    @ActivityMethod(name = "settle_funds")
    String settleFunds(Transfer transfer);
}

class ClearingActivitiesImpl implements ClearingActivities {
    // @tempo begin fn:screen_sanctions
    @Override
    public void screenSanctions(Transfer transfer) {
        clearing.screen(transfer);
    }
    // @tempo end

    // @tempo begin fn:settle_funds
    @Override
    public String settleFunds(Transfer transfer) {
        return clearing.settle(transfer);
    }
    // @tempo end
}

@WorkflowInterface
interface SettlementWorkflow {
    @WorkflowMethod
    String run(Transfer transfer);
}

class SettlementWorkflowImpl implements SettlementWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    // @tempo begin run
    @Override
    public String run(Transfer transfer) { // @tempo run_head
        ClearingActivities activities = Workflow.newActivityStub(ClearingActivities.class, TIMEOUTS);
        activities.screenSanctions(transfer); // @tempo call:screen_sanctions
        return activities.settleFunds(transfer); // @tempo call:settle_funds return
    }
    // @tempo end
}

@ServiceImpl(service = ClearingService.class)
class ClearingServiceImpl {
    // @tempo begin fn:settle
    @OperationImpl
    public OperationHandler<Transfer, String> settle() {
        return WorkflowRunOperation.fromWorkflowMethod((ctx, details, transfer) ->
                Nexus.getOperationContext().getWorkflowClient().newWorkflowStub(SettlementWorkflow.class,
                        WorkflowOptions.newBuilder().setWorkflowId("settle-" + transfer.id()).build())::run);
    }
    // @tempo end
}
