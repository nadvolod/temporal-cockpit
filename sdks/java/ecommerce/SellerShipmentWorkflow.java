package io.temporal.tempo.ecommerce;

import io.temporal.tempo.DemoSettings;
import io.temporal.workflow.NexusServiceOptions;
import io.temporal.workflow.QueryMethod;
import io.temporal.workflow.Workflow;
import io.temporal.workflow.WorkflowInterface;
import io.temporal.workflow.WorkflowMethod;

// The marketplace sellers team's code. It runs in its own Namespace, on its own Worker.
// It calls the shipping team through the same Endpoint the orders team calls. Whether that call
// is let through is up to the Endpoint's allowlist, not to this code.
@WorkflowInterface
interface SellerShipmentWorkflow {
    @WorkflowMethod
    String run(Order order, DemoSettings settings);

    @QueryMethod(name = "get_status")
    String getStatus();
}

class SellerShipmentWorkflowImpl implements SellerShipmentWorkflow {
    private String status = "received";

    // @tempo begin query:get_status
    @Override
    public String getStatus() {
        return status;
    }
    // @tempo end

    // @tempo begin run
    @Override
    public String run(Order order, DemoSettings settings) { // @tempo run_head
        // Another team, another Namespace: the shipping Endpoint is all it knows.
        status = "shipping";
        ShippingService shippingService = Workflow.newNexusServiceStub(ShippingService.class,
                NexusServiceOptions.newBuilder().setEndpoint("tempo-shipping").build());
        shippingService.ship(order); // @tempo op:ship
        status = "completed";
        return status; // @tempo return
    }
    // @tempo end
}
