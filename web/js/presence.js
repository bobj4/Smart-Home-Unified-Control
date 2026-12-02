/**
 * Presence (backend/app/presence.py): the People list at the top of the
 * Schedules and Scenes tab (who is home; each person's Auto / Home / Away
 * switch, theirs or, for admins, anyone's), and the app's check-in: with
 * "Check in with my phone's location" on (kept with the person, on the
 * server), the app open on a phone or tablet sends where it is every few
 * minutes; the server keeps only home or away.
 */

const CHECKIN_EVERY_MS = 5 * 60 * 1000;
const CHECKIN_MIN_GAP_MS = 2 * 60 * 1000;

/** Only a phone or tablet checks in (a computer at home would always say
 * home). An iPad says it is a Mac, but a Mac has no touch screen. */
function carriedDevice() {
  const agent = navigator.userAgent;
  return /Android|iPhone|iPad|Mobile/i.test(agent) || (/Macintosh/.test(agent) && navigator.maxTouchPoints > 1);
}

const presenceCheckIn = {
  lastAt: 0,
  on: {}, // home id -> whether this person checks in (kept on the server)

  /** One check-in now, if it is on for this person and this is a phone; the answer. */
  async send(force = false) {
    const app = window.smartHomeApp;
    if (!app || !app.account || !app.home || !navigator.geolocation || !carriedDevice()) return null;
    const homeId = app.home.id;
    if (!(homeId in this.on)) {
      const data = await app.api.getPresence(homeId).catch(() => null);
      const me = data && data.people.find((p) => p.id === data.me);
      this.on[homeId] = Boolean(me && me.app_checkin);
    }
    if (!this.on[homeId]) return null;
    if (!force && Date.now() - this.lastAt < CHECKIN_MIN_GAP_MS) return null;
    this.lastAt = Date.now();
    const where = await new Promise((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(resolve, reject, { enableHighAccuracy: false, maximumAge: 60000, timeout: 20000 });
    });
    return app.api.checkIn(homeId, {
      latitude: where.coords.latitude,
      longitude: where.coords.longitude,
      accuracy: Math.min(where.coords.accuracy || 0, 10000),
    });
  },

  start() {
    const tick = () => this.send().catch(() => {}); // no location or offline: next time
    setInterval(() => { if (document.visibilityState === 'visible') tick(); }, CHECKIN_EVERY_MS);
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') tick(); });
    setTimeout(tick, 5000);
  },
};

class PeoplePanel {
  constructor(view, data) {
    this.view = view;
    this.app = view.app;
    this.data = data;
  }

  render() {
    const { people, me, can_admin: admin } = this.data;
    if (!people.length) {
      return admin ? el('p', { className: 'muted', testid: 'people-empty', text: 'Presence: add the people who live here in Settings > Admin > Schedules and Scenes, for Away Mode when everyone leaves.' }) : '';
    }
    const rows = people.map((p) => this.row(p, p.id === me, admin));
    const away = this.data.away_mode;
    return el('section', { className: 'room', testid: 'people' }, [
      el('h2', { text: 'People' }),
      el('p', { className: 'muted', testid: 'people-summary', text: `${this.data.someone_home ? 'Someone is home' : 'No one is home'} · Away Mode ${away ? 'on' : 'off'}` }),
      el('div', { className: 'device-grid' }, rows),
    ]);
  }

  row(person, mine, admin) {
    const home = this.app.home.id;
    const parts = [
      el('div', { className: 'card-head' }, [
        el('h3', { text: person.name }),
        el('span', { className: `badge ${person.home ? 'on' : ''}`, testid: 'person-state', text: person.home ? 'Home' : 'Away' }),
      ]),
    ];
    if (mine || admin) {
      const mode = stepChoice([['auto', 'Auto'], ['home', 'Home (until Auto)'], ['away', 'Away (until Auto)']], person.mode, 'person-mode');
      mode.setAttribute('aria-label', `${person.name}: home or away`);
      mode.addEventListener('change', () => this.view.act(() => this.app.api.setPresenceMode(home, person.id, mode.value), () => `${person.name}: ${mode.options[mode.selectedIndex].text}.`));
      parts.push(field('Switch', mode));
    } else if (person.mode !== 'auto') {
      parts.push(el('p', { className: 'muted', text: `Set to ${person.mode} by hand.` }));
    }
    if (mine) parts.push(this.checkInBox(person));
    return el('div', { className: 'device-card person-card', testid: 'person-card', 'data-person-id': person.id }, parts);
  }

  checkInBox(person) {
    const home = this.app.home.id;
    const box = el('input', { type: 'checkbox', testid: 'presence-checkin', checked: Boolean(person.app_checkin) });
    box.addEventListener('change', () => this.app.run(async () => {
      await this.app.api.setPresenceCheckIn(home, person.id, box.checked);
      presenceCheckIn.on[home] = box.checked;
      if (!box.checked) return;
      if (!this.data.location_set) {
        this.app.status.error('The home\'s location is not set yet (Settings > Admin > Schedules and Scenes).');
        return;
      }
      if (!carriedDevice()) {
        this.app.status.success('Check-in is on: your phone checks in while the app is open on it.');
        return;
      }
      try {
        const answer = await presenceCheckIn.send(true);
        if (answer) this.app.status.success(answer.home === null ? 'Checked in: too close to the edge to tell yet; it tries again in a few minutes.' : `Checked in: ${answer.home ? 'home' : 'away'}.`);
      } catch (error) {
        this.app.status.error(error && error.code === 1 ? 'Location is blocked for this app: allow it in the browser\'s settings.' : `Check-in failed: ${error.message || error}`);
      }
      await this.view.load();
    }));
    return el('label', { className: 'check' }, [box, ' Check in with my phone\'s location (while the app is open on it)']);
  }
}

window.PeoplePanel = PeoplePanel;
window.presenceCheckIn = presenceCheckIn;
document.addEventListener('DOMContentLoaded', () => presenceCheckIn.start());
