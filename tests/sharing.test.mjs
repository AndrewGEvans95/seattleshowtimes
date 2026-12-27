import assert from 'node:assert/strict';
import test from 'node:test';
import { inviteUrl, filmPage } from '../frontend/sharing.js';

const screening = {
  id: '0123456789abcdef', title: 'Bāhubali: Lights & Sound #2',
  venue: 'SIFF', location: 'SIFF Cinema Uptown', show_date: '2027-01-10', show_time: '19:15:00',
  film_url: 'https://www.siff.net/cinema/in-theaters/lights?ref=calendar#top',
};

test('only public details travel in the fragment, including the exact cinema and screening', () => {
  const url = new URL(inviteUrl(screening, 'SIFF Cinema Uptown'));
  assert.equal(url.origin + url.pathname, 'https://theinvite.si/host/events/new');
  assert.equal(url.search, '');
  assert(url.hash.startsWith('#seattle?'));
  assert.deepEqual(Object.fromEntries(new URLSearchParams(url.hash.slice(9))), {
    id: screening.id, venue: 'SIFF Cinema Uptown', title: screening.title,
    start: '2027-01-11T03:15:00Z', film: 'https://www.siff.net/cinema/in-theaters/lights',
  });
});

test('uses Seattle summer time and rejects a skipped hour and malformed calendar dates', () => {
  const link = (show_date, show_time) => inviteUrl({ ...screening, show_date, show_time }, screening.venue);
  assert.equal(new URLSearchParams(link('2027-07-02', '19:30').split('?')[1]).get('start'), '2027-07-03T02:30:00Z');
  assert.equal(link('2027-03-14', '02:30'), null);
  assert.equal(link('2027-02-29', '18:00'), null);
  assert.equal(new URLSearchParams(link('2027-01-10', '00:05').split('?')[1]).get('start'), '2027-01-10T08:05:00Z');
});

test('retains venue-specific public film details and drops tracking and unrelated addresses', () => {
  assert.equal(filmPage({ venue: 'The Beacon', film_url: '/calendar/movie/lights' }),
    'https://thebeacon.film/calendar/movie/lights');
  assert.equal(filmPage({ venue: 'Central Cinema', film_url: 'https://central-cinema.com/movie/up/?date=2027-01-10&ref=x' }),
    'https://central-cinema.com/movie/up/?date=2027-01-10');
  assert.equal(filmPage({ venue: 'Grand Illusion Cinema', film_url: 'https://grandillusioncinema.org/?p=17' }),
    'https://grandillusioncinema.org/?p=17');
  for (const film_url of [null, 'https://www.siff.net@other.test/film', 'javascript:void(0)', 'https://other.test/']) {
    assert(!inviteUrl({ ...screening, film_url }, screening.venue).includes('&film='));
  }
});
