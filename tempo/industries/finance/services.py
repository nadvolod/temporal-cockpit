"""Stand-ins for core banking, the clearing house and notices. Not shown on screen."""
from tempo.industries.stub import unit as _unit, work as _work


class _Accounts:
    async def hold(self, account: str, amount: int) -> None:
        await _work()

    async def release(self, account: str) -> None:
        await _work()

    async def debit(self, transfer_id: str, amount: int) -> str:
        await _work()
        return f"dbt_{transfer_id}"

    async def reverse(self, transfer_id: str) -> None:
        await _work()


class _Clearing:
    OPEN_ACCOUNTS = {"40011837", "52209164", "61873320"}

    async def account_exists(self, account: str) -> bool:
        await _work()
        return account.strip() in self.OPEN_ACCOUNTS

    async def credit(self, transfer) -> str:
        await _work()
        return f"crd_{transfer.id}"

    async def screen(self, transfer) -> None:
        await _work()

    async def settle(self, transfer) -> str:
        await _work()
        return f"stl_{transfer.id}"


class _Ledger:
    async def post(self, transfer, n: int) -> None:
        await _unit()

    async def unpost(self, transfer, posted: int) -> None:
        pass


class _Notices:
    async def send(self, to: str, subject: str) -> None:
        await _work()


accounts, clearing, ledger, notices = _Accounts(), _Clearing(), _Ledger(), _Notices()
