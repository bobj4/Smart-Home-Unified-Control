/**
 * Settings > Admin > Presence (backend/app/presence.py): the people who
 * live here (a name, the member whose app checks in for them, their
 * phone's address on the home Wi-Fi), Away Mode when everyone has left,
 * how long a phone may be unseen, how near the home a check-in counts,
 * and the scenes run when the first person arrives and the last leaves.
 */

class PresenceAdminPanel {
  constructor(app) {
    this.app = app;
  }

  async render(container) {
    this.box = el('div', { className: 'subpanel', testid: 'presence-admin' }, [el('h3', { text: 'Presence' })]);
    container.append(this.box);
    await this.load();
  }

  async load() {
    const home = this.app.home.id;
    const [data, automation, members] = await Promise.all([
      this.app.api.getPresence(home).catch(() => null),
      this.app.api.getAutomation(home).catch(() => null),
      this.app.api.getMembers(home).catch(() => []),
    ]);
    if (!data || !automation) return; // at another site with its server not connected
    Object.assign(this, { data, scenes: automation.scenes, members: members.filter((m) => m.role !== 'guest') });
    this.box.replaceChildren(
      this.box.querySelector(':scope > h3') || el('h3', { text: 'Presence' }),
      el('p', { className: 'muted', text: 'Who is home, from their phone on the home Wi-Fi, the app\'s check-in, or their own Home / Away switch (on the Schedules and Scenes tab). See docs/PRESENCE.md.' }),
      data.location_set ? '' : el('p', { className: 'notice', testid: 'presence-no-location', text: 'Check-ins need the home\'s location (Schedules and Scenes, above).' }),
      this.settingsForm(data.settings),
      el('h4', { text: 'People' }),
      el('div', { className: 'people-table', testid: 'presence-people' }, data.people.map((p) => this.personRow(p))),
      this.personForm(null),
    );
  }

  settingsForm(s) {
    const auto = switchInput('presence-auto-away', s.auto_away, 'Away Mode when everyone leaves');
    const minutes = el('input', { type: 'number', testid: 'presence-away-minutes', min: '2', max: '120', value: String(s.away_minutes), required: true });
    const radius = el('input', { type: 'number', testid: 'presence-radius', min: '50', max: '5000', step: '10', value: String(s.radius_m), required: true });
    const sceneChoice = (value, testid) => stepChoice([['', 'None'], ...this.scenes.map((x) => [x.id, x.name])], value || '', testid);
    const arrive = sceneChoice(s.arrive_scene_id, 'presence-arrive-scene');
    const leave = sceneChoice(s.leave_scene_id, 'presence-leave-scene');
    const form = el('form', { className: 'grid', testid: 'presence-settings' }, [
      settingRow('Away Mode when everyone leaves', 'Pauses every schedule (but those "Only when Away Mode is on") when the last person leaves; the first one back turns it off. Away Mode turned on by hand stays on.', auto),
      el('div', { className: 'row' }, [
        field('Away after the phone is unseen for (minutes)', minutes),
        field('Check-ins within (metres of the home)', radius),
      ]),
      el('div', { className: 'row' }, [field('When the first person arrives, run', arrive), field('When the last person leaves, run', leave)]),
      el('button', { type: 'submit', testid: 'presence-settings-save', text: 'Save' }),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.app.run(async () => {
        await this.app.api.setPresenceSettings(this.app.home.id, {
          auto_away: auto.checked,
          away_minutes: Number.parseInt(minutes.value, 10),
          radius_m: Number.parseInt(radius.value, 10),
          arrive_scene_id: arrive.value || null,
          leave_scene_id: leave.value || null,
        });
        this.app.status.success('Presence settings saved.');
        await this.load();
      });
    });
    return form;
  }

  personRow(p) {
    const member = this.members.find((m) => m.user_id === p.user_id);
    const phone = [p.phone_ip, p.phone_mac].filter(Boolean).join(' · ');
    const seen = p.wifi_seen_at ? `seen ${new Date(p.wifi_seen_at).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' })}` : 'not seen yet';
    const remove = el('button', { type: 'button', className: 'ghost', testid: 'person-delete', text: 'Delete' });
    remove.addEventListener('click', () => {
      if (remove.dataset.confirm !== 'yes') {
        remove.dataset.confirm = 'yes';
        remove.textContent = 'Press again to delete';
        return;
      }
      this.app.run(async () => {
        await this.app.api.deletePerson(this.app.home.id, p.id);
        this.app.status.success(`${p.name} removed.`);
        await this.load();
      });
    });
    return el('div', { className: 'person-admin-row', testid: 'person-admin-row', 'data-person-id': p.id }, [
      el('div', {}, [
        el('strong', { text: `${p.name} · ${p.home ? 'Home' : 'Away'}` }),
        el('p', { className: 'muted', text: `${member ? `App: ${member.name || member.email}` : 'No app account'} · ${phone ? `Phone ${phone}, ${seen}` : 'No phone on Wi-Fi'}` }),
      ]),
      el('div', { className: 'row' }, [
        el('button', { type: 'button', className: 'secondary', testid: 'person-edit', text: 'Change', onclick: (e) => e.target.closest('[data-testid="person-admin-row"]').replaceWith(this.personForm(p)) }),
        remove,
      ]),
    ]);
  }

  personForm(p) {
    const name = el('input', { type: 'text', testid: 'person-name', maxlength: '100', required: true, value: p ? p.name : '' });
    const account = stepChoice([['', 'None'], ...this.members.map((m) => [m.user_id, m.name || m.email])], p ? p.user_id || '' : '', 'person-account');
    const ip = el('input', { type: 'text', testid: 'person-ip', maxlength: '45', value: p ? p.phone_ip || '' : '', placeholder: '192.168.1.50', autocomplete: 'off' });
    const mac = el('input', { type: 'text', testid: 'person-mac', maxlength: '17', value: p ? p.phone_mac || '' : '', placeholder: 'AA:BB:CC:DD:EE:FF', autocomplete: 'off' });
    const form = el('form', { className: 'grid subpanel', testid: p ? 'person-form-edit' : 'person-form' }, [
      el('strong', { text: p ? `Change ${p.name}` : 'Add a person' }),
      el('div', { className: 'grid' }, [
        field('Name', name),
        field('Their app account (for check-ins and their switch)', account),
        field('Phone IP on the home Wi-Fi', ip),
        field('Phone MAC (Wi-Fi address)', mac),
      ]),
      el('p', { className: 'muted', text: 'For the Wi-Fi: give the phone a fixed address in the router (a DHCP reservation), and on iPhone or Android set that network\'s private Wi-Fi address to Fixed (or Off). Either the IP or the MAC is enough.' }),
      el('div', { className: 'row' }, [
        el('button', { type: 'submit', testid: p ? 'person-save' : 'person-add', text: p ? 'Save' : 'Add person' }),
        p ? el('button', { type: 'button', className: 'ghost', testid: 'person-cancel', text: 'Cancel', onclick: () => this.load() }) : '',
      ]),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const body = { name: name.value.trim(), user_id: account.value || null, phone_ip: ip.value.trim() || null, phone_mac: mac.value.trim() || null };
      this.app.run(async () => {
        await this.app.api.savePerson(this.app.home.id, p && p.id, body);
        this.app.status.success(`${body.name} saved.`);
        await this.load();
      });
    });
    return form;
  }
}

window.PresenceAdminPanel = PresenceAdminPanel;
