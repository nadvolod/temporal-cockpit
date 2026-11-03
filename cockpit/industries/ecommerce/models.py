from dataclasses import dataclass


@dataclass
class Order:
    id: str
    items: list[str]
    total: int
    customer: str = "customer@example.com"
    address: str = "742 Evergreen Terrace, Springfield 97403"

    @property
    def summary(self) -> str:
        return ", ".join(self.items)
