"""Stand-ins for inventory, payments, shipping and email. Not shown on screen."""
from tempo.industries.stub import unit as _unit, work as _work


class _Inventory:
    async def reserve(self, items: list[str]) -> None:
        await _work()

    async def release(self, items: list[str]) -> None:
        await _work()


class _Payments:
    async def charge(self, order_id: str, amount: int) -> str:
        await _work()
        return f"ch_{order_id}"

    async def refund(self, order_id: str) -> None:
        await _work()


class _Shipping:
    async def create_label(self, order) -> str:
        await _work()
        return f"lbl_{order.id}"

    async def schedule_pickup(self, label: str) -> str:
        await _work()
        return f"pickup_{label}"


class _Warehouse:
    async def pack_item(self, order, n: int) -> None:
        await _unit()

    async def unpack(self, order, packed: int) -> None:
        pass


class _Email:
    async def send(self, to: str, subject: str) -> None:
        await _work()


inventory, payments, shipping, warehouse, email = _Inventory(), _Payments(), _Shipping(), _Warehouse(), _Email()
