import asyncio
import random
import re

from temporalio import activity
from temporalio.exceptions import ApplicationError

from tempo import settings
from tempo.industries.ecommerce.models import Order
from tempo.industries.ecommerce.services import email, inventory, payments, shipping, warehouse


class PaymentGatewayError(Exception):
    pass


class AddressNotFound(Exception):
    pass


@activity.defn
async def reserve_inventory(order: Order) -> None:
    await inventory.reserve(order.items)


@activity.defn
async def charge_payment(order: Order) -> str:
    if random.random() < settings.payment_failure_rate:
        raise PaymentGatewayError("gateway timeout")
    return await payments.charge(order.id, order.total)


@activity.defn
async def ship_order(order: Order) -> str:
    if settings.ship_fails:
        raise ApplicationError("address rejected", non_retryable=True)
    return await shipping.create_label(order)


@activity.defn
async def ship_to_address(order: Order, address: str) -> str:
    if not re.search(r"\d{5}$", address):
        raise AddressNotFound(f"no ZIP code in '{address}'")
    return await shipping.create_label(order)


@activity.defn
async def send_confirmation(order: Order) -> None:
    await email.send(order.customer, "Your order is on its way")


@activity.defn
async def release_inventory(order: Order) -> None:
    await inventory.release(order.items)


@activity.defn
async def refund_payment(order: Order) -> None:
    await payments.refund(order.id)


UNITS = 8  # long enough to cancel, or kill the Worker, part-way


@activity.defn
async def pack_order(order: Order, heartbeats: bool) -> int:
    """Pack the items one at a time. A retry resumes from the last heartbeat's details."""
    details = activity.info().heartbeat_details
    packed = details[0] if details else 0
    try:
        while packed < UNITS:
            await warehouse.pack_item(order, packed + 1)
            packed += 1
            if heartbeats:
                activity.heartbeat(packed)  # alive, and this far: the reply carries any cancel
        return packed
    except asyncio.CancelledError:
        await warehouse.unpack(order, packed)  # only reached through a heartbeat
        raise


ALL = [reserve_inventory, charge_payment, ship_order, send_confirmation, release_inventory, refund_payment]
