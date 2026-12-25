/**
 * Filters at the top of the Devices page: a search box (name or room), and
 * a drop-down of check boxes: the types to show (none ticked: all) and
 * "On only" or "Off only". Remembered with the person's layout (per screen
 * type). The bar is created once and kept while the page refreshes, so
 * typing is never interrupted.
 */

function filterState(saved) {
  const state = { text: '', types: [], on: false, off: false, ...(saved || {}) };
  if (state.type && !state.types.length) state.types = [state.type]; // saved before the drop-down
  delete state.type;
  return state;
}

class DeviceFilters {
  constructor(view) {
    this.view = view;
    this.state = filterState(view.layoutFilters);
    this.search = el('input', { type: 'search', testid: 'filter-search', placeholder: 'Search devices', 'aria-label': 'Search devices', value: this.state.text });
    this.on = el('input', { type: 'checkbox', testid: 'filter-on', checked: Boolean(this.state.on) });
    this.off = el('input', { type: 'checkbox', testid: 'filter-off', checked: Boolean(this.state.off) });
    this.typeBoxes = el('div', { className: 'filter-types', testid: 'filter-types' });
    this.summary = el('summary', { testid: 'filter-type-summary' });
    this.menu = el('details', { className: 'filter-menu', testid: 'filter-type' }, [
      this.summary,
      el('div', { className: 'filter-options' }, [
        this.typeBoxes,
        el('hr'),
        el('label', { className: 'check' }, [this.on, ' On only']),
        el('label', { className: 'check' }, [this.off, ' Off only']),
      ]),
    ]);
    this.search.addEventListener('input', () => this.changed());
    // On only and Off only: one or the other.
    this.on.addEventListener('change', () => { if (this.on.checked) this.off.checked = false; this.changed(); });
    this.off.addEventListener('change', () => { if (this.off.checked) this.on.checked = false; this.changed(); });
    document.addEventListener('click', (event) => {
      if (this.menu.open && !this.menu.contains(event.target)) this.menu.open = false;
    });
    // Refresh: every integration is asked for its devices' state now
    // (otherwise the server reads them every few minutes by itself).
    this.refresh = el('button', {
      type: 'button', className: 'secondary', testid: 'devices-refresh', text: 'Refresh',
      title: "Ask every integration for its devices' state now",
      onclick: () => this.refreshNow(),
    });
    this.element = el('div', { className: 'device-filters', testid: 'device-filters' }, [this.search, this.menu, this.refresh]);
    this.label();
  }

  async refreshNow() {
    const { app } = this.view;
    this.refresh.disabled = true;
    this.refresh.textContent = 'Refreshing…';
    try {
      await app.run(async () => {
        const out = await app.api.refreshDevices(app.home.id);
        await this.view.load();
        const trouble = out.problems.map((p) => `${p.integration}: ${p.reason}`).join('; ');
        if (trouble) app.status.error(`Refreshed, but ${trouble}.`);
        else app.status.success(out.refreshed ? 'Devices refreshed.' : 'Devices refreshed a moment ago.');
      });
    } finally {
      this.refresh.disabled = false;
      this.refresh.textContent = 'Refresh';
    }
  }

  ticked() {
    return [...this.typeBoxes.querySelectorAll('input:checked')].map((box) => box.value);
  }

  label() {
    const { types, on, off } = this.state;
    const kinds = types.length === 0 ? 'All types' : types.length === 1 ? typeLabel(types[0]) : `${types.length} types`;
    this.summary.textContent = `${kinds}${on ? ' · on' : ''}${off ? ' · off' : ''}`;
  }

  changed() {
    this.state = { text: this.search.value, types: this.ticked(), on: this.on.checked, off: this.off.checked };
    this.label();
    this.view.render(this.view.lastDevices);
    // Saved a moment after the last change, not on every key.
    clearTimeout(this.saving);
    this.saving = setTimeout(() => {
      const { app } = this.view;
      app.api.setLayout(app.home.id, { filters: this.state, screen: this.view.layoutScreen }).catch((error) => app.handleError(error));
    }, 600);
  }

  /** Another screen type's (or home's) saved filters. */
  use(state) {
    this.state = filterState(state);
    this.search.value = this.state.text;
    this.on.checked = Boolean(this.state.on);
    this.off.checked = Boolean(this.state.off);
    this.typeBoxes.querySelectorAll('input').forEach((box) => { box.checked = this.state.types.includes(box.value); });
    this.label();
  }

  get active() {
    return Boolean(this.state.text.trim() || this.state.types.length || this.state.on || this.state.off);
  }

  clear() {
    this.search.value = '';
    this.typeBoxes.querySelectorAll('input').forEach((box) => { box.checked = false; });
    this.on.checked = false;
    this.off.checked = false;
    this.changed();
  }

  /** The type boxes: only the types this home has. */
  setTypes(types) {
    // Not for guests (they use the devices they were given, as they are).
    this.refresh.hidden = !this.view.app.can('member') || Boolean(this.view.app.api.guest);
    const wanted = [...new Set(types)].sort();
    const have = [...this.typeBoxes.querySelectorAll('input')].map((box) => box.value);
    if (wanted.join('|') !== have.join('|')) {
      this.typeBoxes.replaceChildren(...wanted.map((t) => {
        const box = el('input', { type: 'checkbox', value: t, testid: 'filter-type-option', checked: this.state.types.includes(t) });
        box.addEventListener('change', () => this.changed());
        return el('label', { className: 'check' }, [box, ` ${typeLabel(t)}`]);
      }));
    }
  }

  /** Whether a device (or a group shown as one) passes the filters. */
  matches(item) {
    const { text, types, on, off } = this.state;
    if (types.length && !types.includes(item.type)) return false;
    // Offline counts as off, as its tile shows it (its last report may say on).
    const lit = item.online !== false && Boolean(item.state && item.state.on);
    if (on && !lit) return false;
    if (off && (lit || !item.state || typeof item.state.on !== 'boolean')) return false; // only what can be on
    const words = text.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const hay = `${item.name} ${item.room || ''}`.toLowerCase();
    return words.every((w) => hay.includes(w));
  }
}

window.DeviceFilters = DeviceFilters;
