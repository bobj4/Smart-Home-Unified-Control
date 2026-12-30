/**
 * Settings > Admin > Users > Access (a guest's row): checkboxes for what
 * that guest may use. The server enforces these on every request.
 */

const GUEST_FLAGS = [
  ['light_power', 'Turn lights and plugs on and off'],
  ['light_settings', 'Change light brightness and color'],
  ['cameras', 'See the cameras'],
  ['water_heater', 'Use the water heater'],
  ['scenes', 'Run scenes (Schedules and Scenes), whatever their devices'],
  ['thermostat_settings', 'Change thermostat settings (Early On, °C, daylight saving) on the thermostats below'],
  ['thermostat_installer', 'Change thermostat installer settings (system, wires, thresholds) on the thermostats below'],
  ['show_blocked', 'Show devices they cannot use, greyed out (otherwise hidden)'],
];

class GuestAccessDialog {
  constructor(app) {
    this.app = app;
    this.overlay = el('div', { className: 'overlay', hidden: true });
    this.overlay.addEventListener('click', (e) => { if (e.target === this.overlay) this.close(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !this.overlay.hidden) this.close(); });
    document.body.append(this.overlay);
  }

  async open(member) {
    const homeId = this.app.home.id;
    const [access, devices, cameras] = await Promise.all([
      this.app.api.getGuestAccess(homeId, member.user_id),
      this.app.api.getDevices(homeId),
      this.app.api.getCameras(homeId).catch(() => []), // Frigate off or not set up: none
    ]);
    const boxes = {};
    // Only what the home has (a choice already on stays shown, to turn off;
    // a hidden one keeps its value when saved).
    const types = new Set(devices.map((d) => d.type));
    const has = { light_power: types.has('light') || types.has('plug'), light_settings: types.has('light'), cameras: cameras.length > 0, water_heater: types.has('water_heater'), thermostat_settings: types.has('thermostat'), thermostat_installer: types.has('thermostat') };
    const flagRows = GUEST_FLAGS.map(([key, label]) => {
      boxes[key] = el('input', { type: 'checkbox', testid: `guest-${key}`, checked: Boolean(access[key]) });
      return has[key] === false && !access[key] ? '' : el('label', { className: 'check' }, [boxes[key], el('span', { text: label })]);
    });
    const thermostats = devices.filter((d) => d.type === 'thermostat');
    const thermoBoxes = thermostats.map((d) => {
      const box = el('input', { type: 'checkbox', testid: 'guest-thermostat', 'data-device-id': d.id, checked: access.thermostat_ids.includes(d.id) });
      return { id: d.id, box, label: el('label', { className: 'check' }, [box, el('span', { text: d.name })]) };
    });
    // With "See the cameras": only some of them (none ticked: every camera).
    const cameraBoxes = cameras.map((name) => {
      const box = el('input', { type: 'checkbox', testid: 'guest-camera', value: name, checked: (access.camera_names || []).includes(name) });
      return el('label', { className: 'check' }, [box, el('span', { text: name.replace(/_/g, ' ') })]);
    });
    const cameraPart = el('div', { testid: 'guest-camera-list' }, [
      el('h3', { text: 'Cameras' }),
      el('p', { className: 'muted', text: 'None ticked: every camera.' }),
      el('div', { className: 'guest-flags' }, cameraBoxes),
    ]);
    const showCameras = () => { cameraPart.hidden = !boxes.cameras.checked || !cameraBoxes.length; };
    boxes.cameras.addEventListener('change', showCameras);
    showCameras();
    const save = el('button', {
      type: 'button', testid: 'guest-access-save', text: 'Save',
      onclick: () => this.app.run(async () => {
        const body = Object.fromEntries(Object.entries(boxes).map(([key, box]) => [key, box.checked]));
        body.thermostat_ids = thermoBoxes.filter((t) => t.box.checked).map((t) => t.id);
        body.camera_names = cameraBoxes.map((l) => l.querySelector('input')).filter((b) => b.checked).map((b) => b.value);
        await this.app.api.setGuestAccess(homeId, member.user_id, body);
        this.close();
        this.app.status.success(`Saved what ${member.email} can use.`);
      }),
    });
    this.overlay.replaceChildren(el('div', { className: 'remote info-panel', testid: 'guest-access', role: 'dialog', 'aria-label': `Access for ${member.email}` }, [
      el('div', { className: 'remote-head' }, [
        el('h2', { text: `Access: ${member.name || member.email}` }),
        el('button', { type: 'button', className: 'ghost', testid: 'guest-access-close', text: '✕', 'aria-label': 'Close', onclick: () => this.close() }),
      ]),
      el('div', { className: 'guest-flags' }, flagRows),
      cameraPart,
      el('h3', { text: 'Thermostats' }),
      thermoBoxes.length
        ? el('div', { className: 'guest-flags' }, thermoBoxes.map((t) => t.label))
        : el('p', { className: 'muted', text: 'This home has no thermostats.' }),
      el('div', { className: 'row' }, [
        save,
        el('button', { type: 'button', className: 'secondary', text: 'Cancel', onclick: () => this.close() }),
      ]),
    ]));
    this.overlay.hidden = false;
  }

  close() {
    this.overlay.hidden = true;
    this.overlay.replaceChildren();
  }
}

function guestAccessDialog(app) {
  if (!app.guestAccessDialog) app.guestAccessDialog = new GuestAccessDialog(app);
  return app.guestAccessDialog;
}

window.guestAccessDialog = guestAccessDialog;
