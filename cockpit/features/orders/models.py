from dataclasses import dataclass


@dataclass
class Order:
    id: str
    items: list[str]
    total: int
    customer: str = "customer@example.com"
    address: str = "742 Evergreen Terrace, Springfield 97403"


@dataclass
class DemoSettings:
    max_attempts: int = 5
    approval_threshold: int = 500
