/**
 * Settings > AI Agents > Keys (ai-agents.js draws the rest of the page):
 * the keys of this home's AI agents, a new key's form (shown once, with its
 * private key when it signs), and changing a key's permissions.
 */

const AI_EXPIRY = [['', 'Never expires'], ['30', '30 days'], ['90', '90 days'], ['365', '1 year']];

class AiKeysPanel {
  /** section: the page (AiAgentsSection): its data, and how it redraws. */
  constructor(section) {
    this.section = section;
    this.app = section.app;
  }

  keySummary(key) {
    const devices = key.devices === null ? 'all devices' : `${key.devices.length} device${key.devices.length === 1 ? '' : 's'}`;
    const where = key.networks.map((n) => (n === 'home' ? 'home network' : n === 'any' ? 'anywhere' : n)).join(', ');
    return [
      key.can_control ? 'read and control' : 'read only', devices, `from ${where}`,
      key.signed ? 'signed requests' : null,
      key.expires_at ? `${key.expired ? 'expired' : 'expires'} ${aiWhen(key.expires_at)}` : null,
      `last used ${aiWhen(key.last_used_at)}${key.last_used_ip ? ` from ${key.last_used_ip}` : ''}`,
    ].filter(Boolean).join(' · ');
  }

  render() {
    const list = el('ul', { className: 'plain-list', testid: 'ai-key-list' }, this.section.info.keys.map((key) => this.keyRow(key)));
    const box = el('div', { className: 'subpanel', testid: 'ai-keys' }, [
      el('h3', { text: 'Keys' }),
      this.section.info.keys.length ? list : el('p', { className: 'muted', testid: 'ai-no-keys', text: 'No keys yet.' }),
    ]);
    box.append(el('h4', { text: 'New key' }), this.keyForm(null, box));
    return box;
  }

  keyRow(key) {
    const row = el('li', { className: 'row ai-key', testid: 'ai-key' });
    const actions = el('span', { className: 'row' });
    const remove = el('button', {
      type: 'button', className: 'ghost', testid: 'ai-key-delete', text: 'Delete',
      onclick: () => actions.replaceChildren(
        el('span', { text: 'Delete? Agents using it stop at once.' }),
        el('button', {
          type: 'button', className: 'danger', testid: 'ai-key-delete-confirm', text: 'Delete',
          onclick: () => this.section.act(() => this.app.api.deleteAiKey(this.app.home.id, key.id), `Key ${key.name} deleted.`),
        }),
        el('button', {
          type: 'button', className: 'ghost', testid: 'ai-key-delete-cancel', text: 'Cancel',
          onclick: () => actions.replaceChildren(edit, remove),
        }),
      ),
    });
    const edit = el('button', {
      type: 'button', className: 'ghost', testid: 'ai-key-edit', text: 'Edit',
      onclick: () => row.replaceChildren(el('strong', { text: key.name }), this.keyForm(key, row)),
    });
    actions.append(edit, remove);
    row.append(
      el('strong', { text: key.name }),
      el('code', { text: key.shown }),
      el('span', { className: key.expired ? 'warning' : 'muted', testid: 'ai-key-summary', text: this.keySummary(key) }),
      actions,
    );
    return row;
  }

  /** A new key's form (key null), or a key's (its permissions; signing
   * and the secret stay as they are: make a new key to change those). */
  keyForm(key, holder) {
    const isNew = key === null;
    const name = el('input', { type: 'text', testid: 'ai-key-name', maxlength: '60', required: true, value: key ? key.name : '', placeholder: 'Claude at home' });
    const access = el('select', { testid: 'ai-key-access', 'aria-label': 'Access' }, [
      el('option', { value: 'read', text: 'Read only', selected: !key || !key.can_control }),
      el('option', { value: 'control', text: 'Read and control', selected: Boolean(key && key.can_control) }),
    ]);
    const chosen = new Set(key && key.devices ? key.devices : []);
    const mode = el('select', { testid: 'ai-key-devices-mode', 'aria-label': 'Devices' }, [
      el('option', { value: 'all', text: 'All devices', selected: !key || key.devices === null }),
      el('option', { value: 'some', text: 'Only these devices', selected: Boolean(key && key.devices !== null) }),
    ]);
    const boxes = this.section.info.devices.map((d) => {
      const box = el('input', { type: 'checkbox', testid: `ai-key-device-${d.id}`, value: d.id, checked: chosen.has(d.id) });
      return el('label', { className: 'check' }, [box, el('span', { text: `${d.name}${d.room ? ` (${d.room})` : ''}` })]);
    });
    const deviceList = el('div', { className: 'guest-flags', testid: 'ai-key-device-list', hidden: mode.value !== 'some' }, boxes);
    mode.addEventListener('change', () => { deviceList.hidden = mode.value !== 'some'; });
    const networks = key ? key.networks : ['home'];
    const listed = networks.filter((n) => n !== 'home' && n !== 'any');
    const where = el('select', { testid: 'ai-key-network', 'aria-label': 'Where from' }, [
      el('option', { value: 'home', text: 'Home network only', selected: networks.length === 1 && networks[0] === 'home' }),
      el('option', { value: 'home+', text: 'Home network and these addresses', selected: networks.includes('home') && listed.length > 0 }),
      el('option', { value: 'listed', text: 'Only these addresses', selected: !networks.includes('home') && !networks.includes('any') }),
      el('option', { value: 'any', text: 'Anywhere (the internet too)', selected: networks.includes('any') }),
    ]);
    const addresses = el('textarea', { testid: 'ai-key-addresses', rows: '2', maxlength: '1000', placeholder: '203.0.113.7, 198.51.100.0/24', value: listed.join(', ') });
    const addressField = field('Addresses and ranges', addresses);
    const showAddresses = () => { addressField.hidden = !['home+', 'listed'].includes(where.value); };
    where.addEventListener('change', showAddresses);
    showAddresses();
    const expiry = el('select', { testid: 'ai-key-expires', 'aria-label': 'Expires' },
      (isNew ? AI_EXPIRY : [['keep', key.expires_at ? `Expires ${aiWhen(key.expires_at)}` : 'Never expires'], ...AI_EXPIRY.map(([v, t]) => [v || '0', v ? `${t} from now` : t])])
        .map(([value, text]) => el('option', { value, text })));
    const signed = el('input', { type: 'checkbox', testid: 'ai-key-signed' });
    const publicKey = el('textarea', { testid: 'ai-key-public', rows: '3', maxlength: '400', placeholder: 'Optional: your agent\'s Ed25519 public key (PEM). Empty: one is made for you.' });
    const publicField = field('Public key', publicKey);
    publicField.hidden = true;
    signed.addEventListener('change', () => { publicField.hidden = !signed.checked; });
    const form = el('form', { className: 'grid', testid: isNew ? 'ai-key-form' : 'ai-key-edit-form' }, [
      el('div', { className: 'grid-fields' }, [
        field('Name', name), field('Access', access), field('Devices', mode), field('Where from', where), field('Expires', expiry),
      ]),
      deviceList,
      addressField,
      isNew ? el('label', { className: 'check' }, [signed, el('span', { text: 'Signed requests: the agent also signs each request with a private key (stops a stolen key being used alone)' })]) : '',
      isNew ? publicField : '',
      el('div', { className: 'row' }, [
        el('button', { type: 'submit', testid: isNew ? 'ai-key-create' : 'ai-key-save', text: isNew ? 'Make key' : 'Save' }),
        // Cancel: the key's row as it was (nothing else on the page changes).
        isNew ? '' : el('button', { type: 'button', className: 'ghost', testid: 'ai-key-edit-cancel', text: 'Cancel', onclick: () => holder.replaceWith(this.keyRow(key)) }),
      ]),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const list = addresses.value.split(/[\s,]+/).map((a) => a.trim()).filter(Boolean);
      const chosenNetworks = { home: ['home'], 'home+': ['home', ...list], listed: list, any: ['any'] }[where.value];
      const devices = mode.value === 'some' ? boxes.map((b) => b.querySelector('input')).filter((b) => b.checked).map((b) => b.value) : null;
      const body = { name: name.value.trim(), can_control: access.value === 'control', networks: chosenNetworks };
      if (isNew) {
        Object.assign(body, { devices, signed: signed.checked, public_key: signed.checked && publicKey.value.trim() ? publicKey.value.trim() : null, expires_days: expiry.value ? Number(expiry.value) : null });
        this.app.run(async () => {
          const made = await this.app.api.createAiKey(this.app.home.id, body);
          this.app.status.success(`Key ${made.key.name} made: copy it now, it is not shown again.`);
          holder.replaceChildren(el('h3', { text: 'Keys' }), this.madeKey(made));
        });
      } else {
        if (devices === null) body.all_devices = true;
        else body.devices = devices;
        if (expiry.value !== 'keep') body.expires_days = Number(expiry.value);
        this.section.act(() => this.app.api.changeAiKey(this.app.home.id, key.id, body), `Key ${body.name} saved.`);
      }
    });
    return form;
  }

  /** The new key (and its private key) once: the page does not redraw by
   * itself while they show (class "secret"). */
  madeKey(made) {
    const copy = (text, what) => el('button', { type: 'button', className: 'ghost', text: `Copy ${what}`, onclick: () => navigator.clipboard?.writeText(text).then(() => this.app.status.success('Copied.')) });
    return el('div', { className: 'ai-made', testid: 'ai-key-made' }, [
      el('p', { text: `The key for ${made.key.name}. Copy it now: it is not shown again (only its start is kept to recognise it).` }),
      el('pre', { className: 'code secret', testid: 'ai-key-token', text: made.token }),
      copy(made.token, 'key'),
      made.private_key ? el('p', { text: 'Its private key, for signing requests (keep it with the agent only):' }) : '',
      made.private_key ? el('pre', { className: 'code secret', testid: 'ai-key-private', text: made.private_key }) : '',
      made.private_key ? copy(made.private_key, 'private key') : '',
      el('div', { className: 'row' }, [el('button', { type: 'button', testid: 'ai-key-done', text: 'I have saved it', onclick: () => this.app.run(() => this.section.load()) })]),
    ]);
  }
}

window.AiKeysPanel = AiKeysPanel;
