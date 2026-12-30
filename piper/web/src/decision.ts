// W13: one decision, drawn the same
// everywhere - the floating card, the DB write card, the queue row and the Feed card. IntelliJ's dialog
// order: Deny · [always] · Allow, the grant on the right; a dangerous grant is red with its own words and
// never a key. The keys (n / y) are written only where they work (the queue). Pure: no DOM.

export type DecisionRole = 'deny' | 'always' | 'session' | 'allow';

export interface DecisionButton {
  role: DecisionRole;
  label: string;
  /** the button class: '' plain, 'primary' the green grant, 'danger' the red one */
  cls: '' | 'primary' | 'danger';
  key?: 'n' | 'y';
  title: string;
}

export interface DecisionOpts {
  allowLabel?: string | undefined;
  /** the "always" button's label (from piperd), none = no such button */
  always?: string | null | undefined;
  /** the always button runs the action too, so it is red like the Allow (host_run: Run, keep output here) */
  alwaysDanger?: boolean | undefined;
  /** the always button's tooltip where it is not "allow and keep the decision" */
  alwaysTitle?: string | undefined;
  /** this session and environment only; independent of the legacy always grant */
  sessionAlways?: string | undefined;
  /** the red Allow's words ('' = an ordinary Allow) */
  danger?: string | undefined;
  /** write the keys n / y into the labels (the queue, where they work) */
  keys?: boolean | undefined;
  /** F17: the keys as chips beside plain labels (the focused floating card, where they work) */
  chips?: boolean | undefined;
}

export const DANGER_TITLE = 'production, a host outside the environment, weaker isolation or a hidden file: read the whole card first';

export function decisionButtons(o: DecisionOpts = {}): DecisionButton[] {
  const k = o.keys || o.chips;
  const out: DecisionButton[] = [{ role: 'deny', label: o.keys ? 'Deny n' : 'Deny', cls: '', title: k ? 'deny (n)' : 'deny', ...(k ? { key: 'n' as const } : {}) }];
  if (o.always) out.push({ role: 'always', label: o.always, cls: o.alwaysDanger ? 'danger' : '', title: o.alwaysTitle ?? 'allow and keep the decision' });
  if (o.sessionAlways) out.push({ role: 'session', label: o.sessionAlways, cls: o.danger ? 'danger' : '', title: 'allow this action for the lifetime of this session, only in the displayed environment' + (o.danger ? '; ' + DANGER_TITLE : '') });
  if (o.danger) out.push({ role: 'allow', label: o.danger, cls: 'danger', title: DANGER_TITLE + (k ? ' (no y shortcut here)' : '') });
  else out.push({ role: 'allow', label: o.keys ? (o.allowLabel ?? 'Allow') + ' y' : (o.allowLabel ?? 'Allow'), cls: 'primary', title: k ? 'allow (y)' : 'allow', ...(k ? { key: 'y' as const } : {}) });
  return out;
}

/** the role of a Feed op (feed.py sends Allow · always · Deny); null = not a decision */
export function opRole(op: { op: string; args: Record<string, unknown> }): DecisionRole | null {
  if (op.op !== 'decide') return null;
  return op.args.ok === false ? 'deny' : op.args.session_always === true ? 'session' : op.args.always === true ? 'always' : 'allow';
}

const RANK: Record<DecisionRole, number> = { deny: 0, always: 1, session: 2, allow: 3 };

/** the Feed card's ops in the one order: the decisions Deny · always · Allow first, the rest after them as sent */
export function orderOps<T extends { op: string; args: Record<string, unknown> }>(ops: T[]): T[] {
  const dec = ops.filter((o) => opRole(o)).sort((a, b) => RANK[opRole(a)!] - RANK[opRole(b)!]);
  return [...dec, ...ops.filter((o) => !opRole(o))];
}

// F17: one approval card = a header (session · kind, the risk in a word), the one fact
// (command / domain / file) on a mono line, a context line, the full text folded under Details, the rule that asks.

/** a db_unmask card of a query that selects rows by personal data (payload.personal_filter): nothing is unmasked,
 *  the query runs on the real values - its own words in the header, the queue and the red Allow */
export const PERSONAL_QUERY = { short: 'query by personal data', text: 'wants a query that selects rows by personal data',
  allow: 'Allow this query' };

/** the card header's kind, short (every feed KIND_TEXT kind; decision.test.mjs keeps them in step) */
export const KIND_SHORT: Record<string, string> = {
  git_commit: 'git commit', git_push: 'git push', git_run: 'git', git_run_project: 'git in another project',
  send_to_session: 'write to a session', stop_session: 'stop a session', propose_session: 'new session proposal',
  spawn_session: 'start a session', gitlab_comment: 'GitLab comment', gitlab_note: 'GitLab comment',
  gitlab_note_edit: 'edit a GitLab note', gitlab_issue_write: 'GitLab issue', gitlab_mr_write: 'merge request',
  gitlab_mr_merge: 'merge', gitlab_job_play: 'CI job', gitlab_job_protected: 'CI job, protected branch',
  gitlab_upload_file: 'GitLab upload', gitlab_job_log: 'CI job log', gitlab_read: 'GitLab read',
  github_comment: 'GitHub comment', github_note_edit: 'edit a GitHub comment', github_issue_write: 'GitHub issue',
  github_pr_write: 'pull request', github_job_log: 'Actions job log',
  write_exec: 'host-run file', edit_file: 'edit file', write_file: 'write file',
  http_auth_signin: 'HTTP sign-in', http_cert_passphrase: 'certificate passphrase', http_runtime_file: 'HTTP runtime file', http_runtime_code: 'HTTP runtime code', http_env_set: 'HTTP environment update', properties_set: 'properties update',
  http_dev: 'HTTP on dev', http_test: 'HTTP on test', http_prod: 'HTTP on PROD', http_host: 'HTTP, outside host',
  db_write_dev: 'DB write', db_write_test: 'DB write', db_write_prod: 'DB write', db_read_test: 'DB read',
  db_read_prod: 'DB read', db_other: "another project's DB", db_unmask: 'unmask',
  allow_domain: 'allow domain', settings_change: 'settings', stack_mode: 'dev stack',
  notes_access: 'Notes access', host_run: 'command on this Mac', project_build: 'isolated project build',
};

/** host_run: its second button runs the command and keeps the output from the agent */
export const HOST_RUN_KEEP_TITLE = 'run the command, but the agent gets only the exit code - the output stays in the host shell';

/** a session grant's row in the session inspector › Approval grants, where it differs from KIND_SHORT */
export const GRANT_LABEL: Record<string, string> = { notes_access: 'Notes · read and write' };

/** N3: the module a card's action belongs to - with that module off the card does not float over the
 *  content (it still waits in the queue and on the rail); null = no module, always floats */
export function cardModule(kind: string): 'agent' | 'gitlab' | 'github' | 'http' | 'db' | 'notes' | null {
  if (['spawn_session', 'propose_session', 'send_to_session', 'stop_session'].includes(kind)) return 'agent';
  if (kind === 'notes_access') return 'notes';
  const m = /^(gitlab|github|http|db)_/.exec(kind);
  return m ? m[1] as 'gitlab' | 'github' | 'http' | 'db' : null;
}

/** A notebook provider's decision cannot depend on modules installed on its server. */
export function cardVisible(card: { kind: string; local_provider?: boolean }, enabled: (module: string) => boolean, selected = false): boolean {
  const module = cardModule(card.kind);
  return !!card.local_provider || !module || enabled(module) || selected;
}

/** kinds that only read or stay local: no risk word; everything else that leaves the sandbox is MEDIUM */
const LOW = new Set(['git_commit', 'propose_session', 'gitlab_job_log', 'gitlab_read', 'github_job_log', 'db_read_test', 'db_other']);

export type RiskLevel = 'low' | 'medium' | 'high';

export interface CardWhy {
  group: string;
  label: string;
  /** Exact Security item; null means a mandatory check with no optional switch. */
  rule?: string | null;
  detail?: string;
}

export interface CardModel {
  short: string;
  /** the header's word: LOW / MEDIUM / HIGH / PROD */
  risk: { word: string; level: RiskLevel };
  /** the one mono line ('' = none: the DB card draws its own statement) */
  fact: string;
  context: string;
  /** the ⚠ lines: never folded (sessions.py puts the reason first) */
  warns: string[];
  /** "Asks because …": the Settings › Security path, null = an older piperd without `why` */
  why: string | null;
  whyDetail?: string;
  dbRead?: { scope: string; note: string; sql: string; metadata: boolean };
  httpApproval?: { bodies: string; requests: string };
}

export interface CardInput { kind: string; summary: string; payload?: Record<string, unknown> | null | undefined; why?: CardWhy | null | undefined }

const lines = (s: string) => s.split('\n').map((l) => l.trim()).filter(Boolean);
/** an absolute path down to its last two parts: the whole path stays in Details */
export function shortPaths(s: string): string {
  return s.replace(/(^|[\s(])\/(?:[^\s/]+\/)+([^\s/]+\/[^\s/)]+)/g, '$1…/$2');
}
const cut = (s: string, n = 160) => (s.length > n ? s.slice(0, n - 1) + '…' : s);
const str = (v: unknown) => (typeof v === 'string' ? v : '');

/** the card's model; `danger` = its red Allow ('' ordinary, cardDanger) */
export function cardModel(p: CardInput, danger = ''): CardModel {
  const all = lines(p.summary);
  const warns = all.filter((l) => l.startsWith('⚠'));
  const plain = all.filter((l) => !l.startsWith('⚠'));
  const pl = p.payload ?? {};
  const read = (p.kind.startsWith('db_read_') || p.kind === 'db_unmask') && pl.db_read && typeof pl.db_read === 'object'
    ? pl.db_read as Record<string, unknown> : null;
  const productionHttp = (p.kind === 'http_prod' || p.kind === 'http_host') && pl.cls === 'prod' &&
    typeof pl.request_count === 'number' && Number.isInteger(pl.request_count) && pl.request_count > 0;
  const settings = p.kind === 'settings_change' && Array.isArray(pl.setting_changes)
    ? pl.setting_changes.map(str).filter(Boolean) : [];
  let httpApproval: CardModel['httpApproval'];
  let fact = '';
  let context = '';
  let m: RegExpMatchArray | null;
  if (p.kind === 'git_push' && (m = /^Push of branch (\S+) → (.+?) \((\d+) commits? ahead\)/.exec(plain[0] ?? ''))) {
    fact = pl.evidence && str(pl.remote) && str(pl.branch) ? `git push ${str(pl.remote)} ${str(pl.branch)}`
      : `git push ${m[2]!.replace(/\/.*$/, '')} ${m[1]}`;
    context = pl.evidence ? '' : `${m[3]} commit${m[3] === '1' ? '' : 's'} ahead · → ${m[2]}`;
  } else if (p.kind === 'git_commit' && (m = /^Commit on branch (\S+) \((\d+) files?\)/.exec(plain[0] ?? ''))) {
    fact = plain[1] ?? 'git commit';
    context = `branch ${m[1]} · ${m[2]} file${m[2] === '1' ? '' : 's'} · ${pl.unseen === true ? 'part of the diff is not shown' : pl.preview ? 'pinned diff in Details' : 'unverified content'}`;
  } else if ((p.kind === 'git_run' || p.kind === 'git_run_project') && Array.isArray(pl.args)) {
    fact = 'git ' + (pl.args as unknown[]).map(String).join(' ');
    // a warning the summary already shows as a ⚠ line is not said twice
    const w = (Array.isArray(pl.warnings) ? (pl.warnings as unknown[]).map(String) : []).filter((x) => !warns.some((l) => l.includes(x)));
    context = w.length ? w.join(' · ') : '';
  } else if (p.kind === 'host_run' && str(pl.command)) {
    fact = '$ ' + str(pl.command);   // the whole command, never cut: it is what runs
    context = [str(pl.reason), `in ${str(pl.cwd)}`, str(pl.shell) ? 'the session’s open host shell' : 'a new host shell beside the session'].join(' · ');
  } else if (p.kind === 'project_build') {
    fact = `$ ${str(pl.command)}\n${str(pl.cwd)}`;
    context = [str(pl.reason), pl.private_registry === true ? 'Uses registry credentials only for downloads.' : 'Dependencies can use the network.',
      'The build has local loopback only.'].filter(Boolean).join(' · ');
  } else if (p.kind === 'allow_domain' && str(pl.domain)) {
    fact = str(pl.domain);
    context = 'network.allow in .hole/settings.json · applies from the next start';
  } else if (p.kind === 'http_auth_signin') {
    fact = `${str(pl.backend)} · ${str(pl.grant)}${pl.pkce === true ? ' (PKCE)' : ''}\n${str(pl.provider)}`;
    context = `environment ${str(pl.env) || '-'} · ${str(pl.file)} · this run only · until ${typeof pl.deadline === 'number' ? new Date(pl.deadline * 1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}) : '?'}`;
  } else if (p.kind === 'http_cert_passphrase') {
    const entry = pl.entry && typeof pl.entry === 'object' ? pl.entry as Record<string, unknown> : {};
    fact = `${cut(str(entry.file))}\n${typeof entry.bytes === 'number' ? entry.bytes.toLocaleString('en') : '?'} bytes · sha256 ${/^[0-9a-f]{64}$/.test(str(entry.sha256)) ? str(entry.sha256) : '?'}`;
    context = `SSLConfiguration · environment ${str(pl.env) || '-'} · ${str(pl.file)} · this run only`;
  } else if (p.kind === 'http_runtime_code') {
    const entry = pl.entry && typeof pl.entry === 'object' ? pl.entry as Record<string, unknown> : {};
    const origin = pl.origin && typeof pl.origin === 'object' ? pl.origin as Record<string, unknown> : {};
    const site = pl.site && typeof pl.site === 'object' ? pl.site as Record<string, unknown> : {};
    const size = (n: unknown) => typeof n === 'number' && n >= 0 ? n.toLocaleString('en') : '?';
    const hash = /^[0-9a-f]{64}$/.test(str(entry.sha256)) ? str(entry.sha256) : '?';
    fact = `${cut(str(entry.file))}\n${size(entry.bytes)} bytes · sha256 ${hash}\n${size(pl.files)} files · ${size(pl.bytes)} bytes with its imports`;
    const index = typeof origin.index === 'number' ? ` #${origin.index + 1}` : '';
    const deadline = typeof pl.deadline === 'number' ? new Date(pl.deadline * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}) : '?';
    const trigger = pl.trigger === 'downloaded' ? 'code from a response of this run' : pl.trigger === 'script_path' ? 'script path picked at run time' : 'computed import';
    context = `${trigger} in ${cut(str(site.file), 64)}${typeof site.line === 'number' ? ':' + site.line : ''} · ${pl.phase === 'pre' ? 'the pre-request script' : 'the response handler'} of ${cut(str(origin.file), 64)}${index} ${cut(str(origin.method), 24)} ${cut(str(origin.target), 64)} · environment ${cut(str(pl.env), 32) || '-'} · this code, this run only · run deadline ${deadline} · Piper loads exactly these ${size(pl.files)} files; a computed import inside them asks again`;
  } else if (p.kind === 'http_runtime_file') {
    const origin = pl.origin && typeof pl.origin === 'object' ? pl.origin as Record<string, unknown> : {};
    const size = typeof pl.bytes === 'number' && pl.bytes >= 0 ? pl.bytes.toLocaleString('en') : '?';
    const hash = /^[0-9a-f]{64}$/.test(str(pl.sha256)) ? str(pl.sha256) : '?';
    fact = `${cut(str(pl.file))}\n${size} bytes · sha256 ${hash}`;
    const index = typeof origin.index === 'number' ? ` #${origin.index + 1}` : '';
    const deadline = typeof pl.deadline === 'number' ? new Date(pl.deadline * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}) : '?';
    context = `picked by the pre-request script of ${cut(str(origin.file), 64)}${index} ${cut(str(origin.method), 24)} ${cut(str(origin.target), 64)} · environment ${cut(str(pl.env), 32) || '-'} · this file, this run only · run deadline ${deadline}`;
  } else if (p.kind.startsWith('http_') && str(pl.file)) {
    if (productionHttp) {
      fact = `Send ${pl.request_count} ${pl.request_count === 1 ? 'request' : 'requests'} to production`;
      httpApproval = {
        bodies: typeof pl.response_bodies === 'boolean'
          ? `Response bodies to the agent: ${pl.response_bodies ? 'YES' : 'no (withheld)'}` : '',
        requests: lines(str(pl.request_line)).map((line, i) => `${i + 1}. ${line}`).join('\n'),
      };
    } else {
      fact = str(pl.request_line) || str(pl.file);
    }
    const hosts = Array.isArray(pl.hosts) ? (pl.hosts as unknown[]).map(String) : [];
    context = [`environment ${str(pl.env) || '-'}`, hosts.length ? `outside host ${hosts.join(', ')}` : ''].filter(Boolean).join(' · ');
    if (Array.isArray(pl.auth)) {
      const backends = pl.auth.map((item: unknown) => {
        const backend = item && typeof item === 'object' ? item as Record<string, unknown> : {};
        return `${str(backend.grant).toLowerCase()} → ${str(backend.endpoint) || 'Mock'}`;
      });
      if (backends.length) context += ` · auth backend: ${backends.join(' · ')}`;
    }
  } else if (p.kind === 'settings_change') {
    fact = settings.length ? settings.join('\n') : plain.find((l) => / → /.test(l)) ?? plain[0] ?? '';
    const n = settings.length ? 0 : plain.filter((l) => / → /.test(l)).length;
    context = [str(pl.section) && `Settings › ${str(pl.section).charAt(0).toUpperCase()}${str(pl.section).slice(1)}`, n > 1 ? `${n} values` : ''].filter(Boolean).join(' · ');
  } else if (p.kind === 'db_unmask' && Array.isArray(pl.personal_filter) && str(pl.sql)) {
    fact = str(pl.sql);   // a query that selects rows by personal data (dbtools._db_personal_gate)
    context = pl.personal_filter.map(String).join(' · ');
  } else if (read) {
    fact = str(read.target);
  } else if (p.kind.startsWith('db_read_') && str(pl.sql)) {
    fact = str(pl.sql);
  } else if (['edit_file', 'write_file', 'write_exec'].includes(p.kind) && str(pl.path)) {
    fact = [str(pl.project), str(pl.path)].filter(Boolean).join('/');
  } else if (p.kind.startsWith('db_') && pl.card) {
    fact = '';
  } else if (p.kind === 'notes_access' && str(pl.folder)) {
    fact = `${str(pl.folder)}\n${str(pl.rights)}`;
    context = plain[1] ?? '';
  } else {
    fact = plain[0] ?? '';
    context = plain[1] ?? '';
  }
  const prod = productionHttp || /prod/.test(p.kind) || /\bPROD\b/.test(danger);
  const risk: CardModel['risk'] = danger ? { word: prod ? 'PROD' : 'HIGH', level: 'high' }
    : LOW.has(p.kind) && (p.kind !== 'git_commit' || !!pl.preview && pl.unseen !== true) ? { word: 'LOW', level: 'low' } : { word: 'MEDIUM', level: 'medium' };
  const why = p.why?.label ? (p.why.group ? `Security › ${p.why.group} › ${p.why.label.replace(/\s*\([^)]*\)\s*$/, '')}` : p.why.label) : null;
  const runtime = p.kind === 'http_auth_signin' || p.kind === 'http_cert_passphrase' || p.kind === 'http_runtime_file' || p.kind === 'http_runtime_code';
  const short = str(read?.action) ||
    (p.kind === 'db_unmask' && Array.isArray(pl.personal_filter) ? PERSONAL_QUERY.short : KIND_SHORT[p.kind] ?? p.kind);
  return { short, risk, fact: read || settings.length || runtime || p.kind === 'host_run' || p.kind === 'project_build' ? fact : cut(shortPaths(fact)), context: runtime ? context : cut(shortPaths(context), p.kind === 'host_run' || p.kind === 'project_build' ? 900 : 200), warns, why,
    ...(read ? { dbRead: { scope: str(read.scope), note: str(read.note), sql: str(pl.sql), metadata: read.metadata === true } } : {}),
    ...(httpApproval ? { httpApproval } : {}),
    ...(p.why?.detail ? { whyDetail: p.why.detail } : {}) };
}

/** the bar under the card: "2 more waiting · question · allow domain" */
export function moreLine(kinds: string[]): string {
  if (!kinds.length) return '';
  const uniq = [...new Set(kinds)];
  return `${kinds.length} more waiting · ${uniq.slice(0, 3).join(' · ')}${uniq.length > 3 ? ' …' : ''}`;
}

/** which pending card the stack shows: the one picked (bar / queue), else the first red one, else the oldest */
export function shownCard<T extends { id: string }>(list: T[], picked: string, isDanger: (p: T) => boolean): T | undefined {
  return list.find((p) => p.id === picked) ?? list.find(isDanger) ?? list[0];
}

/** y / n on the focused card: never inside a text field, never a red grant, never with a modifier */
export function cardKey(e: { key: string; metaKey: boolean; ctrlKey: boolean; altKey: boolean }, danger: boolean, editing: boolean): 'allow' | 'deny' | null {
  if (editing || e.metaKey || e.ctrlKey || e.altKey) return null;
  if (e.key === 'n' || e.key === 'N') return 'deny';
  if ((e.key === 'y' || e.key === 'Y') && !danger) return 'allow';
  return null;
}

/** the question of a waiting AskUserQuestion dialog: its title and option labels (digest.py's "- label: description") */
export function questionParts(text: string): { title: string; options: string[] }[] {
  return text.split('\n\n').map((part) => {
    const [title = '', ...lines] = part.split('\n');
    return { title, options: lines.filter((l) => l.startsWith('- ')).map((l) => l.slice(2).split(': ')[0]!) };
  }).filter((q) => q.title);
}
