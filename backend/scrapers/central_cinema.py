from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import urljoin, urlsplit

from playwright.async_api import Error as PlaywrightError, Page, Response, async_playwright

from backend.models import Showtime, Venue
from backend.scrapers.base import PACIFIC, BaseScraper, pacific_today, parse_12h_time

logger = logging.getLogger(__name__)

# Only the rendered calendar includes dates for the full upcoming schedule.
CALENDAR_LINK = 'a[href^="/movie/"][href*="?date="]'
TIME_BUTTON = '[data-test-id="showing-for-date-container"] button.showing'
SKIP = ("closed", "private-rental", "moviecat-trivia", "garfield-jazz-jam-session")


def _listings(links: list[dict], today: date) -> dict[str, tuple[str, date]]:
    cutoff = today + timedelta(days=7)
    listings = {}
    for link in links:
        match = re.fullmatch(r"/movie/([^/]+)/\?date=(\d{4}-\d{2}-\d{2})", link["href"])
        if not match or match[1].startswith(SKIP):
            continue
        try:
            day = date.fromisoformat(match[2])
        except ValueError:
            continue
        title = re.sub(r" poster$", "", link["label"], flags=re.I).strip()
        if title and today <= day <= cutoff:
            listings[link["href"]] = (title, day)
    return listings


def _sales_by_time(screens: dict, rows: list[dict], slug: str, day: date) -> dict[time, tuple[int, int]]:
    # The film page can include other days, repeat a showing, or list standby.
    sales = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("movie"), dict):
            continue
        if row["movie"].get("urlSlug") != slug or not isinstance(row.get("screenId"), (str, int)):
            continue
        screen = screens.get(row.get("screenId"))
        if not screen or screen.get("name") == "Standby" or row.get("private") or row.get("isMarathon"):
            continue
        try:
            start = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
        except (KeyError, ValueError, AttributeError, TypeError):
            continue
        if start.tzinfo is None:
            continue
        start = start.astimezone(PACIFIC)
        if start.date() != day:
            continue
        seats = screen.get("seatCount")
        held = row.get("customHeldSeatCount") if row.get("overrideHeldSeatCount") else screen.get("heldSeatCount")
        sold = row.get("ticketsSold")
        if not all(type(n) is int and n >= 0 for n in (seats, held, sold)):
            continue
        if seats > held and sold <= seats - held:
            sales[start.time()] = (sold, seats - held)
    return sales


async def _read_sales(responses: list[Response], url: str, day: date) -> dict[time, tuple[int, int]]:
    # Use only the public data loaded by the same browser page as the time buttons.
    screens = {}
    rows = []
    for response in responses:
        try:
            data = (await response.json()).get("data") or {}
            config = (data.get("addOrUpdateClientConfig") or {}).get("clientConfig") or {}
            for screen in config.get("screens") or []:
                screens[screen["id"]] = screen
            rows.extend((data.get("showingsForDate") or {}).get("data") or [])
        except (PlaywrightError, ValueError, AttributeError, KeyError, TypeError) as exc:
            # Requests left over from the previous film may already be gone.
            logger.debug("Central Cinema: skipped response on %s: %s", url, exc)
    slug = urlsplit(url).path.rstrip("/").split("/")[-1]
    return _sales_by_time(screens, rows, slug, day)


class CentralCinemaScraper(BaseScraper):
    venue = Venue.CENTRAL_CINEMA
    source_url = "https://central-cinema.com/calendar/"

    async def scrape(self) -> list[Showtime]:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(args=["--blink-settings=imagesEnabled=false"])
            try:
                page = await browser.new_page(timezone_id="America/Los_Angeles")
                page.set_default_timeout(15000)
                return await self._read_calendar(page, pacific_today())
            finally:
                await browser.close()

    async def _read_calendar(self, page: Page, today: date) -> list[Showtime]:
        await page.goto(self.source_url, wait_until="domcontentloaded")
        anchors = page.locator(CALENDAR_LINK)
        await anchors.first.wait_for(state="attached")
        links = await anchors.evaluate_all("""items => items.map(a => ({
            href: a.getAttribute('href'), label: a.getAttribute('aria-label') || ''
        }))""")
        listings = _listings(links, today)
        showtimes: dict[str, Showtime] = {}
        responses: list[Response] = []

        def capture(response: Response) -> None:
            if response.ok and response.url.endswith("/graphql"):
                query = response.request.post_data or ""
                if "showingsForDate" in query or "addOrUpdateClientConfig" in query:
                    responses.append(response)

        page.on("response", capture)
        for href, (title, day) in listings.items():
            # The date parameter selects just this day's screenings.
            url = urljoin(self.source_url, href)
            responses.clear()
            try:
                await page.goto(url, wait_until="domcontentloaded")
                buttons = page.locator(TIME_BUTTON)
                await buttons.first.wait_for(state="attached")
                times = await buttons.all_inner_texts()
            except PlaywrightError as exc:
                logger.warning("Central Cinema: failed to load %s: %s", url, exc)
                continue
            sales = await _read_sales(responses.copy(), url, day)
            if not sales:
                logger.warning("Central Cinema: no matching sales data for %s", url)
            for text in times:
                start = parse_12h_time(text)
                if start is None:
                    continue
                show = self.build_showtime(
                    title=title, show_date=day, show_time=start,
                    film_url=url, ticket_url=url,
                )
                if start in sales:
                    sold, capacity = sales[start]
                    show.tickets_sold = sold
                    show.sellable_seats = capacity
                    show.sold_percentage = round(100 * sold / capacity, 1)
                showtimes[show.id] = show
        if listings and not showtimes:
            raise ValueError("Central Cinema calendar returned no readable showtimes")
        return list(showtimes.values())
