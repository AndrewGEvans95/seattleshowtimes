const pacific = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/Los_Angeles', hourCycle: 'h23',
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
});

// Match the wall clock in Seattle, even for someone browsing from another zone.
// Neither Pacific offset matches a skipped spring hour. Prefer the first occurrence in fall.
function utcStart(day, time) {
  if (!/^\d{4}-\d\d-\d\d$/.test(day) || !/^\d\d:\d\d(?::00)?$/.test(time)) return null;
  const clock = time.slice(0, 5);
  for (const offset of ['-07:00', '-08:00']) {
    const start = new Date(day + 'T' + clock + offset);
    if (!Number.isFinite(start.getTime())) return null;
    const parts = Object.fromEntries(pacific.formatToParts(start).map(p => [p.type, p.value]));
    if (day === `${parts.year}-${parts.month}-${parts.day}` && clock === `${parts.hour}:${parts.minute}`) {
      return start.toISOString().replace('.000Z', 'Z');
    }
  }
  return null;
}

const venues = {
  'SIFF': ['www.siff.net'],
  'Northwest Film Forum': ['nwfilmforum.org'],
  'The Beacon': ['thebeacon.film'],
  'Central Cinema': ['central-cinema.com'],
  'Grand Illusion Cinema': ['grandillusioncinema.org'],
  'The Egyptian': ['www.strangertickets.com', 'app.promotix.com'],
};

// Keep the public film page. Only a few venues use a query to identify the listing.
export function filmPage({ venue, film_url }) {
  const hosts = venues[venue];
  if (!film_url || !Array.isArray(hosts)) return null;
  let url;
  try {
    url = new URL(film_url, 'https://' + hosts[0]);
  } catch {
    return null;
  }
  if (!hosts.includes(url.host) || url.protocol !== 'https:' || url.username || url.password) return null;
  const field = { 'Central Cinema': 'date', 'Grand Illusion Cinema': 'p', 'The Beacon': 'showtime' }[venue];
  const value = field && url.searchParams.get(field);
  url.hash = '';
  url.search = '';
  if (value && /^[\w-]+$/.test(value)) url.searchParams.set(field, value);
  return url.href;
}

export function inviteUrl(screening, venue) {
  const { id, title, show_date, show_time } = screening;
  const start = utcStart(show_date, show_time);
  if (!start || !title?.trim() || !venue?.trim() || venue.length > 200 || !/^[a-f0-9]{16}$/.test(id)) return null;
  const fields = new URLSearchParams({ id, title, start, venue });
  const film = filmPage(screening);
  if (film) fields.set('film', film);
  const hash = '#seattle?' + fields;
  return hash.length <= 4096 ? 'https://theinvite.si/host/events/new' + hash : null;
}
