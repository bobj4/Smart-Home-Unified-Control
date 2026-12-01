/**
 * Settings > Integrations > WiZ, Govee (backend/app/lan_lights.py) and
 * Shelly (backend/app/shelly_home.py): their devices on the home network,
 * a search of the network, and Add by address (operators). Rename, move to
 * rooms and remove them like any device.
 */

const LAN_LIGHTS = {
  wiz: ['WiZ', 'WiZ lights and plugs answer on the home network (no account). Set them up in the WiZ app first.', 'Find lights on my network'],
  govee: ['Govee', 'Turn on LAN Control for each light in the Govee Home app (the light\'s settings), then search.', 'Find lights on my network'],
  shelly: ['Shelly', 'Relays and plugs switch on and off; their power, and Shelly meters\' (EM, Pro 3EM), show on the Energy window. A device with a password is not supported.', 'Find Shelly devices on my network'],
};

class LanLightsPanel {
  constructor(app, brand) {
    this.app = app;
    this.brand = brand;
  }

  async render(container) {
    this.box = el('div', { className: 'subpanel', testid: `lan-${this.brand}` });
    container.append(this.box);
    await this.load();
  }

  async load() {
    const [name, about, search] = LAN_LIGHTS[this.brand];
    let devices = [];
    try {
      devices = (await this.app.api.getLanLights(this.app.home.id, this.brand)).devices;
    } catch (error) {
      // At another site with its server not connected: the buttons still show.
    }
    const host = el('input', { type: 'text', testid: 'lan-host', placeholder: '192.168.1.60', maxlength: '15', required: true, 'aria-label': 'IP address' });
    const form = el('form', { className: 'row' }, [
      host,
      el('button', { type: 'submit', className: 'secondary', testid: 'lan-add', text: 'Add by address' }),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.app.run(async () => {
        const added = await this.app.api.addLanLight(this.app.home.id, this.brand, host.value.trim());
        this.app.status.success(`${[].concat(added).map((d) => d.name).join(', ')} added.`);
        await this.load();
      });
    });
    this.box.replaceChildren(
      el('h3', { text: name }),
      el('p', { className: 'muted', text: about }),
      devices.length
        ? el('ul', { className: 'plain-list', testid: 'lan-devices' }, devices.map((d) => el('li', { text: `${d.name} · ${d.host}${d.online ? '' : ' · not answering'}` })))
        : el('p', { className: 'muted', testid: 'lan-empty', text: 'None yet.' }),
      el('button', {
        type: 'button', testid: 'lan-discover', text: search,
        onclick: () => this.app.run(async () => {
          const found = await this.app.api.discoverLanLights(this.app.home.id, this.brand);
          this.app.status.success(`${name}: ${found.created} new, ${found.updated} already here.`);
          await this.load();
        }),
      }),
      form,
    );
  }
}

window.LanLightsPanel = LanLightsPanel;
