package io.temporal.cockpit.travel;

import io.nexusrpc.Operation;
import io.nexusrpc.Service;

// The contract between the two teams: what the airline team offers over Nexus.
@Service
interface TicketingService {
    @Operation
    String ticket(Booking booking);
}
