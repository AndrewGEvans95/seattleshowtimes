from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import unquote, urlsplit

import requests
from bs4 import BeautifulSoup

from backend.models import Showtime, Venue
from backend.scrapers.base import BaseScraper, pacific_today, parse_12h_time

# Captions include e.g. "SAT // 12.26 // MIDNIGHT" and "Friday // 1.1.27 // 4:20 PM".
SCREENING = re.compile(
    r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{4}|\d{2}))?\s*//\s*"
    r"(midnight|noon|(?:1[0-2]|0?[1-9])(?::\d{2})?\s*[ap]m)\b",
    re.IGNORECASE,
)


def _screening_datetime(caption: str, today: date) -> datetime | None:
    match = SCREENING.search(caption)
    if not match:
        return None
    month_text, day, year, clock = match.groups()
    month = int(month_text)
    if year:
        show_year = int(year) + (2000 if len(year) == 2 else 0)
    else:
        # Yearless listings can cross New Year's in either direction at midnight.
        show_year = today.year
        if today.month == 12 and month == 1:
            show_year += 1
        elif today.month == 1 and month == 12:
            show_year -= 1
    try:
        show_date = date(show_year, month, int(day))
    except ValueError:
        return None

    if clock.lower() == "midnight":
        # A Saturday midnight movie follows Saturday's evening screenings.
        return datetime.combine(show_date + timedelta(days=1), time.min)
    show_time = time(12) if clock.lower() == "noon" else parse_12h_time(clock)
    return datetime.combine(show_date, show_time) if show_time else None


def _ticket_title(url: str) -> str:
    # WFLM's posters have empty alt text. Both ticket providers put the
    # event title in the final URL component, even for JS-only ticket pages.
    slug = unquote(urlsplit(url).path.rstrip("/").split("/")[-1])
    slug = re.sub(r"-tickets$", "", slug, flags=re.I)
    slug = re.sub(r"^midnight-movie-+", "", slug, flags=re.I)
    slug = re.sub(r"--(\d{4})-$", r" (\1)", slug)
    title = re.sub(r"[-_]+", " ", slug).strip()
    return title.title() if title.islower() or title.isupper() else title


class EgyptianScraper(BaseScraper):
    venue = Venue.EGYPTIAN
    source_url = "https://www.wflmseattle.com/coming-soon"

    async def scrape(self) -> list[Showtime]:
        response = await asyncio.to_thread(
            requests.get,
            self.source_url,
            headers={"User-Agent": "SeattleShowtimes/1.0 (personal aggregator)"},
            timeout=15,
        )
        response.raise_for_status()
        return self._parse(response.text, pacific_today())

    def _parse(self, html: str, today: date) -> list[Showtime]:
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.select("figure.gallery-grid-item")
        if not cards:
            raise ValueError("The Egyptian schedule gallery was not found")

        cutoff = today + timedelta(days=7)
        showtimes: dict[str, Showtime] = {}
        for card in cards:
            link = card.select_one("a[href]")
            caption = card.find("figcaption")
            if not link or not caption:
                continue
            text = caption.get_text(" ", strip=True)
            start = _screening_datetime(text, today)
            if not start or not today <= start.date() <= cutoff:
                continue

            url = link["href"].strip()
            if not url.startswith(("https://", "http://")):
                continue
            poster = card.find("img")
            alt = poster.get("alt", "").strip() if poster else ""
            # For special events the ticket link may name only the event.
            extra = text.rsplit("//", 1)[-1].strip()
            title = extra if "screening of " in extra.lower() else alt or _ticket_title(url)
            if not title:
                continue
            show = self.build_showtime(
                title=title,
                show_date=start.date(),
                show_time=start.time(),
                film_url=url,
                ticket_url=url,
                poster_url=(poster.get("data-src") or poster.get("src")) if poster else None,
            )
            showtimes[show.id] = show
        return list(showtimes.values())
