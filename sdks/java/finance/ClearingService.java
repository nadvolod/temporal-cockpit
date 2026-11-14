package io.temporal.cockpit.finance;

import io.nexusrpc.Operation;
import io.nexusrpc.Service;

// The contract between the two teams: what the clearing team offers over Nexus.
@Service
interface ClearingService {
    @Operation
    String settle(Transfer transfer);
}
