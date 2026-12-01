/**
 * Settings > Integrations > Zigbee2MQTT (backend/app/zigbee2mqtt.py): the
 * MQTT broker Zigbee2MQTT uses (admins), whether it is connected, how many
 * devices came from it, and letting new Zigbee devices join.
 */

class Zigbee2MqttPanel {
  constructor(app) {
    this.app = app;
  }

  async render(container) {
    this.box = el('div', { className: 'subpanel', testid: 'zigbee2mqtt' });
    container.append(this.box);
    await this.load();
  }

  async load() {
    let info;
    try {
      info = await this.app.api.getZigbee(this.app.home.id);
    } catch (error) {
      info = { configured: false, status: error.message, devices: 0 };
    }
    this.draw(info);
  }

  draw(info) {
    const admin = this.app.can('admin');
    const connected = info.status === 'connected';
    this.box.replaceChildren(
      el('h3', { text: 'Zigbee2MQTT' }),
      el('p', { className: 'muted', text: 'Lights, plugs and sensors paired in Zigbee2MQTT show up here by themselves, and follow its names (rename them there). Contact, motion and leak sensors can be "Only when" conditions on scenes and schedules.' }),
      el('p', { className: connected ? 'muted' : 'warning', testid: 'zigbee-status', text: info.configured ? `Broker ${info.host}:${info.port}: ${info.status}. ${info.devices} ${info.devices === 1 ? 'device' : 'devices'}.` : 'No broker yet.' }),
      admin && connected ? el('button', { type: 'button', className: 'secondary', testid: 'zigbee-permit-join', text: 'Allow new devices to join (4 minutes)', onclick: () => this.permitJoin() }) : '',
      admin ? this.form(info) : '',
      admin && info.configured ? el('button', { type: 'button', className: 'ghost', testid: 'zigbee-remove', text: 'Disconnect', onclick: () => this.remove() }) : '',
    );
  }

  permitJoin() {
    return this.app.run(async () => {
      await this.app.api.zigbeePermitJoin(this.app.home.id);
      this.app.status.success('Zigbee2MQTT: new devices can join for 4 minutes. Put the device in pairing mode.');
    });
  }

  remove() {
    return this.app.run(async () => {
      this.draw(await this.app.api.removeZigbee(this.app.home.id));
      this.app.status.success('Zigbee2MQTT disconnected (its devices stay until removed).');
    });
  }

  form(info) {
    const text = (testid, value, attrs = {}) => el('input', { type: 'text', testid, value: value ?? '', autocomplete: 'off', ...attrs });
    const host = text('zigbee-host', info.host, { required: true, maxlength: '253', placeholder: '192.168.1.10' });
    const port = el('input', { type: 'number', testid: 'zigbee-port', min: '1', max: '65535', value: String(info.port || 1883), required: true });
    const username = text('zigbee-username', info.username, { maxlength: '200' });
    const secret = el('input', { type: 'password', testid: 'zigbee-password', autocomplete: 'new-password', maxlength: '200', placeholder: info.password_saved ? 'Kept: leave empty' : '' });
    const tls = el('input', { type: 'checkbox', testid: 'zigbee-tls', checked: Boolean(info.tls) });
    const base = text('zigbee-base', info.base || 'zigbee2mqtt', { required: true, maxlength: '64' });
    const form = el('form', { className: 'grid', testid: 'zigbee-broker' }, [
      el('div', { className: 'grid-fields' }, [
        field('MQTT broker', host), field('Port', port),
        field('Username', username), field('Password', secret),
        field('Base topic (Zigbee2MQTT\'s mqtt.base_topic)', base),
      ]),
      el('label', { className: 'check' }, [tls, ' TLS (usually port 8883)']),
      el('button', { type: 'submit', testid: 'zigbee-save', text: 'Save and connect' }),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.app.run(async () => {
        const saved = await this.app.api.saveZigbee(this.app.home.id, {
          host: host.value.trim(), port: Number.parseInt(port.value, 10), username: username.value.trim() || null,
          password: secret.value || null, tls: tls.checked, base: base.value.trim(),
        });
        this.app.status.success('Zigbee2MQTT broker saved: connecting (a few seconds).');
        this.draw(saved);
        setTimeout(() => { if (this.box.isConnected) this.load(); }, 12000);
      });
    });
    return form;
  }
}

window.Zigbee2MqttPanel = Zigbee2MqttPanel;
