# The `glide` Command Line

One codebase, two ways in: the installed `glide` console script and
`python -m glide` call the same entry point. There is no second code path.

## The Output Contract

Only stdout is machine-readable.

**stdout is always JSON. Operator-facing prose goes to stderr.**

That split is what lets a host script parse a result without scraping human text,
and it is why the harness plan, the resume notice, every idle warning, and the
whole `--dry-run` report are on stderr. A dry run follows the same contract as
every other command: the payload on stdout is the plan.

`result-json.md` is the reference for the payload. The exit codes are in
`running.md`, in context.

One case writes no payload: a usage error, which the argument parser refuses
itself. A missing command, or `--customize-harness` combined with something that
starts no harness, prints the parser's own message to stderr and exits `2`.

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

`glide --version` takes no subcommand: it prints the installed version as JSON and
exits.

A check that cannot be answered in the current environment is reported as
**skipped**, never as a failure: a missing model catalog is an environment gap,
and reporting it as a failure would train you to ignore red output.

## Pipeline Flags

Shared by `run`, `selftest`, and `doctor`.

| flag | meaning |
|---|---|
| `--pipeline PATH` | Path to the pipeline YAML file. Required by `run`, `selftest`, and `doctor`. |
| `--input KEY=VALUE` | Set a declared input; repeatable. |
| `--repo DIR` | Working directory the run executes against. Defaults to the current directory. |
| `--dry-run` | Validate and print every prompt. Invokes nothing and saves nothing, but it still resolves the harness plan, so at least one listed CLI must be on PATH. |
| `--show-prompts` | With `--dry-run`, print the full rendered prompts on stderr and include them in the payload. |
| `--resume` | Continue a saved run from `resume.json`. |
| `--from-step STEP` | Resume at `STEP`, and only after proving every dominator of it completed. |
| `--fresh` | Archive the run directory (to `<run_dir>.prev-<epoch>`) and start over. |
| `--customize-harness` | Choose each stage's harness before the job starts. |
| `--reset-rotation` | Delete this pipeline's rotation file and exit. |
| `--mark-done STEP SIGNAL` | Record `STEP` as finished with `SIGNAL` and advance without invoking any harness. |
| `--force` | With `--mark-done`, allow advancing past a `max_rounds` loop cap. |
| `--audit-ledger` | Report ledger authority gaps without changing files. |
| `--migrate-ledger` | Backfill deterministic ledger task pointers. |
| `--repin-head` | Re-point every ledger entry's commit at the current commit. |
| `--repin-reason TEXT` | Why the commit moved. Required with `--repin-head`. |
| `--hooks-override PATH` | Host-local hook override file to read instead of the default. |

The ledger flags—`--audit-ledger`, `--migrate-ledger`, `--repin-head`—are
covered in `ledger.md`. Hooks are covered in `hooks.md`.

### `--customize-harness` Applies Only to a Run That Starts Harnesses

Combining it with a flag that never starts one is a usage error, not a silent
no-op: silently ignoring the flag would leave the operator believing they had
chosen a model.

That covers the subcommands that start no harness — `fuzz`, `autoexit`,
`nudgecheck`, `selftest`, `doctor`, and `check-workers` — and the flags that end
the command before a harness would start: `--audit-ledger`, `--migrate-ledger`,
`--repin-head`, `--mark-done`, and `--reset-rotation`.

## See Also

- `result-json.md`: every key of the payload on stdout.
- `running.md`: invocations, exit codes in context, resuming, and checks.
- `ledger.md`: the completion record, attempt authority, and recovery.
- `hooks.md`: lifecycle hooks and `--hooks-override`.
