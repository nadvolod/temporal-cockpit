from dataclasses import dataclass


@dataclass
class Transfer:
    id: str
    payee: str
    total: int
    payer: str = "ACME Corp checking ••4417"
    payee_account: str = "40011837"  # the account number at the receiving bank
    notify: str = "treasury@acme.example"

    @property
    def summary(self) -> str:
        return f"to {self.payee}"
