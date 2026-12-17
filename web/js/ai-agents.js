/**
 * Settings > AI Agents (admins; in the menu while the Home AI integration
 * is on; backend/app/routes/ai_admin.py): how to connect an agent, what
 * agents may do in this home, their API keys, requests waiting for a
 * person's approval, and what agents did lately.
 */

const AI_RULE_LABELS = { allow: 'Allowed', approve: 'Ask a person first', never: 'Never' };
const AI_EVENT_LABELS = {
  ai_action: 'Did', ai_denied: 'Refused', ai_approval_asked: 'Asked', ai_approval_decided: 'Decided',
  ai_key_created: 'Key made', ai_key_changed: 'Key changed', ai_key_deleted: 'Key deleted', ai_settings_changed: 'Rules changed',
};

function aiWhen(iso) {
  return iso ? new Date(iso).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' }) : 'never';
}

class AiAgentsSection {
  constructor(app) {
    this.app = app;
  }

  async render(panel) {
    this.box = el('div', { testid: 'ai-agents' });
    panel.append(this.box);
    await this.load();
  }

  async load() {
    this.info = await this.app.api.getAi(this.app.home.id);
    this.draw();
  }

  /** Runs a change; its answer (or a reload) redraws the page. */
  act(call, message) {
    return this.app.run(async () => {
      const answer = await call();
      this.app.status.success(message);
      if (answer && answer.settings) {
        this.info = answer;
        this.draw();
      } else {
        await this.load();
      }
    });
  }

  draw() {
    const parts = [this.setup(), this.rules(), this.keys(), this.approvals(), this.activity()];
    this.box.replaceChildren(...parts);
  }

  // ---------------------------------------------------------- connecting

  setup() {
    const origin = window.location.origin;
    const mcp = `${origin}${this.info.paths.mcp}`;
    const rest = `${origin}${this.info.paths.rest}`;
    const code = (testid, text) => el('pre', { className: 'code', testid, text });
    return el('div', { className: 'subpanel', testid: 'ai-setup' }, [
      el('h3', { text: 'Connect an agent' }),
      el('p', { className: 'muted', text: 'AI agents (Claude, ChatGPT and others) use this home with an API key: make one under Keys. They see and do only what the key and the rules below allow, and everything they do is listed at the bottom (and in the Activity Log).' }),
      el('p', { text: 'MCP (for AI apps):' }), code('ai-mcp-url', mcp),
      el('p', { text: 'REST (for scripts and custom agents):' }), code('ai-rest-url', rest),
      el('p', { text: 'Claude Code:' }),
      code('ai-example-claude', `claude mcp add --transport http smart-home ${mcp} --header "Authorization: Bearer YOUR_KEY"`),
      el('p', { text: 'Other MCP apps (their settings file):' }),
      code('ai-example-json', JSON.stringify({ mcpServers: { 'smart-home': { type: 'http', url: mcp, headers: { Authorization: 'Bearer YOUR_KEY' } } } }, null, 2)),
      el('p', { text: 'REST:' }),
      code('ai-example-curl', `curl -H "Authorization: Bearer YOUR_KEY" ${rest}/home`),
      el('p', { className: 'muted', text: 'Apps that run in the cloud (claude.ai, ChatGPT) reach this server only if it is on the internet, with a key set to "Anywhere". Keys that sign their requests need the agent to sign each one: see docs/AI-AGENTS.md. To be told when an agent asks for approval, pick "An AI agent asks..." in My Account › Alerts.' }),
    ]);
  }

  // ---------------------------------------------------------- rules

  rules() {
    const s = this.info.settings;
    const choices = this.info.categories.map((c) => {
      const select = el('select', { testid: `ai-rule-${c.id}`, 'aria-label': c.label },
        Object.entries(AI_RULE_LABELS).map(([value, text]) => el('option', { value, text, selected: s.rules[c.id] === value })));
      return [c.id, field(c.label, select), select];
    });
    const minutes = el('input', { type: 'number', min: '1', max: '60', testid: 'ai-approval-minutes', value: String(s.approval_minutes) });
    const rate = el('input', { type: 'number', min: '1', max: '600', testid: 'ai-rate', value: String(s.rate_per_minute) });
    const mcp = el('input', { type: 'checkbox', testid: 'ai-mcp', checked: s.mcp });
    const rest = el('input', { type: 'checkbox', testid: 'ai-rest', checked: s.rest });
    const form = el('form', { className: 'grid', testid: 'ai-rules-form' }, [
      el('div', { className: 'grid-fields' }, [
        ...choices.map(([, label]) => label),
        field('Wait for approval (minutes)', minutes),
        field('Requests a minute (each key)', rate),
      ]),
      el('label', { className: 'check' }, [mcp, el('span', { text: 'MCP open' })]),
      el('label', { className: 'check' }, [rest, el('span', { text: 'REST open' })]),
      el('button', { type: 'submit', testid: 'ai-rules-save', text: 'Save rules' }),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.act(() => this.app.api.saveAiSettings(this.app.home.id, {
        rules: Object.fromEntries(choices.map(([id, , select]) => [id, select.value])),
        approval_minutes: Number.parseInt(minutes.value, 10),
        rate_per_minute: Number.parseInt(rate.value, 10),
        mcp: mcp.checked,
        rest: rest.checked,
      }), 'AI rules saved.');
    });
    return el('div', { className: 'subpanel', testid: 'ai-rules' }, [
      el('h3', { text: 'What agents may do' }),
      el('p', { className: 'muted', text: 'For keys that may control. "Ask a person first": the agent\'s request waits until an admin approves it here (or it expires). A scene asks first, or is never allowed, if it changes something that would. Agents never see cameras.' }),
      form,
    ]);
  }

  // ---------------------------------------------------------- keys

  keys() {
    return new AiKeysPanel(this).render(); // ai-keys.js
  }

  // ---------------------------------------------------------- approvals

  approvals() {
    const waiting = this.info.approvals.filter((a) => a.status === 'waiting_for_approval');
    const decided = this.info.approvals.filter((a) => a.status !== 'waiting_for_approval').slice(0, 10);
    const decide = (a, approve) => this.act(
      () => this.app.api.decideAi(this.app.home.id, a.id, approve),
      approve ? `Approved: ${a.summary}.` : `Denied: ${a.summary}.`,
    );
    return el('div', { className: 'subpanel', testid: 'ai-approvals' }, [
      el('h3', { text: 'Waiting for approval' }),
      waiting.length
        ? el('ul', { className: 'plain-list' }, waiting.map((a) => el('li', { className: 'row', testid: 'ai-approval' }, [
          el('span', { text: `${a.key} asks to ${a.summary}` }),
          el('span', { className: 'muted', text: `until ${aiWhen(a.expires_at)}` }),
          el('button', { type: 'button', testid: 'ai-approve', text: 'Approve', onclick: () => decide(a, true) }),
          el('button', { type: 'button', className: 'secondary', testid: 'ai-deny', text: 'Deny', onclick: () => decide(a, false) }),
        ])))
        : el('p', { className: 'muted', testid: 'ai-none-waiting', text: 'Nothing is waiting.' }),
      decided.length ? el('ul', { className: 'plain-list muted', testid: 'ai-decided' }, decided.map((a) => el('li', { text: `${aiWhen(a.asked_at)} · ${a.key}: ${a.summary} · ${a.status}` }))) : '',
    ]);
  }

  activity() {
    const rows = this.info.activity.map((e) => {
      const d = e.details || {};
      const what = d.summary || d.command || d.reason || '';
      return el('li', { testid: 'ai-activity-row', text: [aiWhen(e.at), AI_EVENT_LABELS[e.event] || e.event, d.agent, what, d.status, e.ip].filter(Boolean).join(' · ') });
    });
    return el('div', { className: 'subpanel', testid: 'ai-activity' }, [
      el('h3', { text: 'Recent activity' }),
      rows.length ? el('ul', { className: 'plain-list' }, rows) : el('p', { className: 'muted', text: 'Nothing yet.' }),
    ]);
  }
}

/** Settings > Integrations > Home AI: points to its own settings page. */
class HomeAiLinkPanel {
  constructor(app) {
    this.app = app;
  }

  async render(container) {
    container.append(el('div', { className: 'subpanel', testid: 'home-ai' }, [
      el('h3', { text: 'Home AI (agents)' }),
      el('p', { className: 'muted' }, [
        el('span', { text: 'Keys, rules and approvals are in ' }),
        el('a', { href: '#/settings/ai', testid: 'home-ai-link', text: 'Settings › AI Agents' }),
        el('span', { text: '.' }),
      ]),
    ]));
  }
}

window.AiAgentsSection = AiAgentsSection;
window.HomeAiLinkPanel = HomeAiLinkPanel;
