/**
 * TV remote: a panel over the devices view with every TV command the backend
 * accepts. While the TV is off, only Power and Close work.
 */

const TV_INPUTS = [['tv', 'TV'], ['hdmi1', 'HDMI 1'], ['hdmi2', 'HDMI 2'], ['hdmi3', 'HDMI 3'], ['hdmi4', 'HDMI 4'], ['usb', 'USB']];
const TV_APPS = [['netflix', 'Netflix'], ['youtube', 'YouTube'], ['prime_video', 'Prime Video'], ['disney_plus', 'Disney+'], ['hulu', 'Hulu'], ['spotify', 'Spotify']];
const TV_DEFAULTS = { on: false, volume: 10, muted: false, channel: 1, input: 'tv', app: null };
const DPAD = [['up', '▲', 'Up'], ['left', '◀', 'Left'], ['select', 'OK', 'Select'], ['right', '▶', 'Right'], ['down', '▼', 'Down']];
// Media keys are drawn as small icons (24x24 paths), like the other keys.
const MEDIA_KEYS = [
  ['rewind', 'M11 6v12L3 12zM21 6v12l-8-6z', 'Rewind'],
  ['play', 'M7 5v14l12-7z', 'Play'],
  ['pause', 'M6 5h4v14H6zM14 5h4v14h-4z', 'Pause'],
  ['stop', 'M6 6h12v12H6z', 'Stop'],
  ['fast_forward', 'M3 6v12l8-6zM13 6v12l8-6z', 'Fast forward'],
];
// Home and Info sit in their own row under Power; these are the rest.
const MENU_KEYS = [['back', 'Back'], ['menu', 'Menu'], ['guide', 'Guide']];

/** The power symbol drawn, not the ⏻ character: many phones and Windows
 * fonts have no glyph for it and show an empty box. */
function powerButton(button) {
  button.prepend(svg('svg', { viewBox: '0 0 24 24', width: '18', height: '18', 'aria-hidden': 'true', focusable: 'false', className: 'power-icon' }, [
    svg('path', { d: 'M12 3v8' }),
    svg('path', { d: 'M6.3 7.2a8 8 0 1 0 11.4 0' }),
  ]));
  return button;
}

function mediaIcon(path) {
  return svg('svg', { viewBox: '0 0 24 24', width: '18', height: '18', 'aria-hidden': 'true', focusable: 'false' }, [
    svg('path', { d: path, fill: 'currentColor' }),
  ]);
}

class TvRemote {
  constructor(app) {
    this.app = app;
    this.device = null;
    this.overlay = el('div', { className: 'overlay', hidden: true });
    this.overlay.addEventListener('click', (e) => { if (e.target === this.overlay) this.close(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && this.device) this.close(); });
    document.body.append(this.overlay);
  }

  get state() {
    return { ...TV_DEFAULTS, ...(this.device ? this.device.state : {}) };
  }

  open(device) {
    this.device = { ...device, state: { ...(device.state || {}) } };
    this.sources = null;
    this.sourcesAsked = false;
    this.liveInput = null;
    this.render();
    if (device.smartthings) this.loadSources(device.id);
    this.overlay.hidden = false;
    this.overlay.querySelector('[data-testid="remote-power"]').focus();
  }

  /** A TV linked to SmartThings: its inputs by name (else the fixed list). */
  async loadSources(deviceId) {
    this.sourcesAsked = true;
    try {
      const found = await this.app.api.getTvSources(this.app.home.id, deviceId);
      if (!this.device || this.device.id !== deviceId || !found.sources.length) return;
      this.sources = found.sources.map((s) => [s.id, s.name]);
      // The TV's real input, until a command here changes the saved one.
      if (found.current) {
        this.liveInput = { saved: this.device.state.input, current: found.current };
        this.device.state.input = found.current;
      }
      this.render();
    } catch (error) {
      // The fixed inputs still work by key.
    }
  }

  close() {
    this.device = null;
    this.overlay.hidden = true;
    this.overlay.replaceChildren();
    this.app.devices.load().catch((error) => this.app.handleError(error));
  }

  /** A mark that moves on with every command: a device list read before
   * the latest command must not undo what that command just showed. */
  mark() {
    return this.commands || 0;
  }

  /** Keep the open remote in step with a fresh device list. */
  refresh(devices, mark = this.mark()) {
    if (!this.device) return;
    const stale = mark !== this.mark();
    let fresh = devices.find((d) => d.id === this.device.id);
    if (!fresh || !fresh.controllable) {
      if (!stale) this.close();
      return;
    }
    // Read before the latest command: its names and apps are news, its
    // state is not (the command's answer is newer).
    if (stale) fresh = { ...fresh, state: this.device.state, pending: this.device.pending || null };
    const live = this.liveInput;
    if (live && fresh.state && fresh.state.input === live.saved) fresh = { ...fresh, state: { ...fresh.state, input: live.current } };
    else this.liveInput = null;
    const same = JSON.stringify(fresh.state || {}) === JSON.stringify(this.device.state)
      && fresh.name === this.device.name && (fresh.pending || null) === (this.device.pending || null)
      && JSON.stringify(fresh.quick_apps || []) === JSON.stringify(this.device.quick_apps || [])
      && JSON.stringify(fresh.input_names || {}) === JSON.stringify(this.device.input_names || {});
    this.device = { ...fresh, state: { ...(fresh.state || {}) } };
    if (fresh.smartthings && !this.sourcesAsked) this.loadSources(fresh.id);
    // Redraw only when something changed, so the open remote keeps its
    // buttons (and focus) between the 5-second refreshes.
    if (!same) this.render();
  }

  send(command, payload = {}) {
    const device = this.device;
    this.commands = this.mark() + 1;
    return this.app.run(async () => {
      const result = await this.app.api.sendCommand(this.app.home.id, device.id, command, payload);
      this.commands = this.mark() + 1;
      if (this.device && this.device.id === device.id) {
        this.device.state = result.state;
        this.device.pending = result.pending || null;
        this.render();
        if (result.pending) this.waitForPower();
      }
      this.app.status.success(`${device.name}: ${command.replace(/_/g, ' ')}.`);
    });
  }

  /** While the TV has not confirmed On or Off, re-read it every 3 seconds
   * (the page's own refresh pauses while the remote is open). */
  waitForPower() {
    clearTimeout(this.powerTimer);
    this.powerTimer = setTimeout(async () => {
      if (!this.device || !this.device.pending) return;
      try {
        await this.app.devices.load({ live: true });
      } finally {
        if (this.device && this.device.pending) this.waitForPower();
      }
    }, 3000);
  }

  /** 2010-2015 TVs (legacy and encrypted protocols) cannot launch apps. */
  canLaunchApps() {
    const d = this.device;
    return !d || d.integration !== 'samsung_tv' || d.protocol === 'tizen';
  }

  /** The quick-app buttons: [id, name, command]. The TV's chosen apps (⋯ on its tile), else the usual six. */
  apps() {
    const chosen = (this.device && this.device.quick_apps) || [];
    if (chosen.length) return chosen.map((a) => [a.id, a.name, 'open_app']);
    return TV_APPS.map(([id, name]) => [id, name, 'launch_app']);
  }

  button(testid, text, onclick, { label, className = 'key', always = false } = {}) {
    return el('button', {
      type: 'button', className, testid, text, onclick,
      'aria-label': label, title: label, disabled: !always && !this.state.on,
    });
  }

  /** Power, or "Turning on…" (not pressable) until the TV says it is. */
  powerKey(off) {
    const pending = this.device && this.device.pending;
    const text = pending ? `Turning ${pending}…` : 'Power';
    const button = powerButton(this.button('remote-power', text, () => this.send(off ? 'turn_on' : 'turn_off'), { className: `power${off ? '' : ' on'}${pending ? ' pending' : ''}`, always: true }));
    button.disabled = Boolean(pending);
    return button;
  }

  render() {
    const s = this.state;
    const off = !s.on;
    const source = s.app
      ? (this.apps().find(([id]) => id === s.app) || TV_APPS.find(([id]) => id === s.app) || [s.app, 'App'])[1]
      : ((this.sources || namedTvInputs(this.device)).find(([id]) => id === s.input) || [s.input, s.input])[1];
    const screen = el('div', { className: `tv-screen${off ? ' off' : ''}`, testid: 'remote-screen' }, [
      el('strong', { text: off ? 'Off' : source }),
      el('span', { testid: 'remote-channel', text: off ? '' : `Channel ${s.channel}` }),
      el('span', { testid: 'remote-volume', text: off ? '' : (s.muted ? 'Muted' : `Volume ${s.volume}`) }),
    ]);

    const level = el('input', { type: 'range', min: '0', max: '100', step: '1', testid: 'remote-volume-level', value: String(s.volume), disabled: off, 'aria-label': 'Volume level' });
    level.addEventListener('change', () => this.send('set_volume', { level: Number(level.value) }));
    whileSliding(level, (value) => { // the number follows the slider
      screen.querySelector('[data-testid="remote-volume"]').textContent = `Volume ${value}`;
    });
    const channel = el('input', { type: 'number', min: '1', max: '9999', testid: 'remote-channel-input', inputmode: 'numeric', disabled: off, 'aria-label': 'Channel number' });
    const goTo = () => {
      const number = Number(channel.value);
      if (!Number.isInteger(number) || number < 1 || number > 9999) {
        this.app.status.error('Enter a channel from 1 to 9999.');
        return;
      }
      this.send('set_channel', { channel: number });
    };
    channel.addEventListener('keydown', (e) => { if (e.key === 'Enter') goTo(); });
    const named = Boolean(this.sources);
    const input = el('select', { testid: 'remote-input', disabled: off, 'aria-label': 'Input', 'data-named': String(named) },
      (this.sources || namedTvInputs(this.device)).map(([id, name]) => el('option', { value: id, text: name })));
    input.value = s.input;
    input.addEventListener('change', () => this.send(named ? 'set_source' : 'set_input', { source: input.value }));

    const key = (id, text, label) => this.button(`remote-key-${id}`, text, () => this.send('press_key', { key: id }), { label });
    const panel = el('div', { className: 'remote', testid: 'tv-remote', role: 'dialog', 'aria-label': `${this.device.name} remote` }, [
      el('div', { className: 'remote-head' }, [
        el('h2', { text: this.device.name }),
        this.button('remote-close', '✕', () => this.close(), { label: 'Close remote', className: 'ghost', always: true }),
      ]),
      screen,
      el('div', { className: 'remote-row' }, [
        this.powerKey(off),
        this.button('remote-mute', s.muted ? 'Unmute' : 'Mute', () => this.send('toggle_mute'), { className: 'key wide' }),
      ]),
      el('div', { className: 'remote-row remote-split', testid: 'remote-home-info' }, [key('home', 'Home', 'Home'), key('info', 'Info', 'Info')]),
      el('div', { className: 'remote-rockers' }, [
        el('div', { className: 'rocker' }, [
          this.button('remote-volume-up', '+', () => this.send('volume_up'), { label: 'Volume up' }),
          el('span', { text: 'VOL' }),
          this.button('remote-volume-down', '−', () => this.send('volume_down'), { label: 'Volume down' }),
        ]),
        el('div', { className: 'dpad' }, DPAD.map(([id, text, label]) => {
          const button = key(id, text, label);
          button.classList.add(`dpad-${id}`);
          return button;
        })),
        el('div', { className: 'rocker' }, [
          this.button('remote-channel-up', '+', () => this.send('channel_up'), { label: 'Channel up' }),
          el('span', { text: 'CH' }),
          this.button('remote-channel-down', '−', () => this.send('channel_down'), { label: 'Channel down' }),
        ]),
      ]),
      el('div', { className: 'remote-row keys' }, MENU_KEYS.map(([id, text]) => key(id, text, text))),
      el('div', { className: 'remote-row keys' }, MEDIA_KEYS.map(([id, path, label]) => {
        const button = key(id, '', label);
        button.append(mediaIcon(path));
        return button;
      })),
      this.device.integration === 'simulated' ? field('Volume', level) : null,
      el('div', { className: 'remote-row' }, [field('Channel', channel), this.button('remote-channel-go', 'Go', goTo, { className: 'key' })]),
      field('Input', input),
      this.canLaunchApps() ? el('div', { className: 'remote-apps', testid: 'remote-apps' }, this.apps().map(([id, name, command]) => this.button(`remote-app-${id}`, name, () => this.send(command, command === 'open_app' ? { app_id: id } : { app: id }), { className: `app${s.app === id ? ' active' : ''}` }))) : null,
    ]);
    const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.testid : null;
    this.overlay.replaceChildren(panel);
    const again = focused && panel.querySelector(`[data-testid="${focused}"]`);
    if (again && !again.disabled) again.focus();
  }
}

window.TvRemote = TvRemote;
