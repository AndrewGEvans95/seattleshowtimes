import unittest
from datetime import date
from unittest.mock import Mock, patch

from backend.models import Venue
from backend.scrapers.siff import SIFFScraper


class SIFFTests(unittest.IsolatedAsyncioTestCase):
    @patch("backend.scrapers.siff.pacific_today", return_value=date(2026, 12, 21))
    @patch("backend.scrapers.siff.requests.get")
    async def test_same_movie_and_time_at_multiple_locations(self, get, today):
        index = '<div class="item"><h3><a href="/cinema/example">Example</a></h3></div>'
        film = """
        <div class="screenings">
          <div class="day">
            <p class="h3">Monday, December 21, 2026</p>
            <div class="item">
              <h4><a>SIFF Cinema Uptown</a></h4>
              <a data-screening='{"VenueName":"SIFF Cinema Uptown House 1","HasTicketsOnSale":true,"CapacitySoldOutPercentage":42}'>7:00 PM</a>
            </div>
            <div class="item">
              <h4>SIFF Cinema Downtown</h4>
              <a data-screening='{}'>7:00 PM</a>
              <a data-screening='{}'>7:00 PM</a>
            </div>
            <div class="item">
              <a data-screening='{"VenueName":"SIFF Film Center"}'>9:00 PM</a>
              <a data-screening='{}'>9:30 PM</a>
            </div>
          </div>
        </div>"""
        get.side_effect = [Mock(text=index), Mock(text=film)]
        shows = await SIFFScraper().scrape()
        self.assertEqual([s.location for s in shows], [
            "SIFF Cinema Uptown", "SIFF Cinema Downtown", "SIFF Film Center", None,
        ])
        self.assertEqual(len({s.id for s in shows}), 4)
        self.assertTrue(all(s.venue == Venue.SIFF for s in shows))
        self.assertEqual(shows[0].sold_percentage, 42)
