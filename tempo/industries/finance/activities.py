import asyncio
import random

from temporalio import activity
from temporalio.exceptions import ApplicationError

from tempo import settings
from tempo.industries.finance.models import Transfer
from tempo.industries.finance.services import accounts, clearing, ledger, notices


class CoreBankingTimeout(Exception):
    pass


class AccountNotFound(Exception):
    pass


@activity.defn
async def hold_funds(transfer: Transfer) -> None:
    await accounts.hold(transfer.payer, transfer.total)


@activity.defn
async def debit_account(transfer: Transfer) -> str:
    if random.random() < settings.payment_failure_rate:
        raise CoreBankingTimeout("core banking timeout")
    return await accounts.debit(transfer.id, transfer.total)


@activity.defn
async def credit_account(transfer: Transfer) -> str:
    if settings.ship_fails:
        raise ApplicationError("receiving bank rejected the credit", non_retryable=True)
    return await clearing.credit(transfer)


@activity.defn
async def credit_payee_account(transfer: Transfer, account: str) -> str:
    if not await clearing.account_exists(account):
        raise AccountNotFound(f"the receiving bank has no account {account}")
    return await clearing.credit(transfer)


@activity.defn
async def send_receipt(transfer: Transfer) -> None:
    await notices.send(transfer.notify, "Your transfer has been sent")


@activity.defn
async def release_hold(transfer: Transfer) -> None:
    await accounts.release(transfer.payer)


@activity.defn
async def reverse_debit(transfer: Transfer) -> None:
    await accounts.reverse(transfer.id)


UNITS = 8  # long enough to cancel, or kill the Worker, part-way


@activity.defn
async def post_ledger_entries(transfer: Transfer, heartbeats: bool) -> int:
    """Post the ledger entries one at a time. A retry resumes from the last heartbeat's details."""
    details = activity.info().heartbeat_details
    posted = details[0] if details else 0
    try:
        while posted < UNITS:
            await ledger.post(transfer, posted + 1)
            posted += 1
            if heartbeats:
                activity.heartbeat(posted)  # alive, and this far: the reply carries any cancel
        return posted
    except asyncio.CancelledError:
        await ledger.unpost(transfer, posted)  # only reached through a heartbeat
        raise


ALL = [hold_funds, debit_account, credit_account, send_receipt, release_hold, reverse_debit]
