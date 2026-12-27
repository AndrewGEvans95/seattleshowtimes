import json
import unittest
from datetime import date, time
from unittest.mock import AsyncMock, MagicMock, patch

import requests

from backend.scrapers.central_cinema import CentralCinemaScraper, _sales_by_time
from backend.scrapers.egyptian import EgyptianScraper, _stranger_status, _update_tickets


class CentralSalesTests(unittest.IsolatedAsyncioTestCase):
    day = date(2026, 12, 27)
    screen = {"id": "main", "name": "Central Cinema", "seatCount": 120, "heldSeatCount": 10}
    showing = {
        "movie": {"urlSlug": "speed-racer"}, "time": "2026-12-28T00:00:00Z",
        "screenId": "main", "ticketsSold": 22,
    }

    def test_matches_movie_date_and_screen_and_ignores_inconsistent_counts(self):
        screens = {
            "main": self.screen,
            "extra": dict(self.screen, name="Standby", seatCount=20, heldSeatCount=0),
        }
        for change in [
            {"movie": {"urlSlug": "other"}}, {"time": "2026-12-27T00:00:00Z"},
            {"screenId": "extra", "ticketsSold": 5}, {"screenId": "unknown"},
            {"ticketsSold": None}, {"ticketsSold": -1}, {"ticketsSold": 111},
            {"overrideHeldSeatCount": True, "customHeldSeatCount": 120},
            {"time": "not a date"}, {"private": True},
        ]:
            with self.subTest(change=change):
                rows = [dict(self.showing, **change)]
                self.assertEqual(_sales_by_time(screens, rows, "speed-racer", self.day), {})

    async def test_page_sales_match_local_times_with_seat_overrides_and_missing_data(self):
        rows = [
            self.showing,
            dict(self.showing, time="2026-12-28T03:00:00Z", overrideHeldSeatCount=True,
                 customHeldSeatCount=20, ticketsSold=99),
            dict(self.showing, time="2026-12-28T05:30:00Z", ticketsSold=0),
        ]
        page = MagicMock()
        locator = page.locator.return_value
        locator.first.wait_for = AsyncMock()
        locator.evaluate_all = AsyncMock(return_value=[
            {"href": "/movie/speed-racer/?date=2026-12-27", "label": "Speed Racer poster"},
        ])
        locator.all_inner_texts = AsyncMock(return_value=["4:00 PM", "7:00 PM", "9:30 PM", "11:00 PM"])

        async def navigate(url, **kwargs):
            if "/movie/" not in url:
                return
            capture = page.on.call_args.args[1]
            for key, value in [
                ("showingsForDate", {"data": rows}),
                ("addOrUpdateClientConfig", {"clientConfig": {"screens": [self.screen]}}),
            ]:
                response = MagicMock(ok=True, url="https://central-cinema.com/graphql")
                response.request.post_data = key
                response.json = AsyncMock(return_value={"data": {key: value}})
                capture(response)

        page.goto = navigate
        shows = await CentralCinemaScraper()._read_calendar(page, self.day)
        self.assertEqual([s.sold_percentage for s in shows], [20, 99, 0, None])
        self.assertEqual([s.sellable_seats for s in shows], [110, 100, 110, None])
        self.assertEqual([s.tickets_sold for s in shows], [22, 99, 0, None])


class EgyptianTicketTests(unittest.IsolatedAsyncioTestCase):
    url = "https://www.strangertickets.com/events/123/alien"

    def test_only_explicit_availability_or_complete_sellout(self):
        for states, expected in [
            (["InStock"], "available"), (["SoldOut", "InStock"], "available"),
            (["https://schema.org/SoldOut"], "sold_out"),
            (["SoldOut", "PreOrder"], None), ([], None), (["Discontinued"], None),
        ]:
            event = {"@type": "Event", "url": self.url, "offers": [{"availability": v} for v in states]}
            html = f'<script type="application/ld+json">{json.dumps(event)}</script>'
            self.assertEqual(_stranger_status(html, self.url), expected)
            self.assertIsNone(_stranger_status(html, self.url + "-other"))
            self.assertIsNone(_stranger_status(html + '<div class="detailed-event child"></div>', self.url))

    @patch("backend.scrapers.egyptian._fetch", side_effect=requests.Timeout())
    async def test_provider_failure_keeps_ticket_status_unknown(self, fetch):
        show = EgyptianScraper().build_showtime("Alien", date(2027, 1, 2), time(21), ticket_url=self.url)
        with self.assertLogs("backend.scrapers.egyptian", level="WARNING"):
            await _update_tickets([show])
        self.assertIsNone(show.ticket_status)
        self.assertIsNone(show.sold_percentage)

    @patch("backend.scrapers.egyptian.async_playwright")
    async def test_promotix_needs_a_live_button_or_explicit_sellout(self, playwright):
        page = MagicMock()
        page.goto = AsyncMock()
        buy = page.get_by_role.return_value
        buy.or_.return_value.first.wait_for = AsyncMock()
        buy.first.is_visible = AsyncMock(return_value=True)
        buy.first.is_enabled = AsyncMock(side_effect=[True, False])
        page.get_by_text.return_value.first.is_visible = AsyncMock(side_effect=[False, False, True])
        browser = AsyncMock()
        browser.new_page.return_value = page
        playwright.return_value.__aenter__.return_value.chromium.launch = AsyncMock(return_value=browser)
        shows = [
            EgyptianScraper().build_showtime(
                "Example", date(2027, 1, 2), time(hour),
                ticket_url=f"https://app.promotix.com/events/details/{hour}-tickets",
            )
            for hour in (15, 18, 21)
        ]
        await _update_tickets(shows)
        self.assertEqual([s.ticket_status for s in shows], ["available", None, "sold_out"])
        self.assertTrue(all(s.sold_percentage is None for s in shows))
        browser.close.assert_awaited_once()
