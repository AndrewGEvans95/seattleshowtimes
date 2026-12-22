import unittest
from datetime import date, time
from unittest.mock import AsyncMock, MagicMock

from backend.models import Venue
from backend.scrapers.central_cinema import CentralCinemaScraper, _listings


def link(slug, day, title):
    return {"href": f"/movie/{slug}/?date={day}", "label": f"{title} poster"}


class CentralCinemaTests(unittest.IsolatedAsyncioTestCase):
    def test_public_calendar_window(self):
        movie = link("bhubali-the-epic", "2027-01-01", "Bāhubali: The Epic")
        links = [
            movie, movie,
            link("private-rental-event", "2026-12-27", "Private Rental Event"),
            link("closed-for-santa", "2026-12-25", "Closed for Santa"),
            link("the-room", "2026-12-24", "The Room"),
            link("elf", "2027-01-02", "Elf"),
            link("elf", "2026-12-32", "Elf"),
        ]
        self.assertEqual(_listings(links, date(2026, 12, 25)), {
            movie["href"]: ("Bāhubali: The Epic", date(2027, 1, 1)),
        })

    async def test_multiple_screenings_and_date_links(self):
        page = MagicMock()
        page.goto = AsyncMock()
        locator = page.locator.return_value
        locator.first.wait_for = AsyncMock()
        locator.evaluate_all = AsyncMock(return_value=[
            link("speed-racer", "2026-12-27", "Speed Racer"),
        ])
        locator.all_inner_texts = AsyncMock(return_value=["4:00 PM", "7:00 PM", "7:00 PM"])
        shows = await CentralCinemaScraper()._read_calendar(page, date(2026, 12, 27))
        self.assertEqual([s.show_time for s in shows], [time(16), time(19)])
        self.assertEqual(shows[0].venue, Venue.CENTRAL_CINEMA)
        self.assertEqual(shows[0].film_url, "https://central-cinema.com/movie/speed-racer/?date=2026-12-27")
        self.assertEqual(shows[0].ticket_url, shows[0].film_url)
        page.goto.assert_awaited_with(shows[0].film_url, wait_until="domcontentloaded")
