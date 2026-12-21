import unittest
from datetime import date, time

from backend.models import Venue
from backend.scrapers.egyptian import EgyptianScraper


def card(caption, href="https://app.promotix.com/events/details/DIE-HARD-tickets", alt=""):
    return f"""
        <figure class="gallery-grid-item has-clickthrough">
            <a href="{href}"><img alt="{alt}" data-src="https://example.com/poster.jpg"></a>
            <figcaption><p class="gallery-caption-content">{caption}</p></figcaption>
        </figure>
    """


class EgyptianTests(unittest.TestCase):
    def setUp(self):
        self.scraper = EgyptianScraper()

    def test_ticket_links_and_distinct_screenings(self):
        first = card("FRI // 12.25 // 6:00 PM Christmas Day")
        second = card("FRI // 12.25 // 9:30PM")
        shows = self.scraper._parse(first + first + second, date(2026, 12, 25))
        self.assertEqual([s.show_time for s in shows], [time(18), time(21, 30)])
        self.assertNotEqual(shows[0].id, shows[1].id)
        self.assertEqual(shows[0].venue, Venue.EGYPTIAN)
        self.assertEqual(shows[0].title, "Die Hard")
        self.assertEqual(shows[0].poster_url, "https://example.com/poster.jpg")
        self.assertEqual(shows[0].ticket_url, "https://app.promotix.com/events/details/DIE-HARD-tickets")
        self.assertEqual(shows[0].film_url, shows[0].ticket_url)

    def test_midnight_belongs_to_following_calendar_day(self):
        html = card("THU // 12.31 // MIDNIGHT",
                    "https://app.promotix.com/events/details/MIDNIGHT-MOVIE---Party-Monster-tickets")
        for today in [date(2026, 12, 31), date(2027, 1, 1)]:
            show, = self.scraper._parse(html, today)
            self.assertEqual(show.title, "Party Monster")
            self.assertEqual((show.show_date, show.show_time), (date(2027, 1, 1), time(0)))

    def test_year_rollover_and_inclusive_cutoff(self):
        html = (
            card("TUES// 12.29 // 7:00 PM", "https://app.promotix.com/events/details/THE-MUMMY--1999--tickets")
            + card("Friday // 1.1.27 // 4:20 PM", "https://www.strangertickets.com/events/189956050/2001-a-space-odyssey", "2001: A Space Odyssey")
            + card("Fri // 01.01 // 9:00 PM", "https://www.strangertickets.com/events/190035605/rebelle")
            + card("01.02 // 6:00 PM")
            + card("12.24 // 6:00 PM")
        )
        shows = self.scraper._parse(html, date(2026, 12, 25))
        self.assertEqual([(s.title, s.show_date) for s in shows], [
            ("The Mummy (1999)", date(2026, 12, 29)),
            ("2001: A Space Odyssey", date(2027, 1, 1)),
            ("Rebelle", date(2027, 1, 1)),
        ])

    def test_skips_unannounced_and_invalid_cards(self):
        html = (
            card("01.24 // Tickets to be announced soon")
            + card("01.24 // 7:00 PM", "")
            + card("01.24 // 7:00 PM", "javascript:void(0)")
            + card("01.24 // 9:74PM")
            + card("01.32 // 8:00 PM")
            + card("", "https://www.strangertickets.com/189983131/egyptian-2027-calendar")
        )
        self.assertEqual(self.scraper._parse(html, date(2027, 1, 23)), [])

    def test_special_event_includes_film_named_in_caption(self):
        html = card(
            "THU // 01.07// 7:00 PM // SFCS Awards and Screening of WILDWOOD",
            "https://www.strangertickets.com/events/189972323/seattle-film-critics-society-awards",
        )
        show, = self.scraper._parse(html, date(2027, 1, 5))
        self.assertEqual(show.title, "SFCS Awards and Screening of WILDWOOD")

    def test_missing_gallery_reports_a_scrape_error(self):
        with self.assertRaises(ValueError):
            self.scraper._parse("<html>Unavailable</html>", date(2026, 12, 21))
