<p align="center">
  <img src="docs/media/banner.svg" alt="Piper: run a team of coding agents, approve what matters" width="100%">
</p>

<p align="center">
  <a href="https://github.com/Kamest/Piper/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/Kamest/Piper/ci.yml?branch=main&style=flat-square&label=ci&labelColor=26282c"></a>
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/github/license/Kamest/Piper?style=flat-square&color=26282c&labelColor=26282c"></a>
  <img alt="Platforms: macOS, Linux, WSL 2" src="https://img.shields.io/badge/platform-macOS%20%C2%B7%20Linux%20%C2%B7%20WSL%202-26282c?style=flat-square">
  <img alt="Backend: Python standard library only" src="https://img.shields.io/badge/backend-python3%20stdlib%20only-26282c?style=flat-square">
  <img alt="Agents: Claude Code and Codex" src="https://img.shields.io/badge/agents-Claude%20Code%20%C2%B7%20Codex-26282c?style=flat-square">
  <a href="https://github.com/Kamest/Piper/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/Kamest/Piper?include_prereleases&style=flat-square&color=ce9a2e&labelColor=26282c"></a>
</p>

# Piper

**Run Claude Code and Codex side by side. Keep track of what needs you.**

Piper brings your coding agents into one workspace: see who is working, answer approval requests and review
what changed. Work across projects on your computer or SSH servers, and check in from your phone when you
step away.

Free and open source ([Apache 2.0](LICENSE)). Runs on macOS, Linux and Windows through WSL 2, using your own
Claude or ChatGPT plan or API keys. **Early release:** used daily, with [known rough edges](#status).

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#desktop-app">Desktop app</a> ·
  <a href="#what-you-get">Features</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="docs/GUIDE.md">User guide</a> ·
  <a href="https://kamest.github.io/Piper/">Project page</a> ·
  <a href="https://github.com/Kamest/Piper/discussions">Discussions</a>
</p>

<p align="center">
  <img src="docs/media/demo.gif" alt="A tour of Piper: the queue, the Global agent's plan, a conversation, two sessions side by side, Files, the Git window and Security" width="100%">
  <br><sub>A 90-second captioned walkthrough: <a href="docs/media/tour.mp4">tour.mp4</a></sub>
</p>

## Why Piper

When several agents work across repositories, the hard part is keeping up: which one needs an answer,
which changes are ready to review, and which task is still running? Piper gives you one queue for that work,
with the agent's real terminal a click away.

- **See what needs you next.** Sessions are grouped into *Blocked*, *Your turn*, *To review* and *Running*.
  Open the next request instead of checking every terminal.
- **Approve with context.** Choose which actions need permission. A push card shows the outgoing commits,
  diffstat and secret-scan results; database and HTTP cards show what the request will touch. Missing facts
  are marked as unchecked. *Recommended* asks before a push; the default *Minimal* profile allows it.
- **Review the work after each turn.** Read the diff, leave line notes for the agent, or restore files to an
  earlier turn with an Undo backup. Your commits and Git index stay intact.
- **Keep integration passwords with Piper.** Agents query connected databases and run HTTP requests through
  Piper's tools. Connection credentials stay with Piper on your computer, including when the agent runs on
  an SSH server.
- **Step away without losing the thread.** Pair your phone to answer cards, follow sessions and use their
  terminals without a VPN or port forwarding. Traffic is encrypted end to end through an iroh relay.
  Run `piper mobile install` once, then `piper mobile serve`, and pair your phone in **Settings › Mobile access**.
  Open [piper.kamest.dev](https://piper.kamest.dev) on the phone.
- **Close the window and come back.** Sessions keep running when you close the browser or desktop window,
  or restart Piper's controller.

Run sessions in [hole](https://github.com/lukashornych/hole) containers or choose **Run directly** with your
machine's native permissions. In Hole sessions, the mounted files and network access depend on your Hole
configuration; *Minimal* shares your agent login directories by default. Use **Settings › Security** to choose
*Minimal*, *Recommended* or *Strict*, then adjust individual rules. Read the
[security model](https://kamest.github.io/Piper/security.html) for the defaults and boundaries, and the
[mobile access reference](piper/README.md#optional-mobile-access-through-an-encrypted-relay) for relay trust
and self-hosting.

## Quick start

On macOS, Linux or Windows with WSL 2, start Docker, then:

```sh
curl -fsSL https://kamest.github.io/Piper/install.sh | sh
```

[install.sh](install.sh) checks git, Python and Docker, and installs hole and Task after asking. It clones Piper
into `$PROJECT_PATH/piper`, or `~/.local/share/piper` when `PROJECT_PATH` is not set. If you have no
`~/.hole/settings.json`, it copies the example there. Then it runs the doctor and opens the GUI. It never uses
`sudo` and never overwrites your files. `sh install.sh --help` lists the options.

On a clean Ubuntu 24.04 with Docker already there, the installer took about 20 seconds and the first session ran about four
minutes after the start; most of that is the one-time build of the sandbox image.

Prefer a window? The [desktop app](#desktop-app) does the same setup with a wizard.

<details>
<summary><b>What it needs, and the same by hand</b></summary>

**What you need:**

- macOS or Linux (WSL 2 works);
- Docker or Podman with Compose: Docker Desktop, OrbStack, Colima or Rancher Desktop on macOS, Docker Engine 26+
  on Linux;
- [hole](https://github.com/lukashornych/hole) ≥ 2.1.0:
  `curl -fsSL https://raw.githubusercontent.com/lukashornych/hole/main/install.sh | bash`;
- Python ≥ 3.10 and `git` (standard library only, nothing to `pip install`); Codex conversations it compressed (`.jsonl.zst`) need
  Python 3.14 or the `zstd` command;
- [Task](https://taskfile.dev) (`brew install go-task`), or call `sh scripts/piper.sh <command>` directly;
- a Claude or ChatGPT account for Claude Code or Codex.

**Step by step:**

```sh
git clone https://github.com/Kamest/Piper.git piper
cd piper
task piper:doctor            # what this machine still needs; every line that is not ok names its fix
mkdir -p ~/.hole && cp -n examples/hole-settings.json ~/.hole/settings.json   # excludes + registries, edit later
task piper:open              # starts piperd and opens the GUI
```

</details>

**Start your first session:**

1. Press **+ Session**, choose a project and pick Claude Code or Codex.
2. Write a task. With Hole selected, the first start builds the sandbox image; this takes a few minutes once.
3. Log in if asked: `/login` in Claude Code, *Sign in with Device Code* in Codex.
4. Follow the session in the queue. Answer requests under **Blocked** and inspect changes under **To review**.

No project at hand? `piper demo` creates a tiny one with a failing test and starts a session that fixes it,
pushes to a local remote and ends on an approval card ([details](piper/README.md#try-the-demo)).

**Why hole and not plain Docker?** hole gives the agent no route out except a gateway that denies what you did
not allow, hides excluded files inside the container and destroys it on exit. Piper adds the queue across
sessions, the cards and optional guards on top. More in the [user guide](docs/GUIDE.md#faq).

Projects are the git checkouts under `PROJECT_PATH` (your shell's value, otherwise the directory that holds this
checkout). `task piper:install-service` runs piperd as a login service (launchd or systemd `--user`).

The [user guide](docs/GUIDE.md) walks through the first session and daily use. The complete reference is
[piper/README.md](piper/README.md), and the optional services (GitLab, GitHub, Mattermost, IntelliJ IDEA,
production checks) are in [Integrations](piper/INTEGRATIONS.md).

### Keeping CLI approvals in Hole

The built-in Claude Code and Codex launch commands in Hole 2.5.0 and 2.9.0
skip native permission prompts. Piper's approval cards apply to Piper tools.
The first-use Recommended profile shares the agent directories with the host
and leaves verification of the running sandbox off. For isolated interactive
work, select Strict, check its restrictions and use private per-session
Claude and Codex directories, turn off Codex as a Claude subagent and set
`PIPER_HOLE_CLI_APPROVALS=1` in the daemon environment. This option applies
to interactive Hole sessions. Direct sessions keep their own CLI settings.
With a local login service, set the variable when running `piper install-service`.
Reinstalling the same service keeps this choice and `PIPER_LOCAL_MVP`.
Pass an explicit `0` to clear either option. The installer accepts only `0`
or `1`. A running service keeps its existing settings.

Create the following entries under `~/.hole/agents/` in the daemon's home.
Each directory contains only `command.json` and a zero-byte `allow.txt`.
The daemon user must own the entries and the directories leading to them
from `~/.hole`. Only that user may write them. Leave agent arguments out of
global and project settings.

| Directory | Contents of `command.json` |
| --- | --- |
| `piper-claude` | `["claude"]` |
| `piper-codex` | `["$HOME/.nvm/versions/node/v22.22.2/bin/node","$HOME/.nvm/versions/node/v22.22.2/bin/codex"]` |

Use the Node version installed by your Hole image for both Codex paths.
Piper enables the corresponding built-in for installation and uses the
custom entry for launch. Claude starts in default permission mode. Codex
uses `workspace-write` and `on-request` and may require project and hook
review. Some hosts cannot run the nested Codex sandbox. Check the actual
operation there before relying on it. Piper rechecks the launcher after
preparing the session. Resume, forks, switches and local child sessions
keep the requested CLI approvals. An invalid entry blocks the start.
Configure remote servers separately.

Hole can remove other image tags while starting an agent. When CLI prompts
are enabled, Piper waits for a different agent profile on the same server
to finish starting before checking the next profile. Answer any pending
Hole trust prompt in the first terminal or stop the waiting session.
Both agents can run concurrently once started.

### Local MVP evaluation

For an isolated evaluation, set `PIPER_LOCAL_MVP=1` in the environment of a **new local
daemon** with a separate, empty `PIPER_HOME` and disposable projects. Use the local web client.
The daemon binds to loopback, uses the Guarded policy, and accepts only single-project Hole
sessions. The module overlay leaves the normal installation's preferences alone. The GUI
keeps terminals, Files, local Git, Review and interface preferences. The agent tool list is
limited to session information and local Git status, diff, log and reviewed commits.

This opt-in profile excludes Direct, extensions, host shells, remote Git operations, remote
environments, remote provider connections, database and HTTP tools. It limits Piper's own interfaces. It does
not certify the host installation, replace Hole's isolation checks or limit a provider's billing.
Keep profiles separate. Changing the environment of an already running client has no effect.

### Interrupted terminal input

If Piper reports uncertain delivery, inspect the current command line and any resulting changes.
Clear an incomplete line or complete it manually. Use **I checked the terminal** to resume input.
Check the result of an earlier submission before using Retry or Send now. A successful write
receipt only establishes that the terminal received the bytes. Automatic submissions require a
host with input receipts. Schedule the PTY host update after finishing existing sessions.
When using a laptop provider with a remote server, update both ends together so that the
laptop can verify each request against its originating session.

## What you get

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/queue.png" alt="The queue next to a running session with a push approval card"><br>
      <b>Queue and approval cards.</b> Sessions grouped by what they need from you. A push waits on a card that
      shows the command and why it asked. You answer with Allow or Deny, or <kbd>y</kbd> / <kbd>n</kbd>.
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/plan.png" alt="The Global agent's release plan across three projects"><br>
      <b>A Global agent that plans.</b> It reads your projects, writes the plan and starts one session per
      project, each in its own sandbox.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <img src="docs/media/grid.png" alt="Two agent terminals side by side"><br>
      <b>Side by side.</b> Put sessions, host shells or database panes in a grid. Every terminal is the
      agent's real TUI.
    </td>
    <td valign="top">
      <img src="docs/media/conversation.png" alt="A finished turn read as a conversation"><br>
      <b>Read it as a conversation.</b> A transcript view with tool calls, failures and token usage. You can
      filter it and search across sessions.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <img src="docs/media/git.png" alt="The Git window with branches, worktrees, history and a side-by-side diff"><br>
      <b>Git built in.</b> Branches, worktrees, history and side-by-side diffs. Review what an agent changed,
      then commit and push it.
    </td>
    <td valign="top">
      <img src="docs/media/files.png" alt="The Files editor with the agent's new component open"><br>
      <b>Files.</b> Browse and edit the project while the agent works. Hidden files are marked, and Piper asks
      before you overwrite a file the agent has just changed.
    </td>
  </tr>
</table>

Also included:

- **Settings › Security**, where every guard has its own switch ([screenshot](docs/media/security.png); what
  each layer covers and what it does not: [security model](https://kamest.github.io/Piper/security.html); how
  Piper differs from similar tools: [comparison](https://kamest.github.io/Piper/compare.html)).
- **Quiet window.** One session asks for the machine for a heavy build, a migration or a benchmark. The others
  finish their step, confirm that their background tasks have ended and wait until it is released.
- **Your servers in the same queue.** Add an SSH host and start Claude or Codex there, in hole or directly.
  Its sessions sit next to the local ones; HTTP and database tools reach back through a reverse tunnel, so the
  credentials stay on your computer. No sudo and no open port on the server.
  **Set up server** installs missing Claude Code and Codex automatically in `~/.local/bin`, then asks
  you to sign in. Piper includes that directory in the service PATH; add it to your SSH shell's PATH
  yourself if needed. Windows servers require WSL2 with systemd enabled: configure Windows OpenSSH's
  `DefaultShell` as `wsl.exe`, or run an SSH server inside WSL, so SSH opens the Linux distribution.
- **A database client** for MySQL/MariaDB, PostgreSQL, Oracle and SQL Server, with SSH tunnels, table editing,
  own or shared transactions, and a per-connection switch for whether agents may use it at all.
- **An `.http` runner** for IntelliJ's HTTP Client format with environments, OAuth (client credentials,
  authorization code with PKCE, device flow), client certificates and SSE, in its own OS sandbox.
- **Scratch files, a commit panel with per-file staging, handing a session from Codex to Claude and back, Claude
  usage limits, remote access over your tailnet**, and extensions for anything specific to your environment.

<sub>The screenshots and the GIF show demo data generated by <a href="docs/media/showcase.py">docs/media/showcase.py</a>
on top of the end-to-end test harness. No real project or account is involved. See <a href="docs/media/README.md">docs/media</a>.</sub>

## Status

**Early release.** Piper is used daily on macOS and Linux; WSL 2 is supported but less exercised. Expect rough
edges and settings that still change between releases. What is known is in the pinned issue
[Known rough edges](https://github.com/Kamest/Piper/issues/3), changes are in the [CHANGELOG](CHANGELOG.md).
Ask in [Discussions](https://github.com/Kamest/Piper/discussions) and
[report what breaks](https://github.com/Kamest/Piper/issues).

## Extensions

Anything specific to one environment lives outside the core, in an extension: a directory with an
`extension.py`, listed in `PIPER_EXTENSIONS`. An extension can add a dev stack provider, default hosts, extra
doctor checks, protected paths or reserved environment names. The hooks are documented in
[piper/extensions.py](piper/extensions.py). Without an extension, Piper runs as it is.

The installer discovers registered extensions and nearby `piper-extension.json` manifests and asks before
loading their wrapper, showing the label, path, remote and commit. `--yes` accepts registered extensions;
scan results need a terminal answer or `--extension <path>`. Without a terminal nothing is trusted
implicitly. Use `--no-extensions` to run the core alone, or manage consent later with
`piper extensions [--json]`, `piper extensions trust <path>` and `piper extensions untrust <path>`.

## Desktop app

The same Piper GUI in its own window, with a tray that counts what is waiting for you. Get the
[latest desktop downloads](https://kamest.github.io/Piper/#desktop) or use these direct links for
[desktop-v0.1.24](https://github.com/Kamest/Piper/releases/tag/desktop-v0.1.24):

| System | Download |
| --- | --- |
| macOS, Apple silicon | [Piper-0.1.24-mac-arm64.dmg](https://github.com/Kamest/Piper/releases/download/desktop-v0.1.24/Piper-0.1.24-mac-arm64.dmg) |
| macOS, Intel | [Piper-0.1.24-mac-x64.dmg](https://github.com/Kamest/Piper/releases/download/desktop-v0.1.24/Piper-0.1.24-mac-x64.dmg) |
| Windows 10/11, x64 | [Piper-0.1.24-win-x64.exe](https://github.com/Kamest/Piper/releases/download/desktop-v0.1.24/Piper-0.1.24-win-x64.exe) |
| Windows 11, Arm | [Piper-0.1.24-win-arm64.exe](https://github.com/Kamest/Piper/releases/download/desktop-v0.1.24/Piper-0.1.24-win-arm64.exe) |
| Linux, x86_64 | [AppImage](https://github.com/Kamest/Piper/releases/download/desktop-v0.1.24/Piper-0.1.24-linux-x86_64.AppImage) · [deb](https://github.com/Kamest/Piper/releases/download/desktop-v0.1.24/Piper-0.1.24-linux-amd64.deb) |
| Linux, arm64 | [AppImage](https://github.com/Kamest/Piper/releases/download/desktop-v0.1.24/Piper-0.1.24-linux-arm64.AppImage) · [deb](https://github.com/Kamest/Piper/releases/download/desktop-v0.1.24/Piper-0.1.24-linux-arm64.deb) |

On macOS, Homebrew works too: `brew install --cask kamest/piper/piper`.
On Linux, take the AppImage: it updates itself. The app checks for a new version at start and every 6 hours and
offers it (a deb package opens the release page instead).

On first run the app checks Docker and git, then installs hole and Piper after you press **Continue** and asks
before it loads an extension. When a Piper service already runs, it simply attaches to it. Closing or updating
the app never stops the service or your sessions. Windows runs Piper inside WSL 2; the app turns it on after
asking (one administrator prompt and a restart).

**macOS first launch:** drag **Piper.app** from the DMG into **Applications**, then try to open it once.
The current app is not Apple-notarized, so macOS may block it. Open **System Settings › Privacy & Security**,
click **Open Anyway** for Piper, then confirm **Open** ([Apple's instructions](https://support.apple.com/en-us/102445)).

If you trust the app downloaded from this repository's releases, you can instead run this in Terminal
after copying it into Applications, then open Piper again:

```sh
xattr -dr com.apple.quarantine "/Applications/Piper.app"
```

This removes the download quarantine only from Piper.app and its contents. If Terminal reports a permission
error, use **Open Anyway** instead. See the [macOS first-launch guide](docs/CODE_SIGNING.md#macos-first-launch).

On Windows, choose **More info › Run anyway** in SmartScreen. Desktop releases (`desktop-v*`) are separate from Piper's
own; build commands and what is verified are in [desktop/README.md](desktop/README.md), signing in the
[code signing policy](docs/CODE_SIGNING.md).

## How it works

For sessions running in Hole:

```mermaid
flowchart LR
  B["Browser GUI"] -- "HTTP + token, 127.0.0.1" --> D["piperd<br/>Python stdlib"]
  D <--> P["ptyhost<br/>owns the terminals"]
  P --> SB
  subgraph SB["hole sandboxes"]
    direction TB
    S1["Claude Code<br/>project A"]
    S2["Codex<br/>project B"]
    G["Global agent<br/>no project mounted"]
  end
  SB -. "MCP tools: push, start session, DB, HTTP" .-> D
```

- **piperd** (`piper/piperd.py`) is a local daemon that uses only the Python standard library. It serves the GUI,
  keeps session state in `~/.piper`, and answers the agents' MCP tool calls. When a security rule holds a call,
  piperd turns it into a card.
- **ptyhost** (`piper/ptyhost.py`) runs on its own and owns every terminal, so piperd can restart while sessions
  keep running.
- **hole** starts sandboxed sessions with their project and configured libraries and directories mounted, minus
  the excluded paths. The [security model](https://kamest.github.io/Piper/security.html) lists everything else
  that is mounted.
- **The GUI** is TypeScript compiled to `piper/web/dist`, which is committed. You need Node.js only to change it.

More in [ARCHITECTURE.md](ARCHITECTURE.md).

## Development

```sh
task piper:build             # rebuild piper/web/dist from piper/web/src (commit both)
task piper:test              # unit + GUI tests
task piper:e2e               # the whole gate (Docker and agent-browser suites skip when missing)
```

Every test runs inside the OS test sandbox of `scripts/piper-sandbox.py`: Seatbelt on macOS, bwrap or a
container on Linux. Start the tests outside any agent sandbox. See [CONTRIBUTING.md](CONTRIBUTING.md),
[SECURITY.md](SECURITY.md), [ARCHITECTURE.md](ARCHITECTURE.md) and the [code of conduct](CODE_OF_CONDUCT.md).

## License

[Apache License 2.0](LICENSE). Bundled third-party code keeps its own license, see [NOTICE](NOTICE).
