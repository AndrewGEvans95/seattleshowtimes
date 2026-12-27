from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from backend.models import Showtime
from backend.scrapers.base import PACIFIC

logger = logging.getLogger(__name__)

CACHE_FILE = Path(__file__).parent.parent / "data" / "showtimes_cache.json"
INVENTORY_FILE = CACHE_FILE.with_name("egyptian_inventory.json")


def record_egyptian_inventory(show: Showtime, event_id: int, ticket_id: int, quantity: int) -> None:
    """Keep the first observation across restarts and missed scrapes."""
    key = f"{show.show_date}T{show.show_time}/{event_id}/{ticket_id}"
    now = datetime.now(timezone.utc)
    try:
        history = json.loads(INVENTORY_FILE.read_text()) if INVENTORY_FILE.exists() else {}
        # Each key begins with the local screening date.
        today = now.astimezone(PACIFIC).date().isoformat()
        history = {k: v for k, v in history.items() if k[:10] >= today}
        first = history.get(key)
        if first and quantity <= first["quantity"]:
            since = datetime.fromisoformat(first["since"])
            if since.tzinfo and since < now:
                show.sales_tracking_since = since
                show.estimated_tickets_sold = first["quantity"] - quantity
            return

        # An expanded allocation invalidates the old comparison. Start over.
        history[key] = {"since": now.isoformat(), "quantity": quantity}
        INVENTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = INVENTORY_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(history, indent=2))
        tmp.replace(INVENTORY_FILE)
        show.sales_tracking_since = now
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        logger.warning("Skipping inventory estimate for %s: %s", show.title, exc)


def _ensure_data_dir() -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)


def write_venue_cache(venue_key: str, showtimes: list[Showtime], error: str | None = None) -> None:
    _ensure_data_dir()
    cache = _read_raw()
    cache[venue_key] = {
        "showtimes": [st.model_dump(mode="json") for st in showtimes],
        "scraped_at": datetime.utcnow().isoformat() + "Z",
        "error": error,
    }
    try:
        CACHE_FILE.write_text(json.dumps(cache, default=str, indent=2))
    except OSError as e:
        logger.error("Failed to write cache: %s", e)


def _read_raw() -> dict:
    if not CACHE_FILE.exists():
        return {}
    try:
        return json.loads(CACHE_FILE.read_text())
    except (json.JSONDecodeError, OSError) as e:
        logger.error("Failed to read cache: %s", e)
        return {}


def read_all_showtimes() -> tuple[list[Showtime], dict[str, str], list[str]]:
    """Returns (showtimes, last_updated_per_venue, stale_venues)."""
    cache = _read_raw()
    all_showtimes: list[Showtime] = []
    last_updated: dict[str, str] = {}
    stale_venues: list[str] = []

    for venue_key, data in cache.items():
        last_updated[venue_key] = data.get("scraped_at", "unknown")
        if data.get("error"):
            stale_venues.append(venue_key)
        for raw in data.get("showtimes", []):
            try:
                all_showtimes.append(Showtime.model_validate(raw))
            except Exception as e:
                logger.warning("Skipping invalid showtime entry: %s", e)

    return all_showtimes, last_updated, stale_venues
