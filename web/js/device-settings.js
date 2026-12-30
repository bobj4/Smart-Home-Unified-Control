/**
 * Settings > Devices: rooms and groups at the top (create and delete), then
 * every device with its name, room and group; filter by type; one Save at
 * the top and the bottom for every changed row; Delete per device.
 */

const DEVICE_TYPE_LABELS = { light: 'Lights', plug: 'Plugs', tv: 'TVs', thermostat: 'Thermostats', water_heater: 'Water Heaters', camera: 'Cameras', sensor: 'Sensors', garage_door: 'Garage Doors', switch: 'Switches', speaker: 'Speakers' };

class DeviceSettings {
  constructor(app) {
    this.app = app;
  }

  async render(container) {
    const admin = this.app.can('operator');
    const homeId = this.app.home.id;
    const [devices, groups, rooms, alerts] = await Promise.all([
      this.app.api.getDevices(homeId), this.app.api.getGroups(homeId), this.app.api.getRooms(homeId),
      this.app.api.getDeviceAlerts(homeId).catch(() => ({})), // at another site: none
    ]);
    this.alerts = alerts;
    if (admin) await new GroupSettings(this.app).render(container, { rooms, groups });
    if (devices.length === 0) {
      container.append(el('p', { className: 'muted', text: 'No devices yet.' }));
      return;
    }
    const roomList = el('datalist', { id: 'room-options' }, rooms.map((r) => el('option', { value: r })));
    const memberOf = new Map(groups.flatMap((g) => g.device_ids.map((id) => [id, g.id])));
    const rows = el('div', { className: 'device-rows' }, devices.map((d) => this.deviceRow(d, admin, groups, memberOf.get(d.id) || '')));
    const kindOf = (d) => (d.switch ? 'switch' : d.type);
    const types = [...new Set(devices.map(kindOf))];
    const filter = el('select', { testid: 'device-filter', 'aria-label': 'Show device type' }, [
      el('option', { value: '', text: 'All types' }),
      ...types.map((t) => el('option', { value: t, text: DEVICE_TYPE_LABELS[t] || t })),
    ]);
    // Search by name, room, brand, type or network address (IP or MAC).
    const search = el('input', { type: 'search', testid: 'device-search', placeholder: 'Name, room, brand, IP or MAC', 'aria-label': 'Search devices' });
    const haystack = new Map(devices.map((d) => [d.id, [d.name, d.room, d.integration, brandName(d.integration), deviceKindLabel(d), d.network && d.network.ip, d.network && d.network.mac].filter(Boolean).join(' ').toLowerCase()]));
    const apply = () => {
      const words = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      rows.querySelectorAll('[data-testid="device-row"]').forEach((row) => {
        const text = haystack.get(row.dataset.deviceId) || '';
        row.hidden = (Boolean(filter.value) && row.dataset.deviceKind !== filter.value) || !words.every((w) => text.includes(w));
      });
    };
    filter.addEventListener('change', apply);
    search.addEventListener('input', apply);
    const tools = [field('Search', search), field('Show', filter)];
    if (!admin) {
      container.append(roomList, el('div', { className: 'actions' }, tools), rows);
      return;
    }
    const saveAll = () => this.app.run(async () => {
      const changed = [...rows.querySelectorAll('[data-testid="device-row"]')].filter((row) => row.dataset.changed === 'true');
      for (const row of changed) {
        const name = row.querySelector('[data-testid="device-name"]').value.trim();
        const room = row.querySelector('[data-testid="device-room"]').value.trim();
        await this.app.api.updateDevice(homeId, row.dataset.deviceId, { name, room });
        const group = row.querySelector('[data-testid="device-group"]');
        if (group && group.value !== group.dataset.initial) {
          await this.app.api.setDeviceGroup(homeId, row.dataset.deviceId, group.value || null);
          group.dataset.initial = group.value;
        }
        row.dataset.changed = 'false';
      }
      this.app.status.success(changed.length ? `Saved ${changed.length} device${changed.length === 1 ? '' : 's'}.` : 'Nothing to save.');
    });
    const saveButton = (where) => el('button', { type: 'button', testid: `device-save-${where}`, text: 'Save changes', onclick: saveAll });
    container.append(
      roomList,
      el('div', { className: 'actions' }, [...tools, saveButton('top')]),
      rows,
      el('div', { className: 'actions' }, [saveButton('bottom')]),
    );
  }

  deviceRow(device, admin, groups, groupId) {
    const name = el('input', { type: 'text', testid: 'device-name', value: device.name, maxlength: '100', disabled: !admin });
    // Type a new room or pick one from the list.
    const room = el('input', { type: 'text', testid: 'device-room', value: device.room || '', maxlength: '50', disabled: !admin, list: 'room-options', placeholder: 'No room' });
    const fields = [field('Name', name), field('Room', room)];
    if (['light', 'plug'].includes(device.type)) {
      const group = el('select', { testid: 'device-group', disabled: !admin, 'aria-label': `Group for ${device.name}` }, [
        el('option', { value: '', text: 'No group' }),
        ...groups.map((g) => el('option', { value: g.id, text: g.name })),
      ]);
      group.value = groupId;
      group.dataset.initial = groupId;
      fields.push(field('Group', group));
    }
    const row = el('form', { className: 'device-row', testid: 'device-row', 'data-device-id': device.id, 'data-device-type': device.type, 'data-device-kind': device.switch ? 'switch' : device.type }, [
      el('div', { className: 'grid-fields' }, fields),
      deviceInfoButton(device),
      el('span', { className: 'device-kind' }, [
        el('span', { className: 'muted', text: deviceKindLabel(device) }),
        this.alerts[device.id] ? deviceAlertBell(this.app, device, this.alerts[device.id], admin) : '',
      ]),
    ]);
    if (admin) {
      row.addEventListener('input', () => { row.dataset.changed = 'true'; });
      row.addEventListener('change', () => { row.dataset.changed = 'true'; });
      row.addEventListener('submit', (event) => event.preventDefault());
      const actions = el('div', { className: 'row' });
      const trash = el('button', { type: 'button', className: 'danger', testid: 'device-delete', text: 'Remove' });
      trash.addEventListener('click', () => actions.replaceChildren(
        el('span', { text: 'Remove? Find Devices adds it back.' }),
        el('button', {
          type: 'button', className: 'danger', testid: 'device-delete-confirm', text: 'Remove',
          onclick: () => this.app.run(async () => {
            await this.app.api.deleteDevice(this.app.home.id, device.id);
            row.remove();
            this.app.status.success(`${device.name} removed.`);
          }),
        }),
        el('button', { type: 'button', className: 'secondary', text: 'Cancel', onclick: () => actions.replaceChildren(trash) }),
      ));
      actions.append(trash);
      row.append(actions);
    }
    return row;
  }
}

window.DeviceSettings = DeviceSettings;
