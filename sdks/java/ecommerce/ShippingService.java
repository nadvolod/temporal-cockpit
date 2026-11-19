package io.temporal.tempo.ecommerce;

import io.nexusrpc.Operation;
import io.nexusrpc.Service;

// The contract between the two teams: what the shipping team offers over Nexus.
@Service
interface ShippingService {
    @Operation
    String ship(Order order);
}
