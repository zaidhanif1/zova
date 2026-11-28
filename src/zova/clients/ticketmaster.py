"""Read-only Ticketmaster requests, independent of the web API."""

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx

from zova.models import ActivityCandidate

TICKETMASTER_URL = "https://app.ticketmaster.com/discovery/v2/events.json"


async def fetch_ticketmaster_events(
    city: str,
    **kwargs,
) -> list[ActivityCandidate]:
    """Fetch a search response and turn its events into candidates."""

    payload = await fetch_ticketmaster_payload(city, **kwargs)
    return normalize_ticketmaster_payload(payload)


async def fetch_ticketmaster_payload(city: str, **kwargs) -> dict:
    """Fetch the provider JSON object used by the browser search."""

    params: dict[str, str | int | float] = {"apikey": kwargs.get("api_key"), "city": city}

    keyword = (kwargs.get("keyword") or "").strip()

    if keyword:
        params["keyword"] = keyword

    for name, value in {
        "stateCode": kwargs.get("state_code"),
        "countryCode": kwargs.get("country_code"),
        "postalCode": kwargs.get("postal_code"),
    }.items():
        if value and value.strip():
            params[name] = value.strip()

    if kwargs.get("radius") is not None:
        params["radius"] = kwargs.get("radius")

    if kwargs.get("size") is not None:
        params["size"] = kwargs.get("size")

    if kwargs.get("start_date") is not None or kwargs.get("end_date") is not None:
        if (
            kwargs.get("start_date") is not None
            and kwargs.get("end_date") is not None
            and kwargs.get("start_date") > kwargs.get("end_date")
        ):
            raise ValueError("End date must be on or after start date")

        # These are event-local calendar bounds, not UTC instants. Include the full end day.
        start = (
            f"{kwargs.get('start_date').isoformat()}T00:00:00"
            if kwargs.get("start_date") is not None
            else "*"
        )
        end = (
            f"{kwargs.get('end_date').isoformat()}T23:59:59"
            if kwargs.get("end_date") is not None
            else "*"
        )
        params["localStartDateTime"] = f"{start},{end}"

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(TICKETMASTER_URL, params=params)
        response.raise_for_status()
        payload = response.json()

    if not isinstance(payload, dict):
        raise ValueError("Ticketmaster response must be a JSON object")

    return payload


def normalize_ticketmaster_payload(payload: dict) -> list[ActivityCandidate]:
    """Read the search results and normalize each event in order."""

    embedded = payload.get("_embedded", {})
    if not isinstance(embedded, dict):
        raise ValueError("Ticketmaster _embedded must be an object")

    events = embedded.get("events", [])
    if not isinstance(events, list):
        raise ValueError("Ticketmaster events must be a list")

    candidates = []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Each Ticketmaster event must be an object")

        candidate = normalize_ticketmaster_event(event)
        candidates.append(candidate)

    return candidates


def normalize_ticketmaster_event(event: dict) -> ActivityCandidate:
    """Read one provider event and build one candidate."""

    event_id = event.get("id")
    title = event.get("name")

    dates = event.get("dates") or {}
    start = dates.get("start") or {}
    for flag in ("dateTBD", "dateTBA", "timeTBA", "noSpecificTime"):
        if start.get(flag):
            raise ValueError("Event has no specific start date/time")

    utc_start = start.get("dateTime")
    embedded = event.get("_embedded") or {}
    venues = embedded.get("venues") or []
    venue = {}
    if venues:
        venue = venues[0]

    timezone = dates.get("timezone") or venue.get("timezone")
    city_details = venue.get("city") or {}
    city = city_details.get("name")

    if not event_id or not title or not utc_start or not timezone or not city:
        raise ValueError("Event is missing required fields")

    starts_at = datetime.fromisoformat(utc_start)
    if starts_at.tzinfo is None:
        raise ValueError("Event start must include a timezone offset")
    starts_at = starts_at.astimezone(ZoneInfo(timezone))

    classifications = event.get("classifications") or []
    classification = {}
    if classifications:
        classification = classifications[0]
        for item in classifications:
            if item.get("primary"):
                classification = item
                break

    categories = []
    for key in ("segment", "genre", "subGenre"):
        category = classification.get(key) or {}
        name = category.get("name")
        if name is not None and name != "Undefined":
            categories.append(name)

    usd_prices = []
    for price in event.get("priceRanges") or []:
        minimum = price.get("min")
        if price.get("currency") == "USD" and minimum is not None:
            usd_prices.append(Decimal(str(minimum)))

    min_listed_price = min(usd_prices, default=None)

    coords = venue.get("location") or {}
    latitude = None
    longitude = None
    if "latitude" in coords:
        latitude = float(coords["latitude"])
    if "longitude" in coords:
        longitude = float(coords["longitude"])

    status = dates.get("status") or {}

    
    return ActivityCandidate(
        id=f"ticketmaster:{event_id}",
        title=title,
        destination=city,
        categories=tuple(categories),
        starts_at=starts_at,
        venue_name=venue.get("name"),
        latitude=latitude,
        longitude=longitude,
        min_listed_price=min_listed_price,
        url=event.get("url"),
        status=status.get("code"),
    )
