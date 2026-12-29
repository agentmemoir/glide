# Troubleshooting

Every entry here is a failure the engine reports by name. Start with the payload: stdout carries `state`, and `state` says which of these you have. See [result-json.md](result-json.md).

```sh
glide run --pipeline pipeline.yaml --input task=README.md 2>/dev/null | jq
```

## `config_error: step <id>: no harness is available`

**Symptom.** Exit code 2. The error names the step and every missing CLI.

**Cause.** Availability is binary presence: the CLI word in the harness id maps to an executable, and `which` finds it or does not. A pipeline whose every listed id is missing cannot start, so it stops before claiming anything.

**Fix.** Install one of the CLIs the step names, or point the stage at one you have. Then:

```sh
glide doctor --pipeline pipeline.yaml
```

`doctor` answers the same question before a run. **A `--dry-run` fails this way too**, because a preview resolves the same harness plan a run would use, even though it invokes nothing.

## `pipeline: cannot read <path>`

**Symptom.** `run`, `selftest`, and `doctor` exit `2` with a `config_error` payload naming the unreadable path; `check-workers` exits `1` with a worker-contract error report naming it.

**Cause.** The `--pipeline` path is mistyped, moved, or unreadable, and the engine reads that file before any payload exists.

**Fix.** Check the path exists and is readable, then confirm the pipeline loads:

```sh
glide doctor --pipeline pipeline.yaml
```

## A step that never signals

**Symptom.** The step runs and nothing happens. There is no timeout, because only the operator stops a step.

**Why it looks like this.** Silence is ambiguous: "still working" and "finished and never wrote the signal" are the same screen. A TUI can also sit through a long thinking block emitting nothing at all.

**What the engine does.** After a quiet interval it writes the exact command to write the signal to `<run_dir>/reminders.log`, leading with a liveness check — it compares the console capture size 30 s apart, and treats a growing capture as an agent still working. The quiet interval means no progress in the step's run log. The engine reads the current screen too, which is one screen of the current frame, and it waits while that screen shows work that is still happening, so a busy agent is not called idle. That wait has an age: after one quiet interval of continuous busy, the line is written anyway, and the wait is recorded as a `busy-screen-timeout` gate. On the pty path it also types a short reminder into the harness's input. Every decision is recorded in `<run_dir>/reminders.log`, including the ones it did *not* take, and each suppression names its gate. That file is where to look, because a coding agent owns the terminal and the engine does not paint lines over it.

**The caveat worth knowing.** Some CLIs accept a typed prompt and never submit it (opencode issue 20529, closed as "not planned"). The engine re-sends Enter while the console stays flat, but that is best-effort, not a guarantee.

**Recovery.** If the work really is done and only the line is missing:

```sh
glide run --pipeline pipeline.yaml --input ... --mark-done draft DRAFT_DONE
```

That records the completion through the same journal the router uses, with no harness invoked. Verify the work first: `--mark-done` takes your word for it. A declared `post_step` hook still runs first; if it refuses, the step is not recorded. Do not run it while the live run is still attached: two processes writing one run directory produce two completion records for one step, and the rotation counters are written from the recovery's own view of them, which can lower them ([#43](https://github.com/agentmemoir/glide/issues/43)).

## The signal is written but the step does not advance

**Cause, in order of likelihood.** The signal line is not the last non-empty line of the run log; it lacks this invocation's nonce; or it names a word the step does not route on.

A non-`*_BLOCKED*` signal must carry the nonce appended to the task file, as its own token. A nonce quoted from an earlier prompt is stale. A blocked signal needs no nonce, and it is read from the run log only: a `*_BLOCKED` word on the console capture, or in echoed tool output, does not end a step.

`docs/stage-format.md` has the signal rules in full.

## A hook failed

**Symptom.** Exit code 2, and the payload carries `hook_point` and `hook_exit`.

**Cause.** A declared hook that is missing or exits nonzero stops the run at the point it gates. It never proceeds silently.

**Fix.** Fix the command, or remove it from the pipeline's `hooks` block. The run stopped before claiming anything at `pre_run`; a later point means the work up to there is recorded and `--resume` continues from it.

## `run already finished as <state>; --fresh to start over`

**Cause.** The run directory holds a terminal marker, and a finished run refuses to rerun.

**Fix.** `--fresh` archives the run directory to `<run_dir>.prev-<epoch>` and starts over. It refuses a directory with files but none of `run.json`, `resume.json`, `ledger.json` or `harnesses.json`, because no glide run wrote those files; there is no run to archive there, so start without `--fresh`. A **blocked** run is the exception: it is resumable, so its stale marker is dropped and `--resume` continues.

## `no resume state at <path> (nothing to continue)`

**Cause.** `--resume` or `--from-step` was asked for with no saved resume state.

**Fix.** Drop the flag to start normally, or check the run directory you named. A resume state is written while a run is interrupted, not after it finishes.

## Ledger authority fail

**Symptom.** A message naming a step whose output "changed since completion" or whose artifact changed.

**Cause.** The ledger re-proves every entry against the current state on resume, so a doctored or drifted run directory is caught rather than trusted. The recorded commit is advisory and never raises this error.

**Fix.** Read the failure: it names which pin moved. Then use the recovery flags, which report before they change anything:

```sh
glide run --pipeline pipeline.yaml --audit-ledger      # report, change nothing
glide run --pipeline pipeline.yaml --migrate-ledger    # backfill task pointers
glide run --pipeline pipeline.yaml --repin-head --repin-reason "…"
```

`--repin-head` updates the recorded commit for the audit trail; it does not change any output or artifact proof. `docs/ledger.md` covers what each one does.

## A check reports `skipped`

This is not a failure. A check that cannot be answered in the current environment — a missing model catalog, for example — is reported as **skipped**, because reporting an environment gap as a failure trains you to ignore red output, and that is how a real failure gets missed. The model check also reports `skipped` for a CLI that has no catalog to read, such as `claude` or `cline`.

## `<file> does not parse (nested deeper than <n> levels)`

**Symptom.** Exit code 2 with a `config_error` payload. The message names the file and the limit, for example `resume.json does not parse (nested deeper than 200 levels)`. A write that is too deep fails as `cannot write <file>: nested deeper than <n> levels`.

**Cause.** A JSON state file nests deeper than the limit: 200 levels for state files, and 201 for the crash journal, `.pending-commit.json`. The limit is far above any record glide writes, so the file was probably edited by hand or damaged.

**Fix.** Restore the file from a copy of the run directory. Without a copy, run `--fresh` on its own, without `--resume` or `--from-step`. It archives the run directory to `<run_dir>.prev-<epoch>` and starts over, so the damaged file stays in that archive.

## `config_error: step <id>: loop cap hit with no on_exhausted`

**Symptom.** Exit code 2 with a `config_error` payload that names the step. The loop reached its `max_rounds` cap, and the step has no `on_exhausted` state to route to.

**Cause.** A cap with no `on_exhausted` is a config error, because routing onward anyway would silently ignore the cap.

**Fix.** Use one of the two ways on that the error names:

- `--mark-done STEP SIGNAL --force` accepts the work the step already did, and the run moves on.
- `--from-step STEP` runs the step again. That rerun visit is not held to the cap.

To end the loop at a normal state instead, add `on_exhausted` to the step. `pipeline-format.md` describes it.

## Nothing in the docs matches

Report it with the command you ran, what came back, and the version:

```sh
glide --version
```

That prints the installed version as JSON, and needs no subcommand. Include the exit code and your platform; the payload's `state` and the run's `<run_dir>/run.json` are the two files that say what the engine decided.
