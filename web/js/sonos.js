/**
 * Settings > Integrations > Sonos (backend/app/sonos_home.py): the
 * speakers, Find speakers on my network, Add by address (operators), the
 * announcement settings (admins): the Piper server for the words, and the
 * volume; and a test announcement.
 */

class SonosPanel {
  constructor(app) {
    this.app = app;
  }

  async render(container) {
    this.box = el('div', { className: 'subpanel', testid: 'sonos' });
    container.append(this.box);
    await this.load();
  }

  async load() {
    let info = { devices: [], settings: { piper_host: null, piper_port: 10200, volume: 40 } };
    try {
      info = await this.app.api.getSonos(this.app.home.id);
    } catch (error) {
      // At another site with its server not connected.
    }
    const home = this.app.home.id;
    const host = el('input', { type: 'text', testid: 'sonos-host', placeholder: '192.168.1.80', maxlength: '15', required: true, 'aria-label': 'IP address' });
    const add = el('form', { className: 'row' }, [host, el('button', { type: 'submit', className: 'secondary', testid: 'sonos-add', text: 'Add by address' })]);
    add.addEventListener('submit', (event) => {
      event.preventDefault();
      this.app.run(async () => {
        const added = await this.app.api.addSonos(home, host.value.trim());
        this.app.status.success(`${added.name} added.`);
        await this.load();
      });
    });
    this.box.replaceChildren(
      el('h3', { text: 'Sonos' }),
      el('p', { className: 'muted', text: 'Speakers on the home network (no account). Announcements play a chime, then the words, and what was playing comes back after. Use them as scene steps (a doorbell or an input can run the scene).' }),
      info.devices.length
        ? el('ul', { className: 'plain-list', testid: 'sonos-devices' }, info.devices.map((d) => el('li', { text: `${d.name} · ${d.host}${d.online ? '' : ' · not answering'}` })))
        : el('p', { className: 'muted', testid: 'sonos-empty', text: 'None yet.' }),
      el('button', {
        type: 'button', testid: 'sonos-discover', text: 'Find speakers on my network',
        onclick: () => this.app.run(async () => {
          const found = await this.app.api.discoverSonos(home);
          this.app.status.success(`Sonos: ${found.created} new, ${found.updated} already here.`);
          await this.load();
        }),
      }),
      add,
      this.app.can('admin') ? this.settingsForm(info.settings) : '',
      info.devices.length ? this.testForm(info.devices) : '',
    );
  }

  settingsForm(s) {
    const piper = el('input', { type: 'text', testid: 'sonos-piper-host', maxlength: '253', value: s.piper_host || '', placeholder: '127.0.0.1', autocomplete: 'off' });
    const port = el('input', { type: 'number', testid: 'sonos-piper-port', min: '1', max: '65535', value: String(s.piper_port || 10200) });
    const volume = el('input', { type: 'number', testid: 'sonos-volume', min: '5', max: '100', value: String(s.volume || 40) });
    const form = el('form', { className: 'grid', testid: 'sonos-settings' }, [
      el('strong', { text: 'Announcements' }),
      el('div', { className: 'grid-fields' }, [
        field('Piper server (for the words; empty: chime only)', piper),
        field('Piper port', port),
        field('Volume (%)', volume),
      ]),
      el('p', { className: 'muted', text: 'Piper speaks the words, on this server: deploy/linux/smarthome piper-setup (docs/SONOS.md), then 127.0.0.1 here.' }),
      el('button', { type: 'submit', testid: 'sonos-settings-save', text: 'Save' }),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.app.run(async () => {
        await this.app.api.saveSonosSettings(this.app.home.id, { piper_host: piper.value.trim() || null, piper_port: Number.parseInt(port.value, 10), volume: Number.parseInt(volume.value, 10) });
        this.app.status.success('Sonos settings saved.');
        await this.load();
      });
    });
    return form;
  }

  testForm(devices) {
    const speaker = stepChoice(devices.map((d) => [d.id, d.name]), devices[0].id, 'sonos-test-speaker');
    const words = el('input', { type: 'text', testid: 'sonos-test-words', maxlength: '300', value: 'This is a test announcement.' });
    const form = el('form', { className: 'row' }, [speaker, words, el('button', { type: 'submit', className: 'secondary', testid: 'sonos-test', text: 'Test announcement' })]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.app.run(async () => {
        await this.app.api.testSonos(this.app.home.id, speaker.value, words.value.trim());
        this.app.status.success('Announcement sent: it plays in a few seconds.');
      });
    });
    return form;
  }
}

window.SonosPanel = SonosPanel;
