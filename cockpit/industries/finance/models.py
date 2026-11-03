from dataclasses import dataclass


@dataclass
class Transfer:
    id: str
    payee: str
    total: int
    payer: str = "ACME Corp checking ••4417"
    iban: str = "DE89370400440532013000"  # the payee's account
    notify: str = "treasury@acme.example"

    @property
    def summary(self) -> str:
        return f"to {self.payee}"
