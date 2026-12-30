/**
 * Settings > Admin > Schedules and Scenes: the home's time zone, its
 * location (for sunrise and sunset), who may make and change scenes and
 * schedules, and a switch pausing every schedule (going away, say).
 */

function sunClockText(iso) {
  return iso ? new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', timeZone: undefined }) : 'none today';
}

class ScheduleSettingsPanel {
  constructor(app) {
    this.app = app;
  }

  /** Drawn into `container`; or, with `form`, drawn again inside that same
   * form (after a save), so its heading still folds the section. */
  async render(container, form = null) {
    const data = await this.app.api.getAutomation(this.app.home.id).catch(() => null);
    if (!data) return; // at another site with its server not connected
    const s = data.settings;
    const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    const zones = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : [];
    const names = [...new Set(['UTC', s.time_zone, browserZone, ...zones])].filter(Boolean);
    const zone = el('select', { testid: 'schedule-zone' }, names.map((z) => el('option', { value: z, text: z })));
    zone.value = s.time_zone === 'UTC' && browserZone ? browserZone : s.time_zone;
    const place = el('input', {
      type: 'text', testid: 'schedule-location', placeholder: 'e.g. 40.7128, -74.0060',
      value: s.latitude === null ? '' : `${s.latitude}, ${s.longitude}`, 'aria-label': 'Latitude, longitude',
    });
    const editors = stepChoice([['admin', 'Admins'], ['operator', 'Operators and admins'], ['member', 'Everyone (not guests)']], s.editors, 'schedule-editors');
    const paused = switchInput('schedule-paused', s.paused, 'Pause every schedule');
    const nestOn = (this.app.devices.integrationsOn || new Set()).has('google_nest');
    const doorbell = stepChoice([['', 'Nothing'], ...data.scenes.map((x) => [x.id, x.name])], s.doorbell_scene_id || '', 'schedule-doorbell-scene');
    const sun = s.sun_today
      ? el('p', { className: 'muted', testid: 'schedule-sun-today', text: `Today there: sunrise ${sunClockText(s.sun_today.sunrise)}, sunset ${sunClockText(s.sun_today.sunset)} (your device's time).` })
      : el('p', { className: 'muted', text: 'Set the location for sunrise and sunset schedules: from the home\'s address (Admin > Home), or in a map app press and hold (or right-click) your home to copy its latitude and longitude.' });
    const source = el('p', { className: 'muted', testid: 'schedule-location-source', text: s.location_source === 'address' ? 'Location from the home\'s address; it follows when the address changes.' : (s.latitude === null ? '' : 'Location typed in.') });
    const locate = el('button', {
      type: 'button', className: 'secondary', testid: 'schedule-locate', text: 'Use the home\'s address',
      onclick: () => this.app.run(async () => {
        await this.app.api.locateFromAddress(this.app.home.id);
        this.app.status.success('Location set from the home\'s address.');
        await this.render(null, target);
      }),
    });
    const note = formNote('schedule-settings-note');
    const parts = [
      el('p', { className: 'muted', text: 'Schedules this server runs (the Schedules and Scenes tab), in this home\'s time zone.' }),
      el('div', { className: 'row' }, [field('Time zone', zone), field('Location (latitude, longitude)', place)]),
      el('div', { className: 'actions' }, [locate]),
      source,
      sun,
      field('Who may make and change scenes and schedules', editors),
      settingRow('Pause every schedule', 'Away Mode (Scenes still run when pressed)', paused),
      // Only with Google Nest (its doorbells), or a scene still chosen for it.
      nestOn || s.doorbell_scene_id ? field('When a doorbell rings (Google Nest), run', doorbell) : '',
      note,
      el('button', { type: 'submit', testid: 'schedule-settings-save', text: 'Save' }),
    ];
    const target = form || el('form', { className: 'subpanel', testid: 'schedule-settings' });
    target.replaceChildren(target.querySelector(':scope > h3') || el('h3', { text: 'Schedules and Scenes' }), ...parts);
    target.save = () => {
      const numbers = place.value.split(/[,\s]+/).filter(Boolean).map(Number);
      if (place.value.trim() && (numbers.length !== 2 || numbers.some(Number.isNaN))) {
        note.dataset.kind = 'error';
        note.textContent = 'Write the location as latitude, longitude (e.g. 40.7128, -74.0060).';
        return;
      }
      const [latitude = null, longitude = null] = place.value.trim() ? numbers : [];
      this.app.run(async () => {
        await this.app.api.setAutomationSettings(this.app.home.id, { time_zone: zone.value, latitude, longitude, editors: editors.value, paused: paused.checked, doorbell_scene_id: doorbell.value || null });
        this.app.status.success('Schedule settings saved.');
        await this.render(null, target);
      });
    };
    if (form) return;
    target.addEventListener('submit', (event) => {
      event.preventDefault();
      target.save(); // the fields of the latest drawing
    });
    container.append(target);
  }
}

window.ScheduleSettingsPanel = ScheduleSettingsPanel;
