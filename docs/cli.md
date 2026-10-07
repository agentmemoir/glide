# The `glide` command line

One codebase, two ways in: the installed `glide` console script and
`python -m glide` call the same entry point. There is no second code path.

## The output contract

Only stdout is machine-readable.

**stdout is always JSON. Operator-facing prose goes to stderr.**

That split is what lets a host script parse a result without scraping human text,
and it is why the harness plan, the resume notice, and every idle warning are on
stderr.

| code | meaning |
|---|---|
| `0` | The run completed. |
| `1` | A terminal non-complete outcome: rejected, blocked, or exhausted. Also a non-clean ledger audit. |
| `2` | A config error, or a declined harness plan. |
| `130` | The operator pressed Ctrl-C. The resume state is kept. |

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
| `--version` | Print the installed version as JSON and exit. | — |

A check that cannot be answered in the current environment is reported as
**skipped**, never as a failure: a missing model catalog is an environment gap,
and reporting it as a failure would train you to ignore red output.

## Pipeline flags

Shared by `run`, `selftest`, and `doctor`.

| flag | meaning |
|---|---|
| `--pipeline PATH` | Path to the pipeline YAML file. Required by `run`, `selftest`, and `doctor`. |
| `--input KEY=VALUE` | Set a declared input; repeatable. |
| `--repo DIR` | Working directory the run executes against. Defaults to the current directory. |
| `--dry-run` | Validate and print prompts. Invokes nothing, saves nothing. |
| `--show-prompts` | With `--dry-run`, print the full rendered prompts. |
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

The ledger flags — `--audit-ledger`, `--migrate-ledger`, `--repin-head` — are
covered in `ledger.md`. Hooks are covered in `hooks.md`.

### `--customize-harness` applies only to a run that starts harnesses

Combining it with a flag that never starts one is a usage error, not a silent
no-op: silently ignoring the flag would leave the operator believing they had
chosen a model. That covers `--fuzz`, `--autoexit`, `--nudgecheck`, `--selftest`,
`--doctor`, `--audit-ledger`, `--migrate-ledger`, `--repin-head`, `--mark-done`,
`--reset-rotation`, and `--check-workers`.

## See also

- `running.md` — invocations, exit codes in context, resuming, and checks.
- `ledger.md` — the completion record, attempt authority, and recovery.
- `hooks.md` — lifecycle hooks and `--hooks-override`.
