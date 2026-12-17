/**
 * Schedules and Scenes: "Only when" conditions on a scene or a schedule.
 * Each must hold for it to run (the server checks them when it runs, and
 * says which did not): the sun, Away Mode, someone home, a person home or
 * away, an input triggered or clear, between two times. See
 * backend/app/conditions.py.
 */

const CONDITION_KINDS = [
  ['sun', 'The sun is'],
  ['away_mode', 'Away Mode is'],
  ['someone_home', 'Someone is home'],
  ['person', 'A person is'],
  ['input', 'An input is'],
  ['time', 'Between'],
];
const CONDITION_STATES = {
  sun: [['down', 'down'], ['up', 'up']],
  away_mode: [['on', 'on'], ['off', 'off']],
  someone_home: [['yes', 'yes'], ['no', 'no (everyone away)']],
  person: [['home', 'home'], ['away', 'away']],
  input: [['triggered', 'triggered'], ['clear', 'clear']],
};

/** "Only when: the sun is down, Ann is home" for a card. */
function conditionsText(conditions, people = [], devices = []) {
  if (!conditions || !conditions.length) return '';
  const named = (list, id) => (list.find((x) => x.id === id) || { name: '(removed)' }).name;
  const parts = conditions.map((c) => {
    if (c.kind === 'sun') return `the sun is ${c.state}`;
    if (c.kind === 'away_mode') return `Away Mode is ${c.state}`;
    if (c.kind === 'someone_home') return c.state === 'yes' ? 'someone is home' : 'no one is home';
    if (c.kind === 'person') return `${named(people, c.id)} is ${c.state}`;
    if (c.kind === 'input') return `${named(devices, c.id)} is ${c.state}`;
    if (c.kind === 'time') return `between ${c.after} and ${c.before}`;
    return c.kind;
  });
  return `Only when ${parts.join(', ')}`;
}

/** The input sensor cards among the home's devices. */
function inputCards(devices) {
  const inputs = ['url_inputs', 'mqtt_inputs', 'wired_inputs'];
  const sensors = ['zigbee2mqtt', 'ecowitt', 'ambient_weather']; // only their binary ones (leak, contact...)
  return devices.filter((d) => d.type === 'sensor' && (inputs.includes(d.integration) || (sensors.includes(d.integration) && d.state && 'input' in d.state)));
}

class ConditionList {
  /** people: the home's (presence); devices: the home's; conditions: saved. */
  constructor(people, devices, conditions) {
    this.people = people || [];
    this.inputs = inputCards(devices || []);
    this.list = el('div', { className: 'step-list', testid: 'condition-list' });
    const kinds = CONDITION_KINDS.filter(([k]) => (k !== 'person' || this.people.length) && (k !== 'input' || this.inputs.length));
    this.adder = stepChoice([['', 'Add a condition...'], ...kinds], '', 'condition-add');
    this.adder.addEventListener('change', () => {
      if (this.adder.value) this.add({ kind: this.adder.value });
      this.adder.value = '';
    });
    this.box = el('div', { className: 'grid' }, [
      el('p', { className: 'muted', text: 'Only runs when all of these hold (none: always).' }),
      this.list,
      this.adder,
    ]);
    (conditions || []).forEach((c) => this.add(c));
  }

  add(condition) {
    const kind = condition.kind;
    const label = (CONDITION_KINDS.find(([k]) => k === kind) || [kind, kind])[1];
    const parts = [el('span', { className: 'condition-kind', text: label })];
    const row = el('div', { className: 'step-row condition-row', testid: 'condition-row', 'data-kind': kind });
    if (kind === 'person' || kind === 'input') {
      const list = kind === 'person' ? this.people : this.inputs;
      const target = stepChoice(list.map((x) => [x.id, x.name]), condition.id, 'condition-target');
      if (condition.id && !list.some((x) => x.id === condition.id)) {
        target.append(el('option', { value: condition.id, text: '(removed)' }));
        target.value = condition.id;
      }
      parts.push(target);
    }
    if (kind === 'time') {
      const time = (testid, value) => el('input', { type: 'time', testid, value, 'aria-label': testid === 'condition-after' ? 'From' : 'To' });
      parts.push(time('condition-after', condition.after || '22:00'), el('span', { text: 'and' }), time('condition-before', condition.before || '06:00'));
    } else {
      parts.push(stepChoice(CONDITION_STATES[kind], condition.state, 'condition-state'));
    }
    parts.push(el('button', { type: 'button', className: 'ghost', testid: 'condition-remove', text: '✕', 'aria-label': 'Remove this condition', onclick: () => row.remove() }));
    row.replaceChildren(...parts);
    this.list.append(row);
  }

  /** The conditions as the server takes them. */
  value() {
    return [...this.list.querySelectorAll('[data-testid="condition-row"]')].map((row) => {
      const kind = row.dataset.kind;
      const pick = (testid) => row.querySelector(`[data-testid="${testid}"]`);
      if (kind === 'time') return { kind, after: pick('condition-after').value, before: pick('condition-before').value };
      const out = { kind, state: pick('condition-state').value };
      if (pick('condition-target')) out.id = pick('condition-target').value;
      return out;
    });
  }
}

window.ConditionList = ConditionList;
