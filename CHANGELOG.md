# Changelog

Notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The project is in beta and has run in production since September 2026, from a source checkout. Its current version is `0.1.0`, which no release has published yet, so `0.1.0`'s notes stay under `[Unreleased]` until the first tag.

## [Unreleased]

- A live edit of `harnesses.json` between two rounds of a loop is honored at the round boundary even when the edited harness's CLI is discovered through the same PATH the rest of the run uses; the round-boundary re-read no longer falls back to a raw `which` that misses the harness install directories. ([#66](https://github.com/agentmemoir/glide/pull/66))
- Every run writes a stable `<run_dir>/result.json` outcome record for a watcher: `state` (`done`, `failed`, `blocked`, `repair_pending`), `step`, `next`, `reason`, and `via`/`repaired_at`. A resume with no completion record repairs the step from its run log, nonce-matched to its task snapshot, and its required artifact instead of re-running it. The first tick writes the saved output and ledger entry and records `repair_pending`; the next tick re-proves the entry and advances. A failed repair retries without stopping the run, and a moved git commit no longer halts a resume. ([#64](https://github.com/agentmemoir/glide/pull/64))
- `--harness-overlay` can set each machine’s harness list per stage in a sibling overlay file, while preserving the committed list for stages the overlay leaves unchanged. — https://github.com/agentmemoir/glide/pull/58

- `glide run` renders a stage prompt, launches a coding-agent CLI attached, reads its final-line signal, and routes to the next stage.
- Layout-agnostic pipeline and stage formats, with strict, fail-closed validation.
- Harness CLI adapters—`opencode`, `agy`, `cursor`, `hermes`, `cmd`, `claude`, `cline`, `codex`—with model/effort ids and cross-run rotation.
- Lifecycle hooks (`pre_run`, `pre_step`, `post_step`, `post_run`, `on_blocked`, `on_interrupt`) as the engine's only host seam.
- A ledger with attempt authority, a crash journal, and resumable runs.
- Checks: `doctor`, `selftest`, `check-workers`, `fuzz`, `autoexit`, `nudgecheck`.
- Documentation under `docs/`.
- A blocked completion is read from the run log alone: the console-capture scan no longer ends a step on a `*_BLOCKED` word, so echoed tool output or task-prompt text ending in `BLOCKED:` cannot stop a step that is still working. ([#18](https://github.com/agentmemoir/glide/pull/18))
- stdout is machine-readable on every path. `glide run --dry-run` writes its payload as JSON on stdout and its human report on stderr; the step banner and the harness's own console moved from stdout to stderr, so a host script can parse a live run; and a usage error, or a missing `--pipeline` on `run`, `selftest`, `doctor`, or `check-workers`, answers with a `config_error` payload that names the problem. A `--pipeline` path that cannot be read answers with a payload instead of a traceback: `config_error` at exit `2` on `run`, `selftest`, and `doctor`, and the worker-contract error report at exit `1` on `check-workers`. The dry-run payload no longer carries `run_id`, `task_file`, or a copy of the prompt, none of which a preview writes, and `--show-prompts` no longer changes the payload. `--version` reads the version from the distribution that installs the `glide` command, so a clean install reports a number instead of `unknown`. ([#45](https://github.com/agentmemoir/glide/pull/45))
- First-release documentation: an install page, a troubleshooting page, a result-payload reference, and a guide to adding a harness adapter. ([#44](https://github.com/agentmemoir/glide/pull/44))
- `--mark-done` no longer rewinds the cross-run rotation counters. A recovery max-merges the durable counters with the resume snapshot, so a later run cannot re-pick a model an earlier run already used. ([#51](https://github.com/agentmemoir/glide/pull/51))
- The suite runs on a host whose temporary storage is mounted `noexec`. Pytest's base temp directory is now probed for execution, falling back to a checkout-local `.pytest-tmp` when the system temp directory and `/dev/shm` both refuse, so a hook or stub CLI written under `tmp_path` can still run; `mkdtemp`, `TemporaryDirectory`, and a hardcoded `/tmp` are replaced with `tmp_path`; and a lifecycle hook the kernel refuses to execute is reported as `HookRefused` (exit `126`) instead of a missing command. `make noexecscan` and a CI job on noexec storage keep the assumption from returning. ([#53](https://github.com/agentmemoir/glide/issues/53))

