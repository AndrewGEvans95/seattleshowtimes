from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from urllib.parse import urljoin

from playwright.async_api import Error as PlaywrightError, Page, async_playwright

from backend.models import Showtime, Venue
from backend.scrapers.base import BaseScraper, pacific_today, parse_12h_time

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
        for href, (title, day) in listings.items():
            # The date parameter selects just this day's screenings.
            url = urljoin(self.source_url, href)
            try:
                await page.goto(url, wait_until="domcontentloaded")
                buttons = page.locator(TIME_BUTTON)
                await buttons.first.wait_for(state="attached")
                times = await buttons.all_inner_texts()
            except PlaywrightError as exc:
                logger.warning("Central Cinema: failed to load %s: %s", url, exc)
                continue
            for text in times:
                start = parse_12h_time(text)
                if start is None:
                    continue
                show = self.build_showtime(
                    title=title, show_date=day, show_time=start,
                    film_url=url, ticket_url=url,
                )
                showtimes[show.id] = show
        if listings and not showtimes:
            raise ValueError("Central Cinema calendar returned no readable showtimes")
        return list(showtimes.values())
