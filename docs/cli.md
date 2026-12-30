# The `glide` Command Line

One codebase, two ways in: the installed `glide` console script and `python -m glide` call the same entry point. There is no second code path.

## The Output Contract

**stdout is always JSON. Operator-facing prose goes to stderr.**

That split is what lets a host script parse a result without scraping human text, and it is why the harness plan, the step banner, the harness's own console, the resume notice, the pty-unavailable notice, and the whole `--dry-run` report are on stderr. The engine's own step lines are in the run's `reminders.log` instead, so they never land on an agent's screen. A dry run follows the same contract as every other command: the payload on stdout is the plan.

A refusal is an outcome like any other, so it carries a payload too. All four pipeline commands answer a missing `--pipeline` with a `config_error` payload, and so does a usage error the argument parser refuses itself. A `--pipeline` path that cannot be read answers with a payload instead of a traceback: `config_error` at exit `2` on `run`, `selftest`, and `doctor`, and the worker-contract error report at exit `1` on `check-workers`.

The one exception is `--help`: it prints usage text to stdout, where command-line convention expects it.

`result-json.md` is the reference for the payload. The exit codes are in `running.md`, in context.

## Commands

| command | does | flags |
|---|---|---|
| `run` | Run, preview, or recover one pipeline. | Pipeline flags |
| `selftest` | Static harness checks, with no inference spend. | Pipeline flags, `--live` |
| `doctor` | Report which harness CLIs a pipeline needs, and whether they are installed. | Pipeline flags |
| `check-workers` | Static worker-contract check, derived from a pipeline. | `--pipeline` |
| `fuzz` | Randomized router property trials. | `--trials N` |
| `autoexit` | Scripted auto-exit checks with a fake harness (no spend). | — |
| `nudgecheck` | Scripted idle-reminder checks over a pty (no spend). | — |

`glide --version` takes no subcommand: it prints the installed version as JSON and exits.

A check that cannot be answered in the current environment is reported as **skipped**, never as a failure: a missing model catalog is an environment gap, and reporting it as a failure would train you to ignore red output.

`doctor` exits `0` when every step has at least one installed harness CLI, and `2` when a step has none, so a script can gate on it. The JSON report goes to stdout either way. Its `all_installed` field is `false` whenever any listed CLI is missing, even when each step has an installed fallback, so only a step with no installed CLI fails the command.

## Pipeline Flags

Shared by `run`, `selftest`, and `doctor`.

| flag | meaning |
|---|---|
| `--pipeline PATH` | Path to the pipeline YAML file. Required by `run`, `selftest`, `doctor`, and `check-workers`. |
| `--input KEY=VALUE` | Set a declared input; repeatable. |
| `--repo DIR` | Working directory the run executes against. Defaults to the current directory. |
| `--run-root DIR` | Folder that holds `run_dir` and `state_dir`, for a run whose repository is another folder, such as a linked worktree. `run` and `selftest` only. See below. |
| `--dry-run` | Validate and print each prompt's size and task file path. Invokes nothing and saves nothing, but it still resolves the harness plan, so at least one listed CLI must be on PATH. |
| `--show-prompts` | With `--dry-run`, print the full rendered prompts on stderr. The payload is unchanged. |
| `--resume` | Continue a saved run from `resume.json`. |
| `--from-step STEP` | Resume at `STEP`, and only after proving every dominator of it completed. If a crash journal for `STEP` is replayed, its commit is recorded and the run continues at the step it routes to, so `STEP` does not run again. |
| `--fresh` | Archive the run directory (to `<run_dir>.prev-<epoch>`) and start over. A directory that holds files but no glide run is refused. A start over keeps no saved run to continue, so `--fresh` with `--resume` or `--from-step` is refused and leaves the run directory as it was. |
| `--customize-harness` | Choose each stage's harness before the job starts. |
| `--reset-rotation` | Delete this pipeline's rotation file and exit. |
| `--mark-done STEP SIGNAL` | Record `STEP` as finished with `SIGNAL` and advance without invoking any harness. The step's `post_step` hook runs first, and a refusal stops the command. A finished run refuses the flag, and its records stay as they are. |
| `--force` | With `--mark-done`, allow advancing past a `max_rounds` loop cap. |
| `--audit-ledger` | Report ledger authority gaps without changing files. |
| `--migrate-ledger` | Backfill deterministic ledger task pointers. |
| `--repin-head` | Re-point every ledger entry's commit at the current commit. |
| `--repin-reason TEXT` | Why the commit moved. Required with `--repin-head`. |
| `--hooks-override PATH` | Host-local hook override file to read instead of the default. A path that names no file is a `config_error`. |

The ledger flags—`--audit-ledger`, `--migrate-ledger`, `--repin-head`—are covered in `ledger.md`. Hooks are covered in `hooks.md`.

### `--run-root` Keeps the Run Outside the Repository

Without this flag, `run_dir` must lie inside the repository. With `--run-root DIR`, a relative `run_dir` and a relative `state_dir` resolve against `DIR`, and both must lie inside `DIR` after symbolic links are followed. The stages, the inputs, and the git commands keep `--repo`.

`DIR` must be an existing folder, and it must not be a `.git` directory or lie inside one. A relative `DIR` is taken from the current directory. `run_dir` must not be `DIR` itself, a folder that holds the repository, or a git checkout (a folder with a `.git` entry). A folder that breaks a rule stops the command with a `config_error`, before anything is created.

The flag is not saved with the run. Give the same `--run-root` to every later command for that run: `--resume`, `--from-step`, `--mark-done`, `--fresh`, `--reset-rotation`, `--audit-ledger`, `--migrate-ledger`, and `--repin-head`.

### `--customize-harness` Applies Only to a Run That Starts Harnesses

Combining it with a flag that never starts one is a usage error, not a silent no-op: silently ignoring the flag would leave the operator believing they had chosen a model.

That covers the subcommands that start no harness — `fuzz`, `autoexit`, `nudgecheck`, `selftest`, `doctor`, and `check-workers` — and the flags that end the command before a harness would start: `--audit-ledger`, `--migrate-ledger`, `--repin-head`, `--mark-done`, and `--reset-rotation`.

## See Also

- `result-json.md`: every key of the payload on stdout.
- `running.md`: invocations, exit codes in context, resuming, and checks.
- `ledger.md`: the completion record, attempt authority, and recovery.
- `hooks.md`: lifecycle hooks and `--hooks-override`.
