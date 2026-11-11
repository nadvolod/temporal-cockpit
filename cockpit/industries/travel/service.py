"""The contract between the two teams: what the airline team offers over Nexus."""
import nexusrpc

from cockpit.industries.travel.models import Booking


@nexusrpc.service
class TicketingService:
    ticket: nexusrpc.Operation[Booking, str]
