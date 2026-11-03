"""The contract between the two teams: what the clearing team offers over Nexus."""
import nexusrpc

from cockpit.industries.finance.models import Transfer


@nexusrpc.service
class ClearingService:
    settle: nexusrpc.Operation[Transfer, str]
