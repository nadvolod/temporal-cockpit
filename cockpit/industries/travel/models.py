from dataclasses import dataclass


@dataclass
class Booking:
    id: str
    route: str
    nights: int
    total: int
    traveler: str = "traveler@example.com"
    passport: str = "567812349"

    @property
    def summary(self) -> str:
        return f"{self.route} · {self.nights} night{'s' if self.nights != 1 else ''}"
