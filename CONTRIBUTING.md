# Contributing

Development happens in this repository on `main` through pull requests. Questions and ideas go to
[Discussions](https://github.com/Kamest/Piper/discussions).

- Describe the behavior change and how you verified it.
- Include a focused regression test (`tests/piper-unit/`: python for `piper/*.py`, `*.test.mjs` for the GUI).
- Run `task piper:test` (and `task piper:e2e` for larger changes). Tests run only inside the
  repository's OS sandbox, outside any agent sandbox.
- A GUI change updates `piper/web/src` and the built `piper/web/dist` together
  (`sh scripts/piper-build.sh`, then `--check`).
- Third-party client code is vendored and pinned by hand (`piper/web/vendor/*/VERSIONS`, `scripts/vendor/`,
  `scripts/vendor-codemirror.sh`); Dependabot covers only the GitHub Actions. A bump updates the files, their
  `VERSIONS`, NOTICE when a license changes, and passes `sh scripts/piper-build.sh --check`.
- Add a line to the *Unreleased* section of [CHANGELOG.md](CHANGELOG.md), and say there when a change touches
  `piper/ptyhost.py`.
- What stands under *Unreleased* on `main` is released by itself once a day (core and the phone client; the desktop
  app when it changed), or at once with **Actions › release › Run workflow**. Computers that follow releases install
  it without asking and there is no way back but a higher version, so merge only what may ship. For a new minor
  version, write its `## 0.2.0 (date)` heading under an empty *Unreleased* yourself.
- Use synthetic fixtures and neutral example hosts. Never include session state, private
  infrastructure details or credentials in code, examples, test results or reports.

AI contributors read [AGENTS.md](AGENTS.md); `CLAUDE.md` imports the same rules. When a companion extension is
available, inspect its instructions and verify affected core/extension contracts in both repositories.
Run extension checks against the core checkout being changed, and include extension-added flows in a full
functional audit. See [the extension seam](ARCHITECTURE.md#extension-seam); organization-specific code and
instructions stay in the companion repository.

By submitting a contribution you agree that it is licensed under the Apache License 2.0
(section 5 of [LICENSE](LICENSE)).
