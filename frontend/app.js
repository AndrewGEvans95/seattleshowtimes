import { filmPage, inviteUrl } from './sharing.js';

const API_BASE = '/api';

let allShowtimes = [];
let lastUpdated = {};
let staleVenues = [];

// ── Initialise ────────────────────────────────────────────────────────────────
async function init() {
  try {
    const res = await fetch(`${API_BASE}/showtimes`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    allShowtimes = data.showtimes || [];
    lastUpdated = data.last_updated || {};
    staleVenues = data.stale_venues || [];
  } catch (err) {
    document.getElementById('loading').textContent = `Error loading showtimes: ${err.message}`;
    return;
  }

  document.getElementById('loading').classList.add('hidden');
  populateDateFilter();
  populateSIFFLocations();
  renderStaleWarning();
  renderFooter();
  if (location.hash.startsWith('#movie-')) scrollToHash();
  else render();

  document.getElementById('groupFilter').addEventListener('change', render);
  document.getElementById('dayFilter').addEventListener('change', render);
  document.getElementById('venueFilter').addEventListener('change', render);
  document.getElementById('capacityFilter').addEventListener('change', render);
  bindScreeningActions();
  window.addEventListener('hashchange', scrollToHash);
}

// ── Date filter options ────────────────────────────────────────────────────────
function populateDateFilter() {
  const sel = document.getElementById('dayFilter');
  // Collect unique dates from data
  const dates = [...new Set(allShowtimes.map(s => s.show_date))].sort();
  dates.forEach(d => {
    const opt = document.createElement('option');
    opt.value = d;
    opt.textContent = formatDateLabel(d);
    sel.appendChild(opt);
  });
}

function venueLabel(s) {
  if (s.venue !== 'SIFF' || !s.location) return s.venue;
  return /^SIFF\b/i.test(s.location) ? s.location : `SIFF · ${s.location}`;
}

function populateSIFFLocations() {
  const locations = new Set(allShowtimes
    .filter(s => s.venue === 'SIFF' && s.location)
    .map(venueLabel));
  const siff = document.querySelector('#venueFilter option[value="SIFF"]');
  siff.after(...[...locations].sort().map(label =>
    new Option(label.replace(/^SIFF Cinema /, 'SIFF '), label)
  ));
}

// ── Filtering ─────────────────────────────────────────────────────────────────
function getFilteredShowtimes() {
  const dayVal = document.getElementById('dayFilter').value;
  const venueVal = document.getElementById('venueFilter').value;
  const capVal = document.getElementById('capacityFilter').value;
  const today = todayISO();

  return allShowtimes.filter(s => {
    if (venueVal !== 'all' && s.venue !== venueVal && venueLabel(s) !== venueVal) return false;

    // Date
    if (dayVal === 'today' && s.show_date !== today) return false;
    else if (dayVal === 'week' && !(s.show_date >= today && s.show_date <= addDays(today, 6))) return false;
    else if (dayVal !== 'all' && dayVal !== 'today' && dayVal !== 'week' && s.show_date !== dayVal) return false;

    // A ticket being available doesn't tell us how many have sold.
    if (capVal === 'empty' && s.sold_percentage !== 0) return false;

    return true;
  });
}

// ── Main render ───────────────────────────────────────────────────────────────
function render() {
  const group = document.getElementById('groupFilter').value;
  const filtered = getFilteredShowtimes();
  const container = document.getElementById('showtime-list');

  if (filtered.length === 0) {
    container.innerHTML = '<p style="color:#7f8c8d;padding:32px;font-size:12px;">No showtimes found for the selected filters.</p>';
    return;
  }

  if (group === 'by-movie') {
    container.innerHTML = renderByMovie(filtered);
  } else {
    container.innerHTML = renderByDay(filtered);
  }
  linkedMovie()?.classList.add('highlight');
}

// ── By-Day view ───────────────────────────────────────────────────────────────
function renderByDay(showtimes) {
  const byDate = groupBy(showtimes, s => s.show_date);
  return [...byDate.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([dateStr, entries]) => {
      const sorted = entries.sort((a, b) => a.show_time.localeCompare(b.show_time));
      return `
        <div class="day" data-date="${dateStr}">
          <h2>${formatDateLabel(dateStr)}</h2>
          ${sorted.map(s => movieRow(s, showtimes)).join('')}
        </div>`;
    }).join('');
}

// ── By-Movie view ─────────────────────────────────────────────────────────────
function renderByMovie(showtimes) {
  const byTitle = groupBy(showtimes, s => s.title);
  return [...byTitle.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([title, entries]) => {
      const sorted = entries.sort((a, b) =>
        a.show_date.localeCompare(b.show_date) || a.show_time.localeCompare(b.show_time)
      );
      return `
        <div class="movie-group">
          <h3>${escHtml(title)}</h3>
          ${sorted.map(s => movieRow(s, showtimes, true)).join('')}
        </div>`;
    }).join('');
}

// ── Movie row ─────────────────────────────────────────────────────────────────
function movieRow(s, allForContext, showDate = false) {
  const page = filmPage(s);
  const titleHtml = page
    ? `<a href="${escHtml(page)}" target="_blank" rel="noopener noreferrer">${escHtml(s.title)}</a>`
    : `<span class="title-text">${escHtml(s.title)}</span>`;

  // Show Other Times button only if there are other screenings of the same film
  const others = allForContext.filter(x => x.title === s.title && x.id !== s.id);
  const otherTimesBtn = others.length > 0
    ? `<button class="other-times-btn">Other Times (${others.length})</button>`
    : '';

  const label = `Share ${s.title} at ${venueLabel(s)}, ${s.show_date} at ${formatTime(s.show_time)}`;
  const shareBtn = `<button class="share-btn" aria-haspopup="dialog" aria-label="${escHtml(label)}">Share</button>`;

  return `
    <div class="movie" id="movie-${escHtml(s.id)}" data-id="${escHtml(s.id)}">
      <div class="movie-time">${formatTime(s.show_time)}</div>
      <div class="movie-main">
        <span class="movie-title">${titleHtml}</span>
        <div class="movie-meta">
          <span class="movie-cinema" data-venue="${escHtml(s.venue)}">${escHtml(venueLabel(s))}</span>
          ${showDate ? `<span class="movie-date">${formatDateLabel(s.show_date)}</span>` : ''}
          ${ticketInfo(s)}
        </div>
      </div>
      <div class="movie-actions">
        ${otherTimesBtn}
        ${shareBtn}
      </div>
    </div>`;
}

// ── Ticket status and sales ──────────────────────────────────────────────────
function ticketInfo(s) {
  const checked = lastUpdated[s.venue];
  const updated = checked ? `Checked ${new Date(checked).toLocaleString()}` : '';
  if (s.ticket_status === 'available' || s.ticket_status === 'sold_out') {
    const label = s.ticket_status === 'available' ? 'Tickets available' : 'Sold out';
    const status = `<span class="ticket-status" data-status="${s.ticket_status}" title="${escHtml(updated)}">${label}</span>`;
    if (s.ticket_status !== 'available' || !s.sales_tracking_since) return status;
    const start = new Date(s.sales_tracking_since);
    if (!Number.isFinite(start.getTime())) return status;
    const since = start.toLocaleString('en-US', {
      month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: 'America/Los_Angeles'
    });
    const count = s.estimated_tickets_sold;
    const estimate = Number.isInteger(count) && count >= 0 ? `Est. ${count} sold` : 'Tracking sales';
    const note = 'Based on changes in PromoTix inventory. Holds and refunds can affect the estimate.';
    return `${status}<span class="sales-estimate" title="${escHtml(note)}">${estimate} since ${since} PT</span>`;
  }
  const pct = s.sold_percentage;
  if (!Number.isFinite(pct)) return '';
  const clamped = Math.max(0, Math.min(100, pct));
  // Heat level: how full the showing is
  let level = 'low';
  if (clamped >= 80) level = 'full';
  else if (clamped >= 50) level = 'high';
  else if (clamped >= 25) level = 'mid';
  const hasCounts = Number.isInteger(s.tickets_sold) && s.sellable_seats > 0;
  const rounded = clamped > 0 && clamped < 1 ? '<1' : Math.min(99, Math.round(clamped));
  const label = clamped === 100 ? 'SOLD OUT' : `${rounded}% ${hasCounts ? 'sold' : 'full'}`;
  const detail = hasCounts ? `${s.tickets_sold} of ${s.sellable_seats} sellable seats sold` : label;
  const tooltip = [detail, updated].filter(Boolean).join(' · ');
  return `
    <span class="sold-bar" data-level="${level}" title="${escHtml(tooltip)}">
      <span class="sold-fill" style="width:${clamped}%"></span>
      <span class="sold-label">${escHtml(label)}</span>
    </span>`;
}

// ── Other Times dialog ────────────────────────────────────────────────────────
function showOtherTimes(title, currentId) {
  const others = allShowtimes.filter(s => s.title === title);

  const titleEl = document.getElementById('other-times-title');
  const listEl = document.getElementById('other-times-list');
  const dialog = document.getElementById('other-times-dialog');
  const overlay = document.getElementById('dialog-overlay');

  titleEl.textContent = title;
  listEl.innerHTML = others
    .sort((a, b) => a.show_date.localeCompare(b.show_date) || a.show_time.localeCompare(b.show_time))
    .map(s => {
      const isCurrent = s.id === currentId;
      const label = `${formatDateLabel(s.show_date)} · ${formatTime(s.show_time)} · ${venueLabel(s)}`;
      const href = filmPage(s) || '#movie-' + s.id;
      return `<a class="other-times-link${isCurrent ? ' active' : ''}"
                 href="${escHtml(href)}" target="_blank" rel="noopener noreferrer">${escHtml(label)}</a>`;
    }).join('');

  dialog.classList.remove('hidden');
  overlay.classList.remove('hidden');
}

function closeOtherTimes() {
  document.getElementById('other-times-dialog').classList.add('hidden');
  document.getElementById('dialog-overlay').classList.add('hidden');
}

// ── Share / copy link ─────────────────────────────────────────────────────────
function bindScreeningActions() {
  document.getElementById('showtime-list').addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    const screening = allShowtimes.find(s => s.id === button.closest('.movie').dataset.id);
    if (button.classList.contains('share-btn')) openShare(screening);
    else showOtherTimes(screening.title, screening.id);
  });
  document.getElementById('dialog-overlay').addEventListener('click', closeOtherTimes);
  document.querySelector('.closeBtn').addEventListener('click', closeOtherTimes);
  document.getElementById('other-times-list').addEventListener('click', closeOtherTimes);
}

function openShare(s) {
  const dialog = document.getElementById('share-dialog');
  const copy = document.getElementById('copy-showtime');
  const manual = document.getElementById('manual-copy');
  const link = new URL(location.pathname, location.origin);
  link.hash = 'movie-' + s.id;
  const venue = venueLabel(s);
  document.getElementById('share-film').textContent = s.title;
  document.getElementById('share-details').textContent =
    `${formatDateLabel(s.show_date)} at ${formatTime(s.show_time)} PT\n${venue}`;
  const invite = document.getElementById('create-invite');
  const url = inviteUrl(s, venue);
  invite.hidden = !url;
  if (url) invite.href = url;
  else invite.removeAttribute('href');
  manual.hidden = true;
  const status = copy.querySelector('span');
  status.textContent = 'Copy showtime link';
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(link.href);
      status.textContent = 'Link copied';
    } catch {
      manual.hidden = false;
      const input = manual.querySelector('input');
      input.value = link.href;
      input.select();
    }
  };
  dialog.showModal();
}

// ── Stale warning ─────────────────────────────────────────────────────────────
function renderStaleWarning() {
  const el = document.getElementById('stale-warning');
  if (staleVenues.length === 0) return;
  el.textContent = `⚠ Data may be outdated for: ${staleVenues.join(', ')}`;
  el.classList.remove('hidden');
}

// ── Footer ────────────────────────────────────────────────────────────────────
function renderFooter() {
  const el = document.getElementById('footer');
  const lines = Object.entries(lastUpdated).map(([venue, ts]) => {
    const d = new Date(ts);
    const fmt = isNaN(d) ? ts : d.toLocaleString();
    return `${venue}: ${fmt}`;
  });
  el.innerHTML = lines.join('<br>') + '<br><br>Data sourced from SIFF, Northwest Film Forum, Grand Illusion Cinema, The Beacon, The Egyptian, and Central Cinema.';
}

// ── Utilities ─────────────────────────────────────────────────────────────────
function groupBy(arr, keyFn) {
  const map = new Map();
  for (const item of arr) {
    const key = keyFn(item);
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(item);
  }
  return map;
}

function todayISO() {
  // Always "today" in Seattle, regardless of the viewer's own timezone.
  // en-CA locale yields YYYY-MM-DD.
  return new Date().toLocaleDateString('en-CA', { timeZone: 'America/Los_Angeles' });
}

function addDays(isoDate, n) {
  // Anchor at noon UTC and use UTC math so DST / local offsets never shift the date.
  const d = new Date(isoDate + 'T12:00:00Z');
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

function formatDateLabel(isoDate) {
  // isoDate = "2026-03-21"
  const d = new Date(isoDate + 'T00:00:00');
  const today = todayISO();
  const tomorrow = addDays(today, 1);
  if (isoDate === today) return `Today · ${d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })}`;
  if (isoDate === tomorrow) return `Tomorrow · ${d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })}`;
  return d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
}

function formatTime(isoTime) {
  // isoTime = "19:30:00" or "19:30"
  const [h, m] = isoTime.split(':').map(Number);
  const period = h >= 12 ? 'pm' : 'am';
  const hour = h % 12 || 12;
  return `${hour}:${String(m).padStart(2, '0')}${period}`;
}

function escHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// ── Hash-based deep link scroll ───────────────────────────────────────────────
function linkedMovie() {
  return document.getElementById(location.hash.slice(1))?.closest('.movie');
}

function scrollToHash() {
  document.querySelector('.movie.highlight')?.classList.remove('highlight');
  const notice = document.getElementById('showtime-notice');
  notice.hidden = true;
  if (!location.hash.startsWith('#movie-')) return;
  const screening = allShowtimes.find(s => '#movie-' + s.id === location.hash);
  if (!screening) {
    notice.hidden = false;
    render();
    notice.scrollIntoView({ block: 'center' });
    return;
  }
  document.getElementById('groupFilter').value = 'by-day';
  document.getElementById('dayFilter').value = screening.show_date;
  document.getElementById('venueFilter').value = 'all';
  document.getElementById('capacityFilter').value = 'all';
  render();
  linkedMovie()?.scrollIntoView({ block: 'center' });
}

// ── Boot ──────────────────────────────────────────────────────────────────────
init();
