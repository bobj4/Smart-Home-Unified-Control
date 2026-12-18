/**
 * Settings > AI Agents > Requests (first on the page; operators and
 * admins): what AI agents asked for that waits for a person, with Approve
 * and Deny for those this person may decide (admins only for Away Mode and
 * guest invites), then the latest decided. The bell has the same buttons
 * (alert-bell.js). Approving an invite shows its one-time code once.
 */

const AI_STATUS = { done: 'Done', failed: 'Failed', denied: 'Denied', expired: 'Expired', approved: 'Being carried out' };

class AiRequestsPanel {
  /** section: the AI Agents page (AiAgentsSection). */
  constructor(section) {
    this.section = section;
    this.app = section.app;
  }

  render() {
    const { pending, history } = this.section.info.requests;
    this.box = el('div', { className: 'subpanel', testid: 'ai-requests' }, [
      el('h3', { text: 'Requests' }),
      pending.length
        ? el('ul', { className: 'plain-list' }, pending.map((r) => this.waiting(r)))
        : el('p', { className: 'muted', testid: 'ai-none-waiting', text: 'Nothing is waiting.' }),
      el('h4', { text: 'History' }),
      history.length
        ? el('ul', { className: 'plain-list muted', testid: 'ai-history' }, history.map((r) => el('li', { testid: 'ai-history-row', text: this.line(r) })))
        : el('p', { className: 'muted', text: 'Nothing decided yet.' }),
    ]);
    return this.box;
  }

  line(r) {
    const who = r.decided_by ? ` by ${r.decided_by}` : '';
    const why = r.result && r.result.reason ? `: ${r.result.reason}` : '';
    return `${aiWhen(r.asked_at)} · ${r.key} asked to ${r.summary} · ${AI_STATUS[r.status] || r.status}${who}${why}`;
  }

  waiting(r) {
    const row = el('li', { className: 'row', testid: 'ai-approval' }, [
      el('span', { text: `${r.key} asks to ${r.summary}` }),
      el('span', { className: 'muted', text: `until ${aiWhen(r.expires_at)}` }),
    ]);
    if (!r.can_decide) {
      row.append(el('span', { className: 'muted', text: 'An admin decides this one.' }));
      return row;
    }
    row.append(
      el('button', { type: 'button', testid: 'ai-approve', text: 'Approve', onclick: () => this.decide(r, true) }),
      el('button', { type: 'button', className: 'secondary', testid: 'ai-deny', text: 'Deny', onclick: () => this.decide(r, false) }),
    );
    return row;
  }

  decide(r, approve) {
    return this.app.run(async () => {
      const out = await this.app.api.decideAi(this.app.home.id, r.approval_id, approve);
      const said = aiDecision(out, approve);
      if (out.status === 'failed') this.app.status.error(said);
      else this.app.status.success(said);
      await this.section.load();
      const requests = byTestId('ai-requests');
      if (out.enrollment_code && requests) requests.querySelector(':scope > h3').after(aiInviteCode(this.section, out));
    });
  }
}

/** What happened, in words (the bell says the same). */
function aiDecision(out, approve) {
  if (!approve) return `Denied: ${out.summary}.`;
  if (out.status === 'failed') return `Not done: ${out.summary}. ${out.result && out.result.reason ? out.result.reason : ''}`.trim();
  return `Approved: ${out.summary}.`;
}

/** An approved invite's one-time code, shown once (the page does not
 * redraw by itself while it shows: class "secret"). */
function aiInviteCode(section, out) {
  return el('div', { className: 'ai-made', testid: 'ai-invite-code' }, [
    el('p', { text: `The guest's one-time code${out.emailed ? ' (also emailed to them)' : ''}. It is also on their card in Settings › Admin › Users while it is unused.` }),
    el('pre', { className: 'code secret', testid: 'ai-invite-code-text', text: out.enrollment_code }),
    el('button', { type: 'button', testid: 'ai-invite-done', text: 'Done', onclick: () => section.app.run(() => section.load()) }),
  ]);
}

window.AiRequestsPanel = AiRequestsPanel;
window.aiDecision = aiDecision;
