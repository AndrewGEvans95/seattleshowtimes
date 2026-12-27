from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import unquote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from backend.models import Showtime, Venue
from backend.scrapers.base import BaseScraper, pacific_today, parse_12h_time

logger = logging.getLogger(__name__)

HOME = "https://www.wflmseattle.com/"
UP_NEXT = urljoin(HOME, "coming-soon")
CLOCK = re.compile(r"(midnight|noon|(?:1[0-2]|0?[1-9])(?::\d{2})?\s*[ap]m)\b", re.I)
SPECIAL_TIMES = {"MIDNIGHT": time.min, "NOON": time(12)}


def _fetch(url: str) -> str:
    response = requests.get(url, headers={"User-Agent": "SeattleShowtimes/1.0 (personal aggregator)"}, timeout=15)
    response.raise_for_status()
    return response.text


def _matches_date(label: str, day: date) -> bool:
    # The weekly gallery uses 12.26, while Up Next uses JAN 2 or a recurring day.
    numeric = re.fullmatch(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{2}|\d{4}))?", label)
    if numeric:
        month, number, year = numeric.groups()
        return (int(month), int(number)) == (day.month, day.day) and (
            not year or year in (day.strftime("%y"), str(day.year))
        )

    named = re.fullmatch(r"([A-Z]+)\.?\s+(\d{1,2})(?:ST|ND|RD|TH)?(?:,?\s+(\d{4}))?", label)
    if named:
        month, number, year = named.groups()
        return (
            month in (day.strftime("%b").upper(), day.strftime("%B").upper())
            and int(number) == day.day
            and (not year or int(year) == day.year)
        )

    return label == day.strftime("%As throughout %B").upper()


def _screening_starts(caption: str, today: date) -> list[datetime]:
    fields = [" ".join(field.upper().split()) for field in caption.split("//")]
    starts = []
    cutoff = today + timedelta(days=7)
    for label, times in zip(fields, fields[1:]):
        if not CLOCK.match(times):
            continue
        # Include yesterday's late show. Matching calendar days directly handles
        # New Year's without guessing the year of an undated poster.
        days = [today + timedelta(days=offset) for offset in range(-1, 8)]
        days = [day for day in days if _matches_date(label, day)]
        for part in times.split(","):
            match = CLOCK.match(part.strip())
            if not match:
                continue
            clock = match[1]
            show_time = SPECIAL_TIMES.get(clock) or parse_12h_time(clock)
            if show_time is None:
                continue
            for day in days:
                show_date = day + timedelta(days=1) if clock == "MIDNIGHT" else day
                if today <= show_date <= cutoff:
                    starts.append(datetime.combine(show_date, show_time))
    return starts


def _ticket_title(url: str) -> str:
    # WFLM's posters have empty alt text. Both ticket providers put the
    # event title in the final URL component, even for JS-only ticket pages.
    slug = unquote(urlsplit(url).path.rstrip("/").split("/")[-1])
    slug = re.sub(r"-tickets$", "", slug, flags=re.I)
    slug = re.sub(r"^midnight-movie-+", "", slug, flags=re.I)
    slug = re.sub(r"--(\d{4})-$", r" (\1)", slug)
    title = re.sub(r"[-_]+", " ", slug).strip()
    return title.title() if title.islower() or title.isupper() else title


def _series_tickets(url: str) -> dict[datetime, tuple[str, str]]:
    # A series pass links to a separate film or episode block at each time.
    if urlsplit(url).netloc not in {"www.strangertickets.com", "thestranger.boldtypetickets.com"}:
        return {}
    try:
        soup = BeautifulSoup(_fetch(url), "html.parser")
    except requests.RequestException as exc:
        logger.warning("Egyptian: using series pass for %s: %s", url, exc)
        return {}
    tickets = {}
    for child in soup.select(".detailed-event.child"):
        link = child.select_one('h1 a[href^="/events/"]')
        when = child.select_one('[itemprop="startDate"][content]')
        if not link or not when:
            continue
        for fmt in ("%a, %b %d, %Y at %I:%M%p", "%a, %b %d, %Y at %I%p"):
            try:
                start = datetime.strptime(when["content"], fmt)
            except ValueError:
                continue
            tickets[start] = (link.get_text(" ", strip=True), urljoin(url, link["href"]))
            break
    return tickets


class EgyptianScraper(BaseScraper):
    venue = Venue.EGYPTIAN
    source_url = UP_NEXT

    async def scrape(self) -> list[Showtime]:
        return await asyncio.to_thread(self._scrape, pacific_today())

    def _scrape(self, today: date) -> list[Showtime]:
        shows: dict[str, Showtime] = {}
        seen_tickets = set()
        errors = []
        for source in (HOME, UP_NEXT):
            try:
                page = self._parse(_fetch(source), today)
            except (requests.RequestException, ValueError) as exc:
                logger.warning("Egyptian: failed to read %s: %s", source, exc)
                errors.append(exc)
                continue
            for show in page:
                # A series pass and a standalone poster may name the same
                # screening differently but link to the same ticket.
                ticket = (show.ticket_url, show.show_date, show.show_time)
                if ticket not in seen_tickets:
                    show.source_url = source
                    shows.setdefault(show.id, show)
                    seen_tickets.add(ticket)
        if errors and not shows:
            raise errors[0]
        return sorted(shows.values(), key=lambda show: (show.show_date, show.show_time))

    def _parse(self, html: str, today: date) -> list[Showtime]:
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.select("figure.gallery-grid-item")
        if not cards:
            raise ValueError("The Egyptian schedule gallery was not found")

        showtimes: dict[str, Showtime] = {}
        for card in cards:
            link = card.select_one("a[href]")
            caption = card.find("figcaption")
            if not link or not caption:
                continue
            text = caption.get_text(" ", strip=True)
            starts = _screening_starts(text, today)
            if not starts:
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
            series = {}
            if len(starts) > 1 or "throughout" in text.lower():
                series = _series_tickets(url)
            for start in starts:
                film, ticket = series.get(start, (title, url))
                show = self.build_showtime(
                    title=film,
                    show_date=start.date(),
                    show_time=start.time(),
                    film_url=ticket,
                    ticket_url=ticket,
                    poster_url=(poster.get("data-src") or poster.get("src")) if poster else None,
                )
                showtimes[show.id] = show
        return list(showtimes.values())
