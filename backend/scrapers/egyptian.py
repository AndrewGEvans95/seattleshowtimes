from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from urllib.parse import unquote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from playwright.async_api import Error as PlaywrightError, Locator, Page, async_playwright

from backend.cache import record_egyptian_inventory
from backend.models import Showtime, Venue
from backend.scrapers.base import BaseScraper, pacific_today, parse_12h_time

logger = logging.getLogger(__name__)

HOME = "https://www.wflmseattle.com/"
UP_NEXT = urljoin(HOME, "coming-soon")
CLOCK = re.compile(r"(midnight|noon|(?:1[0-2]|0?[1-9])(?::\d{2})?\s*[ap]m)\b", re.I)
SPECIAL_TIMES = {"MIDNIGHT": time.min, "NOON": time(12)}
STRANGER_HOSTS = {"www.strangertickets.com", "thestranger.boldtypetickets.com"}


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
    if urlsplit(url).netloc not in STRANGER_HOSTS:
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


def _stranger_status(html: str, url: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    if soup.select_one(".detailed-event.child"):
        return None  # Series pass availability can differ from individual shows.
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            event = json.loads(script.get_text())
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("@type") != "Event":
            continue
        if event.get("url") and event["url"] != url:
            continue
        offers = event.get("offers")
        if isinstance(offers, dict):
            offers = [offers]
        if not isinstance(offers, list):
            continue
        states = {
            str(offer.get("availability")).rsplit("/", 1)[-1]
            for offer in offers if isinstance(offer, dict)
        }
        if "InStock" in states:
            return "available"
        if states == {"SoldOut"}:
            return "sold_out"
    return None


def _record_promotix(show: Showtime, data: dict) -> None:
    # Only compare a single public ticket type for the same performance.
    tickets = data.get("tickets")
    if not isinstance(tickets, list) or len(tickets) != 1:
        return
    ticket = tickets[0]
    if not isinstance(ticket, dict):
        return
    if ticket.get("shared_inventory_id") is not None or ticket.get("section_id") is not None:
        return
    event_id, ticket_id = ticket.get("event_id"), ticket.get("ticket_id")
    quantity = ticket.get("quantity")
    if not all(type(n) is int and n > 0 for n in (event_id, ticket_id, quantity)):
        return
    start = datetime.strptime(data["event_detail"]["event_date"], "%b %d, %Y %I:%M %p")
    scheduled = datetime.combine(show.show_date, show.show_time)
    # WFLM's midnight films can be listed as 11:55 PM on the ticket page.
    if start != scheduled and not (show.show_time == time.min and scheduled - start == timedelta(minutes=5)):
        return
    record_egyptian_inventory(show, event_id, ticket_id, quantity)


async def _promotix_inventory(page: Page, buy: Locator, show: Showtime) -> None:
    # Read the public ticket picker without selecting or reserving tickets.
    try:
        async with page.expect_response(
            lambda r: r.url.split("?")[0] == "https://api.promotix.com/api/v1/get_ticket_list"
            and r.request.method != "OPTIONS" and r.ok
        ) as response:
            await buy.click()
        ticket_list = await response.value
        data = await ticket_list.json()
        _record_promotix(show, data["data"])
    except (PlaywrightError, ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("Egyptian: inventory unavailable for %s: %s", show.title, exc)


async def _promotix_status(shows: list[Showtime]) -> None:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(args=["--blink-settings=imagesEnabled=false"])
        try:
            page = await browser.new_page(timezone_id="America/Los_Angeles")
            page.set_default_timeout(15000)
            for show in shows:
                try:
                    await page.goto(show.ticket_url, wait_until="domcontentloaded")
                    buy = page.get_by_role("button", name=re.compile(r"^buy tickets$", re.I))
                    sold = page.get_by_text(re.compile(r"^sold out$", re.I))
                    await buy.or_(sold).first.wait_for()
                    if await sold.first.is_visible():
                        show.ticket_status = "sold_out"
                    elif await buy.first.is_visible() and await buy.first.is_enabled():
                        show.ticket_status = "available"
                        await _promotix_inventory(page, buy.first, show)
                except PlaywrightError as exc:
                    logger.warning("Egyptian: PromoTix status unavailable for %s: %s", show.title, exc)
        finally:
            await browser.close()


async def _update_tickets(shows: list[Showtime]) -> None:
    promo = []
    counts = Counter(show.ticket_url for show in shows)
    for show in shows:
        url = show.ticket_url or ""
        if counts[url] != 1:
            continue  # A shared event page doesn't confirm a particular screening.
        host = urlsplit(url).netloc
        if host == "app.promotix.com":
            promo.append(show)
        elif host in STRANGER_HOSTS:
            try:
                show.ticket_status = _stranger_status(await asyncio.to_thread(_fetch, url), url)
            except requests.RequestException as exc:
                logger.warning("Egyptian: ticket status unavailable for %s: %s", show.title, exc)
    if promo:
        try:
            await _promotix_status(promo)
        except PlaywrightError as exc:
            logger.warning("Egyptian: PromoTix browser unavailable: %s", exc)


class EgyptianScraper(BaseScraper):
    venue = Venue.EGYPTIAN
    source_url = UP_NEXT

    async def scrape(self) -> list[Showtime]:
        shows = await asyncio.to_thread(self._scrape, pacific_today())
        await _update_tickets(shows)
        return shows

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
