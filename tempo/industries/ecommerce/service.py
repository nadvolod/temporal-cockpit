"""The contract between the two teams: what the shipping team offers over Nexus."""
import nexusrpc

from tempo.industries.ecommerce.models import Order


@nexusrpc.service
class ShippingService:
    ship: nexusrpc.Operation[Order, str]
