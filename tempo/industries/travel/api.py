"""The hotel's rate API. Tempo serves a stand-in for it at TEMPO_API_URL that answers after a delay."""
import os

import httpx
from temporalio import activity

from tempo.industries.travel.models import Booking

API = os.environ.get("TEMPO_API_URL", "http://127.0.0.1:8000/api/demo")
# one client for every call, with no cap on open connections: 1,000 calls may wait at once
http = httpx.AsyncClient(timeout=60, limits=httpx.Limits(max_connections=None))


@activity.defn
async def check_hotel_rates(booking: Booking) -> str:
    response = await http.get(f"{API}/hotel-rates", params={"id": booking.id, "total": booking.total})
    response.raise_for_status()
    return response.json()["result"]
