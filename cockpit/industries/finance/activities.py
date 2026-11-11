import random

from temporalio import activity
from temporalio.exceptions import ApplicationError

from cockpit import settings
from cockpit.industries.finance.models import Transfer
from cockpit.industries.finance.services import accounts, clearing, notices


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


ALL = [hold_funds, debit_account, credit_account, send_receipt, release_hold, reverse_debit]
