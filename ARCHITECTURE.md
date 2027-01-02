# Architecture

## Design

Piper has a local Python daemon (`piper/piperd.py`), a separately running PTY host
(`piper/ptyhost.py`), a TypeScript web client (`piper/web/src`, compiled to the committed
`piper/web/dist`) and per-session agent processes. A Hole session runs in its own container sandbox;
a Direct session runs on this machine with the agent's native permissions and sandbox. Generated
instructions follow the session's runtime; container-only permissions never apply to Direct sessions.
The backend uses only the Python standard library; running Piper does not need Node.js.

The PTY host owns live terminals independently of daemon and browser lifetimes: piperd can be
restarted (`task piper:restart`) while sessions keep running. Stopping ptyhost ends every session.
The PTY host assigns an input epoch per process and owns the input hold across connections.
The daemon forwards write receipts. A receipt confirms that the PTY accepted the bytes.
Command completion needs separate evidence. The browser records uncertainty before delivery
and never resends unconfirmed input automatically. Automatic submissions require the PTY
process identity and the input version to match at each write. Clearing a hold requires
the same run, input version and pending message that the user reviewed.
The PTY host reports the last two Enter boundaries without recording the input.
When a delayed hook cannot identify one submission, automatic typing waits for
the user's decision.

The session manager associates mailbox workers and pending decisions with a specific run.
A decision authorizes the frozen request. Its executor still has to check the run and resource
version after waits. A local provider verifies that the remote daemon still owns the
specific in-flight call and run through the authenticated environment connection.
A new run receives a fresh local approval context. The manager checks the deadline
under its decision lock. The client also binds a group send to the reviewed
recipients and their runs across asynchronous deliveries.

Native Git staging and commits isolate the index and new objects from the shared checkout.
Git approvals render only the selected changes and identify hidden content by object ID.
Commits publish through Git's prepared ref transaction while holding the real index lock.
A pull keeps fetch metadata private until it selects the integration commit. Push runs
with a snapshot of the approved refs and transport settings. It reconciles local tracking
updates against the expected versions.
For a versioned file replacement, the filesystem layer exchanges entries atomically.
Before discarding a displaced file, it checks for open writers and verifies its
identity and contents. The same check applies to a reversal and to Undo of a creation.
A conflict restores the other version or identifies a retained file for recovery.
A reader can see the new entry before a reversal.

Hidden files keep their mounted inode. In-place updates pin the reviewed inode and
content in a private redo journal. On Linux the writer takes a write lease and
temporarily removes write permissions because the kernel can revoke a lease.
A single-use process receives only the pinned file descriptor for truncation.
It directs lease breaks to itself before checking the lease again. A break
can then stop the truncate even if the process was suspended after the check.
Without an acknowledgement the caller keeps the journal for inspection.
The journal records the original mode, group, ACL fingerprints and the protected
file's size and change time. After a crash, an unconfirmed truncation with the
restriction still present requires manual recovery. A later empty save can have
the same timestamps as a truncation. A lost lease blocks automatic replay.
On macOS the writer temporarily denies new writes and appends through the file's
extended ACL and checks for existing holders with libproc. The journal records
permission fingerprints and a unique marker before the guard is installed.
Recovery can remove only the matching pair of denials from the pinned inode.
Both paths recheck identity and bytes with the guard in place and refuse a save
when the guard cannot be established. Holder checks on macOS are snapshots.
A process that can override permissions can defeat the guard. A vnode event or
a lost lease can flag interference after truncation, when only the original
and proposed versions remain. In-place writes remain non-atomic.
Recovery preserves ambiguous prefixes under PIPER_HOME/recovered
before resuming and sets detected conflicts aside for inspection.

Runtime state lives in `PIPER_HOME` (default `~/.piper`). The checkout is self-contained:
runtime paths resolve within it or through explicit user configuration.

The session manager derives activity from lifecycle hooks and explicit question tools. A bounded
native-conversation index can reconcile a missing completion hook for the same process and turn;
completion alone never confirms terminal readiness or authorizes automatic input. State decisions
are recorded in the existing audit journal without conversation text or tool arguments.

Remote delegation (`piper/delegation.py`) links a project parent to one server session.
The parent controller owns the approval, frozen files and verified server identity. The SSH
peer calls a dedicated loopback endpoint. The receiving controller verifies the repository and
commit, prepares a linked worktree, and keeps the start and terminal delivery receipts outside
the sandbox. Stop can record a canceled request before start arrives. The same
controller guards local worktree changes and session registration against that
cancellation. The parent checks the returned target and output scope before
unpacking a result received over the same SSH path.

Environment files for a server session (`piper/hostenv.py`, opt-in per server) belong to the request that
starts it. The user's computer reads them and announces them; the SSH peer verifies its identity and the
service's `host_env` capability, only then receives them on the same connection and puts them into the one
loopback call. The
receiving controller takes them off the body, validates them again and binds them to the session on the
request's thread, before the start thread runs. They live on the session object for that start only and are
never a persisted field. A start with such values expands `$NAME` through a per-thread environment, so
preflight sees what Hole will see and concurrent starts stay apart.

## Extension seam

Organization-specific behavior is loaded from extensions (`PIPER_EXTENSIONS`, a list of
directories with an `extension.py`; see `piper/extensions.py`). Hooks cover feature modules,
presets and integrations, defaults, settings fields, doctor rows, the dev stack provider,
protected and forbidden paths, allowed and reserved environment names, base rules, session
lifecycle, extra project and infrastructure roots, trusted git config and database links.
Without an extension Piper runs as is. Client features whose backend module is not registered are off.

Project builds (`projectbuild.py`) use an approved snapshot and a disposable local Docker volume.
Dependency fetching and build execution have separate containers. The build container has only
its own loopback. A registry extension identifies which declared registry URLs it serves and
can supply scoped authentication to the approved dependency fetch over stdin. Fetch receives
only vetted package-manager settings alongside the lockfile. The daemon keeps the approval,
snapshot and output separate from the agent's terminal.

The optional stack overview consumes a provider inventory of running roots and parent links. The core
validates and deduplicates that snapshot, dispatches explicit Stop requests and exposes bounded job
status; discovering containers and implementing their lifecycle remain the provider's responsibility.

Human-selected paths outside projects become external Files roots under the key `external:<absolute path>`.
Only the GUI file routes (`workbench.ext_*`) and `POST /api/fs/transfer` resolve that key, behind the full
GUI token. It is never a project for `projects.find` or `gui_project`, git, sessions or agent tools; it does not
register a project, share files with a session or widen agent filesystem grants. Every path, and every entry of
a folder operation, passes the same protection as `fs_target`: Piper's state, agent homes, extension
`protected` and `forbidden` hooks and `.git`, checked by name, realpath and identity with no-follow I/O.
A registered project reached through an external root can be read but not changed there. The transfer route
copies or moves files and folders between any two Files roots of one host: it checks everything first, writes
with O_EXCL, verifies by sha256 and never overwrites; replace and move go through Piper's trash, and a
failure is rolled back.

The Notes folder (module `notes`, `notes.py`) is one such human-chosen external root, never a project. The GUI
reads and writes it through `/api/notes*` and the external Files routes. Agents reach it only through the MCP
tools `notes_list`, `notes_read`, `notes_append` and `notes_write`, which piperd serves after a per-session card
(`notes_access`). Allow applies to the resolved folder until the session ends, access is revoked or the folder
changes. Each tool checks the approved root again before file access. The folder is never mounted into a sandbox
or added to an agent's filesystem grants, and no tool deletes.

Host shells (module `host`, `hostterm.py`) are the human's own login shells on the host, opened only through the
full GUI token. The opt-in module `host_run` (`hostrun.py`) is the one way an agent reaches them: the MCP tool
`host_run` proposes a single command line, piperd shows it on a forced card (no Security switch, session, hour or
late grant applies) and only after Allow types it into that session's host shell, which the GUI shows beside the
session. A command that a Piper tool covers (git, database clients, HTTP clients, GitLab/GitHub CLIs, compose,
file readers) is refused until the session called that tool. The shell sees only `__piper_run 'CMD'`: a function
sourced once from piperd's home prints the per-run OSC 133 markers that give the output's start and the exit code;
the output is read from ptyhost's memory, returned as a scrubbed tail unless the human keeps it, and never stored.
The daemon reserves a host shell on disk before asking the PTY host to start it.
An unresolved start or close stays private and counts against the shell limit.
Reconciliation matches the request and process before cleanup. A signal reply
alone never releases a reservation.

Lines (module `lines`, `lines.py`, off by default and in no preset) take one task from an issue to a merge request
as a state machine of `agent`, `fixed` and gate steps. The automaton is pure; the Manager mixin persists one file per
line under `$PIPER_HOME/lines/runs/`, audits what happens to it and copies its timeline into the Feed while that runs.
Configuration lives in `$PIPER_HOME/lines/config.json`, outside every project and sandbox, written only through the
full GUI token: the module switch and every Lines setting are in `settings.AGENT_DENY`, and per-project levels and
gates have their own route rather than a settings field. Gates G1, G5, G7 and G8 are not configurable. With the module
off, or on without an enrolled project, no thread, file or `/api/state` field of Lines exists; off, its routes are 404.

What a line works with (agents, runtime, Hole options, target) is the project's setting overlaid by the line's own
`setup` (`lines.run_settings`), which only the GUI route writes; levels and gates are never part of it.

The runner (`linerun.py`, a second Manager mixin) is the only writer of a line's record. Its thread `piper-lines`
exists only while a line is queued, active or at a gate. An agent step is an ordinary session (`origin` `line`) in
the line's own worktree `<project>@line-<id>`; what the step produced is read from the handoff directory
`.piper-line/` and from the repository, never taken from the agent's word, and what a step did outside its scope
(a push, a forge write, a prompt typed by hand) is read from the audit log and opens a gate. Fixed steps call the
same host code a human's click does: the push is bound to what G5 showed, the merge request is created after G7.
G7 and G8 stay on the path also when the human agreed to them at G5 (`values.then`, stored as `run["agreed"]` with the commit
and the targets the card showed): a gate that stands exactly on that passes as `by: "agreed"`, anything else asks and drops the
whole agreement (`lines.agreed_why`). The commit's pipeline is read anew there (`_line_ci_now`; one that runs again is waited
for, up to `CI_MAX_S`), and a line that leaves the agreed way (G5, G6, by hand) opens that gate as `held`: never passed by a level,
never answered by the lead. Only the human's answer at G5 writes it; levels, settings and the lead cannot.
A line started from an inbox item takes the issue as the host read it and binds its sessions to it. Extensions
reach a line only through `LINE_TEMPLATES`, `LINE_VERIFY`, `LINE_MR_TARGET` and `LINE_EVIDENCE`.
The build step runs, in this order: an extension's `LINE_VERIFY`; the project's own command run by piperd itself
(`linerun.run_command`: the user's login shell in the line's worktree, an environment without Piper's and the forge's
secrets, its own process group, a time limit) when every session of the line ran without a sandbox (the sessions' own
records, never the settings as they are now; an unknown one counts as sandboxed), where that adds nothing to what the line's agent may do already; the same command in the writer's sandbox, whose result is the agent's report; the isolated
build. Only a result piperd or the host measured (`host_verified`) lets a green G3 be passed; the export
(`/api/lines/export`, `builds`) says for every build who measured it, on which commit and how long it took.
What an agent says about its work - a build it ran, the state of the brief's requirements (`status.md`) - is shown on
the gate cards as its word and never decides about a gate. The model of a step is a property of its session
(`Session.model`, the CLI's `--model`), set only by host code from the project's Lines settings. Tokens of a step come
from the agent's transcript in the step's time (`digest.usage_between`); unknown stays unknown.

Parts and places (`linelap.py`, a mixin of the runner). A finished or stopped line is continued as its next part in the
same record: a fresh writer, a new brief and every gate again; decisions and results of an earlier part count for
nothing (`part_at`). Where a line works is decided by the worker, never in the request, from a fetch and the forge's
merge requests of the branch: a new line starts from the target branch as the server has it, and the target is one
value for that and for the merge request (project setting, `LINE_MR_TARGET`, default branch). Only a merge into that
target ends a branch - one into a test branch does not. What cannot be settled (the forge does not answer, diverged
branches, uncommitted files) stalls the line with the reason; nothing is guessed, merged by force or deleted.

The test branch and the target (`linedeploy.py`, a mixin of the runner). A project that names a test branch (`deploy`,
off by default) gets gate G8 and one fixed step after the merge request: the forge merges exactly the commit the gate
showed into that branch through a merge request (`merge_into` of the forge client), never into the target, the default
branch, main, master, an extension's main line or one Piper's policy protects, and the line's branch stays. The pipeline the merge starts is not the line's. A
target nobody set is the default branch only when the forge's last merged merge requests do not say otherwise.

An agent that stops in the middle of a step (a dialog, or the end of its turn without `report_result`) does not end
the step: the line shows that it waits for the human (`step.ask`), and what the human sends in that time is an answer,
not work by hand - the gate after the step then always asks. A step that found nothing to change is a result, and the
human finishes the line at G2 (`lines.can_finish`).

Events (`lineevents.py`, the sub-switch `events`, off by default) watch only lines whose branch is on the forge
and that no step works on: one waiting at G7 or G8, or a finished one until its merge request is merged or closed, for 90
days at most (hourly after the first week). The line worker asks the forge for
the branch's pipeline and for the ids of the merge request's notes; a red pipeline or new notes become a proposal
in the line's record and a row in Needs you. A proposal starts nothing. Accepting one sends the line into the
pipeline-fix loop, so the push waits at G5 again and no second merge request is made; the forge's text never
enters a prompt (the handoff file names the pipeline or the merge request). Off: no request and no worker.

The project conductor (`lineconductor.py`, the sub-switch `conductor`, off by default) is code without a model,
a session or a thread: after each inbox poll (`inbox._ib_absorb`, never the baseline one) it is handed what is new
in the issues of enrolled projects and stores a proposal to start a line (`$PIPER_HOME/lines/conductor.json`) - a
row in Needs you and a card in the Lines view; accepting calls the same `line_start` as the inbox. For those
issues it replaces the inbox's "analyze only" automation by marking their events handled in the inbox state, so
one issue is never analysed twice (shadow projects and merge requests stay the automation's). News in an issue
that has a line goes to that line as a proposal (`line_issue_news`), also when it is finished: accepted, it opens the
line's next part. The inbox state is changed only after
the proposals are stored; no lock is held across the two. Off: one config
read per poll and nothing else.

The scheduler (`linesched.py`, the sub-switch `scheduler`, off by default) is asked by `linerun._line_begin`
before an agent step and can only make it wait with a reason: the queue of lines (`scheduler_max` agent steps at
once, the longest-waiting first), two free session slots for a step that needs its own session, the plan limit of
the step's agent from the cached numbers of `limits.py` / `codexlimits.py` (`scheduler_budget`; an unknown limit
holds nothing) and a Quiet window. It is never on the path of a session the human starts. Off: it answers before
reading anything.

Lead (module `lead`, `lead.py`, a Manager mixin, off by default and in no preset) keeps a record of each project under
`$PIPER_HOME/lead/`: the led sessions and lines, what was judged and the pairs recommendation x decision. It
recommends, speaks first when something happens on a line, answers what the human says and hands work over; no path in it decides a gate, types into a
session or stops one, except the text a human sends from its view or the chat (`lead_send`), which goes the way of any message of theirs, and what
piperd carries out under a power. Powers (`lead.POWERS`: continue, return, fix, handover, start, lines) are switches per project in the lead's own
config, all off, written only by `POST /api/lead/powers` behind the GUI token and read anew at every act. `_lead_act` then does what the human's
click does, behind the same guards (`_lead_type` never clears a prompt and never answers a dialog; `line_decide(by="lead")` takes Continue and
Return at a gate that may be switched off, never at G1, G5, G7, G8 or an extra gate). `act_power` fixes in code which power covers which act;
two returns or fixes in a row, or `acts_max` acts without the human, leave the next one to them. An act is the outcome `acted` (outside the
score), an entry of the conversation and the audit event `lead-act`. An order is another way in: `lead_line` moves a line (skip, again, resume,
continue, return, takeover, finish, stop) only while the human's own chat message is open, so no text of an agent can cause it; it goes through the
same `line_decide(by="order")`, `line_skip` and `line_resume` as a click, never Continue at `lines.OUT_GATES` (G5, G7, G8), and words of the lead
reach an agent without a sandbox only under a power. Prepared words go the same way (`lead_recommend` with `question`, `lead_answer` with
`send_now`): into a sandbox only, never counted as an act. An open recommendation is rewritten by its `key` under a new id, so a click on the
older card sends nothing. What the lead writes for the merge request (`mr`) only fills the fields of the card. A message about
one session outside a line (`lead_say` with `session`) lets the lead read just that session, led or not; its answer never acts by itself. The lead's session (kind `lead`) runs in an empty
folder of that directory with `lead.LEAD_ARGS`: no built-in tools, only the box's own MCP file and settings, everything
not allowed denied; `piper-mcp.py --role lead` offers its tools (`lead.TOOLS`), answered by the host from that
project only. In a direct session those options are the only fence, so they are passed to `directruntime.prepare` and
stand before `--`. A subject has a key (question, turn or gate); a recommendation whose key is no longer open is stale.
With a recommendation for a line it stores a `summary` for the user; `lines_list` reads the last one per line from that
record (`lead.line_notes`) for the head of the line, also after the line left the lead. Open lines of the project join the lead by
themselves, as does a finished one whose sessions the human goes on in; a finished one stays until the human closes it. `_lead_watch` compares each led line and its sessions with what it
counted last (`w` of the member, host facts only, no model) and leaves one entry `note` per line, which the lead turns into a
message with `lead_tell` or lets go. `lead.waiting()` gives Needs you and Mattermost the fact that it asks, never its words. `lines_asks()` is the one
list of what of a line is announced (an open gate, a stalled step, the lead's question), each once by its key: the client, mobile
push and Mattermost read it. What the human sent to a line's session from the chat is followed to the end of that turn (`_lead_sent`). The same record holds the chat beside a line (`chat`): a
question of the human, or Piper's own when a led line ends, and `lead_answer`. What must be looked at goes to a helper, a
project session of origin `lead` in the line's worktree whose `report_result` is the answer (`lead_report`): the lead may
start one (`lead_delegate`) only for a question that waits, with the runtime of the line. Without a sandbox it starts from
`lead_check` alone, behind the GUI token and not under Strict security; with `about` it verifies an answer of the lead,
which goes into its task quoted, as claims to check. A comment for the issue is
the lead's draft only (`lead_message`, after the human said what they tried); it leaves Piper through `inbox_comment`, by the
human's click. The lead session itself, which reads what agents and
issues wrote, never gets a tool that runs, writes a file or sends anything out of Piper.

`leadwork.py` (a second mixin of the same module) is the lead's view of the whole project. It reads, scrubbed and under the hidden-file
rules, the issues of the repositories mapped to the project (`lead_issues`), every session and line of it, also ended or closed
(`lead_sessions`, then `lead_read`), and its Markdown (`lead_documents`). `lead_plan` keeps the plan of a bigger job in the project's record
(`plan`), so it outlives the lead's session, which is replaced after some turns; items change by id and none goes by being left out. Work starts through `lead_start` (a session, in its own
worktree when it writes), `lead_line_start` (a line, run field `by: "lead"`) and `lead_take` (existing work comes under the lead); `lead_close` ends a
session the lead started and judged done. `_lead_cover` is the one rule for all four: the human's own message that is still open, or the
power `start` or `lines`; `lead_take` only the message. Never without a sandbox, whatever covers it, and at most `started_max` at once, counted by where the
work came from, not by whether it is still led. A line keeps every gate of its own. `_lead_idle` tells the lead once per state of the plan
that items are left and nothing works.

Tracks (module `tracks`, `tracks.py`, off by default and in no preset) keep the questions and tasks of a repository's sessions
and the work they belong to. `$PIPER_HOME/tracks/<repository>/log.jsonl` is append-only and written only by piperd,
under a file lock; `state.json` is computed from it and discarded when its version or hash does not fit. The checks
and `apply(state, event)` are pure, and `tracks.schema.json` documents a line. A session writes to it on purpose only
through the MCP tool `track` (`piper-mcp --tracks`). Two more inputs come from its box and are untrusted: the closing
message, which the scribe reads, and the name of a claimed answer file. The repository comes from the host's record of
the session's checkout, so its worktrees share one log and another repository is out of reach; the number, origin,
time, author, project and session of an event come from the host; an answer can be written only as the human. A session closes
only what it opened or what the scribe found in its messages. The module works in every project except those left out
in Settings > Tracks (`tracks/config.json`; `tracks.enabled`), asked at a session's start and on every call. New
questions are kept only while `Manager._tracks_keep` holds: not for a session under its project's lead (`lead_leads`)
nor for one the human keeps out (`tracks_off`), so Tracks and the lead never watch the same session. The sessions Lines
and the lead start (`tracks.GUIDED`) never get the tool: an answer the hook delivers would not reach
`_line_human_prompt`, and the line would not know that the human stepped in. For the others reading, closing and the delivery of answers go on. `POST /api/tracks/use` moves a session between the two or out of both.
The switch and all settings of Tracks are in `settings.AGENT_DENY`. `Manager._deliver_answers` (poll loop) hands an answer
to the session that asked: as a file in `piper-mailbox/answers/`, which the hook `piper-event.py TrackAnswers` claims
by renaming it, or at the prompt, after piperd removed that file. `delivered` is recorded only then, or when the
session reads the answer with `track`. Before rebuilding a stopped session's mailbox, piperd records any hook claims
it still holds. The prompt's pending input records which points were pasted so an unsubmitted paste cannot be undone
or offered again while it may still be there. A crash of piperd after submission and before logging can repeat an answer.
The session can read back its newest 20 settled tasks delivered in the last 24 hours from the same log. One delivery
can carry several answers and task updates with a receipt per point. A nonblocking task update can join a
delivery to a working agent or another Tracks message. It never starts an idle turn on its own.
`trackscribe.py` finds the questions an agent only wrote: the Stop hook of a Claude session keeps the closing message
(`--last-message`), a worker thread has a model (`claude -p`) list its points against a schema, and `tracks.found`
stores them `by` the scribe in the session that wrote the message; it can close only its own findings there, and only
after the human wrote again. It is off until enabled. A budget stop holds replies in bounded queues, including for ended
sessions. A repeatedly failed reply waits for a retry without holding up newer ones. The GUI can ask once for the
replies it showed or lift the daily or 90 % plan stop for the window shown (`tracks/scribe.json`); Claude's full plan still holds.
`trackview.py` is the GUI's side. The full view reads `GET /api/tracks?all=1`; the pane beside the active project session
uses the same list with a session filter. The lists, writes and search controls use the full GUI token. The client
reads from each computer independently and routes a row's actions to the computer that owns its log. The host
keeps the repository view for existing callers. The grouped view limits answered history per repository and carries
the total count. A repository is named by the projects the host recorded for it.
Every event carries the project key, without the worktree and as it was then. Where a left-out project shares a
repository, only points under a key known to belong to another project are shown, because the left-out one may
have been renamed. Log read failures are reported alongside the available lists.

The host applies task settlement, Undo and Later as log events. Later is evaluated on read, so its expiry updates
`/api/state` counts and the list version without writing an event. Questions and tasks that still block appear in
Needs you until answered, settled or put off. The list supplies a delivery route and batch size for each waiting
point, plus the recorded title and restore availability for removed sessions. The browser refreshes the owning
list after actions and while delivery is pending. Moved sessions show the points left on the source computer and
allow discard there. Restoring a removed session goes through conversation resume.

`scripts/piper.sh` is the CLI and service manager. A wrapper may set `PIPER_SERVICE_LABEL`,
`PIPER_LEGACY_LABEL`, `PIPER_EXTENSIONS`, `PIPER_SERVICE_ENV`, `PIPER_ENV_FILE` and `PIPER_CLI`
before running it; `restart` reinstalls a login service that was installed without the
wrapper's extension.

What changed per release, and how a release was verified, is in [CHANGELOG.md](CHANGELOG.md).
