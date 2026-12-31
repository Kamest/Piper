// The /api/state payload (piper/sessions.py Session.to_json, Manager.pending_list).

import type { FeedAction } from './feed.js';

export type SessionState =
  | 'preflight' | 'blocked' | 'preparing' | 'spawning' | 'trust' | 'starting' | 'attesting'
  | 'ready' | 'working' | 'waiting' | 'attention' | 'stopping' | 'exited' | 'error';

export interface Block {
  kind: 'settings-changed' | 'settings-invalid' | 'uncovered' | 'forbidden-key' | 'protected-mounted'
    | 'forbidden-port' | 'scan-incomplete' | 'settings-legacy' | 'worktree-link-unverified';
  path: string;
  detail?: string;
  previous?: string | null;
  /** settings-changed: unified diff against the last approved content */
  diff?: string;
  /** protected-mounted: the mount that overlaps the protected dir, how it is mounted, what the dir is */
  source?: string;
  via?: 'project' | 'library' | 'include';
  rw?: boolean;
  /** protected-mounted: 'rw' = only a read-write mount is forbidden, 'any' = any mount */
  mode?: 'rw' | 'any';
  what?: string;
}

export interface Session {
  input_run?: string;
  input_hold?: string;
  transfer?: Transfer | null;
  moved?: { environment: string; session: string; at: number } | null;
  transferred_from?: { id: string; source: string; branch?: string; commit?: string; title?: string; manual_stop?: boolean; computer?: string } | null;
  quiet?: string;
  runtime?: 'hole' | 'direct';
  review_pending?: boolean;
  review_summary?: ReviewSummary;
  approvals?: string[];
  approval_grants?: { scope: string; description: string; project: string; expires_at: number }[];
  id: string;
  /** 'prodcheck': the morning production check - no project, one report tool; 'lead': a project's lead (lead.py) */
  kind: 'project' | 'advisor' | 'prodcheck' | 'workspace' | 'lead';
  /** the conversation was compacted this often; null = not known (Codex), absent on an older piperd */
  compactions?: number | null;
  project: string;
  path: string;
  title: string;
  title_source?: string;
  task: string;
  first_prompt?: string;
  last_prompt?: string;
  state: SessionState;
  /** SSH-only observes process lifetime; agent turn/approval state is unknown. */
  process_only?: boolean;
  phase: string;
  phase_since?: number;
  detail: string;
  created: number;
  pid: number | null;
  instance: string | null;
  blocks: Block[];
  attest: { ok: boolean; failures: string[]; checks: number; skipped?: boolean } | null;
  rc: number | null;
  /** 'inbox': started by a GitLab inbox automation rule */
  origin: 'gui' | 'advisor' | 'inbox' | 'handoff' | 'prod' | 'tty' | 'line' | 'lead';
  /** handoff: id of the project session that proposed this one */
  parent?: string | null;
  claude_session: string | null;
  /** 9.140: continued the work of the other agent's session (a handoff document); absent on an older piperd */
  switched_from?: { session: string; agent: Agent; conversation: string; title?: string; worktree?: string; branch?: string } | null;
  /** 9.54: this start took the pending image rebuild (hole -r); absent on an older piperd */
  rebuild?: boolean;
  /** 9.141: a restart (or ptyhost / piperd) ended it - what it was doing; cleared by a start, Remove or Dismiss */
  interrupted?: Interrupted | null;
  gitlab: string[];
  /** GitLab projects outside `gitlab` the user let the session read (a card each; absent on an older piperd) */
  gitlab_extra?: string[];
  /** the project's issue projects (projects.json "issues") at the start: issues live there (absent on an older piperd) */
  issue_projects?: string[];
  /** W23: GitHub repositories at the start while the github module was on (absent on an older piperd) */
  github?: string[];
  /** the repository of its checkout's trusted origin, as Project.repo */
  repo?: string | null;
  profile: string | null;
  hidden: boolean;
  /** 9.157: when the user set it aside for later (0 / absent = not); absent on an older piperd */
  later?: number;
  notice: string;
  storage_error?: string;
  snapshot_error?: string;
  log_error?: string;
  /** a server session whose previous start had the environment files of the user's computer and this one has not */
  handed_warning?: string;
  questions?: { id: string; text: string; ts: number }[];
  /** 'host': the sandbox mounts the host's real ~/.claude (policy claude_dir=host, K2 accepted) */
  claude_mode: 'session' | 'host' | 'none';   // none: a Codex session (own ~/.codex, no ~/.claude)
  task_sent: boolean;
  network: { unrestricted?: boolean; allow?: string[]; gateway?: string[]; denied?: string[] | null; allowed_count?: number };
  /** L5: sensitive paths that appeared after the start and are NOT over-mounted */
  watch: string[];
  /** when the state last changed (epoch s) */
  since: number;
  /** the GitLab issue / MR the session works on (started from the inbox); absent on an older piperd */
  issue?: SessionIssue | null;
  /** the checkout's current git branch (from .git/HEAD); "" without a repository */
  branch?: string;
  /** files the session's agent edited (PostToolUse Edit/Write, project-relative, newest first; '*' = unknown) - Files re-reads them */
  fsedit?: { seq: number; paths: string[]; unknown: number };
  /** the linked worktree (`.claude/worktrees/<name>`) the agent last edited in - Files follows it; absent = the checkout */
  /** turn: the last turn snapshotted in that worktree (0: none) */
  agent_worktree?: { name: string; project: string; turn?: number };
  /** 9.12: piperd holds automatic text back - the human has a half-written prompt; "" = none */
  hold?: string;
  /** 9.12: Claude sits at its prompt - piperd may type a follow-up / issue status prompt (older piperd: absent) */
  at_prompt?: boolean;
  /** active native Claude / Codex subagents, keyed by agent ID */
  subagents?: Record<string, string>;
  background_tasks?: Record<string, 'shell' | 'monitor'>;
  /** display only: the agent's own description of a background task and its start (epoch s); absent on an older piperd */
  background_detail?: Record<string, { label: string; since: number }>;
  /** display only: the latest of the agent's TodoWrite list (src todo) and a progress line matching
   *  Settings › Interface (src line, also Codex) - done of total, the step and when; {} = none */
  progress?: { done?: number; total?: number; step?: string; src?: 'todo' | 'line'; since?: number };
  /** display only: the closing line of the agent's newest answer (Settings › Interface, default "Can close: yes | no – reason");
   *  null/absent = it wrote none, or a new prompt started a turn. Never closes anything. */
  closable?: boolean | null;
  closable_reason?: string;
  /** the time of the answer that carried the line (unix s; 0 = unknown) */
  closable_at?: number;
  /** what the user unlocked for this session at runtime (sessions.UNLOCKS); absent on an older piperd */
  unlock?: SessionUnlock;
  /** hole start options picked in the new-session dialog (sessions.START_OPTS); absent on an older piperd */
  opts?: StartOpts;
  /** attached in a native terminal (`piper attach`), which sizes the PTY; absent on an older piperd */
  tty?: number;
  /** sessions.AGENTS: the CLI hole started; absent on an older piperd (= claude) */
  agent?: Agent;
  /** the sandbox has the real ~/.claude (claude_dir=host - a Codex one too); absent on an older piperd */
  host_claude?: boolean;
  host_codex?: boolean;
}

/** Durable Move to Server record; timestamps mark completed backend phases. */
export interface Transfer {
  id: string;
  environment: string;
  mode: 'wait' | 'now';
  project: string;
  phase: 'requested' | 'handoff_sent' | 'waiting_send' | 'blocked_on_card' | 'stopped' | 'committed' | 'pushed' | 'remote_sending' | 'remote_unknown' | 'remote_created' | 'moved';
  status: 'running' | 'halted' | 'done';
  at: Record<string, number>;
  error?: string;
  branch?: string;
  commit?: string;
  remote_session?: string;
  manual_stop?: boolean;
  pushed?: boolean;
}

/** sessions.AGENTS: the agent CLI a new session runs (fixed for its life) */
export type Agent = 'claude' | 'codex';

/** sessions.START_OPTS: they shape the sandbox, so they are fixed for the session's life */
export interface StartOpts {
  /** hole --with-docker: the DinD sidecar (a privileged container) */
  docker?: boolean;
  /** hole -u: no egress filter (the policy unrestricted_network does it for every session) */
  unrestricted?: boolean;
  /** IntelliJ's MCP as `idea` (the policy idea_in_sessions does it for every session) */
  idea?: boolean;
}

/** The explicit choices of a project's next new session, shared by its worktrees. */
export interface ProjectSessionDefaults {
  agent: Agent;
  opts: (keyof StartOpts)[];
}

export type SessionStartResult = Session & {
  project_defaults?: ProjectSessionDefaults;
  defaults_warning?: string;
  sent?: boolean;
};

/** sessions.UNLOCKS: served by piperd over MCP, so they apply without a sandbox restart */
export interface SessionUnlock {
  projects?: boolean;
  /** edit_file / write_file into other checkouts, each confirmed on a card; implies projects */
  projects_write?: boolean;
  /** git_run on the host checkout, each command confirmed on a card */
  git?: boolean;
  /** db_execute / db_script to another project's database connection, each on a card */
  db_write_other?: boolean;
}

/** GET /api/mattermost (piper/mattermost.py Notifier.status; incoming webhook only) */
export interface MattermostStatus {
  configured: boolean;
  mode: 'webhook';
  replies: boolean;
  detail: 'none' | 'command' | 'full';
  quiet: boolean;
  visible: boolean;
  last_error: string;
  last_ok: number;
  webhook_file: string;
  config_file: string;
  note: string;
}

export interface ImportTarget { key: string; path: string; workspace?: boolean }

export interface HistoryItem {
  session: string;
  conversation: string;
  project: string;
  agent: Agent;
  title: string;
  activity: number;
  created: number;
  source: 'piper' | 'local';
  cwd: string;
  import_from: { conversation: string; agent: Agent; cwd: string } | null;
  state: string;
  closed: boolean;
  messages: number;
  first: string;
  last: string;
  answer: string;
  branch: string;
  snippet: string;
  available: boolean;
  issue: SessionIssue | null;
  fork_from: { session: string; conversation: string } | null;
}

export interface ConversationHistory {
  items: HistoryItem[];
  total: number;
  projects: { key: string; count: number }[];
  /** where a conversation from outside Piper may continue; `workspace` = All projects (first when offered) */
  targets: ImportTarget[];
  index: { busy: boolean; done: number; total: number; error: string };
}

export interface HistoryPreview {
  session: string;
  available: boolean;
  note: string;
  first: string;
  last: string;
  answer: string;
  messages: { role: string; text: string; ts: number }[];
}

export interface SessionIssue {
  key: string;
  gl: string;
  type: 'issue' | 'mr';
  iid: number;
  title: string;
  web_url: string;
}

interface FileVersions { index_version?: string; work_version?: string; orig_index_version?: string; orig_work_version?: string }
export interface GitFile extends FileVersions {
  path: string;
  x: string;
  y: string;
  orig?: string;
  sensitive: boolean;
  /** S2: lines added / removed against HEAD (null = binary, absent = none, e.g. untracked) */
  add?: number | null;
  del?: number | null;
}

interface CommitTarget { checkout: string; ref: string; head: string }
export interface GitStatus {
  target?: CommitTarget;
  root: string;
  branch: string;
  upstream: string;
  ahead: number;
  behind: number;
  files: GitFile[];
  log: string[];
  /** what this session changed (its snapshots + live edits); absent = unknown */
  session_files?: string[];
  operation?: string;
  conflicts?: string[];
}

export interface Pending {
  similar?: string;
  suggestion?: { text: string; link: string };
  id: string;
  kind: string;
  session: string;
  title: string;
  summary: string;
  created: number;
  /** Executed by the optional notebook provider, independent of server modules. */
  local_provider?: boolean;
  /** label of a third button that keeps the decision ("Allow always"); absent = Allow / Deny only */
  always?: string;
  /** grants this action kind and environment only for this session */
  session_always?: string;
  /** the Allow button's words when Allow itself grants the session (notes_access: "Allow for this session") */
  allow_label?: string;
  /** what the card is about (piperd's payload); a db_* write carries `card` (dbview.dbCard) */
  payload?: Record<string, unknown>;
  /** The deciding approval rule or mandatory guard; absent on older daemons. */
  why?: { group: string; label: string; rule?: string | null; detail?: string };
}

/** F17: a card that went unanswered (the agent moved on, it timed out) - the queue says so for 10 s */
export interface PendingGone { id: string; kind: string; session: string; title: string; at: number; note?: string }

export interface Project {
  key: string;
  title: string;
  path: string;
  gitlab: string[];
  /** GitLab projects that keep this project's issues (projects.json "issues"; absent on an older piperd) */
  issues?: string[];
  /** its GitHub repositories in projects.json (absent on an older piperd) */
  github?: string[];
  /** the repository of its trusted origin: a GitLab path or `gh:owner/repo`; null = unknown or elsewhere (absent on an older piperd) */
  repo?: string | null;
  /** null/absent: trusted origins have not been resolved yet. */
  issue_tracker?: boolean | null;
  exists: boolean;
  source?: 'projects.json' | 'discovered';
}

/** W2: a login shell on the host, no sandbox (hostterm.py); rc while it ran is null */
export interface HostTerm {
  id: string;
  session?: string | null;
  project: string;
  path: string;
  title: string;
  created: number;
  rc: number | null;
  alive: boolean;
  /** D5: when it exited (epoch s) - an ended shell outside the grid closes itself after 10 minutes */
  ended?: number | null;
  /** host_run: when piperd last typed an allowed agent command here (epoch s) - the GUI shows the shell beside its session */
  run_at?: number | null;
}

export interface QuietParticipant {
  id: string; title: string; generation: string; status: 'finishing' | 'waiting' | 'unknown' | 'exempt'; meta?: string; detail: string; at: number | null;
  /** operator's exception from this window: allowed = keeps working, returning = removed, must stop and confirm with `rev` */
  exempt?: 'allowed' | 'returning'; rev?: number;
  confirmed_by?: string;
  delivered_at?: number | null; delivery_detail?: string; activity?: string; stale?: boolean;
  resume?: { status: 'pending' | 'sent'; detail?: string };
}
export interface QuietRequest {
  id: string; owner: string; title: string; generation: string; reason: string; minutes?: number | null;
  phase: 'queued' | 'draining' | 'settling' | 'ready' | 'working' | 'recovering' | 'released';
  participants?: QuietParticipant[]; problem?: string; lease_until?: number; work?: boolean;
  ready?: number; selected?: number; now?: number; requested?: number; requested_by?: string; ended?: number; outcome?: string;
  /** a participant has or is returning from an exception: the window is shared, not quiet */
  shared?: boolean;
}
export interface QuietEvent {
  seq: number; at: number; window: string; session: string; generation?: string; title?: string; kind: string; detail?: string; source?: string;
}
export interface QuietSummary {
  events?: QuietEvent[]; event_dropped?: Record<string, number>;
  enabled: boolean; active: QuietRequest | null; queue: QuietRequest[]; last: QuietRequest | null;
  starts?: { id: string; title: string; project: string; phase: string; error?: string; task?: string; agent?: string; runtime?: string; worktree?: { name?: string; branch?: string } }[];
  scope: string; operations: { session: string; kind: string }[];
}

export interface CoreUpdate {
  available: string; current: string; updatable: boolean; reason: string;
  /** this GUI may take it (the computer's own GUI, not a phone or a remote one) */
  can_update: boolean;
  /** "release": a checkout following release tags; absent from an older piperd */
  mode?: string;
  /** that checkout installs `available` by itself once piperd is quiet (Settings › Interface) */
  auto?: boolean;
}

export interface State {
  gui_build?: string;
  /** 9.171: the piper/*.py piperd runs (code_build), the checkout's now (code_disk); absent before 9.171 */
  code_build?: string; code_disk?: string; code_outdated?: boolean;
  /** the update prompt: `available` is a newer release this checkout may pull ("" = offer nothing) */
  core_update?: CoreUpdate | null;
  quiet?: QuietSummary | null;
  /** Current executable availability on a remote server; null/absent = unknown. */
  agent_availability?: Record<Agent, boolean> | null;
  environment?: { id: string; label: string; host: string; mode: string };
  default_runtime?: 'hole' | 'direct';
  /** the host starts All projects sessions (sessions.WORKSPACE): one Direct session over every project folder */
  workspace_session?: boolean;
  gitlab_host?: string;
  /** GitHub and GitHub Enterprise hosts of the settings; absent on an older piperd */
  github_hosts?: string[];
  sessions: Session[];
  pending: Pending[];
  /** F17: cards gone unanswered in the last seconds; absent on an older piperd */
  pending_gone?: PendingGone[];
  projects: Project[];
  /** W2 host terminals: sent to the GUI's full-scope token only ({} otherwise); absent on an older piperd */
  host_terms?: { on?: boolean; user?: string; items?: HostTerm[] };
  terminal_app?: string;   // D4: the app Open in terminal uses ("Ghostty"), "" = none
  /** GitLab inbox summary; absent on a piperd without the inbox */
  inbox?: InboxSummary;
  /** morning production check summary; absent on an older piperd */
  prod?: ProdSummary;
  /** Lines (module `lines`): null / absent while the module is off or no project is enrolled */
  lines?: LinesSummary | null;
  /** Lead (module `lead`): null / absent while the module is off or no project has one */
  lead?: LeadSummary | null;
  /** Tracks (module `tracks`): absent while the module is off; `v` changes when the list is worth reading again
   *  (trackview.tracks_summary), not with every reading of the scribe */
  tracks?: TracksSummary | null;
  /** Feed; `{on: false}` while the feature is off, absent on an older piperd */
  feed?: FeedSummary;
  /** the Overview queue's open actions (feed.derive_actions), also with the Feed off; absent on an older piperd */
  queue?: { actions: FeedAction[]; dismissed?: number };
  /** Legacy policy fallback before a project saves its first explicit preference. */
  start_opts_default?: (keyof StartOpts)[];
  project_session_defaults?: Record<string, ProjectSessionDefaults>;
  start_opts_enforced?: (keyof StartOpts)[];
  /** 9.54: the pending image rebuild - {} none, {at} armed, + {session} once a start took it */
  image_rebuild?: ImageRebuild;
  /** feature modules; absent on an older piperd = everything on */
  features?: FeaturesSummary;
  /** the one-time Security screen after the Minimal change (security.notice); null once shown, absent on an older piperd */
  security_notice?: SecurityNotice | null;
  /** 9.141: the restore card - sessions a restart interrupted, until POST /api/interrupted {seen}; absent on an older piperd */
  interrupted_notice?: InterruptedNotice | null;
  /** the one-time "What's new" screen (piperd._whats_new_notice); null once shown, for a new home and next to
   *  another one-time screen, absent on an older piperd */
  whats_new?: WhatsNewNotice | null;
  /** 9.167: extension requests from a phone / remote GUI waiting for this computer's approval (Settings › Extensions) */
  extension_requests?: number;
  /** the dev stack provider answers */
  stack_up?: boolean;
  /** opt-in GUI behaviour from policy.json (absent on an older piperd = all off) */
  gui_flags?: { gitlab_notifications?: boolean; open_links_on_host?: boolean; clipboard_arm_enter?: boolean; restore_view?: boolean; term_click_opens_files?: boolean; files_copy_on_select?: boolean; files_copy_on_select_editor?: boolean; files_keymap?: 'intellij' | 'classic'; nav_history?: boolean; commit_requires_review?: boolean; theme?: string; ui_font_size?: string; editor_font_size?: string; term_font_size?: string; git_hole?: boolean; unlocks_required?: boolean; attestation?: boolean; l5_watch?: boolean };
  /** Codex plan limits; null when Codex or Usage is off, absent on an older piperd. */
  codex_limits?: LimitsSummary | null;
  /** Claude plan limits (limits.py): the block under the sessions; absent on an older piperd */
  limits?: LimitsSummary | null;   // null: the usage module is off (D16)
}

/** One provider quota window: percent used, reset (epoch s), and API severity. */
export interface LimitWindow {
  percent: number | null;
  resets_at: number | null;
  severity: string;
  window_seconds?: number | null;
}

/** /api/state `limits` / `codex_limits`: the last quota response, never credentials or account IDs. */
export interface LimitsSummary {
  source?: 'host' | 'template';
  v: number;
  /** no-login is hidden; expired/error keep last data; unavailable includes API-key auth. */
  status: 'ok' | 'no-login' | 'expired' | 'error' | 'unavailable';
  /** epoch s of the last good answer (0 none) */
  fetched_at: number;
  error?: string;
  /** subscriptionType of the login (team, max, pro…) */
  plan?: string;
  /** the 5-hour window */
  session?: LimitWindow | null;
  /** the 7-day window, all models */
  week?: LimitWindow | null;
  /** model-scoped weekly limits (label = the model's display name) */
  scoped?: (LimitWindow & { label: string })[];
}

export type Module = 'quiet' | 'workflow' | 'gitlab' | 'agent' | 'grid' | 'http' | 'db' | 'diag' | 'stack' | 'stack_overview' | 'prod' | 'timesheet' | 'usage' | 'mattermost' | 'codex' | 'github' | 'host' | 'composer' | 'notes' | 'lines' | 'lead' | 'tracks';

/** 9.141 a session's `interrupted`: reboot = the machine restarted, ptyhost = Piper's terminal host did, piperd = Piper
 *  restarted during its start; was = the state it had; resumes = Continue resumes its conversation (else it starts again) */
export interface Interrupted {
  at: number;
  was: string;
  cause: 'reboot' | 'ptyhost' | 'piperd';
  resumes: boolean;
}

/** /api/state `interrupted_notice` (sessions.interrupted_notice): the card shown once per id */
export interface InterruptedNotice {
  id: number;
  cause: Interrupted['cause'];
  at: number;
  /** the concurrent-session limit (Settings › Sessions): the card offers only the free slots */
  limit: number;
  /** the card opened already (in any tab): only the section's Restore… shows it now */
  seen: boolean;
  sessions: { id: string; title: string; project: string; issue: SessionIssue | null; was: string; at: number; since: number; resumes: boolean }[];
}

/** /api/state `whats_new`: the notice id and the day its news start */
export interface WhatsNewNotice {
  id: string;
  since: string;
}

/** /api/state `security_notice`: profile =a saved / default profile preselected, custom = an own mix, only informed */
export interface SecurityNotice {
  kind: 'profile' | 'custom';
  /** hole (Minimal) | recommended | guarded (Strict) | custom */
  profile: string;
  on: number;
  total: number;
}

/** /api/state `features` (features.summary) */
export interface FeaturesSummary {
  local_mvp?: boolean;
  modules: Partial<Record<Module, boolean>>;
  onboarded: boolean;
  /** basic | dev | all | custom */
  preset: string;
  /** [id, label, what it hides] in display order */
  list: [Module, string, string][];
  /** [id, label, text] */
  presets: [string, string, string][];
  /** preset id → the modules it turns on (the chips on a preset card); absent on an older piperd */
  preset_modules?: Record<string, Module[]>;
}

/** GET /api/doctor (doctor.py): one row per check */
export interface DoctorRow {
  key: string;
  level: 'fail' | 'warn' | 'info';
  ok: boolean;
  title: string;
  text: string;
  fix: string;
  settings: string;
  action: '' | 'http-install' | 'db-install' | 'deep' | 'extension-enable' | 'service-reinstall';
}

/** 9.54 /api/state image_rebuild */
export interface ImageRebuild {
  at?: number;
  session?: string;
}

/** 9.54 GET /api/image: hole's agent images, newest first */
export interface ImageInfo {
  ok: boolean;
  error?: string;
  images?: { ref: string; size: string; age: string; created: string; in_use: number }[];
  /** containers running any agent image */
  in_use?: number;
}

export interface DoctorReport {
  rows: DoctorRow[];
  at: number;
  deep: boolean;
  fail: number;
  warn: number;
}

/** /api/state `feed`: `v` changes whenever actions, events, seen or the chat queue change */
export interface FeedSummary {
  on: boolean;
  v?: number;
  open?: number;
  unread?: number;
  chat_queued?: number;
}

/** /api/state `prod`: `v` changes whenever the report, mutes or mapping change */
export interface ProdSummary {
  v: number;
  status: 'idle' | 'waiting' | 'running' | 'ok' | 'error';
  /** new, unmuted items in today's report */
  new: number;
  /** when the latest report was saved: a notification only for a new report, not for an unmute */
  report_at?: number | null;
  /** some project is mapped to an observability project */
  on: boolean;
}

// ---- GitLab inbox

/** 'off' = the GitLab module is off (W23: only GitHub's half of the inbox runs) */
export type InboxStatus = 'starting' | 'ok' | 'no-token' | 'error' | 'off';

/** /api/state `inbox`: `v` changes whenever items / rules / seen change */
export interface InboxSummary {
  v: number;
  status: InboxStatus;
  /** items with `new` or `new_notes > 0` */
  new: number;
  total: number;
  /** items with a pending todo or new notes */
  needs: number;
  /** W23: GitHub's poll status, null = the GitHub module is off (older piperd: absent) */
  github?: InboxStatus | null;
}

/** assigned | mentioned | directly_addressed | review_requested | build_failed | unmergeable |
 *  approval_required | authored | marked | ... (unknown ones are shown as they come) */
export type InboxReason = string;

export interface InboxTodo {
  id: number;
  action: string;
  author: string;
  /** ISO 8601 */
  created_at: string;
  note_id: number | null;
  body: string;
}

export interface InboxAuto {
  event: string;
  session: string;
  /** epoch s */
  at: number;
}

export interface InboxItem {
  /** "<gl path>#<issue|mr>#<iid>" */
  key: string;
  /** W23: "github" = gl is "gh:owner/repo" (a PR is type "mr"); absent = GitLab */
  forge?: 'gitlab' | 'github';
  gl: string;
  type: 'issue' | 'mr';
  iid: number;
  title: string;
  state: string;
  web_url: string;
  labels: string[];
  author: string;
  /** ISO 8601 */
  updated_at: string;
  due_date: string | null;
  milestone: string | null;
  reasons: InboxReason[];
  /** the GitLab lists that returned it now: "assigned" (open, assigned to you) / "authored" (own open MR);
   *  a to-do alone may be stale (closed or reassigned since) */
  listed?: ('assigned' | 'authored')[];
  todos: InboxTodo[];
  notes_count: number;
  new_notes: number;
  first_new_note: number | null;
  /** W9: the latest comment by someone else (older piperd: absent) */
  last_note?: number | null;
  /** W9: the comment a task from the inbox answers - addressed to me, else the first new, else the latest */
  target_note?: number | null;
  /** the key was never seen before */
  new: boolean;
  seen_at: number | null;
  /** the local project key, null = not mapped */
  project: string | null;
  /** discovered checkouts whose origin is `gl` (when project is null) */
  candidates: { path: string; key: string }[];
  /** non-hidden linked sessions, newest first */
  sessions: string[];
  auto: InboxAuto[];
}

export type RuleEvent = 'assigned' | 'mentioned' | 'directly_addressed' | 'new_note';

export interface InboxRule {
  id: string;
  /** "*" = every mapped project */
  gl: string;
  on: RuleEvent[];
  action: 'analyze';
  enabled: boolean;
  /** epoch s: only events after this fire */
  since: number;
}

/** One actual event observed by piperd; IDs are monotonic across both forges and daemon restarts. */
export interface InboxNotification {
  id: number;
  /** Source event time + five minutes; sleeping browsers must not announce old activity on wake. */
  expires_at: number;
  key: string;
  forge: 'gitlab' | 'github';
  kind: 'todo' | 'notes' | 'auto';
  reason?: string;
  added: number;
  session?: string;
}

export interface Inbox {
  /** Absent on an older daemon: notifications stay silent until the daemon is updated. */
  notification_seq?: number;
  notifications?: InboxNotification[];
  status: InboxStatus;
  /** epoch s of the last successful poll */
  at: number | null;
  error: string | null;
  me: string | null;
  interval: number;
  items: InboxItem[];
  rules: InboxRule[];
  limits: { per_hour: number; used_hour: number };
  /** W23: GitHub's half, null = the GitHub module is off (older piperd: absent) */
  github?: { status: InboxStatus; at: number | null; error: string | null; me: string | null } | null;
  /** what an issue's files in development/ are called (absent on an older piperd) */
  issue_files?: IssueFiles;
}

/** <stem>-<name>.md of an issue's status / analysis / comment file, and how the comment draft reads */
export interface IssueFiles {
  status: string;
  analysis: string;
  comment: string;
  comment_style: string;
}

export interface InboxNote {
  id: number;
  author: string;
  body: string;
  /** ISO 8601 */
  created_at: string;
  new: boolean;
  mine: boolean;
}

/** GET /api/inbox/item */
export interface InboxPreview {
  key: string;
  type: 'issue' | 'mr';
  iid: number;
  title: string;
  state: string;
  web_url: string;
  author: string;
  created_at: string;
  assignees: string[];
  labels: string[];
  description: string | null;
  notes: InboxNote[];
  mr?: { source_branch: string; target_branch: string; merge_status: string; pipeline: string | null; draft: boolean };
  /** 9.12 D: absent on an older piperd */
  state_file?: IssueStateSummary | null;
}

/** GET /api/sessions/<id>/draft */
export interface CommentDraft {
  path: string | null;
  text?: string;
  /** epoch s */
  mtime?: number;
  key?: string;
  sent?: boolean;
  /** Exact source bytes opened by the reviewer; sent confirmation never marks a newer draft. */
  digest?: string;
}

export interface InitialImage { type: string; data: string }

export interface InboxStartBody {
  images?: InitialImage[];
  runtime?: 'hole' | 'direct';
  key: string;
  mode?: 'work' | 'analyze';
  project?: string;
  note_id?: number;
  task?: string;
  session?: string;
  /** a new session only (with `session` piperd refuses them) */
  opts?: StartOpts;
  /** a new session only; absent = claude */
  agent?: Agent;
  remember_for_project?: boolean;
}

/** board card: where the session is in the issue workflow (transcript + draft + git) */
export interface BoardFlow {
  analysis: boolean;
  impl: boolean;
  verify: number;
  draft: { path: string; mtime: number; sent: boolean } | null;
  commits: number;
  ahead: number | null;
  pushed: boolean;
}

// ---- workbench (piper/sessions.py Manager.fs / issues / conversation / board / audit_log)
export interface DirEntry {
  name: string;
  type: 'dir' | 'file';
  size?: number | null;
  link?: boolean;
  /** hidden from Claude by the isolation policy / excludes (the GUI shows it like any other, marked) */
  hidden?: boolean;
  /** compact packages: the single-subdirectory chain below this directory (`com/acme/shop`) */
  chain?: string;
}

export interface DirListing {
  path: string;
  /** Authoritative checkout root, including derived worktree projects. */
  root?: string;
  entries: DirEntry[];
  truncated: boolean;
  /** S2: the isolation policy cannot be read - no entry is marked hidden, the GUI says so once */
  policy_unreadable?: boolean;
  policy_error?: string;
  /** the folder's change token at the time of the listing (1b) */
  version?: string;
}

export interface FileText {
  read_only?: boolean;
  path: string;
  total_lines: number;
  offset: number;
  /** "<n>\t<text>" */
  lines: string[];
  /** sha256 (hex) of the whole file as read - the optimistic lock of POST /api/fs/write (9.7 #6) */
  sha?: string;
  /** dominant line ending; the write puts it back ("\n" is sent) */
  eol?: '\n' | '\r\n';
  final_newline?: boolean;
  /** the file is hidden from Claude (isolation policy / excludes) */
  hidden?: boolean;
  /** the change token at the time of the read (1b), compared with /api/fs/stat */
  version?: string;
}

export interface FileBlob {
  path: string;
  tree: string;
  state: 'text' | 'missing' | 'binary' | 'too_large' | 'unsupported';
  text?: string;
  mode?: string;
  oid?: string;
  size?: number;
  final_newline?: boolean;
}

export interface GrepResult {
  matches: { path: string; line: number; text: string }[];
  truncated: boolean;
  /** git grep or the Python walker; ere = this git has no PCRE (`-E` instead of `-P`) */
  engine?: 'git' | 'python';
  regex?: 'pcre' | 'ere' | 'literal';
  /** per_file asked: matches past the cap, per path (the panel's "+ n more in this file") */
  more?: Record<string, number>;
}

export interface IssueRow {
  iid: number;
  title: string;
  state: string;
  labels?: string[];
  updated_at?: string;
  web_url?: string;
  /** the token owner's relation to the issue (piper/gitlab.py _mine_first); these come first */
  mine?: ('assigned' | 'mentioned')[];
}

export interface IssueList {
  issues: IssueRow[];
  /** GitLab paths, or one `gh:owner/repo` when the project's issues come from GitHub (W23) */
  projects: string[];
  forge?: 'github';
}

export interface Issue extends IssueRow {
  description?: string | null;
  author?: string;
  assignees?: string[];
  created_at?: string;
  notes?: { id: number; body: string; author?: string; created_at?: string }[];
  forge?: 'github';
}

export interface Turn {
  role: 'user' | 'assistant';
  text: string;
  ts?: string | null;
  /** F05: the details of the text's `[tool X]` markers, in their order (Claude transcripts) */
  tools?: ToolCall[];
}

/** F05: one tool call of a turn - never its result, only how long it ran and how many lines it gave */
export interface ToolCall {
  name: string;
  arg: string;
  ms?: number;
  lines?: number;
  error?: boolean;
}

export interface Conversation {
  total?: number;
  offset?: number;
  has_more?: boolean;
  agent?: 'claude' | 'codex';
  turns: Turn[];
  usage: { input: number; output: number; cache_read: number; cache_write: number; messages: number } | null;
  note?: string;
}

export interface ConvHit {
  session: string;
  title: string;
  turn: number;
  role: string;
  ts?: string | null;
  text: string;
}

export interface BoardCard {
  id: string;
  /** the line this session works for (module `lines`); absent for every other session */
  line?: { id: string; status: string; at: string; label: string; title: string; strip?: LineStripStep[] } | null;
  /** Claude's last answer that is more than a tool call */
  last: string;
  /** the last prompt the human typed */
  asked: string;
  changed: number | null;
  tokens: number | null;
  /** absent on an older piperd */
  issue?: SessionIssue | null;
  flow?: BoardFlow | null;
  /** 9.12 D: the issue's status file in development/ (absent on an older piperd) */
  istate?: IssueStateCard | null;
}

/** 9.12 D: board card - the state file of the session's issue */
export interface IssueStateCard {
  path: string;
  exists: boolean;
  /** epoch s, null = no file yet */
  mtime: number | null;
  /** the last finished turn did not touch the prose (piperd's facts block does not count) and the session does not work */
  stale: boolean;
  live: boolean;
  /** Claude sits at its prompt: the button types one prompt (a live session that does not gets no button) */
  prompt: boolean;
}

/** 9.12 D: POST /api/sessions/<id>/issue-state */
export interface IssueStateUpdate {
  path: string;
  sent?: boolean;
  written?: string;
}

/** 9.12 D: inbox preview - Status and Waiting on of the state file */
export interface IssueStateSummary {
  path: string;
  mtime: number;
  status: string;
  waiting: string;
}

export interface AuditEvent {
  event: string;
  ts: string;
  session?: string;
  [k: string]: unknown;
}

// ---- 9.7: IDEA-replacement workbench (piper/sessions.py; routes in piperd.py)

/** changed lines of a working-tree file against HEAD (GET /api/fs/marks); new-file line numbers */
export interface LineMarks {
  path: string;
  /** [first, last] ranges of added lines */
  added: [number, number][];
  /** [first, last] ranges of modified lines */
  changed: [number, number][];
  /** lines removed just AFTER these line numbers (0 = at the top) */
  deleted: number[];
  /** untracked file: everything is new */
  untracked: boolean;
}

export interface SymbolHit {
  name: string;
  /** class | interface | enum | record | method | function | const | bean | property | key | ... */
  kind: string;
  path: string;
  line: number;
  /** the source line (trimmed, <= 200 chars) */
  text: string;
}

export interface SymbolResult {
  symbols: SymbolHit[];
  truncated: boolean;
  /** files in the index */
  indexed: number;
  /** the first scan of the project still runs (B12): an empty answer is not "no such symbol" */
  building?: boolean;
}

export interface WriteResult {
  sha: string;
  total_lines: number;
  /** the change token of what was written (mtime_ns:size:inode), as /api/fs/stat reports it; '' when unknown */
  version?: string;
}

/** POST /api/fs/stat: the change token of each folder / file, null when it is gone or not the GUI's to see */
export interface FsStat {
  dirs: Record<string, string | null>;
  files: Record<string, string | null>;
}

/** one turn of a session: snapshot trees when the prompt was submitted / when Claude stopped */
export interface TurnSnap {
  n: number;
  prompt: string;
  started: number;
  ended: number | null;
  /** git tree id of the working tree at UserPromptSubmit */
  from: string | null;
  /** tree id at Stop; null while running or when the snapshot failed (see ended/unavailable) */
  to: string | null;
  summary?: ReviewSummary;
  reverted?: boolean;
  unavailable?: string;
  /** turn snapshots that could not be taken while this turn was open (it may span several prompts) */
  failed?: number;
}

export interface ReviewSummary {
  files: number;
  add: number;
  del: number;
  turns: number;
  tests?: { status: 'passed' | 'failed'; turn: number };
}

export interface TurnRevert {
  id: string;
  n: number;
  at: number;
  paths: string[];
  undone: boolean;
  status: string;
}

export interface RevertPreview {
  n: number;
  undo: string;
  current: string;
  files: { path: string; removed: boolean; added_in?: number }[];
}

export interface TurnList {
  turns: TurnSnap[];
  note?: string;
  reverts?: TurnRevert[];
}

export interface TurnFile {
  path: string;
  /** A | M | D | R */
  status: string;
  orig?: string;
  /** matches the isolation policy (like GitFile.sensitive) */
  sensitive: boolean;
}

/** GET /api/sessions/<id>/turns/file: the turns that changed one file */
export interface FileTurns {
  /** newest first; `to` null = the open turn (diffed against now); add/del null for a binary file */
  turns: { index: number; n: number; prompt: string; from: string; to: string | null; at: number; add: number | null; del: number | null }[];
  /** the path relative to the repository: `diff=` of /api/sessions/<id>/turn */
  diff_path: string;
}

export interface TurnFiles {
  from: string;
  to: string;
  files: TurnFile[];
}

export interface BlobVersion { oid: string | null; mode: string | null }
export interface ReviewFile extends TurnFile, FileVersions {
  live_status?: string;
  before?: BlobVersion;
  after?: BlobVersion;
  orig_after?: BlobVersion;
  add?: number | null;
  del?: number | null;
  work_sha?: string | null;
  work_mode?: string | null;
  committable?: boolean;
  /** no content in the review (outside the session's project or repository, unreadable); `sensitive` is
   * only the "hidden from Claude" mark - the human reviews those files, they never go to a session */
  withheld?: boolean;
}
export interface ReviewFiles extends TurnFiles {
  target?: CommitTarget;
  root?: string;
  id: string;
  scope: 'session' | 'head' | 'turn' | 'branch' | 'index' | 'unstaged';
  head: string;
  project: string;
  files: ReviewFile[];
  turns: TurnSnap[];
  note: string;
  /** a live comparison served while its fresh snapshot is still being taken: ask again shortly */
  pending?: boolean;
}
export interface ReviewedCommit {
  review: string;
  head: string;
  versions: Record<string, BlobVersion>;
}
export interface ReviewCheck { head_changed: boolean; changed: string[] }
export interface ReviewAction { id: string; key: number; label: string; kind: 'read' | 'edit'; prompt: string }
export interface ReviewTarget {
  path: string; from: number; to: number; old: boolean; code: string; sha: string | null;
}
export interface ReviewItem extends ReviewTarget {
  id: string; actions: ReviewAction[]; text: string; state: 'open' | 'sent' | 'resolved';
  needsReview?: boolean;
}

export interface Commit {
  hash: string;
  short: string;
  author: string;
  /** ISO 8601 */
  date: string;
  subject: string;
  refs?: string;
}

/** W4: GET /api/git/branches - local + remote branches and the worktrees of the project's repository */
export interface GitBranch {
  name: string;
  upstream?: string;
  ahead?: number;
  behind?: number;
  /** the upstream was deleted on the remote */
  gone?: boolean;
  head: string;
  subject: string;
  /** ISO 8601 */
  date: string;
  /** the path of a worktree that has it checked out ('' = none) */
  worktree?: string;
}

export interface GitWorktree {
  path: string;
  head: string;
  branch: string;
  main: boolean;
  locked: boolean;
  prunable: boolean;
  /** the Piper project key (`<base>@<name>`), '' when Piper cannot open it */
  key: string;
  /** live sessions in it */
  sessions: string[];
}

export interface GitBranches {
  current: string;
  detached: boolean;
  local: GitBranch[];
  remote: GitBranch[];
  worktrees: GitWorktree[];
  project: string;
  /** the main checkout's project key */
  base: string;
  root: string;
}

/** W5: one row of `git log --graph`; a row without hash is a lane-only line */
export interface GitRow {
  graph: string;
  hash?: string;
  short?: string;
  author?: string;
  date?: string;
  subject?: string;
  refs?: string;
  parents?: string[];
}

export interface GitCommitFile {
  path: string;
  old_path?: string;
  /** M A D R C T */
  status: string;
  add: number;
  del: number;
  binary: boolean;
  /** hidden from Claude: shown to the human, marked */
  withheld: boolean;
}

export interface GitCommitDetail {
  hash: string;
  short: string;
  parents: string[];
  author: string;
  email: string;
  date: string;
  committer: string;
  committed: string;
  refs: string;
  message: string;
  files: GitCommitFile[];
  truncated: boolean;
}

/** GET /api/sessions/<id>/git?push: what a push would send (the Push dialog) */
export interface GitPushCommit {
  hash: string;
  short: string;
  author: string;
  date: string;
  subject: string;
  merge: boolean;
}

export interface GitPushCheck {
  /** block = Push disabled */
  level: 'block' | 'warn' | 'info';
  text: string;
  code?: 'behind' | 'operation';
}

export interface GitPullResult {
  output: string;
  branch?: string;
  needs_merge?: boolean;
  ahead?: number;
  behind?: number;
  state?: string;
  conflicts?: string[];
}

export interface GitPushPreview {
  /** Opaque binding of the displayed commits and destination. */
  snapshot: string;
  branch: string;
  remote: string;
  /** the remote branch the push goes to */
  target: string;
  upstream: string;
  /** the remote branch does not exist yet */
  new: boolean;
  command: string;
  /** the commit the files are compared with ("" = the push starts at a root commit) */
  base: string;
  behind: number;
  state?: string;
  conflicts?: string[];
  commits: GitPushCommit[];
  more: boolean;
  files: GitCommitFile[];
  truncated: boolean;
  checks: GitPushCheck[];
}

export interface BlameLine {
  line: number;
  /** short hash; "" for not committed yet */
  commit: string;
  author: string;
  /** epoch s */
  time: number;
  summary: string;
  text: string;
}

export interface Pipeline {
  id: number;
  status: string;
  ref: string;
  sha: string;
  web_url: string;
  updated_at: string;
}

export interface MergeRequest {
  iid: number;
  title: string;
  state: string;
  web_url: string;
  source_branch: string;
  target_branch: string;
}

export interface CiState {
  project: string;
  branch: string;
  pipeline: Pipeline | null;
  mr: MergeRequest | null;
  /** W23: the project's GitHub repo ("owner/repo") - pipeline = Actions run, mr = the open PR */
  github?: string;
  note?: string;
}

export interface MrDraft {
  project: string;
  source: string;
  target: string;
  title: string;
  description: string;
}

/** the verbs the panel may post (stackview.py VERBS); anything else stays in the provider's own dashboard */
export type StackVerb = 'start' | 'stop' | 'restart' | 'down' | 'up' | 'build' | 'rebuild';

export interface RunningStack {
  root: string; name: string; parent: string; running: number; total: number; can_stop: boolean;
}
export interface RunningStacks { supported: boolean; stacks: RunningStack[] }
export interface StackStopResult { root: string; job?: StackJob | null; error?: string }

export interface StackService {
  name: string;
  state: string;
  health?: string;
  /** e.g. "3 min" (plain status) or "4h" (the provider's card) */
  age?: string;
  ports?: string[];
  /** the provider's card only: what it offers for this service (none for a DinD one) */
  verbs?: StackVerb[];
  links?: string[];
  /** builder, minio-seed, *-restore: not counted, its exit is no failure */
  oneShot?: boolean;
  /** "sandbox" etc. when the service runs in a sandbox's DinD, not on the host daemon */
  location?: string;
  /** an exited container's non-zero exit code (137 = killed): it ended, nobody may have stopped it */
  exitCode?: number;
}

/** a job of the stack (stackview.py job_view) */
export interface StackJob {
  id: string;
  verb: string;
  /** running | done | failed | canceled */
  state: string;
  stage: string;
  rc: number | null;
  error: string;
  /** epoch seconds */
  started: number;
  /** the services the job acts on (empty: the whole stack) */
  services?: string[];
}

export interface StackStatus {
  /** the stack's name, null when the project has no dev stack */
  stack: string | null;
  services: StackService[];
  dashboard?: string;
  error?: string;
  /** the provider's card (absent when it has none): long-running services up / expected */
  running?: number;
  total?: number;
  primary?: { verb: StackVerb; label: string } | null;
  /** the whole-stack verbs besides the primary one */
  verbs?: StackVerb[];
  domainBase?: string;
  clock?: { kind: string; value: string };
  sandbox?: boolean;
  /** the stack's running jobs and those that ended in the last two minutes, running first */
  jobs?: StackJob[];
  /** a linked worktree: whose stack this is - the main checkout's (default) or its own;
   * "own" with stack null = not set up yet ("Set up and start"; its setup job in `jobs`) */
  worktree?: { mode: 'main' | 'own'; main: string };
}

export interface StackJobLog {
  job: StackJob;
  offset: number;
  chunk: string;
  state: string;
}

export interface Diagnostic {
  /** mvn | javac | tsc | eslint | gradle | python | junit | ... */
  tool: string;
  severity: 'error' | 'warning';
  /** project-relative when inside the project, else as printed */
  path: string;
  line: number;
  col: number | null;
  message: string;
}

export interface Diagnostics {
  /** timestamp of the tool result the items come from */
  at: string | null;
  /** the command that produced them (first line) */
  source: string;
  items: Diagnostic[];
  note?: string;
}

export interface IdeaProblem {
  line: number;
  col: number | null;
  severity: string;
  message: string;
}

export interface IdeaProblems {
  available: boolean;
  problems: IdeaProblem[];
  note?: string;
}

export interface UsageRow {
  input: number;
  output: number;
  cache_read: number;
  cache_write: number;
}

export interface UsageReport {
  days: (UsageRow & { day: string })[];
  projects: (UsageRow & { project: string; sessions: number })[];
  total: UsageRow;
}

export interface ThemeSet {
  auto: { light: string; dark: string };
  themes: Record<string, { scheme: 'light' | 'dark'; tokens: Record<string, string> }>;
}

declare global {
  interface Window {
    __piperNative?: { platform: string; fileSupport?: boolean; pickDirectory?(initial?: string): Promise<string | null>; file(action: 'reveal' | 'open', path: string): Promise<void>;
      prepareDrag?(path: string): Promise<string>; drag(token: string): void; pathFor?(file: File): string; workspace(action: 'open' | 'bring' | 'close' | 'state' | 'claim', slot: number): Promise<number[]>;
      workspaces?(callback: (slots: number[]) => void): () => void };
    __piperRestart?: { visible(value: boolean): void; listen?(callback: (text: string) => void): () => void;
      start?(): Promise<void>; log?(): Promise<void> };
    __PIPER__?: { origins?: string[]; version: number; guiBuild?: string; port: number; themes: ThemeSet; theme?: string; fontSizes?: { ui_font_size?: string; editor_font_size?: string }; dashboardUrl: string };
  }
}

// ---- Files: noise, hidden marks, policy state - merged into the interfaces above
export interface DirEntry {
  /** tooling noise (projectfs.NOISE, the one list): folded in the tree, left out of ⌘P / search unless all=1 */
  noise?: boolean;
}

export interface DirListing {
  /** S2: the isolation policy could not be read - every entry reads as hidden (fail closed); the GUI shows one banner */
  policy_unreadable?: boolean;
  /** why it cannot be read */
  policy_error?: string;
}

/** /api/fs/files: paths; `hidden` = the ones hidden from Claude (K10); all=1 includes the noise folders (K1) */
export interface FileIndex {
  files: string[];
  truncated: boolean;
  hidden?: string[];
  policy_unreadable?: boolean;
}

/** a search hit of /api/fs/grep with its hidden flag (K10) */
export interface GrepHit { path: string; line: number; text: string; hidden?: boolean }

/** GET /api/git/status?project= (K2): a project's git state without a session; `root` = the repository
 *  root when the project is a subdirectory (paths are repository-relative then) */
export interface ProjectGitStatus { root?: string; branch: string; files: GitFile[] }

// ---- Lead (module `lead`): one lead per project recommends the next step of the work put under it
export interface LeadAdvice {
  id: string;
  /** the one moment it judged: `turn:…`, `ask:…` or `gate:<line>:<opening of the gate>` */
  key: string;
  what: 'turn' | 'question' | 'gate';
  kind: 'session' | 'line';
  ref: string;
  title: string;
  gate?: string | null;
  session?: string | null;
  verdict: string;
  text: string;
  reason: string;
  at: number;
  /** acted: Piper carried it out under a power of the project, nobody judged it */
  outcome?: 'same' | 'different' | 'stale' | 'open' | 'acted' | null;
  decision?: string | null;
  decided?: number | null;
  /** why Piper did not carry it out although a power covers it */
  left?: string | null;
  /** the gate in words */
  gate_label?: string;
  /** how the followed "go on" turned out; null = not known yet */
  proved?: 'held' | 'back' | null;
  /** the merge request as the lead words it, at the gate of the push or of the merge request */
  mr?: { title?: string; description?: string; target?: string } | null;
}
export interface LeadTask {
  kind: 'session' | 'line';
  id: string;
  title: string;
  state: string;
  session: string;
  since: number;
  compactions: number | null;
  /** every session of the task: they are shown under it, not in Running */
  sessions: string[];
  at?: string;
  step?: string;
  issue?: number | null;
  fix?: number;
  project?: string;
  /** a line's sessions: what each did for it */
  labels?: Record<string, string>;
}
export interface LeadCheck { text: string; state: 'reported' | 'failed' | 'open'; evidence: string }
export interface LeadChat { id: string; /** the session outside a line that your question is about */ session?: string | null; /** ask: your words with the answer; note: the lead spoke first */ kind?: 'ask' | 'note' | null; /** it waits for your word */ needs?: boolean | null; /** the words it prepared for the line's session */ send?: string | null; sent?: number | null; /** the session it went to, and when that was done with it */ to?: string | null; back?: number | null; text: string; at: number; state: 'new' | 'told' | 'checking' | 'done' | 'failed'; /** the session that finds it out: the line's kind, or Direct by your click */ helper?: string | null; by?: 'line' | 'direct' | null; /** the answer of the lead that this check verifies */ about?: string | null; /** what the lead said at once when it handed the question over */ said?: string | null; told?: number | null; answer?: string | null; answered?: number | null; checks?: LeadCheck[] | null; /** the power under which Piper did this without your click */ act?: string | null; /** newer words took the place of these, nobody sent them */ old?: boolean | null }
/** one thing of today that Piper did for the lead without your click, or (left) did not and why */
export interface LeadAct { at: number; line: string; title: string; did: string; wrote: string; left: string }
export interface LeadScore { same: number; different: number; judged: number; asked: number; stale: number; /** carried out under a power */ acted?: number; /** followed "go on" after which the line came to its end, or its work came back */ held?: number; back?: number }
export interface LeadProject {
  project: string;
  session: string;
  state: string;
  /** its own session needs you: a permission, or Claude's trust question at the first start */
  asks?: boolean;
  /** changes with every change of the conversation, so that a poll of the state notices one */
  talked?: string;
  /** how many of its messages wait for your word */
  needs?: number;
  paused: boolean;
  /** why it rests although something waits for it ('' = it does not) */
  hold: string;
  tasks: LeadTask[];
  advice: LeadAdvice[];
  /** what Piper may carry out for this lead without your click (lead.ts POWERS); all off until you switch them on */
  powers?: string[];
  /** GET /api/lead only */
  history?: LeadAdvice[];
  acts?: LeadAct[];
  score?: LeadScore;
  wakes?: number;
  wakes_max?: number;
  /** the whole conversation, of every line and about the project (line '') */
  talk?: (LeadChat & { line: string; title: string })[];
}
export interface LeadSummary { projects: LeadProject[]; /** what a lead proposes: each is announced once */ asks?: LineAsk[] }
export type LeadList = LeadSummary;

// ---- Tracks (module `tracks`): the questions the sessions have for the human (tracks.py, trackview.py)
export interface TracksSummary { open: number; blocking: number; v: string;
  /** the left-out projects; null = the list is damaged and Tracks is off everywhere */
  skip: string[] | null;
  /** the sessions the user keeps out */
  off: string[] }

/** a piece of work of a session */
export interface Track { id: string; title: string; parent: string; /** '' = the agent named none */ branch: string; state: 'open' | 'closed'; session: string; opened: string }

/** a question; withdrawn ones are not sent */
export interface TrackPoint {
  id: string;
  title: string;
  context: string;
  kind: 'decision' | 'action' | 'review';
  track: string;
  session: string;
  by: 'agent' | 'host' | 'scribe';
  options: { id: string; text: string }[];
  recommend: string;
  blocking: boolean;
  meanwhile: string;
  state: 'open' | 'answered' | 'delivered' | 'resolved' | 'withdrawn';
  opened: string;
  changed: string;
  answers: { text: string; option: string; at: string }[];
}

export interface TrackExplanation {
  state: 'ready' | 'running' | 'failed';
  text: string;
  focus: string;
  files: string[];
  conversation: boolean;
  at: string;
  error: string;
}
/** a branch or a worktree as git says it; null = not known */
export interface TrackTree {
  /** the branch exists on this computer; also a worktree on no branch */
  found: boolean;
  /** the folder of its worktree; '' = none, or the project's main checkout (`main`) */
  worktree: string;
  main: boolean;
  /** the live sessions there */
  sessions: string[];
  /** changed files that are not committed */
  dirty: number | null;
  /** commits no remote branch has */
  only_here: number | null;
  gone: boolean;
}
/** the branch of a track, with what the forge says */
export interface TrackBranch extends TrackTree {
  pr: { iid: number; title: string; state: 'opened' | 'merged' | 'closed' | 'locked'; web_url: string; forge: 'gitlab' | 'github' } | null;
  ci: { status: string; web_url: string; sha: string } | null;
}
export interface TrackRun {
  session: string;
  track: string;
  kind: 'agent' | 'command' | 'monitor';
  label: string;
  model: string;
  since: number;
  usual: [number, number] | null;
}
/** GET /api/tracks/work */
export interface TracksWork {
  repo: string;
  branches: Record<string, TrackBranch>;
  /** worktrees and recent unmerged branches no open track has */
  loose: (TrackTree & { branch: string })[];
  /** branches and worktrees over the limit, not looked at */
  more: number;
  running: TrackRun[];
  running_more: number;
  error: string;
  forge_error: string;
}
export type TracksSearchLimit = 'limit' | 'plan';

export interface TracksList {
  repos: { id: string; project: string; open: number; blocking: number }[];
  repo: string;
  tracks: Track[];
  points: TrackPoint[];
  over: TrackPoint[];
  over_total: number;
  explained: Record<string, TrackExplanation>;
  damaged: number;
  /** repositories whose log cannot be read */
  unreadable: number;
  settings_error: boolean;
  scribe: { day: string; on: boolean; calls: number; daily: number; error: string; at: number; unread: number; newest: number;
    until: number | null; lifted: Partial<Record<TracksSearchLimit, number>> };
}

// ---- Lines (module `lines`): one task from an issue to a merge request, in fixed steps with gates
export interface LinesSummary { projects: string[]; open: number; waiting: number; shadow: boolean; /** the open lines, each one row of the session queue */ items?: LeadTask[]; /** open gates, stalled steps, the lead's questions: each is announced once */ asks?: LineAsk[] }
export interface LineAsk { key: string; /** '' = not about a line */ line: string; project: string; title: string; what: string; kind: 'line' | 'lead'; session: string }

/** a node of the line's straight path, for the strip in its session's header */
export interface LineStripStep { node: string; kind: string; label: string; state: 'done' | 'skipped' | 'failed' | 'now' | 'todo'; extra?: boolean }

export type LineStatus = 'shadow' | 'active' | 'gate' | 'queued' | 'stalled' | 'paused' | 'stopped' | 'done';

/** one row of a line's rail: what happened, top to bottom, then what is left of the path */
export interface LineRailRow {
  node: string;
  /** part: where a continued line's next part begins */
  kind: 'agent' | 'fixed' | 'gate' | 'end' | 'part';
  label: string;
  state: 'done' | 'bad' | 'skipped' | 'now' | 'todo';
  /** who decided at the gate when it was not a click there: 'lead' (a power of the project), 'agreed' (you, already at the push) */
  by?: string;
  secs?: number;
  agent?: string;
  how?: string;
  /** what the step's CLI got as --model ("" or absent: its own default) and what the step used */
  model?: string;
  tokens?: { input: number; output: number; cache_read: number; cache_write: number; models?: string[] };
  session?: string | null;
  exit?: number;
  status?: string;
  findings?: number;
  skipped?: string;
  host_verified?: boolean;
  /** a gate: its id, why it was passed without asking, what you decided */
  id?: string;
  why?: string;
  decision?: string;
  since?: number | null;
  /** the running row of a line that does not run: queued | stalled | paused | you (its session asks) */
  waits?: string;
  loop?: 'fix' | 'ci';
  round?: number;
}

export interface LineGate {
  id: string;
  gate: string;
  ctx: Record<string, unknown>;
  opened: number;
  /** null: the host is still reading the facts - Continue waits for them */
  evidence?: { boxes: import('./evidence.js').Evidence[]; text: string; summary: string; collected: number;
    /** the push: the commit that goes out, and what may be agreed to together with it (absent: a gate opened by an older version) */
    push?: { head: string } | null; then?: LineThen | null } | null;
  /** it was agreed to at the push and the host still looks whether that holds: nothing is asked yet */
  passing?: boolean;
  /** when the host last saw that the agreed commit's pipeline runs once more */
  polled?: number;
  /** the line may be done here without the rest of its path (nothing changed, or not into the test branch) */
  can_finish?: boolean;
}

/** beyond the push: the merge request (null: the line has one) and the merge into the test branch (null: the project has none).
 *  refused: why it cannot be agreed to; ci: the repository starts a pipeline for a push */
export interface LineThen {
  ci: boolean;
  mr: { draft: { title?: string; target?: string; description?: string }; refused: string } | null;
  deploy: { to: string; refused: string; new: number } | null;
}

/** what came to a finished line's branch after the line's last push (GET /api/lines/<id>/after); {} = nothing */
export interface LineAfter {
  /** false: the branch was rewritten or git did not answer */
  known?: boolean;
  commits?: number;
  /** there are more than were counted */
  more?: boolean;
  at?: number;
  subjects?: string[];
  files?: string[];
  file_count?: number;
  dirty?: string[];
  dirty_count?: number;
  unpushed?: number;
  /** null: the line has no test branch, or this computer never saw it */
  in_test?: boolean | null;
  can?: boolean;
  /** why it cannot be reviewed now */
  why?: string;
}

export interface LineRun {
  /** what you agreed to at the push and what still stands */
  agreed?: { head: string; mr?: object | null; deploy?: string } | null;
  /** what the line works with; `own`: the keys chosen for this line, the rest is the project's */
  setup?: { agent: string; review_agent: string; runtime: 'hole' | 'direct'; opts: (keyof StartOpts)[]; target: string; deploy: string; own: string[] };
  id: string;
  project: string;
  title: string;
  status: LineStatus;
  /** what a paused line was before; `takeover`: you took it over */
  paused_from?: string | null;
  /** the step it stands at may be left out, or start anew, also while its agent works */
  can_skip?: boolean;
  can_again?: boolean;
  at: string;
  created: number;
  updated: number;
  rounds: { fix: number; ci: number };
  loop: string;
  timeline: { ts: number; kind: string; text: string; gate?: string }[];
  sessions: { writer?: string; all?: string[] };
  branch: string;
  worktree: string;
  wait?: string;
  stalled?: string;
  mr?: { iid?: number; web_url?: string; title?: string; state?: string } | null;
  mr_draft?: { title?: string; target?: string; source?: string; description?: string } | null;
  source: { kind?: string; issue?: { key?: string; gl: string; iid: number; type: string; web_url: string; title?: string } };
  step: { node: string; kind: string; label: string };
  /** the running step; blocked: its session waits for the human, ask: with what (absent: before its start, held: with what then) */
  current?: { session?: string | null; blocked?: boolean; ask?: string; held?: string } | null;
  /** the project's test branch, when it has one; what of the line is in it, current: nothing was pushed since */
  deploy_to?: string;
  deployed?: { to: string; at: number; sha: string; mr?: { iid?: number; web_url?: string } | null; current?: boolean };
  gate: LineGate | null;
  waiting: string;
  rail: LineRailRow[];
  proposals?: LineProposal[];
  /** the lead's last summary of the line, written at the opening `gate` of a gate */
  lead_note?: { text: string; at: number; gate: string; end?: number | null; checks?: LeadCheck[] } | null;
  /** how a person tries the change by hand, step by step, as the agent that made it wrote it */
  howto?: string | null;
  /** the newest such steps the lead wrote */
  lead_howto?: { text: string; at: number } | null;
  /** when the finished line's last part was over */
  ended?: number;
  /** what you said after trying the finished part by hand */
  tried?: { at: number; text: string } | null;
  /** the lead's draft of the comment for the issue; you send it */
  message?: Pick<LeadChat, 'id' | 'at' | 'state' | 'answer' | 'answered'> | null;
  /** when a comment went from Piper to the issue after the end of this part (0 = none did) */
  commented?: number;
  gates?: LineGate[];
  /** what you asked the lead about the line, oldest first */
  lead_chat?: LeadChat[];
  /** what came out of the line's current part (lines.facts) */
  facts?: {
    branch: string; test_url: string;
    issue?: { iid: number; web_url: string };
    merge_request?: { iid: number; web_url?: string; title?: string };
    build?: { ok: boolean; exit?: number | null; by: 'host' | 'agent'; skipped?: string };
    pipeline?: { ok: boolean; status: string; skipped: string };
    test?: { branch: string; at?: number; current: boolean };
  };
  /** when the human closed the finished line: out of the list, its record stays */
  closed?: number | null;
  /** which part runs, or ran last: 1, one more each time the line was continued; the earlier ones */
  part?: number;
  history?: { part: number; status: string; branch: string; mr?: { iid?: number; web_url?: string; state?: string } | null; ended?: number; next?: number; deployed?: { to: string; at: number } | null }[];
}

/** what happened on the forge to a line that already pushed; it changes nothing until decided */
export interface LineProposal {
  id: string;
  kind: string;
  title: string;
  text: string;
  url?: string;
  opened: number;
  /** the line can take it now (it waits where the proposal fits) */
  can?: boolean;
  decided?: number;
  decision?: string;
}

export interface LineProject {
  key: string;
  /** a test command the project's files point at, while none is set */
  verify_hint?: string;
  level: string;
  shadow: boolean;
  disabled_gates: string[];
  hold: boolean;
  agent: string;
  review_agent: string;
  runtime: string;
  /** what its Hole sessions start with */
  opts?: (keyof StartOpts)[];
  verify: string;
  target?: string;
  deploy?: string;
  /** where the test branch runs: a link for you and the lead */
  test_url?: string;
  model_intake?: string;
  model_write?: string;
  model_review?: string;
  shadow_effective: boolean;
}

/** the project conductor's proposal to start a line from an issue (lineconductor.py) */
export interface LineConductorProposal {
  id: string;
  project: string;
  key: string;
  iid: number;
  title: string;
  web_url?: string;
  why: string[];
  shadow?: boolean;
  opened: number;
}

export interface LinesList {
  lines: LineRun[];
  conductor?: LineConductorProposal[];
  projects: LineProject[];
  shadow: boolean;
  gates: Record<string, string>;
  mandatory: string[];
  skippable: string[];
  levels: string[];
}
