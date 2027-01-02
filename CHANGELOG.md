# Changelog

Notable changes per release. A release whose notes say **ptyhost changed** needs `task piper:stop -- all` and
`task piper:open` once, which ends every running session. Every other update only needs `task piper:restart`, and
running sessions survive it.

## Unreleased

- **Tracks shows questions and tasks across projects and connected servers.** Answer questions, mark tasks Done or
  Won't do, or put either off. Tracks shows when the agent will get your update and lets you undo a task update
  while it is still queued. Everything that waits for an agent reaches it as one message, with the context of each
  question. An agent can reread its recently delivered task updates. The pane beside a session
  has separate cards for questions, tasks and Later. On the source computer, a moved session's points can be discarded.
  Verified in the Tracks and GUI suites and in headless Chromium at desktop and 390 px widths.

## 0.1.78 (2027-01-02)

- **Releases by themselves.** Once a day, or with a button in GitHub Actions, what stands under *Unreleased* becomes a release:
  `ci` passes on the release commit, then the tag, the GitHub release and the phone client follow. The desktop app is built when it
  changed, installed on all six platforms and only then published. `ci` also checks that the desktop app's copies of the core
  styles are current. Verified by `test_release.py`.

## 0.1.77 (2027-01-02)

- Phone: an approval card shown over the Agent takes taps. The Agent makes the detail it covers inactive, and the card was
  part of that detail: drawn on top, yet Deny and Allow did nothing, also after turning the phone to landscape (where they
  worked) and back. Verified by `test_approval_card_browser.py` (390 x 844, 844 x 390 and back).
- iPhone: after a rotation the app measures the screen again until it settles and drops a leftover page offset, which can
  put touch targets beside what is drawn. Needs a new mobile export and deploy. Verified by `mobileviewport.test.mjs`
  with simulated stale values; a real iPhone not yet verified.
- **Git staging and commits across filesystems.** Host `git_run` now imports verified objects on
  the repository's filesystem when Piper keeps its private Git directory on another volume.
  Regression tests cover staging, commits, interrupted imports and retries.

## 0.1.76 (2027-01-01)

- **The lead can carry a job for the whole project.** Told to "go through my issues about X and finish them", it used to answer that it
  sees no issues and may start nothing. It now reads the project's issues with their comments, every earlier session and line, and
  the project's Markdown documents, writes a plan you see in its view, and starts sessions (in their own worktree) and lines for the pieces.
  Your message that asks for the work is enough; to let it go on between your messages, switch that on under the new button
  **What it may do** in its view. It starts work in a sandbox only, never in a project that works without one, and at most three at once
  (Settings › Lead). The brief, the push, the merge request and the merge still wait for you. Every lead session is replaced once after the update.
  Verified by `test_leadwork.py`, `test_lead.py` and `lead.test.mjs`; how well a real model splits a job was not measured.
- **`.http` runs: an unfilled host stops before the run and says so.** An environment value such as `"domain": "!NOTSET!"`, which a
  project template ships, went to the HTTP client as a host and ended as "HTTP cookie broker refused an invalid update or
  destination", after an approval card. Now the run stops before the card, without repeating the value. Fixes #21. Verified by
  `test_httpclient.py` and with the real `ijhttp` (`http_e2e.py`).
- Docs: the time from the installer to the first session on a clean Ubuntu, and what an uninstall leaves behind (#3). Install,
  update from 0.1.74, first session and uninstall ran in a fresh Ubuntu 24.04 container; the database client also passed its
  live checks against Oracle Free and SQL Server 2022 (`dbprod.py`, all four engines).

## 0.1.75 (2027-01-01)

- **A worktree removed and added again no longer blocks Piper.** With the `.git` guard on and a session running in the same
  repository, renewing the record of such a worktree waited for its own lock, and everything that needs a repository waited with
  it. Taken from #39. Verified by `test_sessions.py`.
- Tracks, an optional module in development (off by default, in no preset, also for an existing home): with it on, a
  project session gets the tool `track`, except in the projects left out in Settings › Tracks, and records its
  questions for you, with their context, options and what it does meanwhile, and the work they belong to. They are
  kept per repository in `$PIPER_HOME/tracks/`, outside every sandbox, in an append-only log; the state is computed
  from it and survives a crash in the middle of a write. The text is bounded, secrets are removed and hidden
  characters made visible; a session cannot answer, reach another repository, close what another session opened, or
  see or propose the switch and the left-out projects. A left-out project that is renamed in Settings › Projects stays
  left out. An answer goes to the session that asked, once: a working Claude gets it from a hook after its next tool,
  any agent at its prompt (never into a half-written one or during a quiet window), and an ended session when it runs
  again; it also survives a restart of piperd. A question an agent only wrote in its reply can be found too, once you turn that on: when a turn
  of a Claude session ends without a reported one, the host's `claude` sends the closing message to Claude Sonnet,
  with your last prompt and the titles of recorded questions (after secrets are removed; no tools, no project), and
  records what the message leaves to you, marked as found and not as the agent's word. It recognizes what is recorded
  already, does not bring back what you dismissed, and settles what it found once you dealt with it in the terminal.
  Settings › Tracks switches this on and limits it (200 messages a day). It costs about 0.02 USD a message at list
  price, or uses your plan, and pauses at 90% of the plan. Replies wait for a reset or a higher daily limit. Tracks
  shows how many are unread and when the search resumes in your browser's local time. You can read the displayed
  replies once, continue until the displayed limit resets, or retry replies that repeatedly failed. Claude's full plan waits
  for its reset. One dismissible row in Needs you opens the notice. On 36 real closing messages it agreed with Opus
  on 34 about whether something waits for the user and missed none. Codex sessions are not read. The view **Tracks** shows the sessions of a repository with
  their open work and, in a panel you can widen, their questions: you pick an option or write an answer and see it
  saved, delivered and taken over; what you are writing survives the view's own updates, also when the question is
  closed meanwhile, but not a reload of the page. In a session's menu you choose who watches it: Tracks (from the start),
  the project's lead, or neither - never both, so a question does not wait in two places. The lead is offered only where
  the project has one. A session that goes under the lead asks nothing new in Tracks; its older questions
  stay there and their answers still arrive. The sessions that Lines and the lead start are not in Tracks at all. The project on the screen stays while you write. A question
  of a left-out project is not shown, and a log that cannot be read is said there. A question that
  blocks an agent is in Needs you until you answer it. An agent is still told to write its questions in its reply as
  well. Sessions started before the switch do not have the tool. Off, there is no tool,
  thread, file, route or `/api/state` field. Verified by `test_tracks.py`, `test_tracks_agent.py`,
  `test_tracks_answers.py`, `test_tracks_scribe.py`, `test_tracks_use.py`, `test_trackview.py`, `tracks.test.mjs` and the additions to
  `test_features.py`, `test_mcp.py`, `test_piperd.py` and `test_sessioncfg.py`; the view in headless Chromium against
  `serve.py --tracks` (1440 and 390 px and the phone layout, dark and light, keyboard, typing during a refresh). The search
  controls and dismissal were also checked in headless Chromium at 1440 and 390 px with synthetic replies. With a real
  Claude session in Hole: recorded questions and one it only wrote in its reply were answered in the view; the answers
  reached the session idle, between two commands of a running turn and after a restart of piperd, and it closed them. Not
  tried yet: a night of real work, Codex, companion extensions.

## 0.1.74 (2026-12-31)

- **A long Claude conversation shows its newest part.** Of a transcript over 32 MiB Piper read only the beginning, so the
  Conversation view, the lead, the issue state and the agent's own reading tool took old turns for the latest ones, and the
  token usage counted the first part only. The whole file is now read in bounded pieces. Verified by `test_digest.py`. (#37)
- **Generated commit messages, merge request drafts and the production check no longer ask the advisor model.** With
  `advisorModel` in your Claude Code settings such a call could pay for a second, dearer model too. Verified by
  `test_gitwindow.py` and `test_sessions.py`; the price of a real call was not measured. (#38)
- **`.http` runs: many stored cookies no longer stop every request.** When a site names its cookies anew each time, the stored
  ones outgrew one message to the HTTP client and each later run ended with "HTTP cookie broker refused…" before it sent
  anything. A request now gets the most recently set ones up to 48 KB, and a refusal says its reason. Verified by
  `test_httpcookies.py`, `test_httpbroker.py`, `test_httpclient.py` and with the real `ijhttp`. The report in #21 has the
  same message, but it is not known whether this was its cause.
- Desktop dependencies: `js-yaml` 4.3.3 (GHSA-2xrw-5p2q-h55j, high; the updater reads its release file with it), and for the
  build only `minimatch` 11.0.31 (GHSA-p9q2-3w37-w9wr, GHSA-69rp-mmxg-f33g) and `tar` 8.2.3 (GHSA-q375-c72j-q2hj). The
  SignPath action is 3.3. `npm audit` reports nothing.
- **Sessions can read and manage Production errors across projects.** With Production enabled,
  `production_errors` reads the latest report and `production_update` mutes, unmutes, resolves or reopens
  an item. Production has Resolve and Reopen buttons. A later check can report a resolved error as new.
  Verified by `test_prodcheck.py`, `test_mcp.py`, `test_sessioncfg.py` and `prod.test.mjs`.

- **iPhone: the header no longer sits under the status bar.** The exported page may cover the whole screen, but only its
  bottom edge kept clear of the system's area; when iOS laid it under the clock too, a session's title, Back and ⋯ were
  blurred and out of reach. Every phone screen now starts below the status bar. Needs a new mobile export and deploy.
  Verified by `test_mobile.py` and `test_imageview_browser.py` with a simulated 62 px inset; a real iPhone not yet verified.
- **"Terminal input may be missing" no longer follows an ended session into the continued one.** Opening an ended session
  replayed the agent's question about the terminal; the terminal's own answer was refused and counted as your lost key,
  and so did a key pressed after the end. The warning then also covered the new process after Continue. Such answers are
  now told apart from typing, and a new process starts without the old warning. Verified by `term-redraw.test.mjs`,
  `test_piperd.py` and in a browser with the real terminal, piperd and ptyhost.
- **Leads no longer crowd the overview and the pane pickers.** Led projects had a row for every project with a lead, also
  the idle ones, and a led session that waited stood there twice. Led work now stands once among the other sessions with
  the mark "led" or the lead's recommendation; a lead has a row only while it needs you, and one line counts them all
  (Open leads). "+ Add pane" and "Choose panes…" list first what waits for you, then your sessions with their project,
  the steps of a line under its name, and the leads last; ⌘K has the leads in a group of their own near the end.
  Verified by `lead.test.mjs`.
- **A paused lead says so beside Send.** In the chat beside a line Send was grey without a reason once you typed; the
  line above it now says that the lead is paused and resumes it. Verified by `lead.test.mjs`.
- **The conversation with the lead is a thread.** Your question is a heading and the answer is text over the whole width;
  only what waits for your word is a card. One Send with a choice of who answers (Ask the lead / Have it checked, which
  was Check it yourself), chosen anew for every question; a running check can be stopped there.
- **An answer of the lead shows at once.** While nothing else changed in Piper, `/api/state` stayed the same (304) and the
  chat beside a line went on saying that the answer is awaited. Verified by `test_lead.py`.
- **Verify asks first.** It stood right beside Show less, and one click started a session without a sandbox. Now a second
  click starts it (Start the check); Try again of such a check too. `<details>` in an answer of the lead is a fold, not
  text. Verified by `lead.test.mjs`.
- **A session's commit with a possible secret or a large diff asks you instead of being refused.** Since the commit card
  shows the exact content, a diff with something the masking hides or over 128 KB could not be committed at all. Now the
  card names the files, masks the values, shows a large file by its object ids only and always waits for your Allow;
  a change after the card still stops the commit. Verified by `test_sessions.py` and `decision.test.mjs`.
- **A production check that reports right after Piper's restart keeps its report.** It was refused until Piper's first
  tick 20 seconds later. Verified by `test_prodcheck.py`.
- **ptyhost changed** (optional: the fix works with the running one too). **"Terminal input may be missing" no longer
  appears when nothing is missing.** It covered the terminal after a reload or a restart whenever your last key was not
  Enter (a digit in a dialog, erased text, a draft), although every key had arrived, and also when only a focus or mouse
  report of the terminal was lost. It now asks only about keys whose delivery is not confirmed. Verified by
  `test_ptyhost.py`, `test_piperd.py`, `term-redraw.test.mjs` and with the ptyhost v11 source.
- **A recommendation of the lead has two answers: Send and Dismiss.** Its words stand in a field on the card, so you can
  change them before they go; the lead then sees what you sent instead. The name on the card opens the session. The score
  follows by itself: sent counts for the lead, dismissed against it, finished work you close counts for it, and closing the
  card of a question counts neither way.
- **The lead changes its own proposals when you say so.** It now sees its open recommendations with their words and rewrites
  them on the same card instead of telling you what to type; a click on the older card sends nothing. Newer words prepared for a
  line's session take the place of older unsent ones, also when you wrote about the whole project. When your message says to send them, Piper sends them to a
  session in a sandbox and shows the exact words under your message; to a session without one they wait for your click. The push,
  the merge request and the merge stay on the line's card.
- **A finished line shows what came after it.** Commits made on its branch after its last push stand under the summary, with
  what is not in the test branch, not pushed or not committed. "Review these changes" has another agent review only those
  commits; findings go through the same decisions as in the line, and nothing is pushed without the push gate.
- **Lines read more plainly.** The inner numbers of the gates (G1 to G8) are gone from the lines, the lead's view and the
  settings, which now name the gate. The timeline is folded inside the steps instead of a second list beside them. An
  approval card no longer covers the field where you write to the lead.
- **iPhone: the bullet of Claude's messages is a plain dot**, not a colour emoji.
- **Ask the lead's opinion of any session.** A session's menu has "Ask the lead's opinion…", also when the lead does not
  lead it: the lead reads that one session and answers in its view, with the exact words for the session when it should be
  told something. Asking sends the session nothing and does not put it under the lead.
- **The lead's score says what came of its advice.** The chip in its view counts how often a followed "go on" held up: the
  line came to its end and the work did not come back (returned later, or a red pipeline; the last such advice answers for
  it). Your agreement moved to its tooltip and stands on the chip only until some line shows a result.
- **The lead words the merge request.** At the push and at the merge request it writes the title and the description (and another target when you name
  one). They stand in the fields of the card, never over what you changed there, and go only with your click.
  Verified by `test_lead.py`, `lines.test.mjs` and `lead.test.mjs`.
- **Lines: a gate says in three lines what is different, what the lead advises and what happens next.** Everything else on
  the card is folded; what is wrong (not built, not fixed, over a limit, a check that did not answer) never is. The answers
  stay in sight while a long card scrolls, Stop and Take over moved under "⋯". The text the lead prepared for the agent
  stands on the card, can be edited and goes only with the answer that sends the work back; a Return without a text opens
  the note first.
- **Lines: one card finishes the line.** At the push you can agree at once to the merge request (title, target and
  description editable there) and to the merge into the test branch; "Only push" asks at each step as before. The agreement
  holds for the shown commit and target only: a red pipeline or one that was not seen, a conflict, another commit on the
  branch, here or on the server, or a failed step stops the line and asks, and the whole agreement is gone. The branch on the server is compared and the pipeline asked again
  before each act; one that runs once more is waited for,
  while a conflict or a failed step is shown at once. A first red pipeline then asks at L3 as well, and only you answer it. No level, setting
  or lead can give it, and a repository without a pipeline says that nothing checks the push. Lines open at a gate from an
  older version go on as they did.
- **Lead: "Done without you" lists what it did today by itself**, with the text it wrote and what it left to you and why,
  under what waits for you and above the conversation. The acts of older records are listed too.
  Verified: `test_linedeploy.py` (FinishTogetherTest), `test_lead.py`, `lines.test.mjs`, `lineover.test.mjs`, `lead.test.mjs`.
- **A line can be steered at any moment, by you and through the lead.** "Skip step" leaves out the step a line stands at,
  also while its agent works or never got its task: the analysis, the implementation once something is committed, the
  build, the review, a fix, or waiting for the pipeline. The gates before the push and the merge request say "Skipped on
  this line - NOT DONE". A working step can start anew. The push, the merge request and the merge are never skipped.
  Tell the lead in its chat "skip the review", "let it run again", "go on", "send it back" or "stop it" and it does so
  (`lead_line`); only your own open message covers that, never an agent's text, and what goes out stays your click.
  `lead_read` shows the session of the running step with any agent: its state, whether its task arrived, its question,
  its turns and the end of its terminal. A step that stands still is told to you at once.
- **A task that never reached the agent does not hold a line.** After 30 seconds the step starts once more in a new
  session; if that fails too, or somebody typed there, the line says it and waits for you. Verified by
  `test_linerun.py` and `test_lead.py`.
- **Nothing is typed into Codex's "Update available".** Piper took that screen for the empty prompt: the task or message
  was lost and its Enter picked "Update now". It now waits as at the trust dialog and says that the terminal asks.
  Verified by `test_directruntime.py` with the frame of codex-cli 0.179.0.
- **Your message wakes a lead whose session ended.** After a failed or ended session the lead waits up to 30 minutes
  before it starts another; what you write to it now starts one at once. Verified by `test_lead.py`, by the new section
  `LINES-LEAD` of `tests/piper-e2e/run.py` (a line led from the chat, also over an older ptyhost with
  `PIPER_E2E_PTYHOST`) and by a line played with the real Claude Code and Codex over ptyhost v9.
- **Sessions get their task again while an older ptyhost runs.** ptyhost outlives Piper's updates, and one from before
  v10 knows no input versions. Piper refused to type into every session there: a new Codex session sat at an empty
  prompt, the lead did not hear you, `host_run` and "Send now" failed, and after each restart every terminal was covered
  by "Terminal input may be missing". With such a host Piper again goes by your last key, as before the update; a draft
  in the prompt still stops it, and only input that really did not leave is asked about. Verified by `test_input.py`,
  `test_hostrun.py`, `term-redraw.test.mjs` and with the ptyhost v9 source.
- **Lines: step 3 builds what the branch changed, and a small fix no longer runs the suite over and over.** The step
  reads the changed files: a change that lies wholly in Node projects below the root (the topmost directory with a
  `package.json`) gets the host's isolated build of them, everything else the project's command, and a change in both the
  command and then the build, also where Piper runs the command itself; up to three Node projects, the others are named
  as not built. A `package.json` in the root changes nothing: the project's
  command stays its proof. A project with nothing to build says so in one sentence without asking Docker, and Return at
  a gate where nothing was built is refused, also as the lead's recommendation, instead of sending the agent to fix
  nothing. The implementation
  step is told to run the tests of what it changes while it works and the module's suite once at the end, and not to
  run the old code again to prove that a failure is old; a fix runs the tests of what it changes. Measured on a line
  whose one-file fix took 58 minutes, 45 of them in repeated suite runs. Verified by `test_linerun.py`, `test_lead.py` and `lines.test.mjs`.
- **Lead: powers per project.** A project's lead can be let to act without your click, one switch per kind of act, all
  off by default: send the next step inside the assignment, return unfinished work, let the agent fix a failed build,
  findings or a red pipeline, tell a session to hand over, start a work session (Lines › the project's settings › Lead,
  `POST /api/lead/powers`, the GUI token only; no session can read or propose it). Piper then does what your click would,
  behind the same checks, also in a session without a sandbox: it never clears text in a prompt, never answers a question
  in a terminal, and decides only gates that may be switched off - the brief, the push, the merge request and the merge
  stay yours. After two returns or fixes in a row, or eight steps without you, the next one waits for you; switched off it
  holds at once. What it did stands in the conversation ("Done without you"), on the line's timeline ("continued by the
  lead"), in the audit (`lead-act`) and outside the score. The new tool `lead_start` starts a session only in a sandbox.
  A running lead is replaced by one with the new tools at its next wake-up. Verified: `test_lead.py` (PowerSwitchTest,
  PowerLineTest), `lead.test.mjs`.
- **Lines: Piper runs and measures the project's build command itself.** In a line without a sandbox (Direct) the
  project's "Build and test command" is run by piperd in the line's worktree, not by the agent: the exit code, the time
  and the commit are Piper's own, the environment holds no secret of Piper or the forge, and a command that could not
  start counts as not run; G3 says when the worktree held changes not committed yet. Whether Piper runs it is decided by
  where the line's sessions really ran, all of them: a Hole line of a Direct project, or a line switched to Direct on
  its way, keeps it in the sandbox. Such a green build lets G3 be passed at L2 and L3; a red one always asks. In Hole the command
  stays in the agent's sandbox and its result stays "reported by the agent". `/api/lines/export` lists every build of a
  line (`builds`: measured by piper, host or agent, exit, seconds, commit) so lines can be compared. The help of the
  levels and gates in the project dialog now says what the code does: L2 and L3 pass these gates without the switches,
  and a gate switched off is passed at L1 too. Verified: `test_linerun.py` (LineCommandTest), `lines.test.mjs`.
- **Phone notifications wait 30 seconds.** A phone got one the moment any session finished a turn or asked, also while you
  sat at the computer. Now it hears only of what is still open after 30 seconds: not of a card or a question answered by
  then, a session that works again, or a finished turn you opened on any device (`POST /api/sessions/<id>/seen`, sent on
  real input with the session on screen; a window left open does not count). The mobile bridge needs a restart too.
  Verified by `test_mobilepush.py`, `test_waiting.py`, `test_piperd.py` and `mm.test.mjs`.
- **Lead: a choice it leaves to you comes with the words for the session.** A recommendation "your decision" for a
  finished turn now carries the exact words the session gets when you take the lead's choice ("Agree and send"); the
  tool refuses one without them, and a handover without them too. The lead no longer calls work finished while the
  session's last message asks you something or leaves items open: what the agent can do itself is "continue", the rest is
  your decision. A card with nothing to send says so, its Agree is "Agree, send nothing" and "Open the session" leads.
  Before, an Agree on such a card sent nothing and the session waited for good. Verified by `test_lead.py` and
  `lead.test.mjs`.
- **Lead: a question Codex asks is judged too.** Codex asks while its turn goes on, so its session stays "working"; the
  lead looked for questions only in a session that waits and never heard of them. Verified by `test_lead.py`.
- **Lead: a session that took the work over is led too.** When a led session hands its work to a new session, the new one
  goes under the project's lead by itself; taken out by you it stays out. A recommended handover says on its card that
  sending it starts a new session ("Agree and hand over"), and a session that handed its work over is not recommended
  for a handover again. A recommendation for a question the agent asks in its terminal opens that session ("Answer in
  the session") instead of an Agree that sent nothing.
- Lead confirms an empty prompt only for the message, session run and input
  version the user reviewed. Tests cover new input, changed text and waiting
  tasks. A terminal with two windows now counts only accepted keystrokes
  when deciding which window controls the size.
- Doctor checks the configured Podman engine using its own version field.
  Tests cover a Docker symlink to Podman, an unavailable engine and a visible
  file under a directory mask, which still fails the isolation check.
- The guide links to the desktop downloads in the README. A regression test
  checks that the guide does not pin a separate release.
- Hole startup no longer leaves the keyboard on hold when a CLI asks for
  terminal attributes, cursor position or focus reports during isolation
  checks. Tests cover focus changes before and after startup, the first
  keystroke, pasted text and recovery after refused user input.
- Notes keeps the file list in place when a note finishes opening. A browser
  test checks that clicking another note still works if the main note loads
  between pressing and releasing the mouse button.
- The project page now builds its download links from the same published
  release as the desktop updater. A missing installer stops the page build.
  Tests cover stale links, incomplete uploads and mismatched asset URLs.
- Hole settings checks reject incomplete files and only carry a blank
  file's approval over to the exact repair. Add excludes and domain changes
  preserve other writers' saves, including new files and Git ignore rules.
  Tests cover concurrent edits, replaced approval targets, the 1 MiB limit
  and permission retention.
- File saves validate the full destination under the selected folder and
  reject absolute paths, empty names and directory aliases before opening it.
  Git checks the checkout root and sets the process working directory
  separately from arguments. Tests cover ambiguous names, similarly named
  sibling directories, spaces and an executable search path with relative entries.
- Approval cards require an explicit boolean decision and expire under the
  same lock that accepts a decision. Tested local and forwarded requests,
  denials, duplicate fields and late replies.
- Remote delegation remembers an early Stop and checks receipts against
  the approved target. Tested reordered requests, conflicting receipts,
  summary-only results and cancellation during worktree preparation.
  Terminal submissions and approved stops stay bound to the reviewed run.
- Composer keeps the draft if the confirmed group changes. It stops sending
  to the remaining sessions after a change during delivery. Verified with
  client tests and a headless browser reading three test terminals.
- Local service installation retains explicit Hole CLI approvals and the
  local MVP profile across reinstalls. Protected Hole sessions carry CLI
  approvals through forks, switches and local child sessions. Verified
  generated launchd and systemd configurations, profile permissions and
  changes to the launcher during preparation.
- Clicking Send now keeps the matching terminal focused so a focus report
  cannot invalidate the confirmation. Verified the desktop and phone controls
  with a live test PTY and the transfer action in the client tests.
- Interactive Hole sessions can retain CLI permission prompts with
  `PIPER_HOLE_CLI_APPROVALS=1` and private, executable-only agent entries.
  Verified both launch commands, rejection of modified entries, persistence
  across reload and Hole 2.9.0 settings resolution for both names.
- Piper waits for a competing Hole CLI profile to attach before starting
  a different agent image. This prevents Hole's image cleanup from removing
  the other tag during startup. Tested cancellation while queued, profile
  changes while waiting and overlapping sessions after attachment.
- Desktop setup checks an existing Hole installation with `hole version`.
  Verified the command on 2.5.0 and 2.9.0, the setup row with 2.9.0 in a
  headless browser, and the missing-tool case in the setup tests.
- The client revision now follows imported modules, styles and the web shell.
  Static file validators use the served bytes. Verified that replacing a module
  with a different one of the same size and timestamp invalidates cached copies
  and that a change during the read cannot publish a mixed revision.
- Security settings now explain that each production database read needs its
  own approval. Verified the four required approval descriptions and the
  one-time read decisions in a headless browser.
- The local MVP first-session instructions now match the Hole-only selector.
  Verified the guidance against the available controls in a headless browser.
- macOS test cleanup now runs inside the test's Seatbelt profile. It can stop
  detached helpers while leaving other runs and host processes that read test
  files alone. Verified with a host reader, concurrent sandboxes, interrupts
  and helpers that ignore termination. The sandbox self-test checks the reader.
- Reviewed saves check the file displaced by the atomic exchange. A writer still
  holding that file can prevent its removal, including during rollback and Undo.
  On macOS the kernel can confirm a sole read-only open without a process scan.
  Tests cover an independent writer, an event observer and the save-to-symbol lookup time.
  Revert checks each reviewed version, and restore refuses a newly occupied destination. In-place writes
  preserve bytes added after creation or truncation and flag mixed content for inspection.
  Recovery keeps both journal versions across an interrupted move and does not replay
  a detected conflict. It saves ambiguous prefixes privately before resuming.
  Hidden saves, restore and Undo check the original file under a temporary
  permissions guard with a Linux write lease or a macOS open-file check.
  Linux keeps ordinary writers out even if the lease expires. A lease break
  interrupts the process doing the truncate if an owner restores write access.
  Recovery checks the protected mode and ACL and leaves uncertain changes for inspection
  in the private recovery directory. Verified with a blocked writer, lease
  revocation while the writer was stopped, a competing owner changing and
  restoring permissions, changed ACLs and a second empty save after process death.
  A competing open file can block a save. In-place writes remain non-atomic.
  On macOS, changing file mode alone no longer reopens the write window. Recovery
  identifies temporary ACL entries after a crash and preserves unrelated rules.
  If a writer defeats the guard, Piper warns on detecting the write. That
  external version may already be lost. Files keeps
  the warning when refreshing from disk and requires confirmation before overwrite.
  Verified with macOS and Linux filesystem regressions, independent writers,
  process interruption, a masked file in Docker and headless browser checks of
  conflicts, undo and rename.
- Case-only renames refuse an occupied hard link or a newly replaced destination
  in both project and external folders. A busy reader during crash recovery
  defers permission repair and prevents replay. A temporary owner-write grant is
  journaled before use. Verified with hard links, interrupted writes, concurrent
  permission changes and refreshed conflict views in the browser.
- A conflict while filling a reserved mailbox reply no longer leaves a completed
  read in the queue. Fresh empty reservations need no permission change or truncation.
  Verified with interrupted, completed and conflicted replies on macOS and Linux.
- Git push cards compare the requested source against the prepared tracking refs.
  With hooks disabled, LFS refuses matching pushes that could upload objects
  from unpublished branches. Explicit HEAD is retained alongside wildcard refs.
  Verified with local repositories and intercepted transport calls.
  Stop also guards LFS launch. Dry runs skip uploads. Staging accepts Git line-ending
  conversion while checking the reviewed bytes and attributes. A pending SQL preview
  without a row version cannot grant a later write. Replayed prompt events no longer
  acknowledge a later Enter. An uncertain host shell start retains its slot through
  manager restart. Verified with temporary repositories, SQLite, terminal tests and
  the browser's push approval card.
- **ptyhost changed**. PTY writes have process-specific receipts. A disconnect with uncertain
  input holds submission until the user checks the prompt. Composer preserves later edits
  and records in-flight messages before sending. Interrupted sends need a manual check.
  Replies keep the earlier draft and recipient through reload. Send now checks the
  session run and the input hold the user saw. On phones the terminal fits above the
  Send now strip from its first frame. Queued messages wait behind manual input.
  Phone editor keys use the visible selection even if the selection event is still pending.
  A host shell exiting while another opens no longer blocks PTY replies. Verified with
  browser caret tests and concurrent shell exit and subscription tests.
- PTY host v11 reports the preceding Enter. A delayed hook cannot release a
  second, unconfirmed Enter. Ambiguous submissions and hosts without those
  boundaries require Send now. Shell reservations survive a lost spawn reply
  and another disconnect before cleanup. Verified with a delayed hook and
  independent shell processes in isolated PTYs.
- Reviewed commits pin the checkout, symbolic branch, HEAD, selected content and index state.
  A concurrent checkout or stale review requires a new decision. Checked-file commits preserve
  a distinct partially staged version. The Git approval card shows the prepared change.
  Native Git approvals show only the selected changes. Hidden files require a separate
  decision with their exact Git versions and no private text. Staging and committing use
  private objects until the result is checked. A changed hidden input expires an add or
  stash approval. Pull checks the run and checkout again after fetching. Push uses the
  reviewed ref versions and destination settings, including non-current sources.
  Verified with the N-I13 Git matrix and browser approval scenarios.
  Opening a diff from Files resolves the selected path even while Git status is loading.
- Stop, exit and retry retire outstanding requests. File approvals compare the reviewed version
  before saving. A concurrent creation or replacement requires a fresh review. Phone editor
  keys use the visible caret or selection even before the selection event arrives. Laptop providers
  require matching versions on both ends to check the originating request. Host commands check
  the approved process and working directory and never retry automatically on missing output.
- Database exports identify the loaded page and column scope. Repeated JSON field names use
  positional columns and rows. An incomplete value blocks copying the affected data.
  SQL drafts survive refresh and navigation with a discard check. Pagination follows the
  last complete row even at the byte limit. Reviewed updates and deletes check the full
  matching row set again before writing. A delayed cancellation can no longer interrupt
  the next user of the same connection. Cancellation before COMMIT rolls the change back.
  Once COMMIT starts, the worker no longer reports a successful cancellation. Console
  cancellation stays within the selected session, even with matching tab names. A read
  timeout lets unrelated writes finish. Verified with the worker and manager suites.
- Added an opt-in local evaluation profile (`PIPER_LOCAL_MVP=1`). The daemon enforces the
  supported operations at the web and agent interfaces. A state poll in this profile skips Lines.
  Both this profile and `piper attach` omit GitHub mappings and recorded origins from repository links.
  HTTP tests cover these boundaries and normal repository links.
- Regression checks include real Git repositories, concurrent approval decisions, interrupted
  terminal input, file conflicts and browser exports from a disposable PostgreSQL database.

- Two manual timesheet entries submitted before the first reply keep distinct IDs. Audit handles
  separate actions in the same second. Approval paging reaches terminal questions alongside requests.
- Notes retries an interrupted read even when the file listing is unchanged. An unsuccessful command
  without diagnostics no longer clears the previous build's errors.
- Grid writes compare original Oracle dates and timestamps with explicit formats and simple
  PostgreSQL arrays as JSON. Unsafe array and time zone conversions require the SQL console.
- Rotating a phone restores the session header and Back button without waiting for another session event.
  When the relay bridge returns 503 during a burst, the phone retries only its read-only state poll
  once on the same connection. Cancellation still stops the poll and writes are never replayed.
- Returning from session commands restores the palette filter, selection and caret. New session keeps
  the selected checkout while refreshing branches and opens the host picker on the first click.
- Timesheet keeps unfinished edits during refresh and assigns a new row ID to work begun after a save.
  Production and Timesheet show pending updates and ignore superseded replies. Audit shows the UTC
  offset so two events at the same local time can be distinguished.
- Database previews label partial samples. Live Oracle tests verified the approval explanation, the
  unchanged rows before approval, the committed change and the result of replaying the same request.
- Jumping from a diff within the open file keeps the editor attached so the caret stays on the target line.
  Browser tests check the editor selection after the jump and disk contents after a move.
- Files keeps the selected line and column, refreshes images and search results after disk changes, and
  shows read-only permissions on open. Notes follows external edits. Diagnostics clears resolved errors
  on a clean build and supports keyboard navigation. Turn comparisons wrap long lines.
- Direct session links and browser history return to the requested view. Audit rows retain keyboard focus.
  The startup screen distinguishes a disconnected service from an empty queue.
- Database history keeps its results after a failed refresh. EXPLAIN supports subsequent pages and failed
  table descriptions report a failure. HTTP history ignores superseded selections.
- Git refreshes the visible index after external changes. Delivered review notes disappear from cached
  comparisons. Detached workspaces wait for the Electron window to close before returning.
- Headless browser checks cover the above interactions. Linux Electron tests and an Agent Browser
  workspace round trip under Xvfb verified the desktop change.

- Database grid writes preserve large integer keys through the worker, browser and SQL parameters. Reloads
  ignore superseded results and follow the selected primary key and column. Submit protects the pending batch
  until acknowledged. A delete checks the original row and rolls back the batch on a conflict.
- Keyboard decisions stay with the focused approval in Queue, Feed and floating cards. Notes requires fresh
  approval for a different folder. HTTP input and code cards show the SHA-256 of the approved bytes while
  previews remain scrubbed.
- Files keeps edits typed during a disk reload, checks the disk version on confirmed overwrites and reports
  read-only files on both manual save and autosave. Git keeps checked files separate from the staged selection.
- Verified adjacent BIGINT keys in SQLite, MySQL and PostgreSQL. Browser regressions cover delayed responses,
  competing approval cards, filesystem conflicts and a Git repository with different checked and staged paths.

- **Lines: the overview of a line answers what one looks for.** The summary, six phases (a step that failed stays red also
  when you went on), the open gate in plain words, then issue, branch, merge request, pipeline, build and test environment as
  the line recorded them, with "not checked" where nothing was. Steps, brief and timeline are folded, rare actions are under
  ⋯, and a row of the list carries the same phases. A failed build, a pipeline or review findings go back to the agent with
  one click; a note is optional there.
- **Lines: every line says how to try the change by hand.** The implementation and each fix write `.piper-line/try.md`:
  numbered steps, where to open it, what to click, what to see, what has to run first - or why it cannot be tried. The line
  keeps it, shows it at its end, and the project's new Test environment address (`test_url`) stands beside it.
- **Lines: after you tried it, the message for the issue.** A finished line from an issue asks what you saw
  (`POST /api/lines/<id>/tried`). When it works, the lead drafts the comment and you read, change and send it in the comment
  dialog; without a lead you write it there. When it does not, the line goes on with your words. Nothing is sent by itself.
- **Lead: a chat beside each line.** A question about a line, open or finished, is answered next to it (`POST /api/lead/ask`,
  the tool `lead_answer`); one the lead left unanswered is asked once more and then said to be lost, and a lead that rests
  says why. A led line that ended gets a last summary with a list of what is to be tried on the test environment; what
  nobody wrote down stands as not checked.
- **Lead: a partner that speaks first.** The lead watches every open line of its project by itself, and a finished one until you
  close it, also one that ended earlier when you go on in its sessions. Piper counts the signals without a model: a finished step, a second fix round, a compaction, a step without a sign of
  life for 15 minutes, a check that reported, and your turns in a line's sessions after its end (after 3, then every 5). What comes
  within two minutes is one message (`lead_tell`): what happened, what the lead thinks, what it proposes - or nothing. One that needs
  you is marked in the chat, the list and Needs you; Mattermost hears only that the lead asks. What you say is a conversation: every
  message is answered, also one about the whole project (the lead's own view shows it all together), and what you settled is not
  raised again. The words it prepares for the line's session go there only by your click (`POST /api/lead/send`). Upgrade: a message
  that waited for the lead at the moment of the restart is not kept.
- **Lead: it answers before it hands over.** `lead_delegate` takes `say`: what the lead sees in the record and what the session is to
  find out, shown at once instead of a bare "Handed to a session". Asked why the work goes in circles, it judges that itself first.
  A line's second review is named Review 2 among its tabs. A check's report is kept whole (it was cut at 4000 characters, which took
  the next steps at its end) and the chat shows answers as Markdown, a long one folded.
- **Lead: it hands over what has to be looked at.** `lead_delegate` starts a session of the line for a question you asked, and
  its report is the answer. "Check it yourself" starts a Claude session without a sandbox for that one question. Only the GUI
  token does it (`POST /api/lead/check`), it is refused under Strict security, and it shows as a tab beside the line. A
  running lead with the older tools is replaced before it hears anything new.
- **Lead: it tells you what came of the words you sent.** After "Send to the session" nothing followed until five more turns. Now
  the lead speaks as soon as the session is done with it, asks something or ends, and the chat shows that state under the sent text.
- **Lead: "Verify this answer" under an answer.** It was "Check it yourself" and sent only your question again, so the session did
  not know what to verify. It now gets the lead's answer too (`about` of `POST /api/lead/check`), quoted as claims to check and
  never as orders, and reports whether it holds. Your unsent text in the field stays when you click under a message.
- **Lines: a gate's buttons do what they say.** "Go on without fixing" at review findings and "Go on with the red pipeline" started
  the fix all the same. They now go on (decision `skip`) and the push and merge request gates say what was left. "Let the agent fix
  it" counts as a round. The lead's recommendation there is scored by what the decision does, not by its name.
- **Lines: a build that could not start is not a failed one.** A missing Docker image or engine reads "did not run", with "Set the
  test command…" (the settings propose one from the project's files) and "Run it again". The gate still asks.
- **Lines: an open gate is announced once**, as is a stalled step and the lead's question: in the app, by mobile push and in
  Mattermost, with the line's title and what is to be decided.
- **Lines: ⌘⏎ gives a gate's main answer** (your note, when you wrote one), and after it "Next" leads to the line that waits longest.
- **Models: the lead runs on `fable`, a line's implementation on `opus`** where nothing else is set (it was `opus` and the agent's own
  default). Both are aliases, so a new session gets the newest version. A model you set yourself stays.
- **Lines has its button on the left rail** with the number of lines that wait, as long as the module is on. It was only in All tools,
  so with no line open nothing of it was visible. Unpin it there and it stays away.
- **Lines: closing a finished line can end its sessions too**; a session beside its line has Stop. The project buttons above the list wrap
  instead of running over the line.
- **Lead: what it proposes is announced**, once, in the window, on the phone and in Mattermost: a recommendation for a session and the words
  it prepared for one. Before, only gates, stalled steps and its questions about a line were.
- **Lines: the steps the lead writes stand on the card "How to try it by hand"**, not only in the conversation. When the session finds what they
  lack (addresses, counts), the lead writes them anew; "Ask for them anew" asks for it.
- **Lead: a restart of piperd no longer throws away a waiting recommendation** as "outdated"; one lost that way comes back.
- **Lead: a text typed and deleted again no longer blocks "Agree and send".** Piper sees that keys were pressed in the session, not whether
  text is left. The card says so and offers "It is empty, send"; a dialog or a running turn still refuses.
- **Lead on a phone: its view scrolls.** A long recommendation ran over the tab bar and there was no way out. Its buttons say what they do:
  "Agree and send" and "Agree, send nothing".
- **Lines on a phone: a tapped line comes into view.** It opened below the list, out of sight.
- **Terminal: the size belongs to the device you are at.** A computer window left in the foreground took the terminal's width back from
  a phone, which then showed lines cut off on the right. A window nobody touched for 30 s follows the other device, also when all
  reconnect after a restart; a tap, a click or a key takes the size back.
  piperd refuses a resize of a window nobody uses while another holds the size, so a window still open from before an update cannot
  take it either.
- **Terminal: any file can be dragged onto a session** (or copied in the file manager and pasted), not only an image. It
  is stored in the session's own directory, not in the project, and its path lands at the prompt without Enter; several
  files go at once. The file keeps its name and extension (`…/piper-drop/1a2b3c4d-report.xlsx`). The terminal shows that it
  takes the file. A resumed session keeps the files it was given. A folder is refused with a hint. Up to 50 MiB (an image, and a session on a server: 10 MiB). In Piper
  Desktop a file of the session's own checkout is not copied, its path is typed. `POST /api/sessions/<id>/drop` takes `?name=`.
- **Terminal: selecting with the mouse copies in Codex too**, and in a host shell. Codex runs without the alternate screen
  and leaves the mouse to the terminal, so its selection never sent the OSC 52 that Claude Code copies with. The release
  now copies the terminal's own selection, also when it ends outside the pane. Both verified by `gui.py --clipboard-only`
  (a real pointer, clipboard and file drag in Chromium), `term-copy.test.mjs`, `test_drop_any_file_keeps_its_name`.
- Terminal links: attachments the agent lists under each other (`[image] path (143KB)`) open one by one. Names of the
  same length were taken for one path wrapped over several rows, so a click said that the glued path does not exist.
  In a narrow pane, where the path and its size wrap each in its own column, both rows open the whole path.
- **Lines: the brief at the first gate reads in the order of the decision.** The Summary, then the questions for the human,
  each with its recommended answer in front and the reasons folded, then Requirements, files, verification and notes under
  their headings with counts. It was raw text in a box 200 px high. Answer differently starts the reply in the note that
  Return sends. A question without a recommendation says that it needs an answer, a brief longer than the card says it is
  cut, and one written with other headings is shown whole. The intake step is told to write it so, and the implementation
  that Continue accepted the recommended answers.
- **Lines: a session opens next to its line.** A step's name and the header's Session show the session's own terminal beside
  the rail, half and half, with a splitter as in the grid (double-click evens it). The list of lines stays and folds to a
  strip like the session queue (its button, ⌘B). The line's other sessions are one click away, Open on its own leads to the
  whole session view. On a phone the session opens on its own.
- **Lines: a line starts with where it stands.** The lead writes one paragraph of three to five sentences with every
  recommendation (`lead_recommend` takes `summary`): what happened, what is happening now, what is left. Under it stands
  what moved since. A line without a lead says the same from its record.
- **Lines: an open line is one row in the session queue.** Its sessions unfold under it, named by their step; they have no
  rows of their own and a finished turn of theirs is not your turn, unless the agent asks or you took the line over. The
  line stands where it waits for you, else under its lead, else in Running (`/api/state` `lines.items`).
- **Lines: a finished line can be closed** (its row's ×, Close in its header, `POST /api/lines/<id>/close`). It leaves the
  list, its record, branch and sessions stay; "show them" at the end of the list brings it back, and so does its next part.
- Lines: next to a session the names of the steps stay whole; what happened goes under them.
- Lead: a record without one of its fields is read with an empty one; it stopped the lead.
- **Lines: a start that waits or cannot work says so.** A question Hole asks in the terminal before the agent runs (trust
  this project, an update, a rebuild) puts the line among what waits for you and names the question; it looked like work.
  A target branch the server does not have is refused in Start a line instead of stalling the first step, the message says
  whether the line or the project's settings named it, and a line without a worktree yet can have its target corrected.
  The running step opens its session from the rail and from the header, also before the line has a writer.
- **Lines: a project's settings can be reached to the end.** The dialog cut its form off at the window's height, so the
  branches, the models and Save could not be reached. It scrolls now, Save stays in sight and the branches come before the gates.
- **Lines: Start a line offers what New session does.** The issue comes from the same list (search, `#number`, a pasted
  address, also of another project with lines), the text next to it is what the human adds, and the agent, the review
  agent, Hole or Direct, the Hole options and the target branch are chosen for that line, prefilled from the project.
  The host reads a picked issue itself, so its title and address never come from the browser, and refuses at the start
  what cannot run (an agent switched off or not installed, Hole options in Direct, Direct under Strict security).
  A line shows what it works with and lets it be changed between steps (`POST /api/lines/<id>/setup`); another agent or
  sandbox starts a new writer session. The sandbox and its options are also a project's defaults, and the empty view
  leads to the first line. Only the GUI token can choose them; an accepted proposal works as its project is set.
- **Lines: what real lines in Hole and in Direct found.** A step that reports without the file it should leave (the brief,
  the findings, the build's result) is asked for it once instead of ending with nothing. A Direct session that stops at
  the CLI's login or trust question says that the line waits for you; it looked like work. The empty view no longer
  stays at "Loading…".
- Hole Codex sessions now use the same GitHub MCP flag as Claude for both private and host Codex homes.
  `github_pr` names the head commit (`head_sha`) and `github_runs` can list the runs of that commit only.
  Verified by `test_codexcfg.py`, `test_github.py` and `test_mcp.py`; not tried in a real Codex session yet.
- Lines, an optional module (off by default, in no preset, also for an existing home): the foundation of a line that
  takes one task from an issue to a merge request in fixed steps with gates a human decides at. This first part adds
  the switch, Settings › Lines (the project list and the sub-switches, all off), per-project levels L0–L3 and
  switched-off gates (`POST /api/lines/project`), the line's state machine and its record in
  `$PIPER_HOME/lines/`, and the shadow mode: a line of a shadow project only records the steps and gates it would
  run, in its own timeline and in the Feed while that is on, and starts nothing. Off, or on with no project listed,
  nothing exists: no thread, no file, no `/api/state` field (off, the routes are 404). The gates for the brief, the push and
  the merge request cannot be switched off by a level, a project setting or a hand-edited file, and no session can
  see or propose any Lines setting (`settings.AGENT_DENY`). Verified by `test_lines.py` (state, board, feed, queue,
  threads and files compared with the module off and with it on without a project; mandatory gates; round limits of
  the automaton; untrusted issue text) and `test_features.py` (off for a new home, an existing one and every preset).
- Lines: the engine and the view (still off by default). A line of an enrolled project now runs: each agent step is
  an ordinary session in the line's own worktree, its result is read from handoff files and the repository, and
  every gate shows what the host found (commits, changed files, the build's log, review findings). The push and
  the merge request happen only behind G5 and G7; a build the agent ran is marked as reported by the agent, not
  verified by the host. A line waiting at a gate for 10 minutes stops its writer session and resumes it on the
  decision; a session a line holds at a gate does not count against a manual start. Extensions can give a step's
  text, run the build, name the merge request's target and add evidence (`LINE_TEMPLATES`, `LINE_VERIFY`,
  `LINE_MR_TARGET`, `LINE_EVIDENCE`). The Lines view lists the lines by what they wait for and shows one line as a
  rail of steps with the open gate's card and the timeline; a gate is a row in Needs you that opens the line, and a
  line's session carries a "Line" chip and the line's steps in its header. Verified by `test_linerun.py` (the whole
  path with a fake agent over a real repository, fix rounds, restarts, limits, the hooks, the module switched off
  mid-run) and `lines.test.mjs`; not yet exercised in a browser or with a real agent.
- Lines: the first run through a real piperd found four defects. A writer whose sandbox was still shutting down at
  the gate's decision was replaced by a second, fresh writer instead of being waited for; a step whose session
  start waited for the human (preflight findings of the new worktree) stalled the line; the "Start a line" button
  of the inbox passed the issue as the browser saw it, so the line's sessions were never bound to the issue (the
  host now reads the inbox item and refuses a project that is not mapped to the issue's forge project); and below
  900 px the list of lines overlapped the open line. `tests/piper-e2e/run.py` has a `LINES` section (a real piperd,
  sessions and worktrees, the echo-only CLI played by the test, a fake forge: shadow, the whole path with one fix
  round to a draft merge request, a line from an inbox issue, the module off before and after) and `serve.py
  --lines` seeds lines for the browser. Verified by that section (35 checks), `test_linerun.py` and headless
  screenshots of the Lines view at 1440 and 390 px against the chosen mock; not yet exercised with a real agent.
- Lines: events (Settings › Lines › "React to pipeline and review events", off by default). A line that waits at the
  merge-request gate or finished within a week is asked about on the forge by the line worker: a red pipeline of
  its branch or new comments in its merge request become a proposal - a card in the line's view and a row in Needs
  you. Nothing happens without the card: "Fix it" sends the line through fix, build and tests and the push gate G5
  again (a finished line ends without a second merge request), "Dismiss" only closes the proposal. The comment's
  text is never read by the host or put into a prompt; the step's handoff file names the merge request. With the
  switch off no forge request is made and the worker does not run for finished lines; saving the switch wakes the
  worker even when no GUI is open. Verified by `test_lineevents.py`, `lines.test.mjs`, the `LINES` section of
  `tests/piper-e2e/run.py` (47 checks; the fake forge's call log shows no request while the switch is off) and
  headless-browser screenshots of the proposal card at 1440 and 390 px.
- Lines: the project conductor (Settings › Lines › "Project conductor", off by default). When the inbox poll finds
  a new assignment, mention or somebody else's comment in an issue of a project that has lines, the conductor -
  plain code, no model and no session - proposes to start a line from it: a row in Needs you and a card in the
  Lines view ("Start the line" / "Dismiss"). A proposal starts nothing at any level. For those issues it replaces
  the inbox's "analyze only" automation, so an issue is not analysed twice, and the automation does not catch up on
  them when the conductor is switched off again; merge requests, projects without lines and shadow projects keep
  the automation. An issue that already has an open line gets no second one, and what was in the inbox before the
  switch was turned on proposes nothing.
  Verified by `test_lineconductor.py` (the inbox poll over a fake forge, the switch on/off/on, a second line
  refused, a shadow project; and a level switched in the middle of a line changes only the gates that can be
  skipped), `lines.test.mjs`, the `LINES` section of `tests/piper-e2e/run.py` (57 checks) and headless-browser
  screenshots at 1440 and 390 px.
- Lines: the scheduler (Settings › Lines › "Queue and budget for line steps", off by default, with "Agent steps of
  lines at once" = 2 and "Hold line steps from this plan usage (%)" = 70). With it on, an agent step of a line
  waits - and the line says why, once - while two agent steps of other lines run (the longest-waiting line goes
  first), while fewer than two session slots are free for a step that needs a session of its own, while the plan
  limit of the step's agent is at or over the threshold in a window that has not reset (the reason names the reset
  time; a limit that is not known holds nothing) and during a Quiet window. A session you start yourself is never
  asked. The agent of a step stays the project's setting; a model per step is not offered. Verified by
  `test_linesched.py` (each rule, the off state reading nothing, a manual start passing while a line waits) and the
  `LINES` section of `tests/piper-e2e/run.py` (the queue over real sessions); the plan-limit rule is exercised with
  the limit numbers faked in the unit tests only.
- Lines: what an independent review of the branch found, each with a regression test (`test_linerun.py`
  `LineReviewedTest`, `test_linesched.py`, `test_lineconductor.py`). A push the agent makes by itself after the
  line's own push now opens the scope gate (the line remembers the commit it pushed). Continue at the scope or
  manual gate, and a take-over, keep what the step found: the findings reach G4 and the fix round runs. A findings
  file that is neither findings nor `No findings.` is trouble on G4 and is never skipped as "no findings";
  `[critical]` is read. Shadow mode switched on, or a project taken off the list, holds a line that already runs.
  A prompt the human types into a line's session - in the terminal too, not only from the Composer - opens the manual
  gate; one typed while the line waits at a gate opens it before the next step (the push and the merge request, whose
  gate has just approved an exact commit, go on). A key that only answers the agent's own dialog opens nothing. A
  Quiet window makes a step typed into the live writer wait instead of stalling the line. Scheduler: the two free
  slots count every live session (as the inbox automation does), and a step that became ready later no longer
  passes a line that waits for a place. Conductor: events older than the moment it was switched on stay
  with the inbox automation instead of being marked handled.
- Lines: a line no longer waits for the slot its own idle session holds (that session is stopped and resumed when
  needed), and such a session of a waiting line gives way to a session you start, as one at a gate does. A line
  whose project was the only one on the list and was taken off still takes its running step's report and stays in
  Needs you. A build or review result from before a take-over or a scope gate is marked as not made again and its
  gate is never skipped (`test_linesched.py`, `test_linerun.py`).
- Lines: the context panel of a line's session shows the steps of the line (section "Line", with "Open") instead of
  the guessed issue workflow, which stood at "0 of 6" beside a line at its third gate (`lines.test.mjs`; checked in
  a headless browser at 1440 and 390 px).
- Lines: the open ends of the module. **Model per step** (Settings › Lines › the project): analysis, implementation
  and review each take a model name for the agent's `--model`; empty means `opus` for the analysis and the review
  when Claude runs them and the agent's own default otherwise, `inherit` the agent's own default. A name of the
  other agent's models is not passed on, and no session, tool or HTTP field can set a session's model. **Tokens**:
  the rail and `GET /api/lines/export` give the model and the tokens of each finished agent step from the agent's
  transcript (main conversation only); a step that cannot be read is counted as unknown, never as zero.
  **Requirements**: every gate after the brief lists its numbered requirements with what the agent said about each
  in `.piper-line/status.md` - always marked as reported, never as verified, and without effect on any gate.
  **News in an issue** that already has an open line becomes a proposal on that line: at G1 the brief is written
  anew, later it is worked in, built, reviewed and asked about again. A step whose agent stopped on a used-up plan
  limit waits for the reset and then asks to be run again.
- Lines: fixes. A push with the Git panel's own button opened the "outside its scope" gate instead of "changed by
  hand"; a session given up for a session you start could get the line's next step at the same moment; a remote not
  called `origin` was not watched for pushes; `No findings.` above a finding in another form counted as none; a
  prompt you sent while piperd was down was not noticed, however long it was down; stopping a line left its proposals
  in Needs you; an event whose proposal could not be stored was still marked as handled in the inbox. A writer session
  stopped for a session you start and resumed later never got another step and the line waited for good. Your push
  excuses only the commit it put on the server (the audit's `git-push` now names it), from any view of the worktree;
  a reservation written as prose beside `No findings.` counts as unread; news of an issue is given to a returned step again
  until it was reviewed; a shadow project's news stays with the inbox automation only; the
  brief's Summary, which becomes the merge request's description, no longer carries remarks about handoff files.
- Desktop: the startup panel's copy of the core's status texts lacked the sandbox-image step ("Building the sandbox
  image"); desktop CI runs only on `desktop/**` changes, so the copy fell behind. `desktop-shared-copies.test.mjs` now
  fails core CI whenever `text.js`, `restartview.js` or `restart.css` differ from what `prepare.mjs` copies.
- Desktop: Electron 45.0.0 → 45.8.2 (the 45.x patch line with the Chromium security fixes since October). The
  desktop lockfile no longer resolves the versions GitHub reported: the shipped updater's semver moves to 7.8.6
  (GHSA-rfgr-cjwv-66j6, through an override, as electron-updater 6.8.11 still asks for `~7.7.3`), and the build-only
  minimatch to 11.0.20 and tar to 8.1.12 (the node-tar symlink-escape and PAX advisories; electron-builder 26.18.0
  still asks for tar 7). glob 7 stays, only electron-builder's own dependencies use it. Dependabot now also proposes
  npm updates for `desktop/`. Verified by `desktop-dependencies.test.mjs` (floors per lockfile entry, the real
  electron-updater loading the patched semver), the desktop unit suite, `npm audit` and a macOS arm64 `npm run pack`
  whose toolset archives electron-builder extracted with tar 8.
- Lines: a finished line can be gone back to. **Continue the line** (`POST /api/lines/<id>/continue`) on a done or
  stopped line starts its next part - a change request, a deployment to prepare - with a fresh writer, a new brief and
  every gate again; the earlier parts stay in the record, folded in the rail. The line works where the earlier work is: in
  the same branch and merge request while that is open, in a new branch from the target once it is merged there (a
  squash merge too), in the same branch with a new merge request when it was closed. A merge of the branch into another
  branch, such as a test branch, does not count as the end of the work and is only named at G1; an open one is no longer
  adopted as the line's own at G7. A removed worktree is made again. A forge that does not answer, diverged branches or
  uncommitted files stall the line with the reason. Commits of an earlier part that were never pushed are named at G1
  and stay in what the review and the gates before the push show. A part with nothing to change is closed at G1. News in the issue of
  a finished line is a proposal on that line instead of a second line; a second open line of one issue is refused.
- Lines: a line of an issue works in a branch named as GitLab names it (`<iid>-<title>`), and every new line starts from
  the fetched target branch instead of what the project's checkout has now. The target is a project setting
  (Settings › Lines › the project › "Target branch"). An issue's existing branch is offered when a line is started and
  never taken silently. A finished line's merge request is watched until it is merged or closed, for 90 days at most.
  Verified by `test_linelap.py`, `lines.test.mjs`, the `LINES` section of `tests/piper-e2e/run.py` (78 checks) and on a
  separate instance with a real agent and a fake forge: a record of the previous version aged by 14 days, with its
  worktree removed, continued after each state of its merge request; headless screenshots at 1280 and 390 px. Not
  exercised: a real GitLab or GitHub.
- Plan usage: when the login on this computer expired and the last numbers are over 40 minutes old, the row under the
  sessions says "login expired · run claude" (Codex: "run codex login") instead of showing the old percentage; the
  strip tile shows the alert. The detail keeps the last numbers with their age and says where to run the command: a
  login used on another server does not renew this one. Verified by `limits.test.mjs` and headless screenshots.
- Lines: what an ordinary week of issues needs (still off by default, in every preset). **A test branch**: a project may
  name one (Settings › Lines › the project › "Test branch"); after the merge request a new gate G8, which no level or
  setting passes, asks whether the forge is to merge the line's branch there too. It merges exactly the commit the gate
  showed and keeps the branch, so a change request goes on in it; a conflict or a refusal comes back to the gate, and a
  repository that deletes merged branches is refused. **An issue without a change** is no longer the error "no commit":
  G2 says that nothing was changed and the line is finished there (or at G1). **An agent's question** in the middle of a
  step is shown on the line and counted as waiting for you; the line no longer stalls after five minutes of silence,
  your answer is not taken for work by hand, and the gate after that step always asks. **A target branch nobody set** is
  said at G1, and when most of the merged merge requests went to another branch the line does not start until it is
  set. An issue of a forge project that is not mapped is refused with what to do about it. The writer session is kept
  for 45 minutes at a gate (was 10). Verified by `test_linedeploy.py`, `lines.test.mjs` and the `LINES` section of
  `tests/piper-e2e/run.py` (88 checks, a merge in a real bare repository behind a fake forge).
- GitHub: review threads of a pull request. `github_pr` now also returns `review_threads` (thread id, path, line,
  resolved, outdated, who resolved it, the comments in order; a cut list says so, and so does
  `review_threads_error` when GitHub does not give the threads), `github_comment` with `thread_id`
  replies in one, and the new `github_resolve` resolves or, with `resolved: false`, reopens it. A thread's id is global
  on GitHub, so it is accepted only for a thread of the pull request and repository the call names, checked before the
  card; the card shows the file, the line and the start of the thread's first comment. Replies follow the GitHub
  comment switch, resolving the pull request switch, as with GitLab. GitHub Enterprise uses `/api/graphql`.
  Regression tests in `test_github.py`, `test_sessions.py` and `test_mcp.py`; reading, replying, resolving
  and reopening tried with a Claude session on a real pull request, not on Enterprise Server.
- Lead, an optional module (off by default, in no preset): one lead per project watches the sessions and lines you put
  under it and recommends what to do when a turn ends, an agent asks or a gate waits. **It only recommends**: nothing
  is sent, decided or stopped by it, and a gate never waits for it. The queue has the group **Led projects** with the
  lead and its work beneath; its view shows the open recommendations (Agree, Disagree, Send it), the led work and how
  often your decision matched, and a gate in Lines shows the recommendation above its evidence. A recommendation is
  tied to the turn or gate it judged and disappears when that is over. The lead is an ordinary Claude session with
  three tools (overview, read, recommend) and nothing else: no built-in tools, none of your MCP servers, account
  connectors, plugins, hooks or CLAUDE.md; it reads the conversation and the Markdown documents of the led work, not
  the code. It is woken by events only, batched, at most a set number of times a day, and Piper replaces its session
  after a limit. It takes no session slot and a Quiet window does not wait for it. A session of its own that ends by itself keeps the work, says why and is tried again later. The
  switch, the projects and the model are set by a human only (`settings.AGENT_DENY`).
- Git window: removing a worktree deleted the files git ignores there (`.env`, local settings) without a word, because
  `git worktree remove` does. Piper now lists them, single files before whole folders, and removes the worktree only
  after a second confirmation; `POST /api/git/worktree` answers `{removed: "", ignored}` until it gets `force: true`.
  Uncommitted changes still make it refuse. Verified by `test_gitwindow.py`.
- Sessions: Piper counts how often a Claude conversation was compacted (`compactions`; for Codex it is not known and
  not shown as 0). Verified, with the lead, by `test_lead.py`, `lead.test.mjs`, `test_feed.py` and on a separate
  instance with real direct sessions: a question, finished turns and three gates judged, a recommendation sent, a
  decision scored, headless screenshots at 1280 and 390 px. Not exercised: the lead in a Hole session, its replacement
  after a real plan limit.

## 0.1.73 (2026-12-21)

- Hidden properties, follow-up to 0.1.72: overriding a key that exists in a hidden file is forbidden as a way around
  hidden files or approval, so a new local stack's generated properties stay allowed as before. A new key in a
  project's versioned non-secret file now needs `properties_keys` to show it is absent from the hidden files it would
  override; without that check (no Piper tools) the agent reports instead. Verified by `test_sessioncfg.py` /
  `test_codexcfg.py` and a headless Claude run against a stub `properties_keys` / `properties_set`: a hidden key is
  changed only through `properties_set` (a declined write is reported, no override file), a new absent key goes to the
  project's versioned file, and without the tools nothing is written.

## 0.1.72 (2026-12-21)

- Session instructions (Claude and Codex) on hidden properties now name the behaviour instead of one project's directory:
  an agent must not introduce a visible replacement or later-loaded propertyfile, change the loading order or remap an
  environment to get around hidden files or approval, and never overrides a key that exists in a hidden file. A
  versioned file for non-secret settings that the project itself already introduced and loads may receive new
  non-secret keys through a normal commit and review. Verified by `test_sessioncfg.py` and `test_codexcfg.py`
  (generated private/host Claude and Codex instructions).
- With the GitHub module on, a number in the terminal or the conversation opens where the repository lives. `#N`,
  `issue N` and `owner/repo#N` always went to GitLab, so a session of a GitHub repository opened a GitLab address or
  said "No GitLab project is configured". The session's repositories decide (its trusted origin, or projects.json): on
  GitHub `#N` opens the issue or pull request, also on a GitHub Enterprise host and for a repository the output named by
  a GitHub URL. A session that has both forges offers a choice, `!N` stays GitLab's there. Sessions created before the
  module was on are covered: `/api/state` names the repository of each checkout's recorded origin (`repo`). For a
  session on a server that server's module decides. With the module off nothing changes. Verified by
  `references.test.mjs`, `test_sessions.py`
  (`test_recorded_repo_names_the_repository_of_the_trusted_origin_without_git_or_lock`), `test_piperd.py`
  (`test_state_names_the_repositories_of_a_project_for_the_links`) and clicks in headless Chromium over a stand-in API.

## 0.1.71 (2026-12-17)

- Settings → Sessions → Global agent → Runtime now applies to every start of the Global agent. The GUI's start
  (⌘0 with the Feed off, the palette's "Start the Global agent") sent the project sessions' default runtime along,
  so the agent ran in Hole although Direct was saved; a start queued for a quiet window did the same. The daemon now
  takes the runtime from Settings only, also when a request names Direct while Hole is set. An ended agent that is
  resumed keeps its runtime. Verified by `test_directruntime.py` (the GUI's request and queued starts, both ways).
- Servers: a Hole session started on a server can get the environment files of this computer (Settings › Sandbox ›
  Environment files). Server setup mirrors only the setting, so the server looked for a file it does not have and every
  start went on without the variables. Settings › Servers › a server with the Piper service has a new switch, off by
  default: every variable of these files (they are read again at each start) and the references of this computer's Hole
  settings `environment` (`"GH_TOKEN": "$AGENT_PAT"`; without one a sandbox would not see the value) go to the server with
  the request that starts the session, over SSH stdin, and only after its identity and its service were verified on the same connection. The server's
  Piper keeps them in memory, on that session, until its start is over: not in a file, log, audit entry or reply, which
  hold names only. A variable that a library or include path uses shows up there as a path, as on this computer.
  Create, Retry, Approve, Continue, Resume, Fork, Import, Switch agent, the inbox, the production check, a review's new
  session, the Global agent, Move to server and delegation (its approval card names the number of variables) carry them.
  A session an agent on the server proposes, one from the Quiet window queue or an automation, and a start that does not
  pass through this computer get none; when the session had them before, its bar and its row say so. Direct sessions and
  SSH-only servers never get them. An entry of the Hole settings without such a reference stays here; text around a
  reference travels with the composed value.
  The server's own environment files win on the same name, and its isolation rules apply as before. Two starts at once
  never see each other's values. An unreadable file, or a service without this version (use Update service), refuses the
  start and says why. Checked with two separate daemons and the real SSH peer (stand-ins for ssh, Hole and Docker),
  against the previous service too, and by a search for a planted value in everything the server wrote; not yet on a
  real server with a real Hole.

## 0.1.70 (2026-12-16)

- Database console (read-write): a transaction the server ended itself is no longer shown as open. MySQL commits
  implicitly around a DDL (`ALTER TABLE … ADD INDEX`, `CREATE`, `TRUNCATE`…, also one that fails, including on a
  metadata-lock timeout), `LOCK TABLES`, a typed `BEGIN` / `START TRANSACTION` or `COMMIT [AND CHAIN]`; a typed
  `ROLLBACK` or a deadlock rolls it back. After such a statement and once per batch the worker asks the server
  (MySQL `SERVER_STATUS_IN_TRANS` via `DO 0`, PostgreSQL's libpq transaction status; Oracle and SQL Server, which
  cannot be asked - pytds begins a transaction before every query -, trust only a DDL (not `ALTER SESSION`) or a typed
  COMMIT / ROLLBACK that ran, and a change after it in the same batch opens one again), clears or keeps the Commit / Rollback banner,
  says how it ended (committed, rolled back, or ended - verify), counts only the rows still pending (the worker
  keeps the count, also after a failed batch), reloads the table list after a DDL (also when the batch then failed)
  and records the end in the query history (not for a batch that left a change pending after it). A transaction in
  which only plain reads ran since it began - built-in functions included, a failed read too - is rolled back, one of
  only plain `SET`s of a session setting or variable is committed (a PostgreSQL `SET` stays); neither leaves a
  banner. A locking read, a stored-function call or a typed `BEGIN` keep it. PostgreSQL's console schema
  (`search_path`, transaction-local) is set again after a typed COMMIT within a batch. The console's connection now outlives its
  transaction, so `SET SESSION` (e.g. `lock_wait_timeout`) stays in force; a new connection (after 10 idle minutes)
  is announced. Session locks (`LOCK TABLES`, `FLUSH … WITH READ LOCK / FOR EXPORT`, `LOCK INSTANCE FOR BACKUP`, `GET_LOCK()`,
  PostgreSQL advisory locks) keep the banner until Commit / Rollback releases them; a Commit with nothing but locks
  says so instead of "outcome unknown". The next page of a plain read runs on the console's connection. Only open transactions count
  against the console limit; ended ones make room first. Checked against MySQL 8.0 by the live
  `test_dbworker.LiveMySQL` (`…implicit_end_of_a_transaction`, `…ddl_timing_out_on_a_metadata_lock…`) and against
  MySQL 8 and PostgreSQL 17 through piperd by `dbprod.py` section DB-TX-END; covered by `test_dbworker` and
  `test_dbtools`. SQL Server and Oracle are covered by unit tests only.
- Database view: opening a table no longer scrolls the table list - or the search results - back to the top; the
  list keeps its place per connection, schema and search text. Covered by the headless `dbview_sql_browser` checks.

## 0.1.69 (2026-12-16)

- Files: a new setting Settings → Interface → Files → *Also in an editable file* (`files_copy_on_select_editor`,
  on by default, so nothing changes) lets the editor keep the clipboard when you select text with the mouse, so
  ⌘V pastes over the selection instead of pasting it back. The Markdown preview, a diff and a read-only file
  still copy on select. Covered by `clipkeys.test.mjs` (`selectionEditable`),
  `test_state_exposes_files_copy_on_select_editor_on_by_default` and `gui.py --clipboard-only` (`files_clipboard`).

## 0.1.68 (2026-12-15)

- Resume conversation: the project filter lists projects, not each of their worktrees. Choosing a project shows the
  conversations of its main checkout and all its worktrees (`project@412-slug`), its count includes them, and the
  conversation's metadata line names the project without the worktree. Covered by
  `test_sessions.test_history_project_filter_groups_worktrees_under_their_project`.

## 0.1.67 (2026-12-15)

- Sessions: an extension can supply the closing-line pattern (`DEFAULTS["closable_rx"]`), so a team gets its own
  language's *Can close* line without each member setting it; the pattern a user saved still wins, without an
  extension the English line stays. Covered by `test_boundary.test_extension_supplies_the_closing_line_default`.

## 0.1.66 (2026-12-15)

- Sessions: a session row shows whether the agent's last answer says the work can be closed. When the final line
  of its newest answer is `Can close: yes`, the row gets a green **can close** chip; with `Can close: no – reason`
  an amber **unfinished: reason** chip (the full reason in its tooltip). No line, a new prompt or a running turn:
  no chip. The context panel shows the line in full right under the issue workflow bar - a green *Can close* or an
  amber *Not ready to close* box with the reason and the answer's time - and as its own *Closing* section for a
  session without an issue. Settings › Interface › Session list › *Closing line in agent replies* takes the pattern of your own
  instructions (groups `(?P<yes>…)`, `(?P<no>…)`, optional `(?P<reason>…)`). piperd reads the line from the agent's
  own transcript (Claude and Codex), newest first and only when that file changed, and keeps only the yes/no and the
  scrubbed reason (at most 200 characters), never the message; nothing is closed automatically. `handoff_result`
  returns a child session's value as `closable_from_other_agent`. Covered by `test_closable_line_parser`,
  `test_closable_follows_the_last_answer_for_claude_and_codex` and the `queue-w17` chip tests.

## 0.1.65 (2026-12-12)

- Databases: the K8S relay pod and the TLS setting of 0.1.64 are removed again; the code is that of 0.1.63.
  Covered by the 0.1.63 database regressions.

## 0.1.64 (2026-12-11)

- Databases: a K8S reach can now target a database **outside** the cluster that only the cluster may reach (a
  managed database's allow-list). Choose Target "a host outside the cluster (relay pod)" with the database's
  host and port. Opening the tunnel deletes this machine's earlier relay of that connection, creates a short-lived
  socat pod in the kubeconfig's namespace, waits for it to be Ready, port-forwards to it and deletes it on close,
  when the tunnel is closed or the connection changed while the pod starts, and when piperd restarts.
  The pod is non-root, drops every capability, has no service account token, listens on its loopback only and
  stops by itself after 12 h (the stopped Pod object is swept by the next open of that connection). The default
  image is `alpine/socat` pinned to a digest that was run once with these constraints (socat as uid 65534,
  read-only root, no capabilities); a connection can name its own (a registry mirror, also `host:port/…`). A
  session's call that would start the pod always asks on a `db_relay` card, decided by the tunnel's opener, so a
  relay that ends meanwhile is not restarted without it; a card's evidence reuses an open relay only. A cluster
  sign-in during pod creation is announced like the port-forward's. Covered by fake-kubectl regressions; not yet
  exercised against a real cluster.
- Databases: MySQL / MariaDB and PostgreSQL connections get an optional TLS setting: **require** encryption, or
  **verify** the certificate against a pasted CA (or the system trust store) and the server's name. Through a
  tunnel the name is the database's own (the relay's host, the host behind ssh, or a name set by hand), not
  127.0.0.1 (PostgreSQL dials the resolved address). Without the setting the drivers keep their default (the
  bundled PyMySQL already encrypts when the server offers TLS, without verifying). A MySQL connection that
  requires TLS but stayed plaintext is refused. Covered by driver and connection regressions.

## 0.1.63 (2026-12-09)

- `/api/state` no longer carries each session's mount bookkeeping (`coverage`, `excludes`, `mount_roots`),
  which no client reads. With about 400 ended sessions this cut every poll from 4.5 MB to 1.2 MB and its
  serialisation from 33 ms to 9 ms. Covered by a `manager.list()` regression.
- The desktop window title and tray count running sessions only, not every ended session still listed.
  "Open Session in New Window" offers running sessions only; it used to list the 30 oldest, long ended ones.
  Covered by the desktop tray model tests and the real-piperd desktop E2E.
- The desktop app polls `/api/state` with its ETag and reuses the last state on `304`, instead of reading
  the whole state every 5 seconds. Covered by a desktop service test.

## 0.1.62 (2026-12-08)

- Opening a Markdown note from Notes starts in Edit, including when reopening a note previously shown in
  Preview. Covered by the desktop and phone browser tests.
- On macOS, opening, downloading or editing an external file (including a note) retries after `EDEADLK`
  with File Provider downloads enabled on the request thread. Quick append also recovers before writing.
  If macOS still cannot read the file, Piper explains how to make a cloud file available offline.
  Covered by Notes API regressions and a headless editor check using the native macOS I/O policy.

## 0.1.61 (2026-12-07)

- Approval cards show the redacted query and scope before unmasking a database result, whether a
  production HTTP run shares response bodies, and every setting in a batch change. Covered by the
  database, HTTP, settings and headless approval regressions.

- Database read approvals show the exact operation, connection, schema or object, and the grant's
  scope before the decision. Metadata approvals explain what structure they return. The shared card
  shows the action first. Covered by the DB approval and headless browser regressions.

- Production database connections default to read-only for agents. The connection editor can enable agent
  writes per connection, subject to the existing production approval policy. Turning the switch off also blocks
  writes awaiting approval. Covered by the database permission regressions and connection editor checks.

## 0.1.60 (2026-12-07)

- `piper_build` can request a 3–8 GiB limit for compilation and displays it on the approval card.
  The default and dependency setup remain at 3 GiB. Setup distinguishes an unavailable Docker Engine
  from a missing build image. Covered by the project build and headless approval card tests.

## 0.1.59 (2026-12-06)

- **Import from IDEA** finds database connections in nested IntelliJ projects within the selected checkout.
  Each IDEA project keeps its own data source and SSH settings. Covered by the DB import unit and headless browser tests.

## 0.1.58 (2026-12-06)

- Require a fresh, one-use approval for every agent read of a production database, including metadata.
  Ignore existing session and hourly read grants and drop the once-per-session setting. Card evidence
  uses only the supplied SQL. An unmask approval applies only to the approved
  result and its cached pages. Regression coverage in `test_dbtools.py`, `test_evidence.py`,
  `test_sessions.py` and `test_approval_card_browser.py`.

## 0.1.57 (2026-12-04)

- Added `piper_build` for approved npm/pnpm build verification from a snapshot of the session's
  chosen worktree and build directory. The approval includes npm's pre/post-build scripts and
  the declared registries that use a provider token. Compilation has its own loopback so
  builds such as Next.js Turbopack can bind local ports. A registry extension can authenticate
  the preceding pnpm fetch without giving the credential to the build. npm lockfile options and
  pnpm workspace policies carry through to dependency setup. Regression coverage in
  `test_projectbuild.py`, `decision.test.mjs`, `test_approval_card_browser.py` and
  `projectbuild_e2e.py` (included in `task piper:e2e`).
- New workspaces open without a selected session or any grid panes. Open a session from the list or use
  **Choose panes…** to select several. Each existing workspace keeps its own layout. Covered by the headless
  workspace regression in `test_feedback_browser.py`.

- New session opened from a linked worktree shows the base project in Project and preselects the worktree
  under Where. Verified by `startwork.test.mjs` and a headless browser run starting sessions in both checkouts.
- Project agents can delegate a user-requested task to Claude or Codex on a configured Piper
  server. One approval covers the frozen worktree changes and attachments. The parent can
  follow up, stop the child, and retrieve its summary and files. Regression coverage in
  `test_delegation.py` uses separate Git checkouts and simulates a lost server reply.
- Files preserves room for the filename and status controls when the editor is squeezed between
  other panes. The browser tests exercise the compact toolbar and status bar.

## 0.1.56 (2026-12-02)

- New session: a pasted issue / MR URL (in the task or the issue search) no longer switches away from a project
  the human picked in the dialog, so an older checkout can start work on an issue kept in its successor's
  repository. A preselected project still follows the URL. Verified by `startwork.test.mjs` (`refSwitch`).

## 0.1.55 (2026-12-02)

- The Database view lists a project's worktree stacks under the project instead of a group per worktree: the
  project lists each dev database once, and its Reach column picks the stack it comes from ("main :3307 ▾": the
  main checkout or a worktree whose own stack runs that database) for that row only. A database only a worktree
  runs is listed once, from that worktree. Test/prod and manually added connections stay as they are, and opening
  a worktree's connection (Open ↗ from its session) picks that worktree for it. Verified by `db.test.mjs` and
  headless screenshots of the view (desktop and 390 px).

## 0.1.54 (2026-12-02)

- The Database view now lists a linked worktree that uses its own dev stack (for example a substack an agent set
  up with `piper_worktree_stack`) as its own group `<key>@<name>`, right after its project. Its dev connections
  were reachable only from the session's Database pane; the view and the session's Open ↗ could not find them.
  Worktrees on the main stack add no copy, and shared test/prod connections stay under their owner. Verified by
  `test_dbtools.py` (listing and a query that reaches the worktree's stack, not the main one).

## 0.1.53 (2026-12-01)

- Terminal links such as `#2456` now pick up the GitLab project named earlier in the session when the server is
  configured as a hostname, as it is by default. Hostnames and full server URLs use the same parsing for
  reference lookup and navigation. Verified by `references.test.mjs`.

## 0.1.52 (2026-12-01)

- A bare `#N` / `issue N` / `!N` in the terminal opens the project that the session's own output or task already
  named with that number (a GitLab URL on the configured host, also `/-/work_items/`, or `group/project#N`) instead
  of the session's repository, so "issue #2456" after a link to another project's work item 2456 opens that one.
  An explicit project and the linked issue still win; two named projects offer a choice. Verified: references
  unit test, and the real output of an affected session resolves `#2456` to the other project.
- A project can keep its issues in another GitLab project: Settings › Projects has an issue project per row
  (projects.json `issues`). Its sessions get that project in their GitLab scope (`Session.issue_projects`); an
  issue URL of it or a bare `#N` in a prompt becomes the session's issue (header chip, timesheet), a Start work
  task that is such a URL links at once, and `issue N` / `#N` in the terminal opens the issue project while merge
  requests and pipelines stay with the repository. The issue picker lists it first, the inbox maps its items to
  the project, and Start work accepts pasted `/-/work_items/N` URLs. Foreign URLs outside the declared projects
  still never link automatically. Verified: `tests/piper-unit/test_inbox.py`
  (`test_mention_key_sends_bare_issues_to_the_issue_project`,
  `test_declared_issue_project_links_prompt_urls_and_bare_numbers`), `test_settings.py`
  (`test_issue_project_is_saved_validated_and_cleared`), `references.test.mjs`, `startwork.test.mjs`,
  `settings.test.mjs`.

## 0.1.51 (2026-12-01)

- Follow-ups to the 0.1.50 hang. hole's start output keeps its line structure: a carriage return starts a new line
  (as on the screen) instead of being dropped, so a redrawn progress line no longer grows into one 64 KB line, and a
  question drawn after a progress line is quoted without it. The question scan of a starting session reads only the
  lines its previous scan had not seen complete (the 64 KB trim and resets included). A session whose process ended
  while piperd was away (killed by hand, crashed) while ptyhost kept running is a normal exit with its exit code -
  before it said "lost (ptyhost restarted)" and was offered for restore. `piper restart` / `piper ensure` name a
  piperd that runs but does not answer yet ("piperd (pid N) is running but does not answer ... still starting or
  busy", with the `kill -USR1` hint) instead of "did not come up"; the start without a login service now waits 30 s
  like the service (`PIPER_UP_SECONDS`). Verified: a randomized comparison of the incremental and the full scan,
  the chunked/replay question tests, exit-while-away, both `not_up` branches with fake launchd/systemd; the
  companion extension's suite against this checkout.

## 0.1.50 (2026-12-01)

- piperd no longer stops responding while a hole session builds its agent image. The start-phase question
  detection scanned the session's 64 KB text on every output chunk with an unanchored pattern; BuildKit's
  progress line, redrawn with `\r` (dropped by the ANSI strip), became one line without `\n` and each scan took
  O(L²), 2.7 s at 64 KB, holding the GIL: HTTP and WebSockets timed out, `piper restart` reported "did not come
  up" and only recovered after the build ended. The pattern is anchored to line starts (same matches, 64 KB scan
  under 1 ms). A PTY reader that does not stop within 5 s is logged instead of becoming an unhandled error in
  `GET /ws/<sid>`, and `kill -USR1 <piperd pid>` now writes every thread's stack to piperd.log (not on Windows).
  Verified: regression tests for the scan time and matches, the WebSocket close and the stack dump.

## 0.1.49 (2026-12-01)

- Piper updates itself where an installer lets it follow releases: a checkout detached on a `vX.Y.Z` tag with
  `git config piper.follow releases` (an extension's wrapper sets it on the checkout it cloned) is offered the newest
  release of `origin` like a branch checkout - the Update banner, the desktop's Machine › Update Piper and
  `piper update` move it to that tag (shallow fetch, checkout). Before that never happened: a detached checkout
  counted as pinned, so its users heard of a release only from `task piper:restart`. The new tree must load every
  extension piperd runs (`extensions.APIS`), pass the restart check and start (`piperd.py --print-url`), else the
  checkout goes back to the previous tag and that version is not offered again. Settings › Interface › Install
  Piper updates automatically (on by default, never an agent's proposal) installs it without a click once no
  session is starting, working or has been active for 15 minutes and no quiet window runs; piperd then restarts
  and sessions keep running. Without the git setting (an installer freezing a version) nothing changes.
  Verified by `test_coreupdate.py` and `extensions.test.mjs`.

## 0.1.48 (2026-11-30)

- **Fix** – New project (Clone a repository / Empty project) creates missing parent folders of the location like
  `mkdir -p` instead of failing with "The destination's parent folder must already exist." A file in the path is
  still rejected and left untouched. A project created outside the projects root is registered as
  `<parent>/<name>` (`acme/eshop`), like a discovered one, instead of a bare `eshop` that hid the client.
  Verified by `tests/piper-unit/test_project_create.py`.

## 0.1.47 (2026-11-30)

- **Fix** – `properties_set` writes `:`, `=`, `#`, `!` and inner spaces of a value literally
  (`url=https://example.com`, not `https\://`). Java reads both alike, but a loader that takes values verbatim
  broke on the backslash. Keys, a leading space, backslashes, line breaks and non-ASCII stay escaped. Verified by
  `tests/piper-unit/test_propertyfiles.py` (including the Java `Properties` oracle when a JDK is present).

- **Behaviour change** – database anonymization: on a table an extension's anonymization rules cover, the rules
  decide its columns like the dump they anonymize. A column the old name masking hid (`phone`, `street`, an
  extension's words) although the rules leave it is shown; a rule that keeps a value (`login` without `@`) shows
  it instead of `••••`. Only a column read as itself in a flat query of the connection's own database: credential
  words (passwords, salts, tokens, secrets, card numbers, an extension's new `SECRET_WORDS`), words added only in
  Settings › Databases, aliases, nested queries, set operations, other or unreported databases (PostgreSQL),
  tables without rules and computed columns keep the name masking. Regression tests
  `test_the_rules_decide_a_mask_word_column_of_a_table_they_cover` and live MySQL 8.4
  `test_a_mask_word_column_the_rules_leave_is_readable`.
- Database anonymization after a second independent review: the rules decide a mask-word column only when the
  outer SELECT list names it as a bare column (or lists only bare columns and `*`) - a string alias
  (`password AS 'phone'`), a parenthesized query and `TABLE` / `VALUES` rows keep the name masking. No leak was
  reproducible on MySQL 8.4 / MariaDB 11 (the servers report the real source column); this no longer relies on it.

## 0.1.46 (2026-11-30)

- Settings › Sandbox › Environment files: host files such as `~/.zsh_secrets` that every session start reads,
  Hole and Direct. Secrets kept in a shell file no longer depend on how Piper was launched: a desktop launcher
  without the shell, an AppImage update rewriting the launcher, or a piperd started before the file changed.
  `export NAME=value` lines are parsed, never executed; `$NAME`, `${NAME}` and `~/` are expanded. A line only a
  shell can compute (`$(...)`, backslashes, an unknown variable) and Piper's own or process-control variables
  (`PATH`, `HOME`, `PIPER_*`, `GITLAB_TOKEN`, ...) are skipped and named in piperd.log; `piper_session` lists the
  names a session gets, never a value. Adding a file needs confirmation and an agent cannot propose it.
  A `$NAME` in a library or include path is checked by piperd with the same values hole expands it with
  (protected-path check, library splitting, attestation), read once per start before the settings are built.
  Verified by `test_env_files.py`.

- Terminal links across wrapped rows open what was printed. A path that fills its row and ends a sentence
  (`…/notes.md.` | `Do …`) now ends at the file name. Claude Code and Codex links stay intact across cuts before
  `/`, inside `https://`, inside an extension (`AddressForm.ts` | `x:12`) or before a line number (`term.ts` |
  `:706`). A folder before the next sentence (`…/session/` | `Next`) stays a folder. URLs exclude trailing
  sentence punctuation and capitalised or accented sentence starts.
  Bare paths exclude backticks. Attachment columns preserve the real path when prose is directly above it.
  The join uses the wrap-ansi rule that a word fitting the row wraps whole. Verified by `terminal-wrap.test.mjs`:
  a wrap-ansi 9.0.0 port (checked against the package on 200 000 random sentences) lays out paths, links, quotes,
  punctuation and following words under the Claude Code / list / plain indents; `PIPER_WRAP_SWEEP=1` sweeps every
  width 20-140 (6,083,880 layouts). When a hard wrap permits both a complete destination and a longer one,
  a click offers both targets for URLs and file line numbers. Closing the chooser leaves the destination unopened.
  The browser suite replays 7,000+ layouts through xterm and clicks the reported layout.

## 0.1.45 (2026-11-27)

- Review follows the agent into its worktree, as Git and Files already do: the Review tab shows the worktree's
  turns (`<session>~<worktree>`), switches when the agent enters or leaves it, and reloads when a turn ends there
  (`agent_worktree.turn` in /api/state); review notes resolve paths in the worktree. Before, it showed the
  checkout's turns while the agent worked in the worktree. Done reviewing there clears the session's NEW mark, a
  turn that changed only the worktree lights it, and a Revert there is listed in the session's History.
- The checkout's turn snapshots leave the session's agent worktrees (`.claude/worktrees/<name>` holding a `.git`)
  out (literal exclude pathspecs of the snapshot's `add`): a worktree added during a turn no longer appears in the
  checkout's turn as a changed path (a gitlink) before `info/exclude` names it. Other files under that directory,
  tracked or not, and the user's ignore files behave as before. Revert skips such a gitlink in older snapshots
  instead of refusing the whole turn as a submodule. Known limit: a gitlink the agent staged in the real index
  stays in the snapshot.
  Verified in the isolated GUI (`tests/piper-e2e/serve.py`): an agent adding a worktree mid-turn, Review at
  desktop and 390 px; regression tests in `test_worktree_trust.py` and `turnreview.test.mjs`.

## 0.1.44 (2026-11-27)

- **Files tree selection**: ⇧-click / ⇧↑↓ select a range, ⌘-click (Ctrl) toggles a row, ⌘A all; ⌘C / ⌘X / ⌘V copy or move the selection into a folder, ⌫ deletes it after one question, dragging a selected row moves all of it, F5 duplicates; one Undo each (`treesel.ts`, browser test `test_tree_selection_moves_copies_cuts_and_deletes_together`).
- **Files layout C**: the compact bar's ⋯ menu closes the file (there is no tab bar to close it from).
- **Files search panel** (mock A s5): the query, its toggles, the glob and ✕ form the panel's one top row; F4 / ⇧F4 sit with the match count.
- **Files tabs drag with a real mouse**: the tab's "drag = path as text" handler limited the drag to copy, so the browser cancelled the bar's move drop and the order did not change (synthetic test events hid it); a regression test now drags with Chrome's own input.
- **Files tree file dropped onto the editor or the tab bar opens it** (IntelliJ); before, CodeMirror typed the file's absolute path into the open file and autosaved it. A folder that cannot take the dragged row no longer stays highlighted from the previous hover (both found by a real-mouse audit).
- **Files tooltips**: the status bar (Ln/Col opens Go to line, line endings, encoding, language), the search panel's Search button, the gutter's change marks and fold arrows say what they are on hover.
- **Files missing file** (mock A s4): the banner leads with ⚠ and a bold first sentence; an open file deleted on disk stays in the tree as a struck-through row until its tab is closed.
- **Files tabs drag**: a tab dragged along the bar is reordered (a mark shows where it lands); in Piper Desktop a tab dragged out and back onto the bar reorders too (`filedrop.ts` `tabDropIndex` / `moveItem`).

- Files keeps up with the disk and never loses or silently overwrites text (Files → IDE level, phase 1 core).
  An open file is now one document with a state - clean, unsaved, saving, conflict, gone, read-only - and the
  status bar says which, including "saves in 2 s" only while that save is really due. Saves of one file run one at
  a time: a save asked for while one is running follows it with the new lock instead of failing as a conflict. A
  read answered after a newer save or read is dropped, and a slow file never takes the tab over from one opened
  after it. A file deleted or moved while open is marked gone (struck-through tab) with Save as… / Create again /
  Close instead of a Reload / Overwrite that could not succeed. A change on disk under unsaved text offers Compare
  (disk and yours side by side), Keep mine and Load from disk; every "load from disk", including the ⋯ menu's
  Reload from disk, can be undone. Back from the diff view, a pending autosave runs. While Files is shown it polls
  the new `POST /api/fs/stat` every 2.5 s and on focus, so a change made outside Piper (sed, git checkout,
  IntelliJ, another browser) reaches the tree and a clean editor within 3 s, in place: the caret stays, the tree
  keeps its rows, scroll and focus (no "loading…" on every agent edit), only changed folders are listed again and
  git status no longer re-reads every open file. A ↻ Refresh button sits above the tree. A file dropped
  in from Finder shows too, also inside a compacted row (`src/main/java`): the poll asks the folders in between and
  reloads the row's parent when one of them changed (`test_files_reliability_browser.py`: Finder copy with an old
  mtime, a new folder, a drop into a compacted row). A change first seen by
  the poll and then reported by the agent is named as the agent's. The symbol index re-parses only the saved file
  (5 s → 10 ms in a 30 000-file project) and scans a cold project in the background; go to definition says so
  while it runs (`building: true`).
  Files has drag & drop in the tree: a row dragged onto a folder moves there (⌥ copies), open tabs follow, a move
  into its own folder or subtree is refused, and Undo moves it back. Files and folders dragged in from Finder or
  the desktop are copied into the folder under the pointer (a file row means its folder); a name that exists asks
  Cancel / Keep both / Replace (replaced files go to the trash), and Undo removes the copy. In Piper Desktop a file
  of the same checkout dragged back in is moved instead (`pathFor`). One drop takes at most 1000 entries and
  200 MiB (`filedrop.ts`, `filedrop.test.mjs`, `test_files_reliability_browser.py` dnd tests).
  Files has a new layout (A, `development/files-ide/design/a.html`): the bottom strip of panel tabs is gone - the
  status bar says the document's state plainly (`✓ saved`, `● unsaved · saves in 2 s`, conflict), shows "Claude is
  working" instead of a banner over the code, and its Search / Problems (Usages, Diagnostics when on) switches open
  and close the panel, which has a slim title row with ✕; the editor's head groups its tools (← → · blame, history,
  diff · @, + Actions · ⋯; IntelliJ, file structure and the rest moved into ⋯); the tab bar ends with the count of
  open files and their menu; the scopes are All / Changed / Agent (the turn's files) / Open, Scratches is reached
  from the scratch menu; a file an agent changed carries a purple dot in the tree, on its folders and on its tab
  until it is opened. Switching files is a step of ← / → (⌘[ / ⌘]) like in IntelliJ. Narrow (a phone, a grid pane)
  Files has one compact bar instead of tabs and breadcrumbs (layout C: tree · file ▾ › symbol · state · @ · ⋯) and
  wraps lines on a phone-wide window (`test_files_reliability_browser.py` layout tests).
  **API**: `POST /api/fs/upload?project=&path=&conflict=fail|keep-both|replace` writes the raw request body as a new
  file behind the GUI token (50 MiB, 413 `too_large`; 409 `conflict` when it exists) with a `gui-upload` audit
  event.
  **API**: `POST /api/fs/write` (and other POST routes raising these errors) answers by kind with a `code`: 409
  `conflict` (the file changed since it was read), 410 `missing`, 413 `too_large`, 415 `binary`, 422
  `unsupported` (a symlink); the messages are unchanged and every kind is still a `ValueError` for Python callers.
  Before, a missing file, an oversized file and a symlink answered 409, and a binary or oversized file on other
  POST routes answered 404; an external client that matched on those statuses should match on `code`. A 409
  without a `code` (a permission or OS error) is shown with its own message, never as a conflict.
  `/api/fs/list`, `/api/fs/read` and the write answer carry a change token `version` (`mtime_ns:size:inode`);
  `POST /api/fs/stat {project, dirs, files}` (GUI token, at most 1000 paths) answers each path's token, or null
  for a path that is missing or not the GUI's to see, so a hidden or refused path reads like a missing one. Agent
  tools (`read_file`, `grep`, writes) are unchanged. Regression tests: `test_files_core.py`, `filedoc.test.mjs`,
  `test_files_reliability_browser.py` (K1, K3, K4, K6, K8, S1 no longer expected failures; new K5 branch switch
  with ten tabs, K10 two browsers), updated pins in `files.test.mjs`, `feedback-round.test.mjs`,
  `test_workbench97.py`.
- Files keys, search and tabs (Files → IDE level, phase 1 "keys").
  **Shortcut change:** the Files editor and tree now use IntelliJ's macOS keymap: ⌘E recent files, ⌘B / ⌘+click
  go to declaration, ⌘⇧O go to file, ⌘F12 file structure, ⌘D duplicate line, ⌘⌫ delete line, ⌥⇧↑↓ move line,
  ⌥↑ / ⌥↓ extend / shrink the selection, ⌃G next occurrence, ⌃⌘G all occurrences, ⌘R replace, ⌘W (Piper Desktop)
  or ⌥W close the tab, ⌘⇧[ ⌘⇧] / ⌃Tab switch tabs. With the focus in Files no key leaves it any more (⌘E opened the
  Composer, ⌘B folded the queue) and ⌥W no longer types a character in the editor. Outside Files the keys are
  unchanged. **Settings → Interface → Keys in Files → Piper classic** (policy `files_keymap`) keeps the earlier keys
  (⌘E Composer, ⌘B queue strip, ⌘⇧O outline, ⌘D next occurrence). In both keymaps the editor keeps several carets
  (⌥+click adds one, it no longer jumps to the definition), ⌘+click goes to the declaration on the click rather
  than the mouse-down, and keys bind to the physical key; an ⌥ key a layout types an ASCII character with (such as
  ⌥W = | ) stays the layout's; ⌥W closes the tab from the editor in Piper classic too. Off a Mac Files keeps Piper
  classic (⌃G, ⌃Tab and Ctrl+⌫ mean other things there), with Ctrl+click for the declaration and Alt+click for a
  caret. Editing keys in the Find / Replace fields edit the field, not the file. One table in `shortcuts.ts` drives the bindings and the Keys dialog, which lists the
  keymap in use.
  Project search takes the query as text by default; Aa (match case), W (whole words) and .* (regex) toggle it, an
  invalid regex is reported under the field instead of "0 matches", an older slow answer no longer replaces a newer
  one, and a file shows at most 50 matches with "+ n more in this file". `/api/fs/grep` gains opt-in `literal=1`,
  `word=1` and `per_file=N` (the result then carries `more`); without them it behaves as before, and the agents'
  `grep` tool stays a regex.
  The tab menu offers Close / Close Others / Close All / Close Unmodified / Copy Path instead of the tree's file menu
  with Delete; several unsaved tabs are closed only after one confirmation. A tab's name takes the tree's git colour;
  the only dot left is the unsaved one.
  Regression tests: `filekeys.test.mjs`, `test_files_keys_browser.py` (whole GUI: ⌘E / ⌘B / ⌥W stay in Files, Piper
  classic), `test_files_reliability_browser.py` (B5, B7 and B9 no longer expected failures; ⌥+click typing at two
  carets, ⌘+click, every IntelliJ key row, the editing and navigation keys, keys in the Replace field, "+ n more" with
  a changed field, the tab menu, the regex error),
  `test_filesops.py::test_gui_search_options_literal_word_and_per_file` (also a 400-character literal), `test_piperd.py` (`files_keymap`),
  `files.test.mjs` (search highlight, the regex error said once), `filekeys.test.mjs` (off a Mac).
  Verified: `task piper:test`, the Files browser tests headless (`PIPER_BROWSER_TESTS=1`), the companion extension
  suite against this checkout (`PIPER_SRC`), headless screenshots at 1440 and 390 px against the design. Not
  verified: a Czech keyboard layout on real hardware, ⌘W / ⌘R / ⌘⇧[ ] / ⌃Tab in a desktop browser and in Piper
  Desktop (headless key events reach the page directly).

- Files reliability net (tests only, no behaviour change). `tests/piper-unit/test_files_reliability_browser.py`
  drives the real Files component over a real piperd and filesystem in a headless browser through the scenarios
  where the user and an agent edit the same files: an agent edit of a clean or a dirty editor, a change outside
  Piper, a file deleted while edited, a save while a save is running, a concurrent user and agent write, the tree
  under repeated agent edits, several carets, autosave across the diff view and the project search's answer order
  and literal input. The scenarios Files fails today are marked as expected failures with their finding: the tree
  blanks to "loading…", jumps to the top and loses focus on every agent edit; a save during a running save is
  reported as a conflict; a deleted file offers only Reload / Overwrite; a change outside Piper never reaches the
  tree or a clean editor; the editor keeps one caret; "saves in 2 s" stays without a save after the diff view; an
  older slow search replaces a newer one; `place(` finds nothing. A fix removes its marker. `test_projectfs.py`
  pins the agent tools' `read_file` / `grep` defaults, so GUI changes to search and reading stay opt-in.
  Verified: the new module with `PIPER_BROWSER_TESTS=1` (OK, 10 expected failures, each first run without its
  marker and failing for the stated reason), without it (skipped), `test_projectfs.py`, `files.test.mjs`.

## 0.1.43 (2026-11-27)

- The session header's branch chip names the agent's worktree's branch while its Git panel shows that worktree
  (from the status the panel already fetched; none until it arrives), instead of the checkout's branch.
- Turns in the agent's worktree: each turn record also keeps the worktree's snapshots (`trees.<name>` from / to,
  pinned under the session's `refs/piper/turns/<session>/w<hash>_<name>-<n>`), so the worktree's Review lists its
  turns ("All turns", a turn's diff, file history) and Revert undoes a turn there. A worktree first seen at a turn's
  end starts at the merge base of its branch with the checkout's HEAD (noted on that turn). Undo stays within the
  same tree; turns of the checkout are unchanged. A worktree removed and added again under the same name is another
  one (its `.git` file's identity): its turns start anew, the removed one's are neither its baseline nor offered
  for Revert. The worktree's snapshot stores expire with the session's. Known limit: that first "branch" baseline
  is approximate - a branch merged into the checkout in the same turn, a worktree based elsewhere or files changed
  by eol / clean filters can show more or less than the turn did.
- The agent's `git_status`, `git_diff`, `git_log`, `git_run`, `git_commit` and `git_push` take `worktree` (the name
  under `.claude/worktrees`): git runs in that worktree under the session's trust, the approval cards stay the
  session's (they name the worktree), and hidden files follow the worktree's rule joined with the checkout's.
  `project` and `worktree` together are refused. The joined rule keeps the checkout's flags (a moved over-mount
  still forces the card) and the `git-run` audit names the worktree.
- A worktree the agent removes and adds again under the same name, which git may register under another admin dir
  (`worktrees/<name>1`), is derived anew by the same proof on the files instead of staying refused; its new admin
  dir passes the git guard before host git runs there.
- Regression tests: `test_worktree_trust.py` (turns and revert in the worktree, the agent's git tools there, a
  re-added worktree, tree ids over HTTP, review dispatch and the message draft) and `the session header names the
  branch …` (files.test.mjs).

## 0.1.42 (2026-11-27)

- Piper Desktop: About no longer reports a running service as "Not reachable" or a finished update check as
  "Couldn't check for updates" when only the desktop's own handling failed. Only a failed `/api/state` now marks the
  service offline; a fault in the tray, notifications or About is recorded but never stops the status poll, which is
  now always rescheduled. A failing tray or About listener no longer turns a finished check into an error. Copy
  Details adds a safe reason (error name, system code or HTTP status, never the message) for a failed service check
  or update check, while About itself still shows only the generic text. Regression tests: desktop-poll.test.mjs and
  `a failing tray or About listener …` / `a failed check keeps a safe reason …` (desktop-updates.test.mjs).
- The Git panel works in the agent's worktree. While Files shows the agent's linked worktree
  (`.claude/worktrees/<name>`), the session's Git panel shows that worktree too: its branch (`COMMIT <name> ·
  <branch>`), changes, diffs and Review, and Commit, Commit & Push, Push, the drafted commit and MR messages act on
  the worktree. The checkout's HEAD, index and files stay untouched, and Show checkout / Open worktree switch Git
  along with Files. It stays one session and one repository: piperd serves the session over the worktree as
  `<session>~<name>` on the session's Git and Review routes only, validated per request (a known linked worktree of
  the session's own checkout). Selection, message and review notes are kept per tree. Turn snapshots still cover the
  checkout; the worktree's Review compares HEAD with the working tree or the branch. The agent's `git_*` tools
  still act on the checkout.
- Trust for a worktree an agent added while its sandbox runs: piperd used to refuse host git there ("no trusted
  repository") until the session stopped. It now trusts such a worktree only as a linked worktree of the checkout's
  recorded repository, proven on the files: the checkout's own `.git` directory, the worktree's `.git` naming
  `<common>/worktrees/<id>` that points back, a `commondir` (not a symlink) naming the recorded common dir. Git there
  then runs with `GIT_DIR` / `GIT_COMMON_DIR` / `GIT_WORK_TREE` pinned from the record, so a `.git` file or
  `commondir` swapped after the check cannot hand host git another repository's config (filters, aliases); a
  tampered `commondir` is refused before any git runs. Known limit: git still reads refs through `commondir`, so
  a swap racing one request's git runs can redirect that request's ref reads and writes; the next request
  refuses the worktree. Git with its own `GIT_DIR` (turn snapshot stores) and `git init` never take the pin.
  Only worktrees under `.claude/worktrees/` get a Git panel view; a removed worktree drops its pin. The checkout gets `/.claude/worktrees/` in
  `info/exclude`, so it no longer lists its worktrees as untracked or snapshots them as a gitlink. A worktree whose
  `.git` holds no text is refused instead of raising.
- Hidden files in a worktree project (`<project>@<name>`) follow its checkout's rule too: the checkout's
  `.hole/settings.json` (live and approved) and the excludes its sessions pinned at start count beside the
  worktree's own, so removing an exclude in the worktree's settings file reveals nothing.
- Regression tests: `test_worktree_trust.py` (forged worktrees, a swapped `.git` with an evil filter, hidden-file
  union, the session's Git panel and reviewed commit and push in the worktree, tree ids, turn snapshots of a
  session in a pinned worktree, external worktrees, unpinning) and `the Git panel shows
  the tree Files shows …` (files.test.mjs).
- Issue search follow-up after a check against real histories and GitLab: Resume found a conversation of an
  already removed worktree (`project@412-slug`) by `#412` but not by the issue URL, because the worktree is no
  longer registered; its checkout's repository links count now. The picker's lookup by number skips the list's
  "mine first" lookups (assignee, to-dos), about 1.5 s on GitLab before. Resume lists the issue's own
  conversations above those that only quote its URL, and highlights a pasted URL as itself and its `#412` / `!7`
  instead of every `p` or `com` of the address. Regression tests:
  `test_history_finds_an_issue_by_url_or_number_not_only_by_its_words` and
  `test_the_issue_picker_finds_an_issue_by_number_or_url` (test_sessions.py), `Resume highlights a pasted issue
  URL …` (convo.test.mjs).
- Resume by issue URL in a project registered without repository links: the project's repository now comes from
  its checkout's origin, as in the issue picker, so a worktree conversation found by `#412` is found by the
  issue's URL too. The origin is read only for conversations that match the issue's number (reading it for every
  project took Resume ~7 s). Regression test: `test_history_finds_an_issue_by_url_or_number_not_only_by_its_words`.

## 0.1.41 (2026-11-26)

- Terminal file links resolve again in large checkouts. A bare name such as `156-shot.png` under a line naming
  `development/` said "File not found in this project": the link looked the name up in the quick-open listing with
  the excluded folders included, capped at 20000 files, and a nested worktree under `.claude/worktrees` (or a big
  `development/` folder) filled it before the file. A new `GET /api/fs/find` searches the whole checkout for a path
  ending with the reference, bounded by time (1.5 s) instead of a listing cap: first the tree without the excluded
  folders, then inside them (a bare name only in IDE metadata such as `.claude` or `.run`, never in dependencies
  or build output), then nested worktrees. Among several matches the one versioned in git opens directly (copies in
  `development/` or a packaged app no longer ask), otherwise the chooser lists versioned files first. Also:
  `~/…` paths open the host's home file, `a/.../B.java` matches any folders in between, a worktree session's
  reference to a file that only exists in the main checkout (unversioned `development/`) opens it there, and
  counts such as `10/10` or `3/4` are no longer links. An audit replayed 6213 file references from 215 local
  sessions: the links that open rose from 1638 to 2330 and the choosers among 4+ copies fell from 388 to 72. A
  reference to nothing that exists now answers within 1.5 s ("Not found within the search time limit") where the
  checkout is large. Verified: `test_projectfs`, `test_workbench`, `cross-project-reference.test.mjs`,
  `references.test.mjs`, and a headless browser run of the reported step (`test_cross_project_reference_browser`).

## 0.1.40 (2026-11-26)

- Issues are found by their URL or number. New session's issue picker passed `#42` or an issue URL to the forge's
  text search, which reads only titles and descriptions, and only open issues: the issue itself was missing. Now
  `#42`, `42` or a GitLab / GitHub issue URL lists that issue first, in any state (a number also keeps the text
  matches); a URL of another linked repository of the project uses that repository, a URL of another Piper
  project switches the picker to it, and an unrelated repository's URL finds nothing. Resume conversation split a
  URL into words that all had to occur in a conversation; an issue URL or number now also finds the conversations
  opened from that issue or recorded on its branch or worktree (`412-slug`, `feature/412-slug`), for a URL only
  in a project linked to that repository. Regression tests: `test_the_issue_picker_finds_an_issue_by_number_or_url`,
  `test_history_finds_an_issue_by_url_or_number_not_only_by_its_words`, `test_issue_query_reads_numbers_and_forge_urls`
  (test_sessions.py), `test_issues_by_number_any_state` (test_gitlab.py) and
  `test_issues_by_number_one_issue_in_its_state_never_a_pull_request` (test_github.py).

## 0.1.39 (2026-11-26)

- Files follows the agent into its worktree. When the agent of a session started on the checkout edits files in a
  linked worktree under `.claude/worktrees/<name>` (a worktree it created itself), Files showed the checkout and so
  a different state than the agent's. piperd now derives the worktree from the edited paths (PostToolUse, no
  transcript read; only a linked worktree of the same repository counts), keeps it in the session (also across a
  restart) and reports it as `agent_worktree` until the agent edits another worktree or the worktree is gone; an
  edit in the checkout itself (a plan, a revert) does not take Files back. Files then shows `<project>@<name>` when
  you switch to the session, and switches along between the checkout and the worktree while it is shown, unless it
  holds unsaved edits or you picked another project; a hop to another worktree (subagents) is only offered. A
  banner above the tree names the worktree, with Show checkout / Open worktree. The agent's edits re-read the
  worktree's open files, and GUI saves there wait while the agent works. A sibling worktree outside the checkout
  is not detected; the worktree view has no session features (turns, review notes, inserting a reference).
  Regression tests: `test_agent_edits_in_a_linked_worktree_point_files_at_it` (test_workbench97.py) and
  `Files follows the agent between checkout and worktree …` (files.test.mjs).

## 0.1.38 (2026-11-26)

- Your turn: a Codex session that had finished its work was listed up to four times, once per async question
  (`request_user_input_async`) it had asked in earlier turns. Codex records no dismissal when the user answers in
  a new prompt instead, so those questions stayed open forever. The user's prompt of a later turn now closes them
  (injected context and messages steering the running turn still do not), and several open questions of one
  session are one row: the newest, with "N questions". Regression tests:
  `test_a_new_user_turn_supersedes_async_questions_of_earlier_turns` (test_log_recovery.py) and
  `several open questions of one session are one Your turn row` (queue.test.mjs).

## 0.1.37 (2026-11-25)

- Resume / Continue: Codex conversations that Codex compressed in place (`rollout-…-<id>.jsonl.zst`, Codex 0.167
  compresses finished rollouts) were reported as "The saved conversation is missing". Piper now finds, validates,
  previews and indexes them in their decompressed text (bounded, no symlink follows); a plain `.jsonl` of the same
  conversation wins, also for a running session that resumed it. The text is streamed into a private spool
  (PIPER_HOME/cache/rollouts, the last 3), so a 270 MiB rollout keeps the daemon's memory bounded; a fork copies
  it as plain text. Decoding uses Python 3.14's `compression.zstd`, else the `zstd` command; with neither, the
  preview says so, Continue leaves the resume to Codex, and other views skip it as unreadable (decoded once).
  Regression tests: `test_codex_*compressed*` (test_digest.py), `test_codex_fork_of_a_compressed_rollout_*` and
  `test_retry_resumes_only_a_conversation_with_a_transcript` (test_sessions.py); each decoder runs where the host
  has it (locally both).

## 0.1.36 (2026-11-25)

- Overview: with two or more workspace tabs, a session row shows the number of another tab that shows that session
  (its active session or its grid) beside the name, and the tooltip names the tab. The Overview icon pressed from another
  tool (a view, the Agent drawer, a zoomed pane) with the left hidden first shows the sessions alone, and opens the
  queue on the next click. Regression tests: `a session shown in another workspace gets that tab's place…`
  (environment.test.mjs) and `Overview icon from another tool with the left hidden…` (layout.test.mjs). Verified in a
  headless browser against the showcase data.
- Overview: a click (or Enter) on that workspace number switches to the tab; the rest of the row still opens the
  session here. Regression test: `the workspace number in the Overview switches to that workspace tab`
  (environment.test.mjs). Verified in a headless browser: a mouse click on the number moved from tab 1 to tab 2.
- Overview icon: the left folded to the session strip (the default) counts as hidden too, so from another tool the
  first click returns to the sessions with the strip and the second opens the queue. Regression test: the strip case in
  `Overview icon from another tool with the left hidden or the strip…` (layout.test.mjs). Verified in a headless
  browser from Files.

## 0.1.35 (2026-11-25)

- Agent host commands: the host shell shows only ` __piper_run 'CMD'` instead of the marker `printf`s and the
  nonce. A shell function, sourced once per shell from a 0600 file under `~/.piper/host-run/` (the first line
  shows that `. …`), prints the markers and reads the per-run nonce from a 0600 file it removes. A new shell is
  given its first prompt (output, then 1 s quiet, 8 s at most) before the first line, so that line is no longer
  echoed twice. A shell that lost the function (`exec zsh`, `unset -f`) prints no start marker: piperd sources it
  again and types the command once more - nothing ran the first time. Regression tests
  `test_the_typed_line_the_marker_and_the_output`, `test_a_shell_that_lost_the_function_gets_it_again_and_nothing_runs_twice`
  and the real-shell cases (sh, dash, bash, zsh: the command runs in the shell itself, `unset -f __piper_run`).

## 0.1.34 (2026-11-25)

- Fix: `db_connections` no longer claims a test connection unmasked before its first read. The listing never reads
  the database, so for a test connection whose database's anonymization rules decide it said `"masked": false`
  although the rules then masked its personal columns; it now adds `mask_rules` (masked when the database has
  anonymization rules, known after the first read) until a read has fetched them. Regression test
  `test_the_listing_says_rules_decide_until_the_first_read`.

- **Agent host commands** (new opt-in module `host_run`, needs Host shells, in no preset, never proposable by an
  agent): a session's new MCP tool `host_run` asks to run one command line on the host. Every command is a red
  card (Run on this Mac / Run, keep output here / Deny) that no Security setting, session, hour or late grant
  skips. After Allow piperd opens or reuses the session's host shell, shows it beside the session, waits until
  the shell is idle and nobody types (2 min at most) and types the command; the exit code comes from an
  invisible per-run marker and the agent gets the scrubbed last 16 kB of output unless the user keeps it. The
  command is typed as one quoted `eval` argument (`command eval` outside zsh/fish, so dash keeps the rest of the
  line after a syntax error), so a trailing `;`/`&`, an unterminated `for`/`(`/`|` or a here-document is its own
  syntax error and never leaves the shell at a continuation prompt; a start marker keeps a prompt that dash prints
  after a typed-ahead line out of the output. A command that
  git_run, db_*, http_run, gitlab_*/github_*, piper_worktree_stack or read_file covers (`cat`/`head` only with a
  file operand, not as a pipe filter) is refused until the session called that tool, and then needs `why_no_tool`. The audit records the command (scrubbed,
  2 kB), folder and exit code, never the output. ptyhost's `list` now reports `shell_in_front` (a job in front of the
  shell); a running ptyhost without it falls back to `ps` until its next restart - no restart is required.
  Verified: `tests/piper-unit/test_hostrun.py` (router, card, reuse, busy shell, real sh/bash/zsh through the
  in-thread ptyhost incl. the syntax-error forms), `decision.test.mjs`, and in a browser on the
  `tests/piper-e2e/serve.py` harness (routed refusal, red card, shell placed beside the session, reuse, Deny,
  390 px). Not verified: a fish shell, a heavily customised zsh prompt, a Codex session.
- Settings › Security: Mask database values and Production writes need WHERE moved from Protections › Agent tools
  into Approvals › Databases, above the database cards (next to Unmask values). The area's summary says what is
  protected and what is not ("Not protected: personal data."); the card count and All Databases approvals still
  cover only the cards; Turn on › from Settings › Databases opens that area. The switches stay Security switches,
  which an agent cannot change. Regression tests `test_database_protections_sit_in_the_database_approvals` and
  `security_gui.test.mjs`; verified in the headless GUI harness at 1440 and 390 px.

## 0.1.33 (2026-11-25)

- Fix: a reload brings back the grid of every workspace again. Switching workspaces stored the layout without its
  grid, so after a reload each workspace showed one session and Restore previous layout; it now follows
  Settings › Reload returns to the last view like any other layout change. Regression browser test
  `test_workspace_switch_keeps_grid_for_reload`.

## 0.1.32 (2026-11-25)

- Workspace tabs in the header take a name (double-click a tab, or Rename workspace… in its context menu; an empty
  name returns to the session caption) and can be reordered by dragging a tab onto another one or with Move
  left / Move right. Names and order are shared by every window and survive a reload; closing a workspace
  forgets its name. Verified by an environment unit test and a headless browser flow
  (`test_workspace_tabs_rename_and_reorder`).

## 0.1.31 (2026-11-24)

- **Behaviour change**: a test connection whose database has an extension's anonymization rules is masked for
  agents like production (rules, masked column words, the personal-data card) without `mask_test`. The rules are
  read on the agent's first statement and kept 10 minutes; a test database without rules stays unmasked, a
  failing rules read masks, and the connection's own mask setting or the policy's masking switch still decides.
  Connection listings show the test connection as masked once a read has found its rules.
- Anonymization hardened after an independent review: the rules come from the connection's own database, the
  schema a statement runs in and every database it names (an agent's `schema` no longer picks them away); a
  write that copies or computes personal data into a column, table or view (`SET note = email`, `INSERT …
  SELECT`, `CREATE … AS SELECT`) forces its card, and every completed write reads the rules again; the guard
  also asks for a quoted alias (`AS 'e'`), a subquery's unnamed expression that is filtered, a condition in the
  select list (CASE / IF / NULLIF / SLEEP / a comparison - its NULL, an error or the time answers), `x = alias`
  of a literal and a `USING (SELECT …)` subquery; a table whose rules name no column (mask_all, drop_rows) is
  guarded - a filter over it asks and a computed column over it is masked; a masked expression's NULL is masked;
  MySQL warnings of an agent's write are masked like its errors.
- Anonymization hardened after a second review: a `*` of a subquery, CTE or set operation (which lets the outer
  query rename personal columns) masks every result column and asks when the query filters or sorts; a user
  variable (`INTO @a`, `@a`) asks; a table function (`JSON_TABLE`) is no flat join; a select-list value computed
  over personal data by anything but functions that cannot fail (CONCAT, LOWER, LENGTH, COUNT, date parts, …) -
  another function, an operator, a cast or JSON function - asks (its error, NULL or time answers); a positional
  ORDER BY outside the query's parentheses and `TABLE t ORDER BY 3` ask; `INSERT t SELECT …` without INTO,
  `SELECT *` copies and renaming a table or column force the write card; the write sample of a table the rules
  mask whole or delete rows of is masked whole; other statements' text in system tables (PROCESSLIST.INFO,
  performance_schema statement history, pg_stat_activity.query, column statistics) is masked and guarded;
  a rule's LIKE condition also matches without accents (MySQL's default collation); a failed rules read is kept
  10 seconds (one read per statement).
- Anonymization after a seventh review: a statement whose tables cannot be listed fails closed even when the
  connection's default database has no rules (`FROM (shop.t_user)` named another database unseen); MySQL `--`
  before a non-ASCII space and MariaDB `/*M! … */` are executable text, not comments (reads refuse them); a write
  with an executable comment or `CREATE INDEX` over a rule table forces the card; `sys.schema_table_lock_waits`
  query texts are masked. Verified live: `LiveMySQLAnonymizationTest` on MySQL 8.4 and MariaDB 11 (MariaDB executes
  `/*M! */`; `--` before U+00A0 is an identifier on both), the new `LivePostgresAnonymizationTest` on PostgreSQL 17
  (join masked by table OID, filters / whole rows / nesting ask, an error quotes no value).
- **Behaviour change – strict anonymization gate** (after six independent reviews kept finding bypasses through
  nesting): on a masked connection with anonymization rules, a read that nests (subquery, CTE, derived table,
  set operation, parenthesized query) over a table with rules asks every time; flat reads keep the per-column scan.
  A write that names a rule table and is not a plain `INSERT … VALUES`, `UPDATE … SET` or `DELETE` (DDL,
  `INSERT … SELECT`, `CREATE TABLE … LIKE`) forces the card. A table name or alias used as a value asks on MySQL
  too.
- Anonymization fails closed after a third review. **More reads ask** on a masked connection: SQL syntax or a
  function the personal-data scan does not know, a stored function, `NATURAL` joins and `USING` joins of nested
  queries, `SELECT DISTINCT` over personal data, `TABLE t` in a set operation or a renamed CTE, `IS [NOT] DISTINCT
  FROM`, JSON aggregates, the implicit name of an unaliased expression, a regex `SUBSTRING … FROM`. A read whose
  tables cannot be listed strictly (an index hint, `PARTITION`, `LATERAL`, a function or parentheses in FROM) gets
  no rules of its own tables: it asks, and every text column is masked. Thread, lock and lock-wait statement texts
  (`threads.PROCESSLIST_INFO`, `data_locks.LOCK_DATA`, `innodb_lock_waits`) are masked whatever their type. Writes:
  `TABLE t` as a source, a nested `*`, `EXCHANGE PARTITION` and prepared statements force the card;
  `INSERT … SET` / `ON DUPLICATE KEY UPDATE` targets, column definitions and indexes no longer do, and a rename
  does only for a rule table or a personal column.
- Anonymization after a fourth review: a comma table after a JOIN's `ON` / `USING`, real tables taken for CTE
  names (`WITH x AS (…) … FROM t AS u`), a CTE shadowing its own source and `FROM ONLY t` are read as tables (so
  their rules, also another database's, apply); `FROM` / `FOR` inside `EXTRACT`, `SUBSTRING`, `TRIM` no longer
  read as clauses (fewer false cards). More reads ask: a PostgreSQL whole row as a value (`to_jsonb(u)`,
  `ORDER BY u`), a `U&"…"` name, a `*` / `TABLE` subquery used as a row value, a personal column in LIMIT /
  OFFSET / FETCH. Writes: `ALTER TABLE t RENAME t2` (MySQL), `INHERIT`, `ATTACH PARTITION`, `MERGE UNION=`, `DO`,
  routine / trigger bodies, expression indexes and PostgreSQL whole rows force the card. PostgreSQL error
  `DETAIL` / `HINT` / `CONTEXT` lines (failing rows, duplicate keys) are cut on masked connections;
  `pg_statistic`, extended statistics and MariaDB `column_stats` values are masked.
- Anonymization after a fifth review: `u.*` inside an expression (`CONCAT('', u.*)`, `ORDER BY u.*`, a row
  comparison), PostgreSQL's `?column?`, `< ALL (SELECT * …)` and a `*` subquery in extra parentheses, a CTE
  name used before its definition or quoted in another case, `ORDER BY (2)` and an `EXPLAIN` of unknown syntax ask;
  `ALTER … USING` / `CHECK` over a whole row forces the write card. Fewer false cards: PostgreSQL `@>` / `<@`,
  common system functions (`current_database()`, `pg_size_pretty`, `ROW_COUNT()`), upsert values
  (`EXCLUDED.c`, `AS new … new.c`) and DDL that names a personal column without copying it (`MODIFY`, `ADD INDEX`,
  `DROP COLUMN`).
- Anonymization after a sixth review: an upsert's `EXCLUDED.c` / `new.c` is skipped only in its `ON CONFLICT` /
  `ON DUPLICATE KEY` part and never for a table alias; `ALTER VIEW … AS SELECT` and `ALTER EVENT … DO` are scanned
  whole, functional indexes and `PARTITION BY` in `ALTER TABLE` count. More reads ask: an alias after a column named
  like an operator word (`a.at e`), a positional ORDER / GROUP BY over a computed, parenthesized or subquery item,
  a query in double parentheses, a schema-qualified whole row, a CTE spelled in another case, a `MATERIALIZED`
  renamed CTE, and on PostgreSQL any read or write whose tables cannot be listed. Fewer false cards for
  `AS MATERIALIZED`, `array_length`, `unnest`, `jsonb_pretty`, `current_setting`.

## 0.1.30 (2026-11-24)

- Resume conversation › a Claude/Codex conversation from outside Piper: Import and continue stayed disabled
  without saying why when the history began outside every registered project (e.g. in `~/.claude`). The target
  is now the dialog's searchable project menu (was a native select) with **All projects** first: such a history
  continues there by default, Direct over every project folder (`--resume <id> --fork-session` of the native
  history, as a Direct import into another checkout already did). Its own checkout stays the default when it has
  one. The target shown next to the button is the confirmation of another folder (the checkbox is gone; the API
  still requires `confirm_checkout`), so Enter or a double click on such a row starts it directly. Whenever the
  main button (Resume / Import and continue) is grey, a line right above it says why and what to do (also its
  tooltip): choose a target, add a project in Settings → Projects, the host is offline, the conversation is still
  loading or unavailable, or the session's own block reason (`resumeReason`, convo.test.mjs; screenshot of the
  no-project state on the throwaway piperd). `import_conversation` accepts `project: "workspace"` (full GUI
  token); All projects still refuses issues, forks of Piper sessions (also of an imported one), switches and
  transfers. The hidden-files question is not asked for All projects: it has no sandbox and reads every checkout
  unfiltered. Verified: unit tests (test_workspace_session.py, convo.test.mjs); a throwaway piperd with the built
  client (desktop 1440 px, phone shell 390 px) - the import started `claude … --resume <id> --fork-session` in the
  All projects folder; `claude -p --resume <id>` (2.1.330) finds a conversation by ID from another folder.
  Not verified: the interactive CLI showing that history after the start, Codex `fork` from another folder,
  remote hosts.

## 0.1.29 (2026-11-21)

- Phone backup: opening or returning to the app while on the backup computer probes the primary at once and goes
  back to it when it answers as paired. Before, one missed ten-second start left the phone on the backup: a later
  open went straight to the backup and only the sixty-second probe, skipped while iOS suspends the app, offered a
  manual Switch back. The load right after falling back does not probe (no ping-pong), a failing primary then waits
  as after a manual Switch back, and the minute probe still only offers Switch back, so a live backup GUI is never
  reloaded under the user. Tests: `mobileboot.test.mjs` (launch, return, unreachable primary). The bridge, relay
  and a paired headless client were verified reachable from this computer; the physical phone is a device check.
- Database anonymization from an extension's rules: a new hook `db_anonymization(connection, read) -> rules | None`
  (extensions.py, format in dbanon.py) says per table.column how the agent sees a masked connection's data -
  a constant, a consistent pseudonym (HMAC under a per-process key: the same value gives the same token, joins
  and counts keep working), a pseudonymous e-mail, a sibling column, selected JSON keys, or masked; rows a dump
  would delete are masked, a view or table can be masked whole. The agent's query runs unchanged and the values
  are rewritten after the fetch, by each column's source table and column (MySQL org_table, PostgreSQL relname,
  new in the worker); the GUI still shows the real data. Rules are kept 10 minutes per database; a failing or
  invalid rule set is not kept and fails closed (every text column masked, every query naming personal data asks).
- **Behaviour change** on masked connections (prod; test with `mask_test` or the connection's own mask): a query
  that filters, joins, groups or sorts by personal data (WHERE / ON / HAVING / GROUP BY / ORDER BY / OVER, a
  subquery in a condition, UNION, a positional ORDER BY, unreadable SQL) runs on the real values, so which rows
  match reveals them - it now asks on its own card ("query by personal data", "Allow this query") every time,
  without a session grant or auto-approval. `x IS [NOT] NULL` and `a.x = b.y` between two bare columns of a flat
  query run without a card. A session that has unmasked the connection is not asked again. A write that selects
  rows that way (`UPDATE … WHERE email LIKE …`: its row count and sample answer) shows the reason on its write
  card and makes it the human's every time, even under a policy or session grant that would allow it.
- Masking fixes: MySQL names an expression's alias as its source once the rows pass a temporary table
  (`SELECT CONCAT(name, email) AS label … ORDER BY id`), and an inner alias of a derived table
  (`SELECT d.x FROM (SELECT email AS x …) d`) was reported as a source column of its own - both now count as
  expressions over personal data and are masked.
- Verified: dbanon / dbtools unit tests, live MySQL 8 (joins, derived tables, CTE, view, UNION, the card and a
  refusal that runs nothing) and PostgreSQL 17 (source table of aliases and expressions) in the test sandbox,
  feed / card label tests and build --check.

## 0.1.28 (2026-11-20)

- Terminal links: a path the CLI broke inside its first segment at the pane edge ("dev" | "elopment/…") is one link
  on both rows again, and a trailing colon no longer stops the join. A prose word that merely ends at the edge looks
  the same, so that join is tentative: the click tries the joined path first and the part on the next row second.
  Verified with references and term-resize regressions, a headless browser test (pointer clicks on both rows open
  the folder, the prose case opens the next row's file) in the test sandbox and build --check.

## 0.1.27 (2026-11-20)

- All projects session: the first row of the New session project picker (on any host that advertises it) - `POST /api/sessions {project: "workspace"}`
  starts one Direct session over every project folder of that computer - PROJECT_PATH as the working directory
  (else the checkouts' common folder, never `/` or home) and every checkout outside it through the agent's
  `--add-dir`, recomputed at each start. Claude or Codex; Hole, start options, issues, forks and agent-initiated
  starts are refused, and only the full GUI token may start it. Its MCP role `workspace` has GitLab, settings and
  quiet tools but no project, git, HTTP, database or orchestration tools; its instructions say the checkouts are
  read unfiltered. Remote servers advertise it with `workspace_session` (service and SSH-only mode).
  The chosen row locks the dialog to Direct (Hole radios, Where and Remember hidden) and states that the agent
  reads every project folder, secrets included; another project restores the earlier runtime. Where is now hidden
  by its `.hidden` class (the `[hidden]` attribute lost to `.where:not(.hidden)`, also for SSH-only hosts).
  The row is found by its name only (a path fragment never puts it first), the rail shows it as AP and its tab
  names it once. Tests: `tests/piper-unit/test_workspace_session.py` (roots, create, Direct start with `--add-dir`,
  MCP tools, SSH-only peer), `test_piperd.py` (tty token refused), headless `test_workspace_picker_browser.py`
  (`PIPER_BROWSER_TESTS=1`); `test_project_create.py` picker indices follow the new first row.

- Session list: a progress line the agents write themselves becomes the `X/Y done` chip, for Claude and Codex.
  Settings › Interface › *Progress line in agent replies* holds a regular expression with the named groups `done`
  and `total` (optional `step`), for example `Done (?P<done>\d+)/(?P<total>\d+)(?:, next: (?P<step>.+))?`; it is
  empty (off) by default. The latest match in the main conversation's assistant messages counts - a later sentence
  keeps it, a later TodoWrite list replaces it and the other way round; subagent messages, user messages and
  impossible counts (over 200, done above total) do not. Its tooltip says it is the last report and how old it is,
  with the `step` text. Only the numbers and the step (80 characters, bidi controls removed) are kept. Each line is
  matched on its own (first 500 characters, last 200 lines of a message), a pattern is at most 300 characters and
  one without both groups (hand-edited `policy.json`) counts as off. Codex has no to-do tool or task records, so
  this is its only source; its rollout is read newest first (at most 200 messages) only when it changed, and its
  path is looked up once. Saving the pattern is presentation only and keeps the sessions' card approvals, like the
  language. Covered by tests in `test_sessions` (Claude and Codex transcripts, the pattern change re-reads the
  transcript, validation, approvals kept) and `queue-w17` (the chip and its tooltip).
- `db_query` / `db_preview` / `db_explain`: an "Unknown column" or "Table ... doesn't exist" error (MySQL; also
  PostgreSQL and SQL Server) now tells the agent the real names - the table's spelling with the right letter case,
  or the columns of the tables the statement reads with the closest matches first (at most 3 tables, 60 columns).
  A session review counted 36 unknown columns and 7 lower-case tables in 14 days, each followed by guessing again.
  The lookup reads only `information_schema` names (no values, defaults or comments) within the read the session
  already had approved - no new card; the driver's quoted text stays masked on masked connections and a failing
  or slow lookup (5 s) leaves the original error unchanged. The GUI console is unchanged. Verified: unit tests
  with a case-sensitive metadata fake and end to end on the test driver (dev, prod card, declined read, GUI).

- Session list: a background task chip says what the session waits for and for how long. Instead of `1 shell` /
  `1 monitor` it shows the agent's own description of the Claude background command or Monitor (the tool call's
  `description` in the transcript) and its elapsed time (`Run the full test suite · 12 min`); with several tasks of a
  kind the oldest one's description and age with `+N` for the rest (`Run the full test suite +1 · 12 min`), each
  description and age in the tooltip. An ended session shows none (its last tasks stay in its record until the next
  start). The text is visible on the
  phone too (no hover there). An agent's TodoWrite list adds a `2/4 done` chip with the step in progress in its
  tooltip. New display-only session fields `background_detail` and `progress`: only the description and the
  result's timestamp are kept, never the command or its output, and the start is reproduced from the transcript
  on a rebuild. Codex is not covered: its transcript has no background task with a description (a yielded `exec`
  cell carries only its script, a command only its argv) and no `update_plan` call in current transcripts; its row
  keeps `working <age>`. Verified: unit tests (`test_sessions`, `queue-w17`, `test_piperd`), headless browser at
  desktop and 390 px against `tests/piper-e2e/serve.py`.

- Dev stacks no longer outlive the session that started them. About a minute after a session ends (a resume
  within that grace keeps everything), Piper stops the stacks it started: the roots of the provider's jobs with
  the session's own label started after it, and the worktree stack it set up through `piper_worktree_stack`.
  A stack that already ran when the session started, one another active session works on, one started again by
  someone else, or anything the provider cannot answer for keeps running. For a linked worktree's own sub-stack,
  the provider's new optional `release_data(root)` then frees its data (volumes, locally built images, data dir;
  never the checkout and never a main checkout's stack) after a configurable time; a new session in that worktree
  cancels it. Settings › Sandbox › "Dev stacks after a session": `stack_stop_on_end` (default on) and
  `stack_data_cleanup` (off / at the end / 1 / 3 / 7 days, default 3 days). Every decision is audited
  (`stack-reap-*`); pending work survives a daemon restart in `$PIPER_HOME/stack-reap.json`. A provider without
  the optional methods is a no-op. Verified: `tests/piper-unit/test_stackreap.py` (attribution, grace, foreign
  and shared stacks, unknown state, data timing and refusals, wiring), `task piper:test`, and the companion
  extension's suites against this checkout.

- The morning production check no longer starts with a 300-560k token first turn and two compactions. Its
  `--tools TodoWrite` also removes ToolSearch, so every MCP schema of the session was sent eagerly: with the
  host's claude.ai connectors, plugins and user servers that was up to 427 tools (759k characters, 71 % one
  connector). The check's own `mcp.json` now defines the observability server next to `piper` (from an
  extension's `prod_mcp_config`, the user's `~/.claude.json` or an installed Claude Code plugin; http/sse only)
  and the check runs with `--strict-mcp-config`. Its tools are then `mcp__<prod_mcp_server>__*`, which the
  allow list now includes; `--tools`, the deny list and the prompts are unchanged. Without a definition the
  check keeps the session's servers as before. Verified with Claude Code 2.1.328: the observability server
  connects (35 tools, `${VAR:-default}` in the URL expanded), no other server loads, first turn 25k tokens.

## 0.1.26 (2026-11-19)

- Sessions take far less disk (an audit found 10 GB in `sessions/`: 6.6 GB snapshot stores, 3 GB terminal
  recordings). Turn snapshots: the first pin of every session copied the whole checkout into the session's own
  pack (0.8 GB for one repository, again for each session) to stay independent of the repository's gc. Pins now
  go to one host-only store per repository (`$PIPER_HOME/snapshots/<hash>.git`, worktrees included, no sandbox
  can read it): still self-contained, but a version is stored once and a session adds only what is new. Remove
  and the 14-day expiry unpin the session's refs there and a background `git gc` reclaims what no other session
  pins (objects of a pack written or used within the last day wait a day loose - no cruft pack - and the daemon
  start collects them; a pin never waits for a gc). Snapshots pinned by older versions stay in the session's
  `snap.git` and are read as before. Terminal recordings: an ended session's `pty.log`/`pty.log.1` are gzipped
  into `pty.log.gz` (about 15x smaller; a resume appends), and the daemon start compresses the ones older
  versions left. Review, Undo/Restore and the terminal view are unchanged. Verified: new
  `test_sessions_of_one_repository_share_pinned_snapshots`, `test_snapshots_pinned_by_an_older_version_stay_in_the_session`,
  `test_terminal_recording_is_compressed_when_the_session_ends`, the snapshot/review suites, `task piper:test`.

## 0.1.25 (2026-11-16)

- Quiet window: stop resending identical owner instructions every 30 seconds, including the legacy MCP
  fallback guide. Notify once per control-state change; keep lease renewal, recovery, exception notices,
  delivery retries and explicit release. Verified with `test_quiet*.py`, including two simulated hours
  of renewed work without duplicate prompts and real PTY delivery with the legacy MCP client.
  Confirmations also wait for the session's asynchronous stack jobs; late competing jobs or an
  unavailable configured provider close owner admission instead of claiming quiet. A refused terminal
  Enter is no longer recorded as delivery: a safe retry submits the existing paste once, while changed
  input or uncertain transport waits for the human. Retry fingerprints survive controller restarts
  without retaining prompt text. Regression coverage includes the real submit helper, pending release,
  provider recovery, exception revocation and jobs discovered after confirmation. ptyhost is unchanged.
  Verified with the Quiet/input/Session/MCP/configuration suites, client unit tests, the 48-screen
  headless Quiet GUI scenario and the client build check.

- Phone: More › Dev stacks opened nothing - the bottom tab bar has neither a Dev stacks button nor All tools to
  anchor the overview to (after a desktop-width render it opened detached in the corner over the tab bar). It now
  opens above the More tab, its height limited to the room above the bar. Verified by the headless phone-shell
  scenario in `test_feedback_browser.py` (390 x 844, mobile.css), which failed before the change.

## 0.1.24 (2026-11-12)

- Database: a Cancel whose kill reached the server just before the statement was running there (KILL QUERY or an
  interrupt of an idle connection does nothing) was lost, and the statement ran on to its time limit. The worker
  now marks a request's own statement as executing and, after a Cancel, kills it again while it still executes
  (every 0.25 s, at most 10 s). This was the occasional CI failure of
  `test_console_cancel_does_not_cancel_another_sessions_gui_transaction`. Verified: new
  `test_a_cancel_just_before_the_server_starts_the_statement_still_stops_it` (query, execute, tx_exec; failed
  before the fix), `test_db*.py`, the formerly flaky test 15× in a row.

## 0.1.23 (2026-11-12)

- Notes (new module `notes`, off by default and in no preset - switched on only in Settings › Features): your
  own plain files in one folder on this computer, outside every project (default `~/Documents/Piper Notes` on
  macOS, `~/Piper Notes` elsewhere; Settings › Notes: folder, main note, line format).
  Backend: `notes.py` appends a line to the main note under one `## YYYY-MM-DD` heading a day (multi-line text
  indented, newest at the bottom, under the Files write lock), saves snippets as new files (never over an existing
  one: `-2`, `-3`; `.json` for a JSON object or array), rewrites a note only with the sha it was read with, lists
  and searches with limits; `GET /api/notes` also gives the main note's newest entry (`last`) for the phone list.
  The folder is created with the first note, never when the module is switched on, and is refused inside Piper's
  data, an agent's home, an extension's protected or forbidden path, a project or a session's checkout (the Files
  protection, checked on every operation); I/O never follows a link. A permission refusal (macOS privacy
  protection of Documents for a background process) is the state `denied` with what to do, never worked around.
  Routes `/api/notes*` need the full GUI token, answer 404 while the module is off and always serve this
  computer's notes. The folder opens in Files as an external root (`external:<folder>`).
  Agents reach notes only by card: project sessions (Hole and Direct, Claude and Codex) get the MCP tools
  `notes_list`, `notes_read`, `notes_append` and `notes_write` (a new file that never overwrites, or a rewrite only
  with the sha from `notes_read`; no delete) while the module is on (piper-mcp `--notes`), served by piperd through
  `notes.py`, never through the sandbox or the filesystem. A session's first call shows the card `notes_access`
  (folder, "read and write · no delete", what it wants; Deny · Allow for this session), always, whatever Settings ›
  Security says; Allow grants that session until it ends or the grant is revoked in the session inspector
  (Approval grants › Notes · read and write), other sessions ask again, Deny or no answer end the call with nothing
  read or written. A folder Piper refuses or macOS denies returns that state without a card. Session instructions
  name the tools when the module is on.
  Desktop: a Notes view (rail and All tools; palette Notes, Notes: quick note / new file / paste as file / reveal
  folder) lists the folder (the main note pinned, the rest newest first, a filter by name and by text, the folder
  with Reveal in Finder / Copy path) and edits a note in the Files editor in an external-only mode (no project
  tree, no External banner, the chip "Agents only by card", autosave and conflicts as in Files; its ⋯ has Save as…),
  with a capture bar for a line. The quick note (⌘⇧J, Alt+Shift+J off a Mac, in the window only, also from the
  terminal and the editor; with the module off the key stays the browser's) has the Line / New file switch on its
  title row: ⏎ appends, ⇧⏎ a new line, ⌘⏎ appends and opens Notes, Esc closes and keeps the draft; New file with a
  name, JSON saved as `.json`, "Also add a line to notes.md", a toast with Reveal in Finder / Copy path; a pending
  autosave of the open main note is saved first, a clean tab reloads after the write. A first run explains Notes
  before the folder exists and says that a session sees them only after you allow it on a card. Settings › Notes
  has Choose…, the folder's state and, when macOS refuses the folder, Open Privacy settings / Try again / Use
  ~/Piper Notes. Toasts take several actions.
  Phone: More › Notes with its own bar (‹ back to More, Paste as file), where the folder is ("on your Mac"), the
  files in 44 pt rows (the main note with its newest entry, others with kind and size) and a capture bar with an
  Append button above the tab bar; a note opens as its own screen with Preview / Edit and ⋯ Save as… (no Reveal on
  the phone). With the module off there is no Notes row.
  Once switched on, new users find Notes pinned on the rail; existing pins are not changed (as for Dev stacks), so
  they add it from All tools.
  Verified with `test_notes.py` (day heading, concurrent appends, refused folders, links, a path with a space, the
  sha lock, a simulated EPERM, the routes, the newest entry; card, grant, other session, revoke, end of session,
  deny, timeout, Security off and scoped, module off, refused / denied folder, sha conflict, extension `protected`
  paths), `test_mcp.py`, `test_sessioncfg.py`, `notes.test.mjs`, and `test_notes_browser.py` (opt-in,
  `PIPER_BROWSER_TESTS=1`: headless Chromium at 1280×800 and 390×844 - the quick note title row, the first run, the
  phone list with Append, a note and its ⋯, the module off, the `notes_access` card raised through `notes.py` with
  Allow and Revoke in the inspector). Not yet verified: the macOS privacy protection from the running login
  service, the desktop app's native Reveal / Choose… / Privacy settings and ⌘⇧J, and ⌘⇧J in browser tabs where the
  browser reserves it.

- Notes: Open Privacy settings did nothing in a desktop app older than this release (its navigation policy dropped the
  `x-apple.systempreferences:` URL). piperd now opens that one Files and Folders pane on its Mac
  (`POST /api/notes/privacy`, nothing taken from the request), and the button shows the reason when it cannot.
  Verified: `test_notes.py` (pane, non-macOS, route token and module switch), `notes.test.mjs`.

- Rail: the Inbox is a pinnable tool like Database or Notes - All tools › Unpin Inbox hides it from the rail without
  switching its feature off (its new count then shows on All tools), Pin puts it back under Overview. Pins are stored
  as `{pins}`; a list saved by an older client keeps the Inbox. Verified: `navigation.test.mjs`, `queue-w17.test.mjs`,
  `test_rail_pins_browser.py` (PIPER_BROWSER_TESTS=1, headless: unpin, reload, pin back).

## 0.1.22 (2026-11-12)

- Mobile (iPhone, installed app): in a session the terminal's key dock (and an ended session's bar) still sat in
  the home-indicator zone after 0.1.21 extended the page under it. Both now pad by the bottom safe area, and the
  dock's hints move up with it. Verified in `test_phone_bottom_bars_pad_above_the_home_indicator` (fails on the
  0.1.21 CSS) and the phone browser tests at 390 × 844; on a real iPhone not yet verified.

## 0.1.21 (2026-11-12)

- Files: a mouse selection in a Markdown preview, the editor or a diff now goes to the clipboard on release, like
  the agent TUIs in the terminal beside it (drag, double or triple click; keyboard selection does not copy). New
  setting Settings → Interface → Files → Copy on select in Files (`files_copy_on_select`, on by default) turns it
  off for those who select text to paste over it. Verified with `clipkeys.test.mjs` (copy-on-select),
  `test_state_exposes_files_copy_on_select_on_by_default` and `gui.py --clipboard-only` (`files_clipboard`: the
  real Chromium clipboard and pointer; preview, editor and diff drags copy, Shift+Arrow and the setting off do not;
  it fails with the copy disabled).

- Mobile (iPhone, installed app): the status bar turned light after a back swipe to Sessions, and the tab bar's
  labels sat in the home-indicator zone, so every tap brought the indicator up over them. The mobile export now
  sets `viewport-fit=cover` (the tab bar's existing `env(safe-area-inset-bottom)` padding takes effect) and an
  opaque black status bar. Verified in `test_export_contains_only_public_assets_and_pins_relay_in_csp`; on a real
  iPhone not yet verified (a re-export, deploy and relaunch of the home-screen app are needed).

## 0.1.20 (2026-11-12)

- Agents sometimes used `propose_session` as a subagent and opened a new Piper session of their own project to
  split their task. The tool description now says it is not a subagent and points to the agent's native
  subagents, the session guidance leaves a new worktree session to the user, and piperd refuses a proposal of
  the caller's own project (or its worktree) before the card unless `user_requested: true` attests the user's
  explicit request. Verified in `test_propose_session_of_its_own_project_needs_the_users_request` and
  `test_propose_session_is_not_offered_as_a_subagent`.

- Image viewer: in Piper Desktop on macOS its Close sat under the window buttons, and the update banner covered its
  header. The full-window viewer now starts below the native title bar and the banner. Verified with
  `test_close_stays_clickable_below_the_window_top_chrome` (fails before) and a 1280 × 800 screenshot.

- New session: a typed project search left with Tab or a click elsewhere now picks the highlighted (first) match
  instead of keeping the previous project. Verified in `test_browser_project_picker_bounds_search_keyboard_and_actions`.

- Projects: linked Git worktrees (`git worktree add`) reached by a glob or `PROJECT_PATH` were listed as projects
  of their own in New session (a glob on `<repo>/.claude/worktrees/*` showed them as `worktrees/<name>`). A worktree
  is no project: they are skipped, and New session offers the ones in `.claude/worktrees/` as Existing worktree of
  the base project. Submodule checkouts stay listed. Verified with
  `test_linked_worktrees_are_never_listed_as_projects` (real `git worktree add`).

- New session → Where → Existing worktree also offers linked worktrees outside `.claude/worktrees/` (another tool's
  worktree folder, a `development/` checkout). They open as `<project>@<name Git registered them under>`, resolved
  through `<repo>/.git/worktrees/<name>/gitdir` and its back-pointer; a `.claude/worktrees/` worktree of the same name
  takes precedence. Verified with `test_a_worktree_elsewhere_opens_by_the_name_git_registered_it_under` and the
  browser test `test_browser_existing_worktree_offers_worktrees_wherever_they_are_never_as_projects`.

- Grid: a session started from New session while the grid shows joins it as another pane instead of replacing the
  focused one (a full grid still replaces). Single now offers Choose panes… in the Beside menu, starting from the
  pane on screen. Verified with `layout.test.mjs`, `gridpanes.test.mjs` and `f03-header.test.mjs`.

## 0.1.19 (2026-11-12)

- Updates: Piper offers a newer release by itself. piperd checks in the background (a minute after start, then
  every 6 h; `PIPER_UPDATE_CHECK_EVERY`, 0 = off) with `git ls-remote` of its upstream remote, not the GitHub API,
  and the GUI shows "Piper X is available" with **Update** (`POST /api/update` pulls, then the usual restart screen;
  sessions keep running) and **Later** (hides that version). It is offered only where `piper update` works: a branch
  with an upstream, nothing ahead, no modified tracked file. A checkout detached at a tag, as an extension's wrapper
  pins a release, or Piper's files inside another repository, is never offered one and never checked over the
  network; `piper update` there now says it is pinned. A branch whose pull does not bring the release (the tag is
  only on main) says so and is not offered that version again; git never prompts (no terminal, credential manager or ssh passphrase). A phone or remote GUI sees
  the text without the button. Verified with `test_coreupdate.py` (real git repositories: pinned, modified, ahead,
  no upstream, a branch without the tag, Piper inside another repository; the route is the local GUI's only) and
  `extensions.test.mjs`; the banner with a headless browser at 1440 px and 390 px.
- Piper Desktop checks for its own updates at start and every 6 h and announces a new version once (notification
  with **Update**, and the tray's top item); Update opens About and downloads. It asks
  `https://kamest.github.io/Piper/desktop/latest.json`, which the Pages workflow rebuilds from the newest published
  desktop release (`scripts/desktop-latest.py`; `desktop-release.yml` redeploys Pages after its smoke test), so a
  shared company address that exhausted GitHub's anonymous API limit no longer breaks the check; the API list is the
  fallback. A Linux deb package opens the release page; only the AppImage installs by itself. Machine › Update
  Piper names the version, and is disabled for a pinned checkout. Verified with `desktop-updates.test.mjs` and
  `test_desktop_latest.py`. Already installed desktop builds still use the API check until updated once.

## 0.1.18 (2026-11-12)

- Files: `/api/fs/target` read the project inventory once per session (about 300 here: 0.35-0.53 s a call, more
  under load), and a session whose project was removed re-ran the project discovery on every call. Piper Desktop
  asks it before a drag-out, so a quick drag started before the file was ready and Finder got a text clipping of
  the path; External listings ask it per entry. It now reads the inventory once a call and skips removed projects.
  Verified with `test_target_reads_the_project_inventory_once_whatever_the_number_of_sessions` (fails before).

- Files: the tree, tab and ⋯ context menus no longer wait for `/api/fs/target` before opening. The lookup fetched
  an `openable` flag that piperd always answers false and the menu ignores, without a timeout, so while piperd
  restarted or answered slowly a right-click in Piper Desktop opened nothing. Reveal in Finder still validates the
  path on the host before it acts. Verified with `nativefiles.test.mjs` (the menu path has no daemon round trip).
- Files: a file outside every project (e.g. a CSV in /tmp) has Reveal in Finder (desktop app) and Save as… in its
  banner (design 11); on a narrow layout both are in the banner's ⋯ menu. Save as… is the existing external
  download, so Piper Desktop asks where to save it (e.g. the Desktop). The read-only viewer of a file that only a
  session's sandbox has gets Save as… as well (design 12); it has no Finder reveal, because the file is not on this
  Mac. Verified with `test_feedback_files_browser.py` (headless: the buttons, the reveal call and the saved bytes).

## 0.1.17 (2026-11-12)

- Phone Commit and Push polish (session F): the Commit check column is exactly a 52 × 44 target, with the 22 pt box
  drawn in its middle. A native checkbox grows with its element and ignores padding, so on the phone the box is the
  input's own ::before, and it keeps the checked, indeterminate, disabled and focus states. The file row is 44 pt,
  and its name sits on the row's middle; a 44 pt button with baseline items had put it at the top. The failed-hook
  strip (board 6b) is one compact 44 pt row: Commit failed in 14/18 over the hook's first line in 12/16, and the
  output in 12/16. The phone no longer shows the ⌘⏎ hint under it. The Push, Revert to here and file-delete sheets get
  the 36 × 5 grab, and those sheets and the Open file and Move pickers dim the screen like the other bottom sheets
  (S5). Inbox's "20769 d ago" came from the phone test's fixture, which stamped the inbox with time 1 (1970). The
  server always stamps time.time(), and the client already hid a missing or zero time, so only the fixture changed;
  its test now asserts "2 min ago" beside ↻. Verified with `test_phone_commit_failure_stays_as_a_strip_with_the_hook_output`
  (red on the previous client: a 22 × 22 box, the name 13 px off the middle, a 48 pt row) and
  `test_phone_inbox_and_alerts_are_full_screens_above_the_tab_bar` (390 × 844).
- Phone back and the last redesign gaps (session E): the browser history now mirrors the phone's screens (Sessions →
  a session → a view pushed over it). Back - Safari's edge swipe, Android's back button - returns to the session or to
  Sessions instead of leaving the page. In the installed app, which has no browser swipe, a swipe from the left edge
  (20 px zone, more than 60 px sideways) does the same, but not while text or the terminal has a selection. Leaving a
  screen with ‹ or the tab bar removes its history entry, and reopening a screen adds no duplicate. The phone does
  not record nav_history stops, so the desktop is unchanged. The editor's changed-row tint now runs through the
  gutter, with the 3 pt bar on the left edge (board 8). The Open file and Move sheets get the 36 × 5 grab and a
  project subtitle (S5, boards F1/F2); the phone titles the file search "Open file". Inbox, Agent, New session and
  Resume use the Sessions density: 44 pt rows with 14/18 titles and 12/16 meta, 17 pt titles, 12/16 labels, and no
  arrow-key hint in Resume. An Inbox row shows ⋯ at rest; its main action appears in the opened preview. Verified
  with `test_phone_back_gesture_returns_to_sessions_without_a_reload` and density/head assertions in the editor,
  picker, Inbox, Agent and New session/Resume tests, red on the previous client and green now (390 × 844).
- Phone density (session D): phone screens now use the Sessions list's density. Sheet rows (Files ⋯, More, the
  session ⋯, Turns), Cancel / Delete, the Settings section list, Alerts, question options, Review / Commit /
  approval footer buttons and Files rows are 44 pt with 14/18 text. Sheet and Session info titles are 17/22.
  Inputs keep 16 px (iOS zoom) and every touch target stays at least 44 pt. Terminal font, rows and columns are
  unchanged.
  - Open file and Move… sheets follow the new Claude boards F1/F2: 44 pt rows with the name 14/18 over its folder
    12/16, a small status badge, and the active row a tile without the keyboard selection's green frame. Their
    title is 17. The rows had shrunk below 44 pt during the sheet's pop animation; they no longer shrink.
  - Board P5d: the dock row scrolls. After the sticky ctrl, ⏎ and Type come after ↓.
  - Desktop is unchanged. Test: `test_imageview_browser.py` (density of More and Settings, Open file and Move), red
    on the previous build and green now.
- Phone terminal, editor and search (Claude boards P5d and 8):
  - The key dock has a sticky ctrl key next to esc. One tap applies Ctrl to the next key, typed or from the dock;
    a second tap within 0.4 s locks it (label CTRL) until it is tapped again. A strip above the dock says which
    state it is in.
  - An edited file in Files shows a floating „Show changes · N lines“ pill that opens the diff. Added and changed
    lines are tinted next to the existing 3 px gutter bar. The pill hides while the editor has focus.
  - Desktop key hints (⌘…, Ctrl+…, ↑↓ ⏎) are hidden on the phone in search everywhere, pickers, the issue picker
    and other phone screens. Hints that are themselves the buttons (Review keys) stay.
  - Desktop is unchanged. Deviation from board 8: only the code row is tinted, not the gutter (the bundled
    CodeMirror has no gutter line classes).
  - Test: `test_imageview_browser.py` (`test_phone_sticky_ctrl_editor_changes_pill_and_no_desktop_key_hints`),
    `termkeys.test.mjs`.
- Tests: the remaining `test_[acfg]*_browser.py` failure of the hard-wrapped sibling test is fixed.
  `test_cross_project_reference_browser.py` left its `team-x/other/helper-kit` checkout on disk. Once the 60 s
  project discovery cache expired during the long modules in between, discovery listed it as a project and
  `helper-kit/.gitlab-ci.yml` had two targets. The module now removes the checkout and invalidates the cache.
  Reproduced with the c+f+ff+g modules together: red 3/3 before, green after.
- Phone terminal (Claude board P5):
  - A scrolled-back terminal shows a ↓ Latest pill over its bottom right corner. The pill is an overlay, so the
    terminal keeps its rows and columns.
  - Input waiting for an empty prompt is a 44 pt strip right above the key dock, with Send now. Session info keeps
    its row.
  - A tapped `path:line` opens a bottom sheet under the path with Open in Files and Copy path, instead of opening
    Files at once.
  - An ended session's bar sits at the bottom where the dock was, with Retry / Conversation / Remove as 44 pt
    buttons. The phone dock's `display: flex` had kept the hidden dock visible over it.
  - Desktop is unchanged. The sticky Ctrl key followed in a later change (see above).
  - Test: `test_imageview_browser.py` (`test_phone_terminal_latest_pill_send_now_strip_path_sheet_and_ended_bar`).
- Tests: `test_git_reference_browser.py`'s hard-wrapped sibling test failed whenever
  `test_cross_project_reference_browser.py` ran first in the same process. It was not load. That module left
  `acme/app` and `acme/helper-kit` in the shared project registry, and its checkout has a `helper-kit/` folder, so the
  tapped sibling path had no single target and Files never opened.
  - Both modules now start from an empty registry and restore it afterwards. Reproduced by running the two files
    together: red before, green after.
  - The link tests also wait for the previous link's pointer to go before hovering the next cell. The assertions
    are unchanged.
  - Fixed later (see above): with `test_approval_card_browser.py` and the other `test_[acfg]*_browser.py` modules in the same run,
    the test still times out waiting for `.gitlab-ci.yml` in Files. It does so with the previous client build too.
- Phone commit failure (Claude board 6b): a rejected commit (a failing hook, for example) stays as a red strip above
  the commit bar - "Commit failed", the first line of the output, Show output with the whole text in a monospaced
  block and a 44 pt dismiss - instead of only a toast that went away. The toast is kept; desktop is unchanged. Test:
  `test_imageview_browser.py` (`test_phone_commit_failure_stays_as_a_strip_with_the_hook_output`).
- Phone editor (Claude boards 8 / 8b): code soft-wraps at 13/20 with ↪ in the gutter on each wrapped row instead of
  scrolling sideways, and while editing a row of 44 pt keys tab { } ( ) ; ← → sits above the keyboard and keeps
  the editor's focus. Not yet: board 8's "Show changes · N lines" pill and the changed-line tint. Test:
  `test_imageview_browser.py` (`test_phone_editor_wraps_lines_and_shows_a_key_row_while_editing`).
- Phone Files pickers: Move… and the file search open as a bottom sheet over the whole width (85 % high, 44 pt
  16 px search, 48 pt rows), and the Files tree bar has an Open file button (44 pt) that opens the file search.
  Test: `test_imageview_browser.py` (`test_phone_open_file_and_move_are_bottom_sheets_with_a_file_search`).
- Phone Resume conversation (Claude board R): the saved conversations take the whole height as 54 pt rows (title and
  project · agent · created) under a 44 pt search and a Filters button that counts the set filters; host, project,
  agent, date and source open as a bottom sheet with 44 pt controls. A tap opens the conversation's detail alone
  under ‹ Conversations with Fork / Continue with… / Resume in one bar of 44 pt buttons; the list's bar keeps New
  conversation…. Enter on the list opens the detail instead of resuming unseen. Desktop is unchanged. Test:
  `test_imageview_browser.py` (`test_phone_resume_lists_over_the_whole_height_with_filters_in_a_sheet_and_the_detail_after_a_tap`).
- Phone Agent (Claude board AG): with the Feed on, the Global agent's chat is the Agent tab's screen above the tab bar
  instead of the desktop drawer over it - a 48 pt header (20/700 title, state, Terminal and close 44 pt), a 16 pt
  gutter, a 16 px field and a 44 pt Send without key hints. The keyboard comes with a tap into the field, not with
  the tab. Desktop and narrow desktop windows are unchanged. Tests: `test_imageview_browser.py`
  (`test_phone_agent_chat_is_a_tab_screen_above_the_tab_bar`), `f28-menu-alerts.test.mjs`.
- Phone: the Sessions list is compact by default - 44 px rows with a one-line title and detail, chips on one clipped
  line, a 17 px title, a 36 px search and a 32 px + with a 44 px touch target.

- Phone Start work (New session, Resume conversation) is a whole screen above the keyboard instead of a card: 52 pt
  tabs without the ⌥ hints, 44 pt controls and 16 px fields so focusing one no longer zooms the page. Desktop is
  unchanged. Test: `test_imageview_browser.py` (`test_phone_new_session_and_resume_are_whole_screens`).
- Phone Settings are master → detail: More › Settings shows the section list alone (group headings, 48 pt rows, a
  44 pt search), a section opens alone under ‹ Settings with one-column fields, 44 pt controls and 16 px inputs; a
  link to a section (e.g. from Isolation) opens that section directly. Desktop and narrow desktop windows keep the
  side list. Test: `test_imageview_browser.py` (`test_phone_settings_are_a_section_list_then_one_section_under_back`).
- Phone Inbox and Alerts are whole screens above the tab bar: Alerts with a 20 pt title, 52 pt rows (Needs you,
  Earlier) and 44 pt actions instead of a small popover; the Inbox over the whole width with 44 pt filters, buttons
  and a 16 px search. Agent keeps opening the Global agent full screen. Desktop is unchanged. Test:
  `test_imageview_browser.py` (`test_phone_inbox_and_alerts_are_full_screens_above_the_tab_bar`).
- Phone Files and editor (Claude boards 7, 7b, 8): the tree covers the whole width with 44 pt rows and a ⋯ at each
  row's end; a row's menu (New file, Rename, Duplicate, Move…, Delete, Copy path…) and every other Files context
  menu open as a bottom sheet with Delete alone in a red last group; Delete and Discard ask in a bottom
  confirmation sheet. The editor header wraps under the file name with a 44 pt Preview / Edit segment for Markdown;
  autosave, conflict banners and the Undo toast are unchanged. Desktop is unchanged. Test:
  `test_imageview_browser.py` (`test_phone_files_row_actions_sheet_delete_confirm_and_markdown_preview`).
- Phone Turn Review and Commit (Claude boards B2, 6, 6b): the chosen turn is a 52 pt row whose tap opens the
  turns as a bottom sheet (All turns, then newest first, the chosen one checked); the chosen turn's `↶ Revert to
  here` is the sheet's red row and asks in a bottom confirmation sheet with a red Revert files. A diff line takes a
  note with a tap on the whole line; Send notes / Done reviewing are 48 pt. ⋯ › Commit & Push opens a Commit screen
  (the Git panel alone under a Commit header) with 44 pt file rows, a 16 px message field and an action bar with
  Commit & Push and Commit; the Push dialog is a full-width bottom sheet. Desktop and narrow desktop windows are
  unchanged. Test: `test_imageview_browser.py` (`test_phone_turn_review_sheet_revert_and_commit_screen`).
- Phone approvals and questions (Claude boards A, 4): the approval card is a full-width bottom sheet whose facts
  scroll while Deny / Allow stay pinned at 48 pt; `Allow ▾` opens a sheet with the same choices as the desktop
  menu (once, this session, similar for 1 hour, always, Change the rule…); several cards page with `‹ 1 of N ›`.
  Conversation shows the session's open question above the composer with its options, Other… and its own pager;
  a tap opens Terminal, whose dialog takes the answer (questions never authorize input). Desktop is unchanged.
  Tests: `test_approval_card_browser.py`, `test_imageview_browser.py`, `decision.test.mjs`.
- Phone Sessions list is compact: rows are 52–56 pt instead of 64 (padding 8 12, 6 pt apart), with tighter
  section and list headers; title and meta stay one line with an ellipsis. Test: `test_imageview_browser.py`.
- Phone session detail (Claude boards 2, 3, 3c, 5c, 5b, 2c): a 48 pt header with ‹ back to Sessions, the state,
  the name and ⋯, and a Terminal · Conversation · Review segment; the bottom tab bar is hidden there. While typing
  the header shrinks to 44 pt with Done. The terminal keys are a 56 pt dock that is always there, in one scrolling
  row (esc ^C tab ↑ ↓ ⏎ Type ⇧tab ← → / space ⇧ Copy… Paste Image…); ^C, Shift Tab and / are new. ⋯ opens a bottom
  sheet with Session info, Commit & Push and every session menu item (Stop last, on its own); Stop asks in a
  confirmation sheet; Session info is the context panel full screen with Done. Toasts sit above the tab bar or
  dock. Desktop and narrow desktop windows are unchanged. Tests: `test_imageview_browser.py`
  (`test_phone_session_detail_header_dock_sheet_stop_and_info`), `termkeys.test.mjs`.
- `gui.py --walk-only` (tests only, not part of the gate) starts from the state the whole gate walks in: it
  answers the fixture's own waiting request, which the gate loses to its restart of the fixture daemon. With
  the card left, the shard failed 17 checks at 1024 px on an unchanged tree. Tests: `test_gui_timing.py`;
  the isolated walk (all, 1024) has no finding.
- Phone: opening the app again no longer leaves it in the top half of the screen. Without a keyboard the shell is
  never shorter than the layout viewport (iOS can keep a keyboard-sized visual viewport after a return from the
  background), leaving the app ends typing, and a cold start re-measures too. Test: `mobileviewport.test.mjs`.
- New session: a task written before picking the right project stays when the project changes (it was replaced
  by the other project's empty draft); an attached issue or an issue / MR URL stays with its project. On a phone
  the project list opens without the keyboard, which squeezed the list and moved a row under the finger.
  Tests: `test_sessions.py`, `startwork.test.mjs`.
- A screenshot only a Hole session's `/tmp` has opens in the image viewer instead of reporting "a binary file"
  (bounded byte read from the running container, Files' raw-image types, limit and CSP).
  Tests: `test_sessions.py`, `test_imageview_browser.py`.
- Phone Review: the session's Review tab shows the chosen turn as one row above a full-width diff whose long
  lines wrap (the turn list beside it left the diff ~165 px); tapping the row opens the list. The Git Review
  dialog shows one version at full width with the block operations beside it, Working by default and Original
  on a switch (side by side they were 44 and 80 px wide); the file list and instructions sit above it.
  Tests: `test_imageview_browser.py`.
- Phone: a folder or file named in a session's output opens in the Files tab instead of a Files pane beside the
  terminal (two 154 px halves, neither usable). Desktop keeps the pane. Test: `test_imageview_browser.py`.
- Phone (mobile export at phone width): a bottom tab bar - Sessions, Inbox, Agent, Alerts, More - replaces the 52 px
  rail. More is a bottom sheet built from the same tool list as All tools (modules turn rows on and off), with Settings
  last; Recent alerts open above the bar; typing hides the bar. The sessions list gets a 20 px title, a round + and card
  rows; the workspace strip is hidden. A narrow desktop window keeps the rail. Test: `test_imageview_browser.py`.
- Phone: a finger tap on a path or URL in the terminal opens it; xterm's links react to mouse hover only, so the
  tap merely raised the keyboard. A path wrapped across rows opens the file, not its folder.
  Tests: `test_imageview_browser.py`, `term-resize.test.mjs`.

## 0.1.16 (2026-11-11)

- A question hole asks during the start that is not about trust (e.g. the growth guard's "Rebuild cleanly now
  ...? [Y/n]", an agent update) no longer reads "hole asks whether you trust the project" in Recent / Recently:
  it says "hole asks a question" with the question, or "hole asks whether to update agents"; the session's state
  word reads "hole asks" instead of "waiting for trust". The answered question no longer stays as the session's
  detail during the rest of the start. The session bar no longer says "Snapshot unavailable" twice.
  Found by a live test of 0.1.11-0.1.15. Tests: `test_feed.py`, `test_sessions.py`, `queue-w17.test.mjs`.
- Files, External folders (live test of 0.1.15): the Undo toasts stack in one column (at most 4) instead of
  covering each other, and sit above the tool strip and status bar, so an older Undo and the "⌘⌥↓ open" hint
  stay clickable / visible. Copy / Move outcomes and their Undo no longer land in Recent alerts (errors and the
  Delete Undo still do). Undo of a Replace says "Restored the original …" instead of "Removed the copy …". A
  "Refused: …" banner in the External group goes with the next action there (a row, ×, open, Copy / Move). The
  External tree is listed again when the browser tab becomes visible and when Files is shown again (besides the
  window focus; no polling). A tree row's tooltip shows the absolute path instead of the internal `root//rel` id
  (the id and remembered tabs are unchanged). A narrow header keeps a compact `EXTERNAL` chip after the file name.
  Tests: `external_files.test.mjs`, `test_feedback_files_browser.py`.
- GUI gate: the daemon-restart helper of `gui.py` (automatic titles) also accepts the board poll's connection
  failure inside the deliberate restart window, like the state / ping poll's; it failed whenever the board poll
  happened to fall into that window.

## 0.1.15 (2026-11-11)

- Diagnosable snapshot failures: `piperd.log` names the cause of a failed turn snapshot, snapshot upkeep,
  saved review or Review warm-up (the exception's first line, scrubbed and bounded) instead of its class
  alone ("failed (GitError)"). Daemon start no longer reports snapshot upkeep for an ended session whose
  worktree was removed. Tests: `test_common.py`, `test_turnreview.py`.
- Database tools name the way out of errors sessions kept repeating: a tunnel that failed without a reason
  reports the job state and points to the stack's job log in the GUI; a refused connection to a local
  database says nothing listens on that address and to start the dev stack; MySQL's "No database selected"
  names `schema=` and `db_schemas`. Tests: `test_dbtools.py`.
- Refusals name the next step: saving a production HTTP response says to repeat the call with
  `include_body=true`; an unknown `project` given as a checkout path or folder name suggests the registered
  key (only keys `list_projects` shows that session); the infrastructure guard of `git_run project=` says
  that no unlock changes it. Tests: `test_httpclient.py`, `test_sessions.py`.

- Production check keeps what it found when time runs out: the task names the time limit
  (`PIPER_PROD_TIMEOUT`, 20 min by default) and how to report an unfinished run, and shortly before the stop
  Piper asks the session once to call `report_production` with what it has. Before, a run that reached the
  limit was stopped and its findings were lost. A partial report closes the day like a full one; the projects
  it did not get to are listed under the report as "not checked: out of time". Tests: `test_prodcheck.py`.

- Server setup: reviewing configuration before the selected projects are on the server names the projects
  still missing and the step to finish (step 6, Projects) instead of "Complete the selected projects step".
  Tests: `test_server_setup.py`.

- Terminal recordings no longer pile up: Remove deletes the session's `pty.log` at once, and daemon start
  deletes the recordings of removed sessions and of sessions that ended more than 30 days ago
  (**changed behaviour**: the first start after the update frees that space; a running session is never
  touched). The terminal view is unaffected - it replays ptyhost's buffer, nothing in Piper reads `pty.log`
  back; reading an old session's raw recording by hand ends with it.
  Tests: `test_sessions.py`.

- An approval card nobody answered no longer vanishes: for database tools, `http_run` and a GitLab / GitHub
  comment or its edit (cards that time out after 10-13 min) the card stays in the queue for 30 more minutes and says the session stopped waiting.
  Allow runs nothing by itself - it is a single-use, in-memory grant for that session's next identical call
  (same kind, card text and payload, within 15 min); any other call, another session, a second identical call
  or a forced card of different strictness gets its own card. A late card offers no "always" / "for this
  session" / similar-hour grant, is never kept for one-card-per-write kinds, runtime inputs or credentials,
  and goes away - like an unused grant - when its session ends. Git commands and the other GitLab / GitHub writes (merge, job, upload, issue and
  merge request changes) take no late Allow - their effect depends on the repository or the item by then -
  but the timeout of a `git_run` card and of those GitLab / GitHub cards now reads "nobody answered the
  approval card ... nothing ran / was sent" instead of "the user declined" (`git_push`, `git_commit` and
  the pull / hidden-files cards keep their wording). Audited as `confirm-late` and `confirm` with `late_approval`. The tool's error tells the session to repeat the exact call once the user allowed it. No client change: the
  existing card renders it. Tests: `test_sessions.py`, `test_dbtools.py`, `test_httpclient.py`,
  `test_approval_card_browser.py`.

- Files outside every project open in Files again, like project files: a terminal link or ⌘P path adds its
  folder to a new **External** group under the project tree, Markdown opens rendered with Preview / Edit, and
  the file can be edited and saved. External items are marked **External · not shared** and are never sent to
  the session. Copy or move files and folders into the project from the banner, the context menu or by
  dragging, with Keep both / Replace on a conflict and Undo. The separate read-only external viewer is gone.
  Backend: external roots (`external:<path>`) for list, read, raw, download, write, create, rename, delete to
  the trash and restore, with Piper's state, agent homes, extension-protected paths and `.git` refused; new
  `POST /api/fs/transfer` (dry run, 1000-entry / 100 MiB limits, sha256 verification, rollback).
  Tests: `test_external_roots.py`, `test_piperd.py`, `test_feedback_files_browser.py`, `test_imageview_browser.py`,
  `external_files.test.mjs`, `api.test.mjs`.

## 0.1.14 (2026-11-11)

- The queue tells a blocked Claude session, one that needs an answer and a running one apart more reliably.
  piperd now also reads Claude's own main conversation, in record order and without clocks: an answered
  permission dialog returns to Running as soon as the dialog leaves the terminal screen (the prompt box is
  drawn again after a dialog that was seen; a repaint or a dialog of an unknown kind never counts), at the
  latest once its tool call has a result; `AskUserQuestion` is a question in Your turn instead of "asks for
  permission"; a turn that starts without a prompt hook (a queued prompt, `!` input) is Running; an
  interrupted turn and a final API error end the turn without waiting for the idle reminder. A piperd restart
  keeps the time a session started waiting, so the queue's order, ages and `wait:` keys survive it.
  The Mattermost notification says that Claude has a question instead of asking for a permission.
  Tests: `test_waiting.py`, `test_mattermost.py`.

## 0.1.13 (2026-11-11)

- Piper tools of a session no longer go dead after a local error: a step of piperd's poll loop that fails on
  every tick (e.g. `meta.json` on a full disk) no longer skips the session's mailbox, and a mailbox write that
  fails in the sandbox fails that one call instead of ending the MCP server for the rest of the session.
  Tests: `test_sessions.py` (`PollLoopMailboxTest`), `test_mcp.py`.

## 0.1.12 (2026-11-10)

- Phone: the New session dialog fits above the on-screen keyboard, so its form scrolls to Task (it was sized
  to the full screen and its lower half sat behind the keyboard). Returning to the app with the keyboard gone
  re-measures the screen, so the app no longer stays in half the screen until a restart (Safari sends no
  resize then). Tests: `mobileviewport.test.mjs`, `test_imageview_browser.py`.

## 0.1.11 (2026-11-10)

- Failed turn snapshots alarm less: the session list shows no **Snapshot unavailable** chip and no bell
  notification rings. The agent keeps working; only that turn's Review/revert is affected. The session bar
  reports it only while the latest turn lacks its snapshot (it previously stayed for the rest of the session
  after any one failure); Review still marks every affected turn. Tests: `queue-w17.test.mjs`,
  `test_log_recovery.py`.
- Terminal links: a path wrapped inside a CLI column (Claude Code's attachment row `[image]` | path |
  `(152.9 KB)`) is one link on both rows and underlines only the path cells, instead of opening the first
  row's truncated prefix ("File not found"). The neighbouring right-hand column must stay aligned on every
  row, so ordinary prose is never stitched together. Tests: `term-resize.test.mjs`.
- Desktop downloads document the first macOS launch, with Open Anyway and an app-scoped quarantine-removal
  command. The README and project page link to desktop 0.1.17; future desktop release drafts include the
  same first-launch instructions.
- Desktop (Linux AppImage): each start registers a per-user launcher
  (`$XDG_DATA_HOME/applications/piper-desktop.desktop`) and icon with `StartupWMClass` and the AppImage's
  current path, and keeps an enabled autostart entry in step. A pinned panel or task-manager launcher (KDE Plasma)
  now resolves to "Piper" with its icon instead of the executable inside the temporary `/tmp/.mount_*`
  directory, which vanished after quit. Only changed files are written, atomically; the deb package is
  unchanged. Tests: `platform.test.mjs`.
- Session start unlocks the terminal for any question hole asks (for example the growth guard's
  "Rebuild cleanly now (also re-runs setup hooks)? [Y/n]"), not only trust and agent updates, shows the
  question in the startup status and relocks at the next start phase. Hole 2.5+'s "Building agent image"
  is its own startup step ("Building the sandbox image") instead of a seemingly stuck agent start.
  The session startup panel sits at the top of the terminal and is see-through (half transparent, nearly solid under the pointer or
  focus), so the log stays readable through it and hole's newest lines and questions below it; in a grid pane it sits below the pane's header.
  fake-hole can ask a further question (`FAKE_HOLE_QUESTION`) and hold an image build (`FAKE_HOLE_IMAGE`),
  also per project in the e2e harness. Verified with session, real-PTY and CSS unit tests, the full suite
  and a headless start in the GUI harness (question, answer in the terminal, image build, attach) in a
  single view, a grid pane, light tokens and 390 px.
  **ptyhost unchanged.**

## 0.1.10 (2026-11-09)

- Mobile terminal Keys adds selectable text copying, clipboard paste with a native text fallback,
  and an image picker using the existing upload path. Multiline text without bracketed paste waits
  for explicit insertion; late clipboard reads and image uploads cannot write after a session switch
  or connection loss. Narrow Overview approvals keep facts above wrapping decision buttons.
  Verified with terminal/queue unit suites and headless mobile browser regressions; physical iOS
  clipboard permissions and photo-picker interaction remain device checks. **ptyhost unchanged.**
- Approval-card browser checks isolate each test session, profile and Git fixture and wait for the toast entrance
  animation before checking overlap; a slow-animation regression covers the timing boundary.
- Git approvals tolerate atomic replacement of a hidden file in its unchanged parent directory;
  commands exposing hidden contents and moved sandbox-hidden paths retain their checks. Approval cards
  name the actual guard, explain why it can apply with routine Git approvals off, and link only to the
  matching optional rule. Mandatory sandbox checks no longer point to a disabled Git switch.
- Project discovery caches each root separately and shares cold scans across concurrent requests;
  state polling reuses one project inventory for the list and start preferences. HTTP environment
  inventories walk each root once per response. Session headers reuse file-presence hints from the
  HTTP panel instead of scanning projects periodically. Slow HTTP, database and stack-log reads no
  longer overlap within their panels; unchanged remote polls avoid duplicate redraws. Session previews
  share one Codex archive index per refresh, including missing histories, instead of searching the
  same directories per session and parser. New files, moves and edits remain visible on the next refresh.
  Board refreshes also share repository status and author reads across sessions; workflow commit windows
  and repository trust checks remain session-specific. File counts reuse each session's validated workflow
  snapshot without extending its refresh deadline or repeating the repository check.
  Clients request Git previews for displayed queue rows and selected panes; folded historical cards
  retain searchable text without periodic Git work. Multiple windows share their recent selections,
  opening a card resumes normal fresh checks, and clients without a selection keep the full response.
  Disposed terminals release their window mouse listener, resize observer and pending sizing timers.
  Historical terminal renderers use an eight-entry recent cache; selected/grid panes and all live
  terminals keep their buffers. Evicted ended sessions replay when opened again.
  Removed servers release setup panels, cached probes, visibility listeners and polling timers.
  Claude previews share one file index per refresh through message, usage and workflow parsing. Codex
  cards read recent complete records from the end and retain only short card text, while preserving
  rewrites, moves and incomplete final lines. State responses read each checkout branch and grant list
  once per response; the next request sees branch changes and revoked grants immediately.
  Claude cards also retain only short text and usage totals instead of full conversation pages.
  Opened conversation pages use a bounded recent-page cache (eight entries, 16 MiB); larger replies
  are returned without being retained. Paging, source edits and returned contents remain unchanged.
  Hidden-file rules resolve each distinct session path once per evaluation, keeping all pinned excludes
  and observing symlink changes on the next read.
  Issue status cards use the read's existing hidden-file check instead of evaluating the same policy twice.
  Project inventories resolve repeated paths from explicit entries, overlapping globs and discovery once
  per response; the next load still sees configuration edits and moved symlinks.
  Slow Files refreshes share one read per tab. Manual reloads and newer session edits queue one follow-up
  without dropping unsaved text, and all pages of a file keep the project in which its read started.
  Transcript iteration decodes individual lines instead of retaining another whole-file text copy.
  Startup log followers are owned by the manager and stop and reap their child process on shutdown
  or timeout, including a log stream that never ends.
  Startup snapshot upkeep checks and pins each session's history as a batch and preserves valid
  snapshots when an older tree is already missing.
  SSH requests share compression of unchanged peer code; each request still reads current sources,
  so edits and read failures are visible immediately.
  Git guard tracks linked worktree signatures independently and preserves their accepted configuration
  baselines, avoiding repeated full baseline writes when unchanged checkouts alternate. Shared hooks
  and each worktree's configuration are still checked on every evaluation.
  Card previews reuse each validated repository root for file status and omit unused merge-operation
  lookups; the Git panel retains its full operation/conflict state and rename handling.
  Sandboxed regression and load coverage exercise alternating roots, concurrent polls and delayed responses.
- Image paths in terminals and conversations open a shared viewer without switching the working session.
  Project and external Files previews use the same viewer, with fit/actual size, zoom, pan, keyboard and
  touch controls, Back/close and saving the loaded original. Local Markdown images become explicit links;
  remote images are not fetched automatically. Reads retain the source project/worktree and host.
  Regression coverage includes headless browser navigation, gestures, errors/retry and URL cleanup;
  physical mobile behavior and native saving remain separate device checks. No agent protocol changes.

- Desktop CI retrieves the same pinned official build dependencies through the GitHub release API and
  seeds the supported Electron and installer-tool caches when public download URLs time out. SHA-256
  checks remain mandatory; no runtime versions or application behavior change. Python download errors
  fall back to the official API only for server/transport failures, preserving authorization failures.

- The migration news includes Workspaces and starting sessions directly on your own server. Moving
  a running session to a server appears separately in Also new with an EXPERIMENTAL tag. The header and
  dismissal stay visible while the highlights scroll, including on narrow screens and with larger
  interface text. The existing one-time display rules are preserved.

- Fix: approval cards float compactly above the composer again, without reserving a clipped strip below
  the terminals. Long content scrolls between a fixed header and decision buttons; drafts and Send stay
  reachable on narrow screens and with larger interface text (approval-card browser tests).

## 0.1.9 (2026-11-08)

- Waiting detection retains unanswered Codex questions across unrelated user messages, matches
  structured replies to the tool call and item, and preserves partial answers after replay. Explicit
  cancellation closes only its matching question. Native transcripts are never rewritten.
- An idle reminder keeps the same waiting turn; informational authentication/agent-completion hooks
  do not create a permission request. Desktop/mobile predictors suppress legacy idle duplicates while
  genuine permission prompts still notify. Desktop inline Reply requires confirmed prompt readiness.
- A bounded own-conversation lifecycle index recovers a lost Stop only from a completed turn after
  process start, with no newer hook, child/background job, approval card or authentication blocker.
  Recovered completion keeps automatic input locked until a genuine prompt hook arrives. Meaningful
  detector changes are journaled with safe source/time metadata. Regressions: `test_waiting.py`,
  `test_log_recovery.py`, `test_sessions.py`, desktop `notify.test.mjs`, GUI `--log-recovery-only`.

- Server setup installs missing Claude Code and Codex before agent sign-in, without sudo or shell
  installers. Agents use the vendor's latest release, verified over HTTPS against Claude's vendor
  manifest or GitHub release digest and package checksums (agents self-update); Python stays pinned.
  Downloads stream to private temporary files with size limits; verified packages and command links
  are published atomically. Missing Python and Windows SSH shells now report actionable prerequisites
  (Windows servers require WSL2 with systemd). Offline regressions cover installation safety, layouts,
  durable writes, PATH and SSH diagnostics (test_remote_service.py, test_server_setup.py, test_remotes.py).
- Fix: on Linux, Set up server enables lingering for the SSH account (`loginctl enable-linger`, no sudo);
  without it systemd stopped the Piper service and phone backup when the last SSH login ended. A refusal
  asks for the one `sudo loginctl enable-linger` command (test_server_setup.py, test_remote_service.py).
- Fix: a refused server write (a clone the forge refused, a blocked agent download) no longer marks a running
  setup pass halted while its later steps still run; the GUI stopped following the pass and stayed on
  "Checking server…" (test_server_setup.py).
- Contributor instructions keep one current task record with all requirements, clarifications, open
  items and evidence. Handoffs preserve source references and earlier details so a shorter summary
  cannot silently discard unfinished work; implemented, tested and deployed remain separate states.
- Direct sessions keep their language instructions without Hole-only masked-file hints or nested-agent
  full-access permissions, even when those options are enabled for Hole sessions. Regression coverage
  checks the actual Claude/Codex Direct launch prompts and the opt-in Hole instruction matrix.
- The `propose_session` tool returns the created session's effective agent, runtime, project and worktree
  alongside its id and state, so the caller can verify the requested launch context without guessing.
  Existing fields and approval behavior are preserved; session and worktree regressions cover the reply.
  Both changes verified with the sandboxed `task piper:test` gate and companion compatibility against
  the edited core checkout; actual agent startup and native/device behavior remain separate checks.
- Server setup supports macOS over SSH without sudo: selects an available Python 3.10+ (including
  ~/.local/bin), or installs pinned, checksummed standalone CPython 3.12.16 (20261026) in the SSH user's
  home on macOS arm64/x86_64 and glibc Linux aarch64/x86_64. Step 1 records Python installation as a durable
  write, reports progress, and continues with the selected interpreter; lost answers require reconciliation.
  The SSH peer travels compressed, preserving stdin and terminal arguments within the command size limit.
  Setup installs server and phone backup LaunchAgents in the launchd user domain, and updates
  their extension environment. Hole is reported as unavailable on macOS; sessions run directly.
  The LaunchAgents use the Background session type (launchd refuses a default Aqua agent in the user
  domain), and ~/.local/bin comes first in PATH on macOS so its /usr/bin stubs (java) do not shadow the
  installed tools. Verified on a real macOS arm64 server over SSH: Python installed by setup, service running
  under launchd, extension tools installed (test_remotes.py, test_server_setup.py, test_remote_service.py).
- Fix: a project clone refused by the forge (server key not added yet) showed "The server answer was lost";
  a failed clone that left nothing behind is now a definite refusal with its reason (test_server_setup.py).
- Git access names only the forges that still refuse the server key ("Add this public key to your gitlab.com
  account…"); a forge that already accepts it is no longer listed (test_server_setup.py).
- Fix: Server setup on a server without Python 3.10+ or systemd said "The server answer was lost" instead of
  the reason. The service installer now refuses such a server before writing anything, so step 1 shows
  what to install or that SSH mode is needed (test_remotes.py, test_server_setup.py).
- Server setup shows a Log under the steps: each step state with its reason, newest first, open while
  running or after a failure. It keeps only the user-facing step texts, never command output or exception
  values (test_server_setup.py, serverSetup.test.mjs).
- Move to Server: a halted move that created nothing on the server can be cancelled with Cancel move; the
  session is an ordinary local session again and its work stays as it is (`POST .../move/cancel`,
  test_transfer.py, move.test.mjs).
- Fix: Move to Server stopped with "pathspec … did not match any files" when the session had a deletion
  already staged; the WIP commit now takes staged deletions (test_gitops.py).
- Desktop build: `minimatch` in electron-builder's dependencies is overridden to 11.0.5
  (GHSA-g3hv-75wg-m249, denial of service via glob patterns). Build-time only; no upstream
  electron-builder release ships the fixed version yet. Other `minimatch` majors are unaffected.
- Fix: a turn whose start snapshot had failed no longer stops the daemon's startup upkeep with a
  TypeError; the other turns and sessions are pinned and pruned again (test_turnreview.py).
- Fix: Claude usage limits no longer go blank with "login expired" on macOS while Claude Code is signed in.
  Claude Code there refreshes its login only in the login keychain; Piper read just the file copy, which
  expires within hours. The limits now also read the keychain item (read-only, never refreshed) and use
  the login that expires last (test_limits.py).

- Fix: inline approval cards keep a bounded width and reachable decision buttons when facts are long,
  including narrow screens and larger interface text. Evidence keeps every original row, with denser
  spacing; SQL, diff and preview overflow remain separate (approval-card browser tests).

## 0.1.8 (2026-11-08)

- Fix: terminal reflow keeps standalone issue and merge-request references separate from a preceding
  wrapped URL or path. Regression tests cover full-width boundaries, qualified references and actual
  terminal-to-Files-to-issue navigation; ordinary URL fragment and query wrapping still work.

## 0.1.7 (2026-11-08)

- Fix: file paths and URLs hard-wrapped by a terminal CLI remain one clickable target, including
  breaks after a hyphen or slash and full-width mid-token breaks. Link ranges keep their displayed
  cell positions; ordinary paragraphs and separate references are not joined. The complete URL
  takes priority over a valid shortened first-line prefix (references, term-resize and browser tests).
- Fix: an explicitly named sibling project can open its file in Files after the exact path in the
  emitting project was checked. Only projects on the same host are considered; ambiguous prefixes
  offer a choice instead of selecting an arbitrary project (cross-project-reference tests).

## 0.1.6 and Desktop app 0.1.15 (2026-11-07)

- Server setup › Phone backup says how many phones the server is paired with instead of still asking to pair
  after pairing; the peer reports only the count, never device ids (test_server_setup.py).
- Server setup › Configuration no longer fails with "Configuration manifest exceeds the setup limit" when a
  full `development/` mirror plus server-only files there pass 10000 entries; the peer inspects up to 50000
  while writes stay bounded (test_server_config_sync.py).
- Server setup › Secrets also offers real `.env*` files of mirrored projects without a template (`.env.local`,
  `.env.sentry-build-plugin`; `.env.local.example` describes `.env.local`), by key name, for Copy to Server.
  Files under `development/`, `build/`, `dist/` and dependencies are skipped. The server peer now writes
  `.env.*` files as key=value lines (needs Update server). Extensions may name where this computer keeps a
  secret in an XML file (`local`, gated by `extensions.SERVER_SECRET_LOCAL`); its value is copied only when
  all named places agree, e.g. Maven settings. Values never reach responses or setup state
  (test_server_config_sync.py, test_server_setup.py, serverSetup.test.mjs).
- Server setup › Secrets offers Copy to Server for missing values found in the same `.env` on this computer.
  Piper reads and sends them over SSH itself; the page gets only whether a value exists. Other values stay
  typed (test_server_config_sync.py, serverSetup.test.mjs).
- Server setup › Secrets no longer waits for keys from a project's `.env.example` when that `.env` is absent on
  this computer too: the server mirrors the computer, the rows stay visible as optional
  (test_server_config_sync.py).
- Fix: the configuration review no longer reads development/ files that no longer fit the setup limit
  (about 3x faster on a large folder), and its button says Comparing… while it prepares. Review and copy wait
  up to 5 minutes instead of failing after 15 s with only a brief notice
  (test_server_config_sync.py, serverSetup.test.mjs).
- Fix: a paired phone can add a backup computer or server: Settings › Mobile access › Scan backup code opens
  the in-app scanner and leads to the Pair as backup confirmation. Before, the only path was the Camera app,
  which opened a browser and started a new pairing. Pair phone on the server explains the steps
  (mobileboot, mobileconnection, serverSetup tests).
- Fix: server setup copies only text files up to 1 MB from each project's `development/` folder and skips
  build output, so a large scratch folder no longer fails the Configuration step; the review lists one row
  with how many files were left out. Machine configuration and policy are packed first. A failed step shows
  its reason instead of a generic line (test_server_config_sync.py, test_server_setup.py).
- Fix: an updated server service no longer fails to start on a policy written by an older Piper.
  The security migration drops items removed since (such as a retired sandbox guard) instead of
  refusing the whole file; the audit records which. Server setup now names the transport reason of a
  failed step and logs every failed or lost step to piperd.log (scrubbed), and a lost server answer
  puts Check result / Retry in the panel header and the server list instead of a disabled Update
  server. Verified: regression tests fail without the fixes; Python and node suites pass.
- Fix: server setup mirrors projects kept outside the local projects root (another root such as
  `~/development`) under their project key, and a server whose projects folder lies outside the SSH home
  (`/srv/projects`) can check, clone and fill project secrets there once the running service verifies that
  folder; an unverified folder is refused before any write (test_server_setup.py, test_server_config_sync.py).
- Fix: server setup no longer stalls on common servers (test_server_setup.py, test_server_config_sync.py):
  the automatic project choice leaves out projects outside the local projects root instead of failing Git
  and Projects; the service update waits for the restarted service to answer before verifying it; phone
  backup builds its runtime with the account's own pip where the distribution lacks `python3-venv`; and
  configuration can mirror `development/` into a verified service projects folder outside the SSH home.
- Fix: the Settings › Servers row follows a running server setup and shows its halted result instead
  of staying on "Updating server…" (serverSetup.test.mjs).
- Fix: server setup commands reach the account's systemd user manager (XDG_RUNTIME_DIR and its
  bus socket path are passed; credentials still are not), so syncing extensions and the phone
  bridge can restart their user services instead of failing with "Failed to connect to bus".

- Human-selected external folders can be browsed read-only without registering a project or granting
  an agent access. Images use a bounded preview; other artifacts offer download.
  Navigation stays within the selected folder and preserves runtime/extension protections.

- New session can clone a repository or create an empty project without losing its task draft.
  Its project list expands inside the dialog scroll area, leaving the action footer reachable.
  Long paths wrap inside the picker; keyboard selection survives list scrolling under a resting pointer.
  Location offers a native parent-folder picker or a folder picker on the selected Piper server.
  Creation runs as a cancellable background job, refuses nonempty destinations and credential-bearing
  URLs, and registers the project before returning to the launcher. URL validation is bounded and
  checks transport components without backtracking. No session starts automatically.
  Running creation keeps its Cancel action keyboard-accessible and ignores Escape even after focus
  leaves a disabled control. Discard confirmation hints disappear with their dialog or a revised draft,
  preserving unrelated alerts and keeping the next dialog's controls reachable.

- Git windows recognize staged and unstaged moves, show the original path and stage both sides of a
  move together. Rename discovery uses a temporary index without changing the project's index.
  Terminal file/URL links span soft-wrapped lines; issue links use their explicit or linked repository,
  with a repository chooser when the session has several possible sources.

- Optional Features → Stack overview opens all running provider stacks and substacks from the activity
  bar. Dev stacks uses the shared All tools pin preference and sits immediately above Settings when
  pinned; an unpinned overview remains reachable from All tools. Stop all previews its targets, keeps
  data and reports partial failures with a retry action.
  Providers without the optional inventory contract display an explicit unsupported state.

- Interface settings include independent interface, editor and terminal font sizes, unsaved previews
  and reset. Saved changes update open clients, measure their editors and refit their terminals;
  previews explicitly distinguish local drafts from Save. Settings keep hidden switch inputs inside
  their labels so keyboard navigation preserves the fixed header; Reset leaves Save reachable on phones.
  Ended sessions can be set aside for Later; opening one shows its
  Conversation without restarting the agent, including when another conversation is already visible.

- Native workspace bars keep their fixed height above restart notices so system controls never cover the notice
  text or its Restart action. Workspace tabs retain their non-draggable click targets.

- Workspaces switch in the window bar without reloading mounted terminals. Renderer recovery is scoped
  to the affected window instead of marking the whole app offline. Failed top-level loads verify
  service reachability before declaring an outage; subframe failures leave other workspaces intact. Sidebar rows and headers share the
  stored session name, with the project shown separately in the header.
  Host pane headers retain a readable path with long session names, and the Agent drawer starts
  below the workspace bar and update notice so its actions stay reachable.
  Compact Host titles share a row with their owner even in a nine-pane grid with a waiting approval.
  On phones, the covered detail leaves keyboard navigation until the drawer closes or the window
  widens; closing a dialog restores focus to an accessible control.
  Notifications follow the measured top of inline approvals, preserving access to decision controls
  and scrolling long stacks; resize updates are batched into animation frames.

- Files offers local file-manager reveal and prepared native drag-out actions. Worktree files use the
  authoritative checkout root even when the project registry contains only the base checkout.
  Windows x64 maps validated paths through the selected WSL distribution; remote and Windows ARM
  paths retain the unsupported native-action/text-drag fallback. Default-application launch is unavailable:
  document handlers can execute files even without an executable bit, and checked paths can change.
  Explicit paths to another registered
  project open that project's Files with a return action; other files open in a bounded read-only tab.
  These GUI-only reads preserve runtime-state protections and never expand an agent's file access.
  Protected roots are also checked by filesystem identity, including case and filesystem aliases.
  Sandboxed Python, client and desktop suites, real HTTP/PTY fixtures and headless browser checks cover
  these changes. Native macOS file actions/window behavior and live provider authentication remain
  unexercised; native file callbacks are verified with mocks. Native Electron window ownership,
  renderer recovery and service reconnect are exercised on an isolated Linux/Xvfb display.
  Real XTest drag-out also transfers a linked-worktree file into a separate process, checking its
  absolute path and exact bytes on Linux x64 and ARM. Windows x64 verifies selected-distribution WSL
  conversion and reads the Linux fixture's exact bytes from Windows; Windows native drop remains unexercised.


- Server setup GUI (S3): Settings > Servers presents the ten-step durable setup snapshot,
  explicit setup/update, per-step fixes and unknown-outcome checks/retries. Running setup is
  polled every two seconds only in the visible detail panel; service servers get a collapsed
  readiness summary, while SSH-only and limited mobile keep their existing scope. Configuration
  review shows additions, changes, removals, server edits and exclusions before confirmed apply;
  refused plans require a fresh review. Project selection, public-key registration guidance and
  agent sign-in reuse the existing APIs and SSH terminal. Secret inputs are cleared on submission
  and dismissal, and never stored or echoed in errors. Phone backup reuses Mobile access's QR
  renderer with expiry, explicit renewal and dismissal cleanup. Uses the existing fonts, theme,
  controls and icons from Claude's boards A–D. Regression cases in serverSetup.test.mjs and
  environments.test.mjs; verified here with strict TypeScript no-emit and test syntax/whitespace
  checks only. Build/dist, sandboxed suites, companion integration and headless visual verification
  are deliberately left to the host verification session. Summaries describe the latest backend
  snapshot (configuration freshness is recalculated by backend setup/review); OS is shown after
  the existing connection probe. No backend or ptyhost changes.

- Server setup S2: configuration review (`POST .../setup/configuration/plan`) and confirmed apply
  (`POST .../setup/configuration/apply {plan_id}`) mirror agent seeds, referenced Claude files,
  project memory, filtered policy/projects and selected projects' development directories. Paths are
  mapped to the server; the diff names additions, changes, removals, server edits and excluded files
  with reasons/rule names only. Filename/size/link exclusions and `common.secret_findings` run before
  archiving. A changed local snapshot or server manifest refuses the confirmed plan. The bare SSH
  peer validates tar/sha256 and writes files atomically within the account home and mirrored roots.
  `GET/POST .../setup/secrets` discovers extension placeholders and project `.env.example` keys,
  returns only names and set/unset, and writes submitted values directly over the existing peer
  channel (0600, atomic). Server-only placeholder offsets allow rotation without retaining a second
  copy of values; editing the template invalidates those offsets. Values never enter laptop phase
  records or responses. Both steps have real states/actions, local GUI authorization and S1's
  write-ahead/unknown-outcome handling. No shell, sudo, new listener or ptyhost changes.
  Regressions: test_server_config_sync.py, test_server_setup.py, test_piperd.py. Syntax compilation
  and diff whitespace checks verified; suites and live SSH/companion flows await sandboxed verification.

- Server setup phone backup (S5): the `phone` step installs the pinned optional mobile runtime
  into `~/.piper/mobile-venv` and enables a `piper-mobile` systemd user bridge sharing the server's
  own state and loopback API. It uses this computer's configured public relay origin (outbound only);
  missing relay configuration or a private relay capability requires user action. No tokens or keys
  are copied. Setup is idempotent, bounded, shell-free and resumes through S1's write-ahead phases.
  `POST /api/environments/<id>/setup/phone/pair {}` returns the server's existing Settings invitation
  `{url, id, expires}` for a notebook QR and explicit phone backup pairing (single use, 60 seconds).
  This local-GUI-only, no-store response never enters setup records or logs. The bundle adds only
  `mobile-requirements.txt`, never the venv. Regressions cover setup, service content, relay refusal,
  recovery, pairing and endpoint authorization in test_server_setup.py, test_remotes.py and test_piperd.py.
  Verification in this session: Python syntax compilation only; suites and live SSH/systemd/relay/phone
  behavior remain unverified. ptyhost is unchanged.

- Server setup backend (S1): ten-step snapshots and background run/Fix endpoints under
  `/api/environments/<id>/setup`, with per-environment `server-setup/<id>/setup.json` phase records.
  Daemon restart resumes completed phases; an in-flight or lost SSH answer requires read-only
  reconciliation before an explicit retry. Peer operations probe Docker/Hole, agent authentication,
  extensions and projects, install or update a checksummed Hole binary (>= 2.1) into the server home (Hole builds its
  image on the first sandboxed session; setup never starts an agent), generate a server-only SSH key, publish scanned trusted
  extension sources with trust and a user-service drop-in, run bounded argv requirements, and clone
  selected projects into their mirrored layout. No shell, sudo, copied credentials or new listener.
  `server_requirements(server)` is the optional extension hook; only secret names/targets are surfaced.
  Git access pins the forge host keys this computer already trusts (`ssh-keygen -F`, public data) in the
  server known_hosts and is `ok` only when `git ls-remote` reads every selected repository - first with
  the SSH account's own keys and config (they never leave the server; no new key is made then), else with
  a Piper server key. Forges have no generic key registration contract here, so that key is shown
  (`needs_user`) for one-time registration as a user or deploy key; clones use the identity that worked.
  Extension sources are refused on high-confidence secret values (`common.secret_findings`: forge/chat
  tokens, private key bodies, AWS key ids, JWTs, URL passwords), not on code that names passwords;
  `tests`/`e2e`/`development` stay local. Requirement argv allows multi-line programs up to 64 KiB.
  The peer command is kept under Linux's 128 KiB single-argument limit (regression test).
  Configuration and secret writes are provided by S2 above; phone pairing remains deferred to S5.
  Requirement output is withheld rather than exporting arbitrary secret-bearing tool output.
  Regressions: test_server_setup.py, test_remotes.py, test_piperd.py. Verified by the sandboxed core
  suites and the companion extension's requirement rows against this checkout; actual Hole download,
  systemd, SSH clones and agent login probes on a server are verified separately (live setup). ptyhost is unchanged.

- Move to Server GUI: session-menu confirmation with wait/now timing and hidden-path consent,
  per-session progress and recovery strips, capability-aware server selection, and a locked local
  session linking to its server continuation. Incoming sessions show their handoff provenance and
  manual-stop warning, dismissible in the client. Regression scenarios: `move.test.mjs`.
  Verified with the sandboxed unit suites and headless screenshots of the dialog and each strip
  against a demo fixture; a live transfer to a real server remains a manual check.

- "Move to server" backend: `POST /api/sessions/<id>/move {environment, mode: wait|now}`
  asks the agent for `HANDOFF.md` (after its turn, or at once into a running one; never into a permission
  prompt or a half-written prompt), stops the session once the agent finished, commits `wip: handoff <sid>`
  (an ignored `HANDOFF.md` added with `-f`), pushes through the push card and asks the server's peer (new
  op `transfer`: Piper's handoff document and the session facts as a checksummed archive, refused without a
  verified identity) to start the continuing session. The local session ends `moved`, locked for
  start/send and never removed automatically. Phases are recorded in `<session>/transfer.json` and continue
  after a piperd restart; a lost server answer stops as `remote_unknown` and `POST .../move/check` asks the
  server instead of replaying. A manual Stop moves on without `HANDOFF.md` and tells the server session so.
  The server service must be updated (`capabilities.transfer`). Regressions in
  tests/piper-unit/test_transfer.py, test_remotes.py and test_piperd.py.

- Phone level 1 retains the paired primary computer and one explicitly paired backup, migrates
  existing phone profiles, and falls back after a ten-second startup deadline through a full reload.
  Backup mode hides Settings (including pairing, providers and environments), offers manual return
  after a sixty-second hello probe, and keeps independent push subscriptions for each computer.
  Regression coverage includes migration, consent/identity, fallback, recovery, limited UI, forgetting
  the backup and local-only push snapshots. Verified with the sandboxed unit suites and a headless
  render of each new phone state; the end-to-end phone/relay flow and real push delivery remain device checks.

- `propose_session` accepts an optional `agent` (`claude` | `codex`, the caller's agent by default) and an
  optional `worktree` name: the proposed session starts with that agent in the project's linked worktree
  `<project>@<name>`, created with a new branch of that name after the card when missing. The card names
  all three. An unknown agent or worktree name is refused before any card. Regressions in
  tests/piper-unit/test_sessions.py.

- Confirmed pushes set their upstream on Git 2.56 even when Git already advanced the matching
  remote-tracking ref during the URL push. A different concurrent tracking tip is still preserved.
  Regressions cover both cases with real local pushes.

- Database dashboards supplied by extensions follow the selected main/worktree stack and stay visible
  and searchable without SQL connections. Extension service env files accept quoted values followed
  by comments. Docker test runners preserve the host CLI context while mounting requested extra
  sources read-only; host Docker configuration is never forwarded into the runner. Verified with
  sandboxed regressions, a real isolated Docker stack and headless browser checks.

- Follow-up audit review makes grid text conflict checks independent of linguistic collations,
  ignores comment-only SQL selections, and retains the launcher project editor during polling and
  nested confirmations. Git pushes pin the reviewed destination through LFS preparation and transfer.
  Regression checks cover lossy collations, real transaction rollback, local Git remotes and headless
  editor recovery.

- Audit repair integration preserves bidi protection on new dynamic labels and covers terminal
  fixtures and revised UI contracts. Verified with the complete sandboxed Python suite (2,826 cases,
  105 conditional skips), the final client suite (1,214 passes, 2 skips), build freshness checks and
  headless browser regressions. External providers and native desktop behavior remain unverified.

- The session launcher opens project registration without losing task/images and explains unborn
  worktrees before Start. Strict/Direct recovery retries the same session in Hole while retaining
  Strict. Project removals are staged, undoable and confirmed, clear observability mappings and
  suppress immediate rediscovery without deleting files. Approvals share the main column above
  Composer; Another session and Restore previous layout are separate actions. Disabled Beside
  Terminal links to Host shells with a return action, and Settings search stays outside its scrolling
  navigation. Verified with sandboxed Settings/client regressions, real HTTP/PTY fixtures and
  headless desktop/390px checks against Claude-authored designs.

- Empty Files offers New file; HTTP remains available before the first request. Creating a starter
  request opens environment guidance and blocks its unresolved host without dispatching a request.
  Empty environment JSON editors show an unsaved schema example and explicit Save. Verified with
  sandboxed HTTP/filesystem/client suites and a full main-client headless flow; no external request ran.

- Conversation history exposes its total and loads earlier pages with stable cursors and scroll
  anchors; refresh retains expanded history. Queued starts show their task, runtime and worktree
  before removal. SSH attachment loss shows a persistent channel warning and explicit reconnect
  without replaying input or marking an unobserved remote process as exited. Verified with
  sandboxed backend/client suites, real HTTP/WebSocket fixtures and headless browser checks.

- Database metadata has an explicit guarded Refresh that keeps SQL/grid drafts. Empty project
  registries link to project registration; IDEA imports distinguish unreadable files from missing
  sources and refuse unsupported engines. Connection forms fit a 390px viewport. Verified with
  sandboxed database/client suites and 70 headless checks, including real permission recovery,
  external schema changes and persisted mobile form edits.

- Comment delivery preserves source-specific drafts and durable operation receipts; checking a lost
  acknowledgement never posts it again. Feed persistence and audit preflight fail before delivery,
  while history failures after confirmed PTY delivery offer a separate retry. Issue pickers refresh
  changed origins, and comment controls name the actual forge. Verified with sandboxed backend/client
  suites and 22 headless browser checks, including response loss and immediate-send draft races.

- Review metadata reuses its request object-store context, and periodic checks validate the
  repository once while still checking every live file and rejecting repository replacement.
  Content search pins Git's automatic thread count against repository overrides. Verified with
  sandboxed Workbench/Git/filesystem suites and real headless HTTP requests on 35k files and
  64 distinct snapshots; all measured requests met the two-second budget on the tested host.

- Grid title controls receive their first click without pane activation replacing them; an open
  pane chooser refreshes session states. Direct exit messages describe the native process, hidden
  transcript consent names its source agent, and project-key errors explain the per-level length
  limit. Verified with sandboxed client/Settings regressions and headless browser checks.

- Settings conflicts retain dirty values over the current saved baseline for explicit Save or
  Discard. Token verification names the saved token and asks to save token edits first. Automation
  rules reject stale snapshots; presentation-language changes preserve session grants, omitted
  automation start options inherit remembered project defaults, and new DB forms use saved SSH
  defaults without reload. Verified with sandboxed Settings/Inbox/Sessions/client suites and a
  headless browser; external providers and actual model/SSH processes remain unverified.

- Cancelling an active CSV import interrupts its own request and waits for rollback before closing;
  a late successful batch cannot commit it. Console cancellation also covers connection preparation
  and prevents later SQL dispatch. Verified with sandboxed DB/client regressions, a controlled SSH
  wait and headless durable-row checks; external SSH/database providers remain unverified.

- Database grid Submit and console Commit/rollback retain operation identities after a lost
  acknowledgement, replay the completed result and refuse an unknown retry instead of repeating SQL.
  Confirmed rejections remain correctable; new intentional operations get fresh identities.
  Transaction messages distinguish an unknown outcome, and detached grids stop observing resizes.
  Verified with sandboxed DB/client/HTTP regressions and headless durable-write response-loss tests;
  receipts are memory-only and expire, so restart recovery cannot confirm a missing receipt.

- HTTP restores active runs after reload and refuses a duplicate GUI run while the project is busy.
  Files refreshes the HTTP toolbar after saving, historical responses keep their recorded URL,
  and Environment JSON editing preserves the settings draft and participates in the unload guard.
  Verified with sandboxed HTTP/filesystem/client regressions and a headless browser; native dialog
  dismissal and external HTTP/SSH/TLS transfers remain unverified.

- Database consoles pin the displayed schema to their actual transaction and lock schema changes
  while running or open. Selected SQL statements run together with separate result tabs; PostgreSQL
  dollar quotes and quoted completion names stay intact, and composite foreign-key jumps use every
  key column. Both Show DDL paths reload metadata, writes expire metadata caches, and schema failures
  expose Retry. Verified with sandboxed DB/client regressions and a headless two-schema SQLite fixture;
  live external database engines remain unverified.

- Review keeps Undo available after the last reverted block and retains Viewed for the exact
  reviewed version across reloads. New repositories can create their first commit; reviewed commits
  refuse an unfinished Git operation. Push confirms an exact source and destination, rejects stale
  previews and sends only the confirmed commit if HEAD moves later. Verified with sandboxed Git,
  manager, HTTP and client regressions plus a headless browser and local synthetic remote.

- Saving an existing server editor refuses a connection removed by another client, preserves
  the name draft and does not reconnect it. Verified with sandboxed remote/client regressions
  and a headless Servers editor against the real local HTTP API without SSH calls.

- Database connection Test probes drafts without saving credentials, agent access or masking.
  Stale editors and occupied Add/rename names are rejected; IDEA imports distinguish engine
  and endpoint and suggest separate names. Invalid explicit ports no longer use defaults.
  Verified with sandboxed DB/client/HTTP regressions and a headless SQLite-driver fixture.

- Timesheet retries keep the same manual-row ID after a lost response, preventing a duplicate
  durable row; a deliberate new add receives a fresh ID. Verified with the sandboxed timesheet
  suite and a headless browser against the real HTTP handler and local storage.

- New session keeps the first task through project import and checkout selection, protects
  unfinished text and image drafts when leaving, and does not start a session after its launcher
  was cancelled during worktree preparation. Late preparation results leave a newer launcher intact;
  an already running Git preparation may finish without launching an agent. Verified with
  sandboxed client regressions and a headless browser through the full application.

- Files refuses editable text with invalid UTF-8, preserves Undo after a restore collision,
  reports failed explicit reloads without clearing drafts, and keeps symlink Rename in its list.
  Verified with sandboxed filesystem regressions and a headless browser scenario.
- HTTP environment files are sensitive candidates at every project depth. Session transport
  trust still requires its pinned excludes; policy-only hiding cannot authorize hosts, SSH or TLS.
  Disabling response sharing also withholds native failure output, including existing run records.
  Verified with sandboxed HTTP/provider and isolation regressions.
- IntelliJ diagnostics switches to a newly configured MCP URL immediately instead of keeping the
  previous connection until its status cache expires. Verified with sandboxed MCP routing regression.
- Usage includes managed Codex rollout token counts, splits cached input from uncached input,
  and counts cumulative usage only once across repeated events. Verified with sandboxed digest
  and workbench regressions using native-format synthetic transcripts.
- Database grid edits preserve complete large cells, refuse incomplete values and detect concurrent
  changes to edited columns. Binary edits and INSERT exports preserve bytes. HTTP execute/transaction
  routes accept the original and changed values within a bounded 14 MiB JSON body. Verified with
  sandboxed DB/client/HTTP regressions and a headless grid over a synthetic SQLite database.

- New session accepts clipboard images with removable previews and keeps them with each project's
  task draft. Attachments travel atomically with the initial prompt, including inbox and queued starts;
  host-owned originals survive rebuilding the session config. PNG, JPEG, GIF and WebP attachments are
  limited to eight images and 10 MiB in total. Verification: sandboxed server/client regressions,
  GUI build/check, and headless agent-browser clipboard, draft, rejection and retry scenarios at
  1024/1920 px, including a real start with 9.1 MiB of image data. Native Electron verification remains
  for remote CI.

- Desktop: report an unsupported legacy `piper update` immediately when the original service is still answering, without waiting for an unrequested restart. Regression verified through the sandboxed desktop restart suite.

- Unexpected service outages use the shared diagnostics with the Piper logo, observed connection state,
  bounded health checks, details and retry. The web logo is retained before the outage so it remains
  visible without the service. The obsolete desktop offline page and immediate red web
  connection banner are removed. A brief outage leaves the workspace intact; after two seconds a neutral
  reconnect notice appears, and after five seconds the diagnostic overlay opens. Desktop retains explicit
  Start Piper and Show log actions, including extension consent, and uses its local diagnostic view if
  the renderer cannot display the overlay. Healthy renderers, drafts and selections are retained;
  only a crashed renderer reloads on recovery. Verification: desktop/client unit regressions, GUI build/check
  and sandboxed headless agent-browser scenarios with screenshots. Native Electron outage/consent flows
  were updated but require remote CI; no installed application was replaced or live service restarted.

- Desktop explains how to update a core that predates `piper update` instead of asking the user
  to repeat the unsupported command. Detection requires the old CLI's usage banner and exit code 2;
  other failures keep their existing diagnostics. Verification: desktop unit and core-update
  regression tests. The Machine E2E scenario includes the message and a screenshot; its execution
  is pending remote CI.

- Proposed project sessions can propose further sessions, forming chains of any depth within the
  concurrent-session limit. Each proposal follows the existing approval and runtime rules; results
  return to the immediate parent. Verification: session regressions for a four-session chain and
  a three-session MCP/PTY flow, plus the daemon handoff end-to-end scenario.

- Restart and service-update actions immediately show diagnostics that remain responsive without the
  daemon. Authenticated health checks have a 1.5-second request limit and a 30-second observation budget;
  the screen shows elapsed time, recent checks, explicit update refusals and unconfirmed or timed-out
  outcomes. A per-start service identity confirms even a fast exec restart. Check again is read-only;
  diagnostics exclude server error bodies, credentials and terminal content. Existing workspace
  renderers, drafts, focus and matching native terminal selections survive recovery without navigation
  or terminal input. Desktop serves the same view locally while the service is unavailable.
  Verification: Python and client regression suites, desktop unit tests and real Electron flows with
  agent-browser screenshots against Claude's OpenPencil design. This does not establish the cause of
  every native freeze. The desktop portion ships in Desktop 0.1.10; the web screen and instance identity
  require the matching controller update. The HTTP asset allowlist includes the restart stylesheet;
  a regression checks every stylesheet linked by the served shell through the real HTTP handler.

- Restarting Piper validates the core Python sources and refuses an unfinished merge before stopping
  the running controller. CLI starts/reinstalls, automatic update checks and the restart API use the same
  preflight; a rejected update does not consume its automatic restart attempt. Diagnostics contain source
  locations without source text or private paths. Desktop startup and restart waits count HTTP probe time
  inside their actual deadlines, preventing a nominal 30-second wait from taking two minutes.
  Verification: codebuild, CLI and restart API regressions; desktop runtime/service tests.

- Native Codex questions appear in Your turn independently of agent activity; opening one focuses its
  existing native terminal without typing or redirecting to Conversation, including attached-TTY sessions.
  Hook persistence failures no longer discard later events, retry in the background and show a history
  warning. Failed snapshots retain actual turn
  boundaries, mark the affected comparison unavailable and preserve access to other finished turns.
  Native authentication detection recognizes expired-token errors, ignores quoted code and clears
  stale warnings after later native activity; outstanding approvals and old hooks cannot clear them.
  **ptyhost changed:** terminal logs rotate at 16 MiB with one backup (`PIPER_PTY_LOG_BYTES`), and write
  failures are reported without losing live terminal output. Existing logs are not purged.
  Verification: `test_log_recovery.py`, `test_ptyhost.py`, session/direct-runtime/workbench/review suites,
  client regression suite, GUI build and `gui.py --log-recovery-only` at 1024/1920 px.

- Review keeps safe diagnostics for failed turn snapshots alongside their actual boundaries. A refused
  snapshot (for example, a fail-closed repository filter) is recorded per session and the lane explains
  the reason. Turns with missing snapshots cannot be compared or reverted; older affected turns read
  "snapshot failed". Error text other than the fail-closed refusal is
  reduced to its type. A running turn no longer claims "no files" before its end snapshot. The tab marks a
  clicked turn at once instead of leaving the previous comparison on screen. Edits by the agent no longer
  refetch and redraw a finished turn. Live comparisons refresh one at a time, with changes coalesced, and an
  unchanged result keeps its nodes. Verification: `test_turnreview.py` (failure attribution, path-free
  reasons, open-turn summary), `turnreview.test.mjs` (click feedback, pinned cache, coalescing, no stale
  session render), and an agent-browser regression with four distinct turns, including one with 600
  files and about 18,600 lines. One render of that turn still blocks a frame for about 0.3 s, now once
  per selection instead of on every edit. An edit of a file in the shown finished turn refreshes only its
  file versions, which are used for the line-note check, and the diff is not redrawn.
- Raw turn snapshots no longer re-walk every path of a large repository. The byte-exact snapshot, taken at
  every turn end and by a live Review comparison, walked each component of every path and opened every
  file even when its cached blob still matched. A repository of about 35,000 files took 25 s per turn,
  and over a minute after a daemon restart. Directories are now opened once along the path-ordered list,
  still without following links. An unchanged file is only lstat-ed. A blob already in the session's
  store is hashed but not compressed again. A full blob cache drops its least recently used tenth instead
  of every session's entries. A Review diff above 1 MiB is filtered only up to the truncation point.
  Measured inside the test sandbox on that repository: 25 s → 3 s warm, 74 s → 9 s after a restart, and
  the All-turns diff of 3,272 files 10.5 s → 4.2 s. Verification: `test_gitops.py` (no file opened and
  each directory walked once for an unchanged tree, a same-size edit read again, a directory swapped for
  a symlink mid-scan refused, no stored blob compressed again while CRLF bytes stay exact, LRU eviction,
  the bounded filter equal to filtering everything and then truncating) and `test_turnreview.py`.
- Review answers each request within about a second on a large repository. All turns and a running turn
  took a fresh snapshot of the whole tree on every open and every refresh. They now answer within 0.8 s.
  When the snapshot takes longer, the previous comparison comes back marked `pending`. The tab shows it
  at once and asks again; the poll joins the computation already running, so an open tab never
  snapshots in a loop. A comparison finished within the last 2 s, with no agent edit since, answers as
  current. A failure is never hidden behind an older result.
  - The end of a turn prepares All turns for the next open, in its own thread, so the next prompt's
    start snapshot never waits for it. After a daemon start, the recently active sessions are prepared
    from their last finished turn, in the background and without a snapshot.
  - The last All turns comparison of a session is saved in its private directory and served as
    `pending` after a daemon start. The first open after a restart took 93 s on the live 3,272-file
    session, computed cold behind the start-up preparation of other sessions. One gzip file per session
    (about 0.5 MB for that session), overwritten; never kept above 8 MiB, after a failure, with the
    session's snapshots, or 7 days after it was written (removed at daemon start or when opened).
  - A long comparison shows its state: with nothing to show yet, a spinner and "Comparing all turns
    with the working tree…" (a turn: "Loading turn N…"); while a previous comparison stays on screen,
    a spinner and "Updating…" next to its title until the fresh one arrives.
  - Turn snapshots no longer keep pinned objects twice. Each snapshot left its new blobs loose and
    pinning packed them again (311 MB of the live session's 483 MB were such copies). Pinning now drops
    the loose copies the session's own packs hold, a later snapshot does not write them back, and a
    daemon start cleans existing sessions and removes temporary files a crash left behind (older than
    a day).
  - File lists, counts, versions and diff texts of compared trees are cached by tree id; trees are
    content hashes, so the cache never goes stale. Live file versions are re-read only when a file's
    inode, size or times changed.
  - The independent git reads of a comparison run in parallel.
  - git is stopped once the shown 1 MiB of a diff is read, instead of writing the whole patch.
  - A raw snapshot rewrites only the entries whose bytes differ from `git add`'s.
  - Measured inside the test sandbox on the 3,272-file session: opening All turns answers in 0.81 s
    with the prepared comparison marked `pending`; the fresh one follows after the live snapshot and
    comparison, about 2–3 s later (about 9 s after a daemon start, 40–50 s for a session's first
    snapshot into an empty store). Before, every open computed it fresh, 25–128 s. Its diff 0.15 s
    (was 12 s). Selecting a finished turn takes 0.8–0.9 s, mostly `git status`; its diff 0.02–0.07 s.
  - Verification: `test_turnreview.py` (turn-end preparation served pending behind a slow snapshot, no
    snapshot loop for an open tab, failure not masked, daemon-start warm-up, the next prompt's snapshot
    not delayed by the warm-up, a finished turn reusing its tree comparison while re-reading live
    versions, the saved comparison after a restart and its retention), `test_gitops.py` (bounded diff equal to the
    truncated full one with hidden blocks withheld, no cut line, minimal `update-index`),
    `turnreview.test.mjs` (a pending result drawn at once, then replaced, and polling stops), and the
    agent-browser regression (All turns with 602 files opens in 0.6–0.9 s).

## 0.1.5 and Desktop app 0.1.9 (2026-11-04)

- Desktop: About Piper Desktop (application menu and tray) shows the desktop version, OS and architecture,
  the running Piper service version, project links and safe copyable details. It remains available while the
  service is offline. Check for Updates opens the same window with progress and an explicit current,
  available or retryable error result. Unsigned macOS builds explain manual replacement; supported automatic
  updates wait for Download, show progress and offer Restart to Update only after the download completes.
  Microsoft Store builds open Store updates. None of these actions restarts the Piper service.
- `/api/state` exposes `service_version` from the core release tag and commit distance captured at daemon
  startup, separately from the unchanged API protocol `version`. Missing release metadata is reported honestly;
  an older running daemon is never relabelled after its checkout changes. Tests: `test_codebuild.py`,
  `test_piperd.py`, `desktop-updates.test.mjs`, `desktop-theme.test.mjs` and the real Electron About scenarios
  in `desktop/test/e2e.mjs` (including agent-browser interaction and screenshots).

## 0.1.4 (2026-11-04)

- Host file writes using a base project's `.claude/worktrees/<name>/…` path resolve to the validated
  linked checkout before checking busy sessions. A session in a sibling worktree no longer blocks
  that write; active sessions in the target or covering its parent still do, including after approval.
  The approval names the actual worktree. Tests: `test_agent_write_worktree.py`, `test_workbench.py`.

- Empty-task sessions acquire a short name from their first actual request, with a later unambiguous
  issue/MR reference as a prefix. Claude's automatic title can refine the name once; explicit CLI and
  Piper renames retain priority. Names persist across restarts and match the conversation picker.
  Quoted logs, injected context and ambiguous references are ignored; naming never attaches an issue
  or changes access or worktrees. Verification: session/digest regression tests and the isolated
  agent-browser `gui.py --auto-title-only` scenario for Claude and Codex at 1024/1920 px.

- Review stays in its session tab: Overview keeps the original Your turn / Running / Later placement and
  order, regardless of pending reviews. History checks snapshot refs and objects in batches, migrates legacy
  refs together and reuses saved turn statistics. The tab shares in-flight requests, loads history and the
  comparison concurrently, and caches recent comparisons until file/state changes or a 15-second refresh.
  Verification: `test_turnreview.py`, `turnreview.test.mjs`, `queue.test.mjs`, `test_workbench97.py`; the
  agent-browser regression opens a 120-turn history in under two seconds and captures Overview and Review.

- GUI: a one-time "What's new" screen (since 2026-10-13: desktop app, phone client, look, cards, review, agent
  switch, restore, updates) for a Piper home that finished the setup and was in use before the first open-source
  release (first audit record before 2026-10-23). A new home never sees it (finishing the setup marks it seen); it
  never opens next to the Security screen, the restore card or the setup, and waits for the next GUI open instead.
  Shown once, `seen` kept by piperd. Its header has buttons to the desktop app downloads on the
  project page and to the GitHub repository; the Desktop app card links the downloads, the phone card piper.kamest.dev, the footer the changelog. Tests: `test_doctor.WhatsNewNoticeTest`, `whatsnew.test.mjs`.

## Desktop app 0.1.8 (2026-11-04)

- Copy bundled Python with relative links intact, so the runtime remains independent of the signed
  application and Linux AppImage mount. Repair links in existing copies without replacing binaries
  used by a running service. Python checks and extension discovery disable bytecode writes into the
  bundle. Tests: `desktop-runtime.test.mjs`, desktop unit and Electron e2e. Verify the macOS application
  signature after launch when installing the update.

## Desktop app 0.1.7 (2026-11-04)

- Desktop: system light/dark changes no longer raise an uncaught main-process error on macOS, including
  while the setup window is hidden after connecting. Update the title bar overlay only when Electron
  provides its Windows/Linux API; the window background and tray still refresh on every platform.
  Regression: `tests/piper-unit/desktop-theme.test.mjs`; real Electron theme switching:
  `desktop/test/e2e.mjs`.

## 0.1.3 (2026-11-03)

- `piper update` fast-forwards the checkout (`git pull --ff-only`) and restarts a running piperd onto it, with
  sessions kept. With local changes or another branch, it changes nothing and says so. Test: `test_piper_cli.UpdateTest`.
- GUI: opened as `?window=N` (a desktop app window), it keeps its own last session, layout and grid; settings and
  logins stay shared. Test: `environment.test.mjs`.
- Resume conversation grows with a big window: at least 1160 x 860, otherwise 80 % of the window's width and 88 %
  of its height (a fixed size was a third of a large monitor). Test: `convo.test.mjs`.
- Database: a test / prod connection on localhost (your own port-forward) is saved; the editor warns that Piper
  trusts whatever listens there, and the server pin still refuses a different database later. Tests:
  `test_dbtools.py`, `db.test.mjs`.

## Desktop app 0.1.6 (2026-11-03)

Update Piper and per-window sessions need core 0.1.3.

- Confirmation cards are answered outside the window. A notification for a card has Allow / Deny
  buttons, and one for a waiting session has a Reply field (macOS, where the build may post native notifications).
  Each card in the tray menu also has an Allow / Deny submenu. Allow is offered only where the GUI's one-key allow is
  (no red card, no card that asks for text or an "always" choice), and Deny is always offered. Tests:
  `desktop/test/hands.test.mjs`, e2e against a real piperd (`allow_domain` cards, audit shows the answers).
- The tray's Machine menu has Start Docker (Docker Desktop, OrbStack or a Podman machine), Start / Restart
  Piper, Update Piper and Copy Diagnostics (`piper status` + `piper doctor`, with tokens and passwords removed). It
  works while piperd is down. The app runs these through the service's own commands and never owns piperd or Docker.
- More windows. File › New Window (⌘N) and Open Session in New Window put each window on its own session,
  layout and grid, for example a second monitor. They come back in the same place after the app restarts, or on the
  main display when that monitor is gone. The GUI keeps its last session, layout and grid per window (`?window=N`).
  There are no new GUI buttons.
- "Open in IntelliJ" (`idea://open?file=…`) reaches the OS again. Other `idea://` commands stay blocked.

## Desktop app 0.1.5 (2026-11-03)

- Notifications come from the app itself: the main process watches piperd's state (every 5 s) and announces a
  session that turns waiting / needs attention / waiting for trust and a new confirmation card, with the window
  hidden or closed too (a session set aside for later stays quiet, as in the GUI). A click shows the window on that
  session. While a Piper window has focus the GUI notifies as before; the GUI's copy is not posted twice.
  macOS refuses notifications to the ad-hoc signed build ("Notifications are not allowed for this application",
  Electron 45); the app then posts them through `osascript` (shown as Script Editor, a click does not open Piper).
  Renderer notifications (inbox, CI, production) use the same fallback. Tests: `desktop/test/notify.test.mjs`,
  e2e transition + click with the window hidden, and the click route into the real GUI (`#session=`).
- Tray: the number counts only what blocks work (confirmation cards, permission / trust, blocked, security). Waiting
  sessions and the inbox (forge, CI, production) are separate menu rows ("4 sessions waiting", "27 in inbox").
  Test: `policy.test.mjs`.

## 0.1.2 (2026-11-03)

**ptyhost changed** (v9, terminal reconnect and replay). `task piper:restart` is enough: sessions survive and
piperd works with the running ptyhost. The new replay arrives after `task piper:stop -- all` and
`task piper:open` once, which ends every running session - do it when convenient.

- Extensions without commands: Piper loads every trusted extension itself (no wrapper or service flag needed, one
  service name `piperd`), Settings › Extensions lists what was found with Load / Turn off / Add folder, a first-start
  card offers a found extension, a phone or remote browser can only request loading (approved on this computer),
  and an extension whose git origin changed stops loading until trusted again. Manifest API 2 adds `description`,
  `env_file` (parsed, never sourced), `service_env` and `legacy_labels`. The first bare `piper` in a terminal asks
  once; `piper extensions decline <path>` records a "no".
- Installer: an explicit terminal "no" to "Load extension …?" is remembered and not asked again (also by `--yes`);
  without a terminal nothing is recorded.
- Updates finish by themselves: after `git pull` the next `piper status` / `open` / `ensure` (or the desktop app)
  restarts an outdated piperd (sessions survive), the GUI shows "Piper was updated" with a Restart button, and an
  install still running under an extension's old service name moves to `piperd` - at the next start of that old
  service too - keeping its python3, port, projects folder and other baked-in settings. An extension inside the
  checkout that the old service loaded is trusted once, without a question. `PIPER_NO_AUTO_RESTART=1` turns the
  automatic restart off. Service manager calls are bounded, so a held-back launchd job no longer hangs the CLI.

- Databases: a K8S reach over `kubectl port-forward` straight from a cluster kubeconfig
  (`<group>/<cluster>-<kind>[.<tag>].yaml` in `$PIPER_KUBECONFIG_DIR`, default `~/.kube/clusters`); Add connection
  gets Project and Kubeconfig typeaheads, Import from IDEA proposes the likely kubeconfig for a test/prod
  connection, the Database view opens faster, MariaDB 10.x connects and a K8S server pin survives a pod restart.
- Sessions: set a session aside for later (kept by piperd, the same on the phone); agent-created sessions inherit
  the runtime; the Global agent's runtime is configurable with Hole as the default.
- Terminal: ⋯ Redraw terminal and ⋯ Copy terminal diagnostics; a fresh terminal gets its modes before the replay.
- Phone: pairing with one QR code and desktop approval, steadier reading, keys and links, coordinated reconnect
  notices, no zoom into fields and full height after the keyboard closes.
- HTTP client: worktree-aware environments (a verified worktree's files, the main/own stack choice), consistent
  loopback targets, bounded worktree domains before host approval, ingress redirects restored, encoded cookie
  paths preserved; a tunnel skips a port an outgoing connection holds.
- Fixes: Claude limits are fetched right after a window resets; the inbox notifies only newly observed events;
  approved in-place writes are honoured and human Git actions are not blocked; `piper:restart` waits out
  launchd's asynchronous bootout. Commit from explains itself (hover help, hint line).

- GitHub Sponsor button: link the repository to [Kamest on GitHub Sponsors](https://github.com/sponsors/Kamest)
  through `.github/FUNDING.yml`. The public sponsorship page is available.

- README: lead with managing Claude Code and Codex sessions, explain the first session before the feature
  gallery and architecture, and clarify approval-profile defaults and Hole versus direct execution. Existing
  screenshots, downloads and reference links are retained. Verification: the sandboxed `test_public_content`
  suite checks local README links, heading anchors and media paths as well as neutral public examples.

- Sessions on SSH servers (Settings › Servers): a user-level service (`systemd --user`, no sudo, no public port)
  or SSH-only (tmux), Remote Hole, and local HTTP/database tools for a server session through a reverse SSH
  tunnel - credentials stay on this computer and access can be revoked. New session: host → project →
  Claude/Codex → Hole/Direct; Resume with history per host. "Run directly" next to Hole.
- Optional mobile access: pair a phone by QR code or a one-time link (60 s), encrypted iroh relay, manage and
  remove phones, optional Web Push notifications, touch keys for the terminal.
- Quiet window (on by default): a session asks for quiet for heavy work, the others finish what they are doing,
  confirm and wait; queue of requests, operator exceptions, Activity history; agent `quiet_*` tools only on the
  user's explicit request.
- Security profiles Minimal / Recommended / Strict and Custom (manual choices survive upgrades); Recommended asks
  before a push. Customize details with search; Isolation section for direct sessions.
- HTTP client: nested imports and `save_to`, exact binary exports, cookies and globals across files, client TLS
  certificates, OAuth (Client Credentials, Password, refresh, Authorization Code + PKCE, Device Authorization),
  SSE streams, Script log, timeouts; runtime code and files outside the project need a one-shot approval.
- Databases: Own tx / Shared console (Commit all / Rollback all), per-connection visibility for agents (new
  test/prod connections are "Only you"), worktrees see the main checkout's connections.
- Editor and Git: scratch files outside Git (⌥⇧S or ⌘K from anywhere), commit panel with Checked files / Git
  index, Markdown Preview / Edit, resizable panes; reviews compare and commit Git's clean/eol-converted content,
  turn snapshots keep raw bytes.
- Fixes: an "Allow similar for 1 hour" grant never answers a forced card (privileged or strict runs) or a scoped
  profile; remote installs carry the GUI's theme file.
- Fixes: a pending file-revert note waits quietly during a Quiet window or a login dialog (it filled the log);
  approval cards relayed from a server never offer an hour grant, and one-time cards show no Allow ▾ menu.

- CI: keep desktop build and signing artifacts for one day, and screenshots, Store packages and package
  manifests for seven days. Published release assets retain their existing lifetime. Both workflow definitions
  are validated with actionlint.

- Approval cards show what an action changes, reads or sends, collected on the host before the card appears
  (two-second budget, late facts fill in): for a push the branch, protection, commits, diffstat, base-branch CI and
  a secret scan of the diff; for test/dev database writes a rolled-back dry run with "N of M rows change" and a
  before/after preview (Security › Databases › "Dry run test writes before asking", on by default; never for
  schema changes or production); for production reads an EXPLAIN summary and personal-data column names, never
  values; for HTTP the host class, first request, body size and the names of secrets used. Facts that cannot be
  checked are stated. Evidence is written to the audit log next to the decision. Repeated allows suggest opening
  the rule; the Allow menu adds "Allow similar for 1 hour" (expiring, revocable grants).
- Push evidence uses the card's push plan for new/existing branch labels, shows commit hashes beside ellipsized
  subjects and uses a 24-hour checked time. Cards with evidence omit the legacy upstream-ahead summary (a new
  branch has no upstream count); outgoing commits still come from the local remote-tracking refs.
- Review: a session enters To review after each finished turn that changed files. The Review tab lists the turns
  with their diffs and line notes, sends notes to the agent and marks the review done. Revert to here restores the
  session's files to the end of a turn without touching commits, HEAD or the index, saves the current files first
  (Undo / Restore), refuses while a turn runs and tells the agent which files changed. Turn snapshots are pinned
  under `refs/piper/turns/` in the session's private repository so Git GC keeps them.

## Desktop app 0.1.4 (2026-11-03)

- When it starts the stopped service itself (no terminal; at app start and from the offline screen's
  Start Piper), a found extension is offered first on the "An extension was found" screen; Not now is remembered
  with `piper extensions decline` before the service starts. Tray › Extensions… shows loaded / found / origin changed /
  incompatible / failed, lets several extensions be loaded at once and uses piperd's extensions API and self-restart
  while the service runs (the CLI otherwise). The build's discovery shim carries every name the
  discovery module imports (`APIS`, `ENV`); the build fails on a missing one.
- A Microsoft Store package (MSIX/appx, x64 and arm64) next to the unchanged NSIS installer. The Store
  build leaves updates to the Store and, after the reboot that enables WSL, continues setup on the next start.
  CI signs a copy with a throwaway certificate, installs it, starts it and checks the bundled Python in WSL.

## 0.1.1 (2026-10-24)

- `piper demo`: a small demo project and a first session that reaches an approval card.
- Project page: a [security model](https://kamest.github.io/Piper/security.html) (what each layer covers, what it
  does not, the defaults of a fresh install) and a [comparison](https://kamest.github.io/Piper/compare.html) with
  similar tools, with sources. The guide and README no longer claim that a fresh install keeps `~/.claude` and
  `~/.codex` out of the sandbox or reviews `.hole/settings.json` changes: under *Minimal* both are switches you
  turn on. The project page lists the protections that hold from *Minimal* up.

- Installer: discover extension manifests and ask before loading their wrapper. `--yes` accepts registered
  extensions; scan results require a terminal answer or `--extension <path>`. `--no-extensions` skips them.
  Verification is covered by `test_install_sh` with a throwaway checkout, stub tools and terminal consent.

- `install.sh`: one-command install (`curl -fsSL https://kamest.github.io/Piper/install.sh | sh`). It checks the prerequisites, installs hole and Task after
  asking, clones or updates the checkout, copies the example hole settings, then runs the doctor and opens the
  GUI.
- Docs: a user guide for newcomers ([docs/GUIDE.md](docs/GUIDE.md)), the integrations (GitLab, GitHub,
  Mattermost, IntelliJ IDEA, the morning production check, Time, remote access) on their own page
  ([piper/INTEGRATIONS.md](piper/INTEGRATIONS.md)), an example `~/.hole/settings.json`
  ([examples/hole-settings.json](examples/hole-settings.json)), the real list of prerequisites in the README.
- Settings › Security speaks of the agent, Claude Code or Codex alike ("The agent asks you before").
- Project page: link previews with absolute URLs, a section menu on phones, readable without JavaScript, a
  video instead of the GIF, and a 90-second captioned walkthrough (`docs/media/tour.mp4`).

## Desktop app 0.1.3 (2026-10-24)

- The macOS app now carries a complete (ad-hoc) signature, so a downloaded build can be
  opened with System Settings > Privacy & Security > Open Anyway instead of being reported as damaged.
  Windows releases are ready for free signing through SignPath Foundation (off until the project is
  accepted; [code signing policy](docs/CODE_SIGNING.md)). Every release generates a Homebrew cask and winget
  manifests and validates them.

## Desktop app 0.1.2 (2026-10-24)

The first desktop release ([desktop-v0.1.2](https://github.com/Kamest/Piper/releases/tag/desktop-v0.1.2), unsigned):
an Electron window and tray for macOS, Windows (WSL 2) and Linux. It attaches to a running service or runs a
first-run wizard (checks, extension consent, install, retry); quitting it never stops the service or sessions.
Desktop releases have their own `desktop-v*` tags; the core version is unchanged.

- Unit and Electron end-to-end tests run in the OS test sandbox on macOS and Linux; CI builds all six
  platform/architecture pairs and tests them, except Windows on Arm (its runner has no WSL).
- Each published release is installed and started on clean CI machines (`desktop-release.yml`).
- Not yet verified: a clean Windows/WSL first run through the wizard, signing and notarization, and updates
  from one desktop release to the next (`desktop/README.md`).

## 0.1.0 (2026-10-23)

The first public release. See the [release notes](https://github.com/Kamest/Piper/releases/tag/v0.1.0).

- One queue for every session (*Blocked*, *Your turn*, *Running*), approval cards with the exact command, a
  risk level and the rule that asked.
- Security presets *Minimal*, *Recommended* and *Strict*; every guard is its own switch, and what an agent does
  on its own goes to the audit log.
- The Global agent, which plans across projects and starts one session per project.
- Sessions that survive closing the browser and restarting the daemon (the terminals live in ptyhost).
- A terminal grid, a conversation view, Files, a Git window with worktrees and diffs, a database client with SSH
  tunnels, `.http` request runs, Codex ↔ Claude handoff, Claude usage limits, remote access over a tailnet and
  extensions for environment-specific behaviour.

Development notes for this release:

- The test sandbox runs in its own work directory, so CI calls the suites by `$GITHUB_WORKSPACE` paths.
  `scripts/piper-build.sh` uses a global `tsc` only when it is `TSC_VERSION`, otherwise npx with the pinned
  version. `svc_install` on systemd falls back to `id -un` without `$USER`.
- Examples use reserved domains and documentation IP addresses. Core imports are checked against the standard
  library and local modules; database drivers are allowed only in the isolated worker.
- The release revision passed `task piper:e2e` (unit, GUI node tests, `run.py`, `dbprod` with MySQL and
  PostgreSQL, `gui.py` with 804 screens). `http_e2e` was skipped on that machine (no `ijhttp`).
