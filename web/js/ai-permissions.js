/**
 * Settings > AI Agents > Permissions (admins): a rule for single device
 * commands, over their kind's rule under "What agents may do" (lights on
 * and off allowed, their brightness asked first...), and which cameras'
 * events and snapshots agents may see (when the home has Frigate).
 */

const AI_TYPE_LABELS = {
  light: 'Lights', plug: 'Plugs', thermostat: 'Thermostats', water_heater: 'Water heaters',
  tv: 'TVs', speaker: 'Speakers', garage_door: 'Garage doors',
};

class AiPermissionsPanel {
  /** section: the AI Agents page (AiAgentsSection). */
  constructor(section) {
    this.section = section;
    this.app = section.app;
  }

  render() {
    const info = this.section.info;
    const own = info.settings.command_rules;
    const kindOf = Object.fromEntries(info.categories.flatMap((c) => c.types.map((t) => [t, c])));
    this.choices = [];
    const groups = Object.entries(info.commands).map(([type, commands]) => {
      const kind = kindOf[type];
      const inherited = `Follow kind (${AI_RULE_LABELS[info.settings.rules[kind.id]].toLowerCase()})`;
      const rows = Object.keys(commands).map((command) => {
        const name = `${type}.${command}`;
        const select = el('select', { testid: `ai-command-${type}-${command}`, 'aria-label': `${AI_TYPE_LABELS[type] || type}: ${command.replace(/_/g, ' ')}` }, [
          el('option', { value: '', text: inherited, selected: !own[name] }),
          ...Object.entries(AI_RULE_LABELS).map(([value, text]) => el('option', { value, text, selected: own[name] === value })),
        ]);
        this.choices.push([name, select]);
        return field(command.replace(/_/g, ' '), select);
      });
      return el('fieldset', { className: 'ai-commands', testid: `ai-commands-${type}` }, [
        el('legend', { text: AI_TYPE_LABELS[type] || type }),
        el('div', { className: 'grid-fields' }, rows),
      ]);
    });
    const form = el('form', { className: 'grid', testid: 'ai-permissions-form' }, [
      ...groups,
      this.cameras(),
      el('button', { type: 'submit', testid: 'ai-permissions-save', text: 'Save permissions' }),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const body = { command_rules: Object.fromEntries(this.choices.filter(([, s]) => s.value).map(([n, s]) => [n, s.value])) };
      if (this.cameraMode) {
        if (this.cameraMode.value === 'all') body.all_cameras = true;
        else body.cameras = this.cameraBoxes.filter((b) => b.checked).map((b) => b.value);
      }
      this.section.act(() => this.app.api.saveAiSettings(this.app.home.id, body), 'AI permissions saved.');
    });
    return el('div', { className: 'subpanel', testid: 'ai-permissions' }, [
      el('h3', { text: 'Permissions' }),
      el('p', { className: 'muted', text: 'A rule for single commands, over the rule for their kind above: for example lights on and off allowed, brightness and color asked first. "Follow kind" uses the rule for its kind.' }),
      form,
    ]);
  }

  /** Which cameras' events agents may see (when camera events are allowed). */
  cameras() {
    const info = this.section.info;
    const found = info.frigate_cameras || [];
    if (!found.length) return '';
    const chosen = info.settings.cameras;
    this.cameraMode = el('select', { testid: 'ai-cameras-mode', 'aria-label': 'Cameras' }, [
      el('option', { value: 'all', text: 'All cameras', selected: chosen === null }),
      el('option', { value: 'some', text: 'Only these cameras', selected: chosen !== null }),
    ]);
    this.cameraBoxes = found.map((name) => el('input', { type: 'checkbox', value: name, testid: `ai-camera-${name}`, checked: Boolean(chosen && chosen.includes(name)) }));
    const list = el('div', { className: 'guest-flags', testid: 'ai-camera-list', hidden: chosen === null },
      this.cameraBoxes.map((box) => el('label', { className: 'check' }, [box, el('span', { text: box.value })])));
    this.cameraMode.addEventListener('change', () => { list.hidden = this.cameraMode.value !== 'some'; });
    const allowed = info.settings.rules.cameras === 'allow';
    return el('fieldset', { className: 'ai-commands', testid: 'ai-cameras' }, [
      el('legend', { text: 'Cameras' }),
      el('p', { className: 'muted', text: allowed ? 'Agents may see these cameras\' events and snapshots (never video).' : 'Camera events are not allowed for agents ("What agents may do"): this choice applies once they are.' }),
      field('Cameras', this.cameraMode),
      list,
    ]);
  }
}

window.AiPermissionsPanel = AiPermissionsPanel;
