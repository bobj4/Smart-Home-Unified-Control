/**
 * Settings > Admin > Schedules and Scenes > Inputs (admins): an alarm
 * relay's output, say, that runs a scene, alerts and shows as a sensor.
 * Which kinds are on (by URL, over MQTT, wired to the server), the MQTT
 * broker and GPIO chip, and each input. See app/inputs.py, docs/INPUTS.md.
 *
 * Also the line on an input's sensor card ("Triggered · 4:31 AM").
 */

const INPUT_SOURCES = { webhook: 'By URL (network module)', mqtt: 'MQTT', wired: 'Wired (GPIO)' };

function inputStatus(state) {
  const on = state.input === 'Triggered';
  const since = state.since ? ` · since ${new Date(state.since).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}` : '';
  return el('p', { className: on ? 'warning' : 'muted', testid: 'input-status', text: `${state.input || 'Clear'}${since}` });
}

class InputsPanel {
  constructor(app) {
    this.app = app;
  }

  async render(container) {
    this.box = el('section', { className: 'subpanel', testid: 'inputs' });
    container.append(this.box);
    await this.load();
  }

  async load() {
    const home = this.app.home.id;
    const [data, automation] = await Promise.all([
      this.app.api.getInputs(home),
      this.app.api.getAutomation(home).catch(() => ({ scenes: [] })),
    ]);
    this.data = data;
    this.scenes = automation.scenes || [];
    this.draw();
  }

  draw(shown = null) {
    const { settings, status, inputs } = this.data;
    const sources = Object.keys(INPUT_SOURCES).filter((s) => settings[`${s}_enabled`]);
    this.box.replaceChildren(
      el('h3', { text: 'Inputs' }),
      el('p', { className: 'muted', text: 'Contacts that tell the app something happened (an alarm relay\'s output, say): each shows as a sensor, can run a scene when it triggers and another when it clears, and can alert.' }),
      this.settingsForm(settings, status),
      shown ? this.urlBox(shown) : '',
      inputs.length ? el('div', { className: 'device-grid', testid: 'input-list' }, inputs.map((i) => this.row(i))) : el('p', { className: 'muted', testid: 'inputs-empty', text: 'No inputs yet.' }),
      sources.length ? el('button', { type: 'button', className: 'secondary', testid: 'input-add', text: 'Add input', onclick: () => this.edit(null, sources) }) : el('p', { className: 'muted', text: 'Turn on a kind of input above to add one.' }),
    );
  }

  settingsForm(s, status) {
    const webhook = switchInput('inputs-webhook', s.webhook_enabled, 'Inputs by URL');
    const mqtt = switchInput('inputs-mqtt', s.mqtt_enabled, 'Inputs over MQTT');
    const wired = switchInput('inputs-wired', s.wired_enabled, 'Wired inputs');
    const host = el('input', { type: 'text', testid: 'inputs-mqtt-host', value: s.mqtt_host || '', placeholder: '192.168.1.10' });
    const port = el('input', { type: 'number', testid: 'inputs-mqtt-port', value: String(s.mqtt_port || 1883), min: '1', max: '65535' });
    const user = el('input', { type: 'text', testid: 'inputs-mqtt-user', value: s.mqtt_username || '', autocomplete: 'off' });
    const password = el('input', { type: 'password', testid: 'inputs-mqtt-password', autocomplete: 'new-password', placeholder: s.mqtt_password_set ? 'Kept: leave empty' : '' });
    const tls = el('input', { type: 'checkbox', testid: 'inputs-mqtt-tls', checked: s.mqtt_tls });
    const chip = el('input', { type: 'text', testid: 'inputs-wired-chip', value: s.wired_chip || '/dev/gpiochip0' });
    const state = (kind) => (status[kind] ? el('p', { className: 'muted', testid: `inputs-${kind}-status`, text: `Now: ${status[kind]}` }) : '');
    const form = el('form', { testid: 'inputs-settings' }, [
      settingRow('Inputs by URL', 'Network modules (Shelly, ESPHome...) call each input\'s own secret address.', webhook),
      settingRow('Inputs over MQTT', 'From your MQTT broker: each input\'s topic and its on and off messages.', mqtt),
      el('div', { className: 'row', hidden: !s.mqtt_enabled }, [field('Broker address', host), field('Port', port), field('Username (optional)', user), field('Password (optional)', password), field('TLS', tls)]),
      s.mqtt_enabled ? state('mqtt') : '',
      settingRow('Wired inputs', 'GPIO lines of this server (the container needs the chip: docs/INPUTS.md).', wired),
      el('div', { className: 'row', hidden: !s.wired_enabled }, [field('GPIO chip', chip)]),
      s.wired_enabled ? state('wired') : '',
      el('button', { type: 'submit', testid: 'inputs-settings-save', text: 'Save' }),
    ]);
    [mqtt, wired].forEach((toggle, index) => toggle.addEventListener('change', () => {
      form.querySelectorAll('.row')[index].hidden = !toggle.checked;
    }));
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.app.run(async () => {
        const body = {
          webhook_enabled: webhook.checked, mqtt_enabled: mqtt.checked, wired_enabled: wired.checked,
          mqtt_host: host.value.trim(), mqtt_port: Number.parseInt(port.value, 10) || 1883,
          mqtt_username: user.value.trim(), mqtt_tls: tls.checked, wired_chip: chip.value.trim(),
        };
        if (password.value) body.mqtt_password = password.value;
        await this.app.api.setInputSettings(this.app.home.id, body);
        this.app.status.success('Input settings saved.');
        await this.load();
      });
    });
    return form;
  }

  sceneName(id) {
    const scene = this.scenes.find((s) => s.id === id);
    return scene ? scene.name : null;
  }

  row(i) {
    const runs = [this.sceneName(i.on_scene_id) && `runs ${this.sceneName(i.on_scene_id)}`, this.sceneName(i.off_scene_id) && `clears with ${this.sceneName(i.off_scene_id)}`].filter(Boolean).join(', ');
    const home = this.app.home.id;
    const act = (work, text) => () => this.app.run(async () => {
      const result = await work();
      if (text) this.app.status.success(text(result));
      await this.load();
      if (result && result.token) this.draw(result);
    });
    return el('div', { className: 'device-card', testid: 'input-row', 'data-input-id': i.id }, [
      el('strong', { text: i.name }),
      el('p', { className: i.triggered ? 'warning' : 'muted', testid: 'input-row-state', text: `${i.triggered ? 'Triggered' : 'Clear'} · ${INPUT_SOURCES[i.source]}${i.enabled ? '' : ' · off'}${runs ? ` · ${runs}` : ''}${i.alert ? ' · alerts' : ''}` }),
      el('div', { className: 'row' }, [
        el('button', { type: 'button', className: 'secondary', testid: 'input-edit', text: 'Change', onclick: () => this.edit(i, [i.source]) }),
        el('button', { type: 'button', className: 'secondary', testid: 'input-test', text: i.triggered ? 'Test: clear' : 'Test: trigger', onclick: act(() => this.app.api.testInput(home, i.id, !i.triggered), (r) => `${i.name}: ${r.triggered ? 'triggered' : 'clear'} (test).`) }),
        i.source === 'webhook' ? el('button', { type: 'button', className: 'secondary', testid: 'input-new-url', text: 'New address', onclick: act(() => this.app.api.newInputUrl(home, i.id), () => 'New address made: the old one no longer works.') }) : '',
        el('button', { type: 'button', className: 'ghost', testid: 'input-delete', text: 'Delete', onclick: act(() => this.app.api.deleteInput(home, i.id), () => `${i.name} deleted.`) }),
      ]),
    ]);
  }

  /** The secret addresses of a URL input, shown once. */
  urlBox(shown) {
    const base = `${window.location.origin}${this.data.hook_path.replace('{token}', shown.token)}`;
    const line = (label, url, testid) => el('div', { className: 'row' }, [
      el('code', { testid, text: url }),
      el('button', { type: 'button', className: 'ghost', text: `Copy ${label}`, onclick: () => navigator.clipboard?.writeText(url).then(() => this.app.status.success('Copied.')) }),
    ]);
    return el('div', { className: 'subpanel', testid: 'input-url-box' }, [
      el('p', { text: `${shown.name}: give the module these addresses (GET or POST). They are shown only now; keep them secret.` }),
      line('trigger', `${base}/on`, 'input-url-on'),
      line('clear', `${base}/off`, 'input-url-off'),
    ]);
  }

  edit(i, sources) {
    const name = el('input', { type: 'text', testid: 'input-name', required: true, maxlength: '100', value: i ? i.name : '' });
    const room = el('input', { type: 'text', testid: 'input-room', maxlength: '100', placeholder: 'Room (optional)' });
    const source = el('select', { testid: 'input-source', disabled: Boolean(i) }, sources.map((s) => el('option', { value: s, text: INPUT_SOURCES[s] })));
    const topic = el('input', { type: 'text', testid: 'input-topic', value: i?.topic || '', placeholder: 'alarm/relay1' });
    const onText = el('input', { type: 'text', testid: 'input-on-payload', value: i?.on_payload || 'ON' });
    const offText = el('input', { type: 'text', testid: 'input-off-payload', value: i?.off_payload || 'OFF' });
    const line = el('input', { type: 'number', testid: 'input-line', min: '0', max: '511', value: i?.line ?? '' });
    const low = el('input', { type: 'checkbox', testid: 'input-active-low', checked: i ? i.active_low : true });
    const scenes = (value, testid) => {
      const pick = el('select', { testid }, [el('option', { value: '', text: 'Nothing' }), ...this.scenes.map((s) => el('option', { value: s.id, text: s.name }))]);
      pick.value = value || '';
      return pick;
    };
    const onScene = scenes(i?.on_scene_id, 'input-on-scene');
    const offScene = scenes(i?.off_scene_id, 'input-off-scene');
    const alert = el('input', { type: 'checkbox', testid: 'input-alert', checked: i ? i.alert : true });
    const enabled = el('input', { type: 'checkbox', testid: 'input-enabled', checked: i ? i.enabled : true });
    const mqttPart = el('div', { className: 'row' }, [field('Topic', topic), field('Triggered when the message is', onText), field('Clear when it is', offText)]);
    const wiredPart = el('div', { className: 'row' }, [field('GPIO line', line), field('Triggered when pulled to ground', low)]);
    const show = () => {
      mqttPart.hidden = source.value !== 'mqtt';
      wiredPart.hidden = source.value !== 'wired';
    };
    source.value = i ? i.source : sources[0];
    source.addEventListener('change', show);
    show();
    const form = el('form', { className: 'subpanel', testid: 'input-editor' }, [
      el('h4', { text: i ? `Change ${i.name}` : 'New input' }),
      el('div', { className: 'row' }, [field('Name', name), field('Room', room), field('Kind', source)]),
      mqttPart, wiredPart,
      el('div', { className: 'row' }, [field('When it triggers, run', onScene), field('When it clears, run', offScene)]),
      el('div', { className: 'row' }, [field('Alert when it triggers', alert), field('On', enabled)]),
      el('div', { className: 'actions' }, [
        el('button', { type: 'submit', testid: 'input-save', text: 'Save' }),
        el('button', { type: 'button', className: 'ghost', text: 'Cancel', onclick: () => this.draw() }),
      ]),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.app.run(async () => {
        const body = {
          name: name.value.trim(), source: source.value, enabled: enabled.checked, alert: alert.checked,
          on_scene_id: onScene.value || null, off_scene_id: offScene.value || null,
          on_payload: onText.value.trim() || 'ON', off_payload: offText.value.trim() || 'OFF', active_low: low.checked,
        };
        if (room.value.trim()) body.room = room.value.trim();
        if (source.value === 'mqtt') body.topic = topic.value.trim();
        if (source.value === 'wired' && line.value !== '') body.line = Number.parseInt(line.value, 10);
        const home = this.app.home.id;
        const saved = i ? await this.app.api.changeInput(home, i.id, body) : await this.app.api.addInput(home, body);
        this.app.status.success(`${saved.name} saved.`);
        await this.load();
        if (saved.token) this.draw(saved);
      });
    });
    this.box.querySelector('[data-testid="input-add"]')?.remove();
    this.box.append(form);
    name.focus();
  }
}

window.InputsPanel = InputsPanel;
