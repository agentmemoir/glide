# Changelog

Notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). This project intends to
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html); no version has
been released yet.

## [Unreleased]

- `glide run` renders a stage prompt, launches a coding-agent CLI attached, reads
  its final-line signal, and routes to the next stage.
- Layout-agnostic pipeline and stage formats, with strict, fail-closed
  validation.
- Harness CLI adapters — `opencode`, `agy`, `cursor`, `hermes`, `cmd`, `claude`,
  `cline`, `codex` — with model/effort ids and cross-run rotation.
- Lifecycle hooks (`pre_run`, `pre_step`, `post_step`, `post_run`, `on_blocked`,
  `on_interrupt`) as the engine's only host seam.
- A ledger with attempt authority, a crash journal, and resumable runs.
- Checks: `doctor`, `selftest`, `check-workers`, `fuzz`, `autoexit`, `nudgecheck`.
- Documentation under `docs/`.

