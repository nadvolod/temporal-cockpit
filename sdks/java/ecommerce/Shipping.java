package io.temporal.cockpit.ecommerce;

import static io.temporal.cockpit.ecommerce.Services.shipping;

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

// The shipping team's code. It runs in the shipping Namespace, on the shipping team's Worker.

@ActivityInterface
interface ShippingActivities {
    @ActivityMethod(name = "create_label")
    String createLabel(Order order);

    @ActivityMethod(name = "schedule_pickup")
    String schedulePickup(String label);
}

class ShippingActivitiesImpl implements ShippingActivities {
    // @cockpit begin fn:create_label
    @Override
    public String createLabel(Order order) {
        return shipping.createLabel(order);
    }
    // @cockpit end

    // @cockpit begin fn:schedule_pickup
    @Override
    public String schedulePickup(String label) {
        return shipping.schedulePickup(label);
    }
    // @cockpit end
}

@WorkflowInterface
interface ShipmentWorkflow {
    @WorkflowMethod
    String run(Order order);
}

class ShipmentWorkflowImpl implements ShipmentWorkflow {
    static final ActivityOptions TIMEOUTS = ActivityOptions.newBuilder()
            .setStartToCloseTimeout(Duration.ofSeconds(30))
            .setHeartbeatTimeout(Duration.ofSeconds(3))
            .build();

    // @cockpit begin run
    @Override
    public String run(Order order) { // @cockpit run_head
        ShippingActivities activities = Workflow.newActivityStub(ShippingActivities.class, TIMEOUTS);
        String label = activities.createLabel(order); // @cockpit call:create_label
        return activities.schedulePickup(label); // @cockpit call:schedule_pickup return
    }
    // @cockpit end
}

@ServiceImpl(service = ShippingService.class)
class ShippingServiceImpl {
    // @cockpit begin fn:ship
    @OperationImpl
    public OperationHandler<Order, String> ship() {
        return WorkflowRunOperation.fromWorkflowMethod((ctx, details, order) ->
                Nexus.getOperationContext().getWorkflowClient().newWorkflowStub(ShipmentWorkflow.class,
                        WorkflowOptions.newBuilder().setWorkflowId("ship-" + order.id()).build())::run);
    }
    // @cockpit end
}
