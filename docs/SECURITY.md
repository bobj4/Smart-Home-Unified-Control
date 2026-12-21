# Security Requirements

This document outlines the security requirements for the smart home control system.

## Authentication and Sessions

Owner decision 2026-10-22

- **SEC-01**: Passwords must be hashed with Argon2id (argon2-cffi). No plaintext storage.
- **SEC-02**: Two-factor login is each person's choice (My Account page); turning it off needs the password and a current code; an owner can require it for everyone in a home, and members without it can then only reach My Account; a server-side script resets a locked-out account.
- **SEC-03**: Server-side sessions with idle and absolute timeouts. HttpOnly, Secure, SameSite=Strict cookies.
- **SEC-04**: CSRF protection on all state-changing requests.
- **SEC-05**: Rate limiting on login, TOTP, and recovery endpoints per account and IP.
- **SEC-06**: Single-use recovery codes, hashed storage, shown only once.
- **SEC-07**: TOTP code reuse prevention within time window.

## Authorization

- **SEC-10**: Deny by default. All routes require authentication except /health.
- **SEC-11**: Home-scoped access. Users cannot access other homes' resources.
- **SEC-12**: Centralized authorization logic.
- **SEC-13**: WebSocket/ SSE connections authenticated and stop on session revocation.
- **SEC-14**: CORS origin allow-list, no origins allowed by default.

## Input and Output

- **SEC-20**: All input validated with Pydantic models, unknown fields rejected.
- **SEC-21**: SQL uses SQLAlchemy bound parameters only. No string-built SQL.
- **SEC-22**: No shell=True, eval, exec, or pickle on external data.
- **SEC-23**: Outbound requests only to declared integration hosts.
- **SEC-24**: Security headers: CSP, X-Content-Type-Options, frame-ancestors, Referrer-Policy.
- **SEC-25**: Service worker never caches authenticated responses or media.
- **SEC-26**: Client address from trusted reverse proxy only.

## Secrets and Data

- **SEC-30**: Secrets from environment variables only. Never in source, logs, or errors.
- **SEC-31**: Vendor tokens encrypted at rest with key not in database.
- **SEC-32**: Audit logs never contain passwords, tokens, sessions, or TOTP seeds.
- **SEC-33**: Camera media not stored by application.
- **SEC-34**: Development uses recorded fixtures only. No real credentials in repo.
- **SEC-35**: Encrypted backups with key stored separately.

## Device Safety

- **SEC-40**: Safety limits enforced in backend on all command paths.
- **SEC-41**: Failed validation commands change nothing and are audited.
- **SEC-42**: Control disabled until safety limits configured.

## Network and Deployment

- **SEC-50**: Only reverse proxy faces internet. Backend, DB, device ports internal only.
- **SEC-51**: TLS 1.2+ with valid certificates. HTTP redirects to HTTPS.
- **SEC-52**: Non-root containers, dropped capabilities, read-only filesystem.
- **SEC-53**: Camera streams only through authenticated backend requests.

## Updates and Plugins

- **SEC-60**: Updates verified by signature/checksum before applying.
- **SEC-61**: Owner approval before update apply (default). Failed health check triggers rollback.
- **SEC-62**: Separate updater component. Web app cannot modify updater or itself.
- **SEC-63**: Integrations declare manifest with allowed hosts and required secrets.
- **SEC-64**: Firmware updates use vendor mechanism with explicit owner confirmation.

## Supply Chain and Audit

- **SEC-70**: Pinned dependencies with hashes. pip_audit and bandit pass before merge.
- **SEC-80**: Audit log records logins, failures, commands, config changes with who/what/when/where.

## AI Agents (Home AI)

Owner decision 2026-12-18 (docs/AI-AGENTS.md)

- **SEC-90**: Agent API keys work only on `/api/v1/ai/*` and never on any other route; those routes never accept a session cookie, so the CSRF check (SEC-04) does not apply to them, and requests carrying an Origin from another site are refused. The integration is off by default.
- **SEC-91**: A key is 256 random bits, shown once when made, and stored only as a SHA-256 hash. The key text never appears in logs, audit rows, errors or later answers.
- **SEC-92**: Each key has an expiry and can be deleted at once; it works only from its allowed networks (the home network by default); it can require every request to be signed with an Ed25519 private key that never reaches the server (timestamp within 5 minutes, single-use nonce). 20 wrong keys from one address in 5 minutes, or more requests than the home's per-key limit, give 429.
- **SEC-93**: What an agent may do is checked on every request: read only or control, the key's devices, and the home's rules for each kind of action and each command (allowed, ask a person first, never). Camera devices are never shown; camera events and snapshots only if the home allows them, from the cameras it chose, never clips or video.
- **SEC-94**: Actions set to "ask a person first" wait for an operator or admin (an admin for Away Mode and guest invites), who can approve only what they could do themselves. A request is decided once only (one atomic status change); approving checks everything again first (key, integration, rules, device) and fails, changing nothing, if anything no longer allows it. At most 10 requests wait per key; undecided ones expire.
- **SEC-95**: The text a person approves is built by the server from the validated command, not written by the agent (an announcement's words are shown quoted).
- **SEC-96**: Agents' commands go through the same validation and safety limits as anyone's (SEC-40, SEC-41): checked before anyone is asked, and again when approved. Nothing bypasses them.
- **SEC-97**: An agent can only ask to invite a guest. The one-time code goes to the approving admin and the invite email only, never to the agent or the audit log.
- **SEC-98**: Every agent action, refusal, request, decision and key change is in the audit log (SEC-80), with the key's name and, for decisions, the person who decided.

## Requests and logs

Owner decision 2026-12-20 (code review)

- **SEC-99**: No request larger than 8 MB is read: one that says it is larger is answered 413 unread, and one that keeps sending is cut off at the limit (app/body_limit.py, outermost). Before this, a request of any size was read into memory before the login or any other check. The weather stations' receiver (port 8012) takes 16 KB, only from the home network (checked before reading), and closes a connection that stops sending after 10 seconds.
- **SEC-100**: Secrets in request addresses are not logged: a webhook input's token is replaced and query strings are left out, in the server's request log and in the activity log's verbose_request rows.
- **SEC-101**: Requests forwarded to another site's server (Homes at other sites) pass the same checks as any other request: an active account, the home's role, and the CSRF token compared in constant time (SEC-04). Wrong site pairing codes count like wrong passwords (SEC-05).

## Threat model

What is protected, from whom, and where the boundaries are. Requirements above
are numbered SEC-xx; this section explains why they exist.

### Assets

- Control of physical devices: thermostat and water-heater set points (safety),
  lights, TVs.
- Camera feeds from Frigate (privacy).
- Account credentials: password hashes, TOTP secrets, recovery-code hashes,
  session tokens.
- Vendor credentials for Cync, Samsung, Rheem EcoNet (SEC-31).
- The audit log, as the record of who did what.

### Attackers considered

1. **Internet attacker** with no account, once the app is public (Phase 8):
   password guessing, session theft, CSRF from another site, XSS, exploiting
   vulnerable dependencies, scanning for exposed ports.
2. **Malicious or careless household member** with a valid account: trying to
   reach another home's devices, raise their own role, or set unsafe
   temperatures.
3. **Compromised device or integration** on the home network: returning
   hostile data to the backend, or being used to reach other hosts.
4. **Compromised update or dependency**: a tampered package, image or
   firmware.
5. **Coding agent mistakes**: the local model writes most of the code, so
   plausible-looking but wrong security code is an expected failure mode, not
   an unusual one.

Out of scope: an attacker with administrator access to the host nodes, and
attacks on the vendors' own cloud services.

### Trust boundaries

- Internet to reverse proxy: TLS ends here (SEC-50, SEC-51). Nothing else is
  reachable from outside.
- Reverse proxy to backend: the backend trusts client-address headers only from
  the proxy's address (SEC-26).
- Browser to backend: every request is untrusted until the session, CSRF and
  home-membership checks pass (SEC-03, SEC-04, SEC-10, SEC-11).
- Backend to devices and vendor services: device data is untrusted input;
  outbound connections go only to hosts an integration declares (SEC-23,
  SEC-63).
- AI agent to backend (Home AI): every request is untrusted until the key,
  address, signature and rate checks pass; what it may do is the key's and
  the home's rules, and risky actions wait for a person (SEC-90 to SEC-98).
- Agent-written code to main branch: nothing merges without passing the
  checks and the review below.

### Main risks and the controls that address them

| Risk | Controls |
|---|---|
| Unsafe heating or hot-water temperature | SEC-40 to SEC-42: backend-enforced limits inside fixed hard bounds, control off until set, owner-only changes, every change audited |
|| Account takeover | SEC-01, SEC-02, SEC-05 to SEC-07: Argon2id, TOTP optional per user with owner override, lockout after repeated failures, single-use recovery codes |
| Session theft or cross-site requests | SEC-03, SEC-04, SEC-14, SEC-24: HttpOnly Secure SameSite cookies, CSRF header check, no CORS by default, strict CSP |
| Access to another home | SEC-10 to SEC-12: deny by default, one central membership check |
| Exposed services | SEC-50, SEC-52: only the proxy faces the internet; non-root, read-only containers |
| Supply-chain compromise | SEC-60, SEC-70: hashed pins, pip-audit and bandit before merge, verified updates |
| Secrets leaking | SEC-30 to SEC-32: environment-only secrets, encrypted vendor tokens, redacted audit log |
| AI agent key leaked, or an agent manipulated by hostile text (prompt injection) | SEC-90 to SEC-98: keys only for the agent routes, hashed, expiring, deletable, limited to networks and optionally signed; least privilege per key and per command; approval for risky actions with server-built summaries, checked again on approval; limits never bypassed; everything audited |

## Review protocol

1. The coding agent works on a feature branch, one step per commit, and never
   merges.
2. Before a step is reported done, `python scripts/check.py` passes from a
   clean checkout: ruff, ruff format, mypy, the full test suite, bandit,
   Alembic schema check, pip-audit (the app's packages and the development
   tools').
3. A change to anything in "Stop and flag" in AGENTS.md (authentication,
   sessions, permissions, encryption, updates, plugin loading, network
   exposure, safety limits) goes to a security review before merge. The
   reviewer reads the diff against this document and the checklist below,
   not the agent's report.
4. Every new behaviour has a test that would fail without it. Tests written by
   the reviewer are protected; the agent may not edit, skip or delete them.
5. Findings are recorded in docs/REVIEW-<n>.md with an ID, a severity
   (blocker, high, medium), file and line, and the fix. A blocker stops the
   merge.
6. The owner merges after the review passes, and runs the manual hardware
   tests; the agent never touches real devices or vendor services (SEC-34).

## Review checklist

Authentication and sessions
- [ ] Two-factor login is optional per user; turning it off needs the password and a current code; an owner can require it for a home; failed logins give one generic error and take the same time for unknown accounts; session token only in an HttpOnly, Secure, SameSite=Strict cookie.
- [ ] Failed logins give one generic error and take the same time for unknown accounts.
- [ ] Session token only in an HttpOnly, Secure, SameSite=Strict cookie; never in a response body, URL or browser storage.
- [ ] Sessions expire on idle and absolute timeouts; logout deletes the row.

Authorization
- [ ] Every new route depends on current_user, except /health and login.
- [ ] Every query for home data goes through require_role with the home in the path.
- [ ] The acting user always comes from the session, never from a parameter or body.
- [ ] State-changing routes depend on require_csrf.

Input, output and headers
- [ ] Every request body is a Pydantic model with extra="forbid".
- [ ] No string-built SQL; no shell, eval, exec or pickle on external data.
- [ ] Web code sets text with textContent only; no innerHTML or inline scripts.
- [ ] Error responses contain no exception text, stack traces or secrets.
- [ ] Security headers present on success and error responses; no CORS origin added without owner approval.

Device safety
- [ ] Every command path validates against limits in the backend before anything changes.
- [ ] Refused commands change nothing and write a device_command_rejected audit row.
- [ ] Limits can be changed only by an owner, only inside the hard bounds, and every change is audited.

Secrets, logging and data
- [ ] No credential, token or key in code, config, tests or logs; settings come from the environment.
- [ ] Audit details are redacted (nested keys included) and record who, what, when and where.
- [ ] Schema changes come with an Alembic migration; `alembic check` reports nothing.

Dependencies and deployment
- [ ] Any dependency change was approved by the owner and recompiled with hashes; pip-audit is clean.
- [ ] Containers run as non-root, with dropped capabilities and a read-only filesystem.
- [ ] Only the reverse proxy is reachable from outside the host; published ports bind to 127.0.0.1.
