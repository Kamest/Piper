# Piper desktop

An Electron window and tray for the independent Piper service. The desktop app never owns piperd,
ptyhost or a session: closing or updating the app leaves them running. The window loads the existing
web GUI unchanged, with isolated, sandboxed renderers and no Node integration.

First launch attaches to an answering local service, otherwise runs an existing `piper ensure`, otherwise
shows the setup wizard. Before every `ensure` (app start and the connection diagnostics' Start Piper), the app lists
extensions (`piper extensions --json`); while none is trusted, a compatible registered, added or
checkout-shipped extension that is not `declined` is shown on the "An extension was found" screen first (the
CLI asks only on a terminal). Load it runs `piper extensions trust <path>`; Not now runs
`piper extensions decline <path>` before the service starts, so neither the app nor the web GUI asks again.
An older core is still served: without the `declined` field the app reads `declined-extensions.json`, and
when the CLI rejects `decline` as a usage error the answer is sent to the started service
(`POST /api/extensions/decline`). A running service is never asked about: the web GUI offers it. Setup checks Docker/Podman without changing it, uses bundled Python, asks about
extensions, and runs `install.sh --yes --no-open --service` with an explicit extension decision. Docker is
the user's prerequisite; optional Podman installation is a separate last-resort action with the OS's
password prompt. Windows uses a WSL 2 distribution; only package installation explicitly runs as root.

Unexpected service interruptions use the shared restart diagnostics instead of a separate offline page.
The web workspace stays intact: no notice for the first two seconds, a neutral reconnect notice until
five seconds, then the diagnostic overlay. A local copy is the desktop fallback when the renderer cannot
show it; the two do not compete. Checks are read-only, bounded to 1.5 seconds each and 30 seconds per cycle.
The desktop view offers Show log and an explicit Start Piper after timeout, retaining extension consent.
Hide returns to the retained workspace without navigation. Only a crashed renderer is reloaded on recovery.

The source of the layout and states is [Claude's Pen design](design/piper-desktop.pen), with
[PNG references](design/png/). Shared CSS controls and dark/light tokens are copied from the web GUI by
`build/prepare.mjs`; do not edit generated `src/ui/shared.css` or `src/ui/themes.json` by hand.

## Prepare and package

Node 22.14+ and npm are build tools only; end users do not need Node. Commands below use an absolute checkout
path. These commands never publish or install a service; macOS packaging signs the bundle ad-hoc
unless certificate credentials are supplied.

Use `ELECTRON_CACHE=/absolute/path/to/scratch/electron` and
`ELECTRON_BUILDER_CACHE=/absolute/path/to/scratch/builder` when the normal user cache is not writable.
The build config forwards the Electron cache explicitly to electron-builder.

CI seeds these isolated caches with `build/prefetch.mjs` using the official GitHub release API
through `gh`; every archive is checked against SHA-256 and the normal npm/builder checks remain
enabled. `electron_config_cache` must match `ELECTRON_CACHE`. The installer toolset pins in
`build/prefetch.mjs` match electron-builder 26.18.0 and must be reviewed when upgrading it.
Python uses the same API as a fallback for server/transport failures; 403/404 and hash mismatches fail.

```sh
PIPER_REPO=/absolute/path/to/Piper
npm --prefix "$PIPER_REPO/desktop" ci --cache /absolute/path/to/scratch/npm
node "$PIPER_REPO/desktop/build/prepare.mjs"
node "$PIPER_REPO/desktop/build/python.mjs" darwin arm64
PIPER_DESKTOP_ARCH=arm64 npm --prefix "$PIPER_REPO/desktop" run pack -- --mac --arm64 --publish never
```

Prepare resources after changing the installer, discovery module, product icons or web theme. It requires
the extension-discovery core (`piper/extfind.py` and the matching `extensions.py` with `API`, and `APIS` from
extension API 2). During integration,
`PIPER_DESKTOP_EXTFIND=/absolute/path/to/core/piper/extfind.py` selects the corresponding source read-only.
The build copies discovery and a constants-only shim (`API`, `APIS` and every other name discovery imports from
`extensions`, such as `ENV`); it never imports extension code. A name discovery imports that `extensions.py`
does not define as a plain constant fails the build, and a unit test runs the prepared discovery. CI requires the core to be
integrated in the checkout and deliberately fails when it is missing.

`build/python.json` pins python-build-standalone 3.13.17+20261021 and the SHA-256 of each archive. Windows
ships Linux Python for WSL, not Windows Python; its links (`bin/python3` → `python3.13`) are replaced by copies,
because Windows tar extracts them as Windows symlinks that 7-Zip cannot pack into the installer. Downloads go into ignored `vendor/<os>-<arch>/python`,
including Python's third-party licenses. Setup copies it to a stable app-data location, so an AppImage's
temporary mount never ends up in the service's PATH. `resources/` and `out/` are also ignored.
Runtime paths include the pinned Python version. Old runtimes are retained for services that still use
them; an app update never overwrites the interpreter of a running service.

Replace `darwin arm64` with `darwin x64`, `linux x64`, `linux arm64`, `win32 x64` or `win32 arm64`.
`PIPER_DESKTOP_ARCH=<arch>` limits the targets to that architecture; a build refuses to start when an
architecture it would package has no prepared Python (an installer without the runtime used to slip through).
`npm run dist -- --<arch> --publish never` creates the platform's configured installers: macOS DMG + ZIP,
Windows NSIS, Linux AppImage + deb. `npm run pack` only builds the unpacked directory.

macOS defaults to a complete ad-hoc bundle signature (`identity: '-'`, hardened runtime off), supported
by the pinned electron-builder 26.18.0. CI verifies the built bundle and the app copied from the released
DMG with `codesign --verify --deep --strict`. This is not an Apple Developer ID signature or notarization:
after copying Piper.app into Applications and trying to open it once, allow it in
System Settings > Privacy & Security > Open Anyway. The
[macOS first-launch guide](../docs/CODE_SIGNING.md#macos-first-launch) also provides a Terminal command
that removes the quarantine only from the installed Piper.app.
`build/config.cjs` uses certificate signing when credentials are explicitly provided
(`CSC_LINK` / `CSC_NAME`, `WIN_CSC_LINK`). Apple notarization additionally requires `APPLE_ID`,
`APPLE_APP_SPECIFIC_PASSWORD`, `APPLE_TEAM_ID`. Supply these through the build environment, never files in
the repository. Windows remains unsigned by default. Tag builds can opt into free SignPath Foundation
signing with repository variable `SIGNPATH_ORGANIZATION_ID`, variables `SIGNPATH_PROJECT_SLUG` and
`SIGNPATH_POLICY_SLUG`, and secret `SIGNPATH_API_TOKEN`. CI packages with `--dir`, signs the app, packages
with `--prepackaged`, signs NSIS, then refreshes updater hashes/blockmaps. Only this path sets
`publisherName` to `SignPath Foundation` for updater certificate verification. See the
[code signing policy and setup](../docs/CODE_SIGNING.md) for approval roles and artifact configurations.
Electron and bundled dependency licenses remain in the package, alongside LICENSE/NOTICE
and the complete Python license tree.

Open **About Piper Desktop** from the application menu on macOS, the Help menu on Windows/Linux, or
from the tray. It shows the desktop version, OS, architecture and the running Piper service version;
**Copy Details** copies both versions without tokens or local paths. Older services that do not report a
product version are marked explicitly. **Check for Updates…** opens the same window and shows progress,
the result, or a retryable error. This window also works while the Piper service is offline.

Updates use public `desktop-v*` releases of Kamest/Piper, separate from core releases. Unsigned macOS
and a Linux deb package offer a release-page download. Signed macOS, NSIS and AppImage use electron-updater and
install on app quit. The check reads `https://kamest.github.io/Piper/desktop/latest.json` (rebuilt by the Pages
workflow from the newest published desktop release; `desktop-release.yml` redeploys Pages after its install test),
falling back to the GitHub API list, whose anonymous limit a shared company address can exhaust. The app checks
30 s after start and every 6 h, announces each new version once (notification with Update, and the tray's top
item) and opens About to download it. Update channels include the architecture; draft releases are never offered. CI attaches installers
to a **draft** release only on a desktop tag. `release.yml` makes that tag when the shipped app changed since the last
published release, and dispatches `desktop-release.yml`, which installs the draft on all six platforms and then publishes it.

### Package manager manifests

For a published stable `desktop-vX.Y.Z` release, download its two DMGs and two Windows installers into
one directory, then generate checksummed manifests without installing dependencies:

```sh
node "$PIPER_REPO/desktop/build/manifests.mjs" desktop-v0.1.2 /absolute/path/to/assets /absolute/path/to/manifests
```

The output contains `Casks/piper.rb` for the personal `Kamest/homebrew-piper` tap and schema 1.10.0
multi-file winget manifests under `manifests/k/Kamest/Piper/<version>/`. Electron 45 requires macOS
13 Ventura or newer. `zap` uses `~/Library/Application Support/piper-desktop` and
`~/Library/Logs/piper-desktop`: Electron takes its name from the package metadata, while
`build.productName` names the bundle. The cask removes only desktop userData/log directories, not the
independent service or its sessions. Docker remains the user's own prerequisite.

After all six install tests pass and the release is published, `desktop-release.yml` downloads the final assets,
generates and uploads `desktop-package-manifests`, runs `winget validate` on Windows (bootstrapping
WinGet if absent), and runs `brew style` and `brew audit --cask` in a temporary local tap on macOS.
Generation and validation require no distribution credentials. Publication steps are skipped without
their respective secrets:

- Create `Kamest/homebrew-piper` separately and set `HOMEBREW_TAP_TOKEN` with Contents write access
  to that repository to commit the validated cask there. Users can then run
  `brew install --cask kamest/piper/piper`. No tap repository is created by this workflow.
- Set `WINGET_TOKEN` to a GitHub classic token with `public_repo` scope for the submitting account.
  The pinned wingetcreate `v1.12.13.0` submits a pull request to `microsoft/winget-pkgs`; acceptance
  remains subject to its review. The token is passed by environment, never a file or command argument.

Do not enable either submission secret until the generated manifests and real release installers have
been reviewed. CI wiring is not evidence of a completed signing, store submission or downloaded update.

## Microsoft Store package

On Windows, `PIPER_DESKTOP_STORE=1` selects electron-builder's `appx` target for x64 and arm64. The output is
`out/store/Piper-<version>-win-<arch>.appx` (AppX in the MSIX packaging family, not a renamed `.msix`).
Without that exact switch the existing NSIS targets, signing path and GitHub release installers are unchanged.
The build hook generates four tile/logo PNGs from the prepared `resources/icon.png`, preserving its artwork
and centering it on the wide tile. Generated PNGs stay in ignored `resources/appx/`; none are committed.

Set these environment variables locally, or repository **variables** with the same names for CI. Copy the
real values exactly from Partner Center's **Product identity** page before building a submission:

| Variable | Placeholder when unset or empty |
| --- | --- |
| `PIPER_STORE_IDENTITY_NAME` | `Piper.Desktop.CI` |
| `PIPER_STORE_PUBLISHER` | `CN=Piper CI` |
| `PIPER_STORE_PUBLISHER_DISPLAY_NAME` | `Piper contributors` |

The display name and manifest application ID are both `Piper`. Placeholders support unsubmitted CI builds;
they are not Store identities. No Store signing credentials or submission secrets are needed.
After `npm ci` and resource preparation, this PowerShell example builds one architecture (repeat with
`arm64`; each architecture needs its own prepared Python):

```powershell
$env:PIPER_DESKTOP_STORE = '1'
$env:PIPER_DESKTOP_ARCH = 'x64'
# Set the three identity variables above to your Product identity values for submission.
node "$env:PIPER_REPO/desktop/build/python.mjs" win32 x64
npm --prefix "$env:PIPER_REPO/desktop" run dist -- --win --x64 --publish never
```

For a first submission, create a developer account in Partner Center, reserve **Piper** as a new app, and
copy its Product identity into the three repository variables. Build a `desktop-vX.Y.Z` tag with an increasing
version, download both `desktop-store-x64` and `desktop-store-arm64` workflow artifacts, and create a submission
by hand. Upload the unsigned `.appx` files under **Packages**, complete the listing, screenshots, privacy
policy, age ratings, availability and certification notes, then submit for certification. Explain the
`runFullTrust` capability and the WSL prerequisite, including the user-approved UAC installation step.
The Store signs accepted packages and distributes updates; no automatic Partner Center submission is wired.
The locally signed smoke-test copy must never be submitted.

Every Windows matrix job builds a Store package. On x64, CI creates a throwaway code-signing certificate
with the manifest's exact publisher subject, signs a temporary copy with the Windows SDK's `signtool`,
trusts it in `LocalMachine\TrustedPeople`, installs with `Add-AppxPackage`, launches through
`shell:AppsFolder\<PackageFamilyName>!Piper`, and checks the package's own executable is running after 20 seconds.
It also reads the packaged Linux Python natively, stages it outside WindowsApps, copies it into WSL and
imports `ssl`, `sqlite3` and `venv`. Cleanup stops only package processes, removes the package and deletes the
temporary certificates. Arm64 is build-only. On tags, CI uploads the original **unsigned** packages as
`desktop-store-<arch>` workflow artifacts; the draft-release upload explicitly excludes these artifacts.

At runtime, Electron's `process.windowsStore === true` disables release checks, electron-updater and the
tray update action. The package directory is read-only: resources are resolved from
`process.resourcesPath` (`app/resources` inside this package). Setup reads them through the native app,
stages the installer and versioned Linux Python under userData, resolves physical paths to account for
MSIX AppData redirection, then copies them into the existing stable WSL runtime directory. It never writes
to WindowsApps, and the service never points into the installed package.

For the WSL-enable reboot, Store builds keep the existing `userData/resume-wsl` checkpoint and skip the
virtualized HKCU RunOnce entry. After restarting Windows, **open Piper manually from Start**: startup reads
the checkpoint, installs Ubuntu if needed, rechecks prerequisites and continues the existing setup wizard.
The marker is removed only after a WSL 2 distribution is detected. No startup task or direct launch of a
WindowsApps executable is required. Non-Store builds retain their existing RunOnce behavior.

The full-trust package keeps `Start-Process wsl.exe -Verb RunAs` for the user-approved `wsl --install` command.
Real-machine verification remains required for that UAC transition, a clean WSL installation, reboot and
manual resumption, actual MSIX AppData redirection/staging, arm64 launch, Store certification and Store-delivered
updates. The CI launch check does not exercise those setup actions or provide visual sign-off.
See [AppX packaging](https://www.electron.build/appx/) and
[packaged desktop file access](https://learn.microsoft.com/en-us/windows/msix/desktop/desktop-to-uwp-behind-the-scenes)
for the packaging and runtime constraints.

## Tests: OS sandbox only

Do not launch the app against a real Piper for tests. Every test imports the existing sandbox guard.
Run these commands **outside** another agent/OS sandbox:

```sh
PIPER_REPO=/absolute/path/to/Piper
node "$PIPER_REPO/desktop/test/run.mjs" unit
node "$PIPER_REPO/desktop/test/run.mjs" e2e
```

The host harness invokes `scripts/piper-sandbox.py`, then `node --test` with absolute test paths. It extracts
only named PNG artifacts from the sandbox's output into ignored `desktop/test/shots/`; tests cannot write
the checkout. The underlying unit command is:

```sh
python3 "$PIPER_REPO/scripts/piper-sandbox.py" -- node --test "$PIPER_REPO"/desktop/test/*.test.mjs
```

For a display-less Linux host, use `xvfb-run -a node "$PIPER_REPO/desktop/test/run.mjs" e2e`.
E2E requires the prepared resources and the host architecture's Python vendor download above; it exercises
the shipped Python in an isolated app-data directory, including when using a fake installer.
For the additional agent-browser snapshot and screenshot (install the CLI before entering the sandbox):

```sh
PIPER_E2E_AGENT_BROWSER=1 node "$PIPER_REPO/desktop/test/run.mjs" e2e
```

Unit tests cover CLI precedence, attach/ensure/wizard decisions, authentication and redaction (including
split output chunks), D1 row states, D2 preselection, single extension consent in the installer (it takes one
`--extension`), the start offer (several may be loaded, Not now recorded by the CLI before the service starts, an older
core's fallbacks), the
Extensions window over piperd's API with the CLI fallback, D3 output, D5 checkpoints,
Podman/WSL commands, autostart formatting, tray counts/bitmap badge, updates and navigation. E2E launches
the real Electron with a fake HTTP service, fake CLI, fake installer and fake container commands in a temporary
home. It covers D1–D8, native-notification callback dispatch into the GUI handler, own-origin popouts,
single-instance focus, extension trust/untrust, the start offer at app start and from the offline Start Piper
(Not now / Load it before `ensure`), offline state and service survival after app quit.
The notification tests exercise the native Notification object's click listener and the main process's
transition notifications with the window hidden; a physical OS notification, its click and OS permission prompts
still require manual validation.

`test/linux-docker.sh` is an opt-in Ubuntu 24.04/Xvfb image that runs sandboxed unit/E2E tests and builds
x64 AppImage + deb. It uses its own container and never mounts a host Docker socket or home directory:

```sh
sh "$PIPER_REPO/desktop/test/linux-docker.sh"
```

## Test-only switches

| Variable | Purpose |
| --- | --- |
| `PIPER_DESKTOP_HOME` | Isolated Electron userData and log directory; activates test safety checks |
| `PIPER_DESKTOP_CLI` | Exact fake CLI path; an absent override never falls back to a user's CLI |
| `PIPER_PORT` | Fake service port; test mode rejects 17895 |
| `PIPER_HOME` | Isolated backend state and tokens |
| `PIPER_DESKTOP_INSTALL_SH` | Fake installer; bundled Python is still used |
| `PIPER_DESKTOP_PLATFORM` | Platform decisions in pure modules; does not emulate OS APIs |
| `PIPER_DESKTOP_NO_CHROMIUM_SANDBOX=1` | Chromium-only flag needed inside the outer OS test sandbox; never the default |

Test mode requires all isolation paths, a fake CLI/installer and an alternate port. Start-at-login is
in-memory in test mode. E2E fixtures also set a temporary HOME, XDG_CONFIG_HOME, PROJECT_PATH and PATH.
`PIPER_E2E_AGENT_BROWSER=1` enables the additional browser-tool check; `AGENT_BROWSER` can select its executable.

## Implementation notes and verification handoff

- D1–D5 keep the four-step rail; D7 and D8 use the designed separate layouts and viewport sizes. Generic extension
  metadata has no `Adds` field, so D2 uses the neutral text “Features provided by this extension”. Missing Docker
  is described conditionally; no Docker Desktop installation is inferred from a failed `docker info`.
- Tray › Extensions… lists every found extension with its state (loaded, found, origin changed, incompatible,
  failed) and lets several be loaded at once. While the service answers `GET /api/extensions`, Load and Turn off
  go through `POST /api/extensions/trust|untrust` and `POST /api/restart` (piperd re-executes itself, sessions
  survive; the window waits for the old socket to close and the new one to answer). Otherwise the CLI is used
  (`piper extensions trust|untrust`, `piper restart`); with a core older than extension API 2 the CLI path
  still turns the other extension off first, because that core loads one trusted extension only.
- Runtime output supplies installer phase hints. A failed installer reruns the same idempotent script, which
  skips already present components; a completed installer is not rerun when only service readiness failed.
- Setup log lives in Electron userData (`setup.log`), per the brief, rather than the illustrative Pen log path.
- Non-Store WSL bootstrap uses UAC and a per-user RunOnce entry without rebooting the computer; Store builds
  use the checkpoint on the next manual launch as described above. After reboot it installs
  Ubuntu if necessary and rechecks prerequisites. A distribution's first-run account setup and availability of
  systemd/user services need clean Windows VM validation; account creation is not bypassed or run silently as root.
- Native tray chrome, window decorations and notification layout belong to the OS. The existing web GUI is
  not restyled. Compare identical states/viewports against `design/png/` before visual sign-off.

- Notifications: the main process polls `/api/state` (5 s) and posts session transitions (waiting, attention, trust)
  and new confirmation cards itself, so they arrive with the window hidden or closed; a click shows the window and
  selects the session through the GUI's `#session=` link. While a Piper window has focus it posts nothing and the GUI
  notifies as in a browser; unfocused, the GUI's copy of those notifications is dropped (its inbox, CI and
  production notifications still go through). The tray number counts only blocking actions (cards, permission,
  trust, blocked, security); waiting sessions and the inbox have their own menu rows.
- macOS without a Developer ID: UNUserNotificationCenter rejects an ad-hoc signed bundle (Electron 45 emits
  `failed` with "Notifications are not allowed for this application"; `Notification.isSupported()` still says true,
  no permission prompt appears and the app never shows in System Settings › Notifications). After the first
  `failed` the app posts through `/usr/bin/osascript` (`display notification`, text passed as arguments). Trade-off:
  macOS attributes these to Script Editor (its own one-time Allow prompt), a click opens Script Editor rather than
  Piper, and they cannot be closed or selected by the app. A Developer ID signed build uses native notifications
  with click-through; there a denied OS prompt also ends in `failed`, so the fallback would still post. Test mode
  records the fallback instead of posting.

- Answers outside the window (`lib/cards.cjs`): a card from `queue.actions` (`p:<id>`, op `decide`) gets Allow only
  when the GUI's one-key allow would work: not `danger` (that includes `allow_domain` of a name of this machine), no
  `prompt`, no `always`. Deny is always offered. Answers go through `POST /api/pending/<id>`. A waiting
  session's notification has a Reply field (`POST /api/sessions/<id>/send`, blank text ignored). Notification
  buttons and reply are macOS-only in Electron, and the osascript fallback has neither, so the tray submenu
  (Allow / Deny / Open in Piper) is the path on every system.
- Machine menu (`lib/machine.cjs`): Start Docker tries `docker desktop start`, then Docker Desktop / OrbStack
  (`open -a`), then `podman machine start` (Windows: `docker.exe desktop start` inside WSL's PATH; Linux: also
  `systemctl --user start docker-desktop`). It then waits up to 2 min for `docker|podman info`. Start / Restart
  Piper runs `piper ensure` or `POST /api/restart`. Update Piper runs `piper update` and reattaches when the
  service restarted. Copy Diagnostics puts the app/OS line, the runtime state, `piper status` and `piper doctor`
  on the clipboard after `redact()`. During a restart or update the poll does not switch the window offline.
- Windows (`lib/windows.cjs`): extra windows load `?window=N` (2..99). The GUI namespaces only its view keys
  (last session, layout, grid, session workspaces) by that slot, so settings and logins stay shared. Their slots and
  normal bounds are saved in userData `windows.json` and restored after the first attach. Bounds outside every
  current display fall back next to the main window. They hide with the main window when offline and come back on
  reconnect.

### Running under the test sandbox

- macOS Seatbelt: Chromium ignores `TMPDIR` for its singleton socket, so the fixtures set `MAC_CHROMIUM_TMPDIR`.
  The sandbox closes LaunchServices, so a window never gets OS focus (the single-instance test asserts a visible,
  restored window instead), and `nativeTheme` switching does not reach the renderer (the theme test emulates
  `prefers-color-scheme`).
- Linux bwrap: `/tmp` is an empty tmpfs; the harness sets `PIPER_SANDBOX_X11=1` so the sandbox binds the Xvfb
  socket and cookie read-only. In Docker, bwrap needs `--security-opt systempaths=unconfined` (Docker masks
  `/proc`); `linux-docker.sh` adds it.
- Electron downloads its binary in `postinstall`: a test sandbox has no network.
- Every `wsl.exe` call uses `--exec`: with `--` the default Linux shell re-parses the command line and eats the
  backslashes of Windows paths. Windows CI runs `test/wsl-smoke.cjs` against the runner's real WSL.
- `linux-docker.sh` writes screenshots to `$SHOTS` and installers to `$OUT` when those are set.
- Screenshots travel through the TAP stream, which node --test splits into several lines; `test/shots.mjs`
  carries a length and an end marker and the harness reassembles them (a damaged shot is reported, not saved).

Not verified by these tests: clean Windows/WSL bootstrap, reboot and login behavior, Linux desktop integration,
privilege prompts, real installation/migration, physical notification clicks, signing, notarization and
downloaded updates. Do not treat a successful unpacked build as runtime or visual sign-off.
