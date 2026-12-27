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

`scripts/piper.sh` is the CLI and service manager. A wrapper may set `PIPER_SERVICE_LABEL`,
`PIPER_LEGACY_LABEL`, `PIPER_EXTENSIONS`, `PIPER_SERVICE_ENV`, `PIPER_ENV_FILE` and `PIPER_CLI`
before running it; `restart` reinstalls a login service that was installed without the
wrapper's extension.

What changed per release, and how a release was verified, is in [CHANGELOG.md](CHANGELOG.md).
