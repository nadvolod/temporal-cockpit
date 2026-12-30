"""Stand-ins for the airline's booking system, hotels, the card network and email. Not shown on screen."""
from tempo.industries.stub import unit as _unit, work as _work


class _Flights:
    async def hold(self, route: str) -> None:
        await _work()

    async def release(self, route: str) -> None:
        await _work()

    async def ticket(self, booking_id: str, passport: str) -> str:
        await _work()
        return f"tkt_{booking_id}"

    async def confirm_seat(self, booking) -> str:
        await _work()
        return f"seat_{booking.id}"


class _Hotels:
    async def book(self, booking) -> str:
        await _work()
        return f"htl_{booking.id}"


class _Cards:
    async def charge(self, booking_id: str, amount: int) -> str:
        await _work()
        return f"ch_{booking_id}"

    async def refund(self, booking_id: str) -> None:
        await _work()


class _Seats:
    async def assign(self, booking, n: int) -> None:
        await _unit()

    async def release(self, booking, seated: int) -> None:
        pass


class _Email:
    async def send(self, to: str, subject: str) -> None:
        await _work()


flights, hotels, cards, seats, email = _Flights(), _Hotels(), _Cards(), _Seats(), _Email()
