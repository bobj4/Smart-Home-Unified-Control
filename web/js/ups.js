/**
 * Settings > Integrations > UPS (NUT) (backend/app/ups_home.py): where the
 * server's upsd is, the UPS's name and an optional login (admins). The UPS
 * then shows as a sensor card, and sends "ups" alerts (My Account > Alerts).
 */

class UpsPanel {
  constructor(app) {
    this.app = app;
  }

  async render(container) {
    this.box = el('div', { className: 'subpanel', testid: 'ups' });
    container.append(this.box);
    await this.load();
  }

  async load() {
    let info = { host: null, port: 3493, ups: null };
    try {
      info = await this.app.api.getUps(this.app.home.id);
    } catch (error) {
      // At another site with its server not connected.
    }
    this.draw(info);
  }

  draw(info) {
    const text = (testid, value, attrs = {}) => el('input', { type: 'text', testid, value: value ?? '', autocomplete: 'off', ...attrs });
    const host = text('ups-host', info.host || '127.0.0.1', { required: true, maxlength: '253' });
    const port = el('input', { type: 'number', testid: 'ups-port', min: '1', max: '65535', value: String(info.port || 3493) });
    const name = text('ups-name', info.ups, { maxlength: '64', placeholder: 'only one: leave empty' });
    const username = text('ups-username', info.username, { maxlength: '64' });
    const secret = el('input', { type: 'password', testid: 'ups-password', autocomplete: 'new-password', maxlength: '200', placeholder: info.password_saved ? 'Kept: leave empty' : '' });
    const state = info.state;
    const form = el('form', { className: 'grid', testid: 'ups-form' }, [
      el('div', { className: 'grid-fields' }, [
        field('upsd (NUT) server', host), field('Port', port), field('UPS name in NUT', name),
        field('Username (if upsd wants one)', username), field('Password', secret),
      ]),
      el('button', { type: 'submit', testid: 'ups-save', text: 'Save and read' }),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.app.run(async () => {
        const saved = await this.app.api.saveUps(this.app.home.id, {
          host: host.value.trim(), port: Number.parseInt(port.value, 10), ups: name.value.trim() || null,
          username: username.value.trim() || null, password: secret.value || null,
        });
        this.app.status.success(`UPS ${saved.ups}: ${saved.state && saved.state.status ? saved.state.status : 'saved'}.`);
        this.draw(saved);
      });
    });
    this.box.replaceChildren(
      el('h3', { text: 'UPS (NUT)' }),
      el('p', { className: 'muted', text: 'The server\'s UPS, through Network UPS Tools on the server (docs/UPS.md). Alerts when the power goes out, comes back, or the battery runs low: pick "The power goes out..." in My Account > Alerts.' }),
      state ? el('p', { className: info.online ? 'muted' : 'warning', testid: 'ups-state', text: info.online ? [state.status, state.battery, state.runtime && `${state.runtime} left`].filter(Boolean).join(' · ') : 'upsd is not answering.' }) : '',
      form,
      info.ups ? el('button', {
        type: 'button', className: 'ghost', testid: 'ups-remove', text: 'Remove',
        onclick: () => this.app.run(async () => {
          await this.app.api.removeUps(this.app.home.id);
          this.app.status.success('UPS removed.');
          await this.load();
        }),
      }) : '',
    );
  }
}

window.UpsPanel = UpsPanel;
