# Running a pipeline

Two ways in, one code path:

```sh
glide run --pipeline path/to/pipeline.yaml --input key=value
python -m glide run --pipeline path/to/pipeline.yaml --input key=value
```

The installed `glide` console script and `python -m glide` are the same entry
point. There is no second implementation.

## Output and exit codes

**stdout is always machine-readable JSON. Operator-facing prose goes to stderr.**

That split is what lets a host script parse a result without scraping human text,
and it is why the harness plan, the resume notice, and every idle warning are on
stderr.

| code | meaning |
|---|---|
| `0` | The run completed. |
| `1` | A terminal non-complete outcome: rejected, blocked, or exhausted. |
| `2` | A config error, or a declined harness plan. |
| `130` | The operator pressed Ctrl-C. The resume state is kept. |

Every code writes a JSON payload on stdout. A config error reports
`{"state": "config_error", "error": ...}`; a declined or aborted harness plan
reports `{"state": "aborted", "reason": ...}` instead, because nothing ran and
nothing was claimed. A hook failure adds `hook_point` and `hook_exit`.

## Common invocations

```sh
# Validate the pipeline and print every prompt. Invokes nothing, saves nothing.
glide run --pipeline pipeline.yaml --input run_number=1 --input task=README.md --dry-run

# The same, with the full rendered text.
glide run --pipeline pipeline.yaml --input ... --dry-run --show-prompts

# Choose each stage's harness before the job starts.
glide run --pipeline pipeline.yaml --input ... --customize-harness

# Continue an interrupted run.
glide run --pipeline pipeline.yaml --input ... --resume

# Start over, archiving the existing run directory.
glide run --pipeline pipeline.yaml --input ... --fresh

# A step's work is done but its run log never got the signal line.
glide run --pipeline pipeline.yaml --input ... --mark-done draft DRAFT_DONE
```

## Resuming

`--resume` continues from `<run_dir>/resume.json`. A run that finds a resume state
without being told to resume continues automatically, because that state existing
means a previous attempt was interrupted.

`--from-step STEP` resumes at a named step, and only after proving that every
*dominator* of that step — a step every path to it must pass through — has a
completion record. Jumping to a step whose inputs were never produced would run it
with no evidence that the work it depends on happened.

A finished run refuses to rerun; use `--fresh`. A **blocked** run is different: it
is resumable, so its stale terminal marker is dropped and the run continues.

## The three states a step can end in

**Completed.** The signal matched and the run routed onward.

**Blocked.** Any `*_BLOCKED: <reason>` signal ends the run from any step. The step's
output and visits are saved, nothing is consumed, and the operator can fix the
blocker and continue. Blocked is the *resumable* non-success: the resume state is
kept.

**Exhausted.** A loop reached its `max_rounds` and ended at its `on_exhausted`
state. A cap with no `on_exhausted` is a config error rather than a silent
continue.

## When a step does not signal

A step runs until it signals. There is no timeout, because only the operator stops
a step. But silence is ambiguous — "still working" and "finished and never wrote
the signal" look the same from outside — so:

- After a quiet interval the engine prints the **exact** command to write the
  signal, not a description of it. An operator who has to reconstruct the quoting
  will get it wrong, and a wrong signal line is worse than none.
- On the pty path it also types a short reminder into the harness's own input. The
  reminder can never complete a step: its text carries no nonce and no token ending
  in `BLOCKED`, it is only ever sent to a CLI whose permissions are already
  auto-approved, it is skipped when the console tail looks like a confirmation
  prompt, and any operator keystroke suppresses it for the rest of the invocation.
  Every delivery is recorded in a run-level `reminders.log`, never in the run log
  the router scans.

If the work really is done and the signal was simply never written, recover it
explicitly:

```sh
glide run --pipeline pipeline.yaml --input ... --mark-done draft DRAFT_DONE
```

This appends the signal to the step's run log, records the completion through the
same journal the router uses, and advances the resume state. No harness is invoked
and rotation is untouched, because no new invocation happened. It refuses a signal
that matches no edge, and refuses a step at its round cap unless you add `--force`.

Verify the work before you use it. `--mark-done` is a statement that the work is
finished, and the engine takes it at your word.

## Host behaviour

Anything specific to your project — claiming work, syncing, notifying, publishing —
belongs in hooks, not in the engine. See `hooks.md`.

The engine decides the harness plan *before* the `pre_run` hook, so a plan this run
cannot honour stops it having claimed anything.

## Checks

```sh
glide doctor --pipeline pipeline.yaml    # which CLIs are installed
glide selftest --pipeline pipeline.yaml   # static checks, no inference spend
glide selftest --pipeline pipeline.yaml --live   # adds probes that spend
glide check-workers --pipeline pipeline.yaml     # the worker contract
glide fuzz --trials 50                   # randomized router property trials
glide autoexit                           # scripted auto-exit checks, no spend
```

A check that cannot be answered in the current environment is reported as
**skipped**, never as a failure. A model catalog that is not configured is an
environment gap, and reporting it as a failure would train you to ignore red
output — which is how a real failure gets missed.

`--dry-run`, `--check-workers`, and the test suite create nothing outside a temp
directory. `glide fuzz` generates random pipelines in temp directories and asserts
the router's invariants on each.

## From a source tree

The supported path is an editable install:

```sh
uv sync
uv run glide run --pipeline pipeline.yaml --input ...
```

If a caller genuinely cannot install the package, it may invoke the module form
with an explicit `PYTHONPATH`. That is a caller decision, not a reason for the
engine to mutate its own import path.
