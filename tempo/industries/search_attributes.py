"""Registers the custom Search Attributes the Search Attributes Lesson's Workflows set."""
from temporalio.api.enums.v1 import IndexedValueType
from temporalio.api.operatorservice.v1 import AddSearchAttributesRequest, ListSearchAttributesRequest
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from tempo.industries import Industry


async def ensure(client: Client, industries: list[Industry]) -> list[str]:
    """Safe on every start: it adds only the ones the Namespace lacks. Returns the names it added."""
    ns = client.namespace
    have = await client.operator_service.list_search_attributes(ListSearchAttributesRequest(namespace=ns))
    known = set(have.custom_attributes) | set(have.system_attributes)
    missing = {k.name: IndexedValueType.ValueType(int(k.indexed_value_type))
               for i in industries for k in i.search_attributes if k.name not in known}
    if not missing:
        return []
    try:
        await client.operator_service.add_search_attributes(
            AddSearchAttributesRequest(namespace=ns, search_attributes=missing))
    except RPCError as err:
        if err.status != RPCStatusCode.ALREADY_EXISTS:  # another Tempo got there first
            raise
    return sorted(missing)
