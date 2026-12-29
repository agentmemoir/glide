# Running a Pipeline

Two ways in, one code path:

```sh
glide run --pipeline path/to/pipeline.yaml --input key=value
python -m glide run --pipeline path/to/pipeline.yaml --input key=value
```

The installed `glide` console script and `python -m glide` are the same entry point. There is no second implementation.

## Output and Exit Codes

**stdout is always machine-readable JSON. Operator-facing prose goes to stderr.**

That split is what lets a host script parse a result without scraping human text, and it is why the harness plan, the step banner, the harness's own console, the resume notice, the pty-unavailable notice, and the whole `--dry-run` report are on stderr. The engine's own step lines are in the run's `reminders.log`, so they cannot be painted over an agent's screen.

| code | meaning |
|---|---|
| `0` | The run completed, or a dry run validated. |
| `1` | A terminal non-complete outcome: rejected, blocked, or exhausted. Also a non-clean ledger audit or migration, and a failed `check-workers`, `fuzz`, `autoexit`, or `nudgecheck`. |
| `2` | A config error, a declined harness plan, a usage error, a `doctor` report in which a step has no installed harness CLI, or a failed `selftest`. |
| `130` | The operator pressed Ctrl-C, or a live run got `SIGTERM` or `SIGHUP`. The resume state is kept. |

Every run outcome writes a JSON payload on stdout, including a dry run and a refusal. A config error reports `{"state": "config_error", "error": ...}`; a declined or aborted harness plan reports `{"state": "aborted", "reason": ...}` instead, because nothing ran and nothing was claimed. A hook failure adds `hook_point` and `hook_exit`. The one stdout exception is `--help`, which prints usage text.

`result-json.md` is the reference for every payload. `troubleshooting.md` starts from the code you got.

## Common Invocations

```sh
# Validate the pipeline and show each step's harness and prompt size. Invokes nothing, saves nothing.
glide run --pipeline pipeline.yaml --input run_number=1 --input task=README.md --dry-run

# The same, with the full rendered text.
glide run --pipeline pipeline.yaml --input ... --dry-run --show-prompts

# Choose each stage's harness before the job starts.
glide run --pipeline pipeline.yaml --input ... --customize-harness

# Use a local harness overlay from an explicit path.
glide run --pipeline pipeline.yaml --input ... --harness-overlay machine.jsonc

# Continue an interrupted run.
glide run --pipeline pipeline.yaml --input ... --resume

# Start over, archiving the existing run directory.
glide run --pipeline pipeline.yaml --input ... --fresh

# A step's work is done but its run log never got the signal line.
glide run --pipeline pipeline.yaml --input ... --mark-done draft DRAFT_DONE
```

`--harness-overlay PATH` selects a local harness overlay instead of the pipeline's sibling `.pipeline.json` or `.pipeline.jsonc`. The flag also works with `doctor` and `selftest`. It replaces lists before `--customize-harness` offers its choices; a saved `harnesses.json` wins on resume while each harness it names is still declared. See [Per-Machine Harness Overlay](harnesses.md#per-machine-harness-overlay) for the format and checks.

## File Modes

glide creates each directory of a run with mode `0700` and each file with mode `0600`, so only the account that runs glide can read them. This covers the run directory, the state directory, their missing parent folders and subfolders, and the `--fresh` archive. A directory that is already there keeps its mode, and so does a file that glide appends to. A file that glide replaces, such as `resume.json`, is a new file with mode `0600`.

glide does not change the umask, so the agents and hooks it starts create files with the modes they would use without glide.

To share a run, change its mode after the run ends, for example `chmod -R g+rX <run_dir>`. The parent folders that glide created need `g+x` too.

## Resuming

`--resume` continues from `<run_dir>/resume.json`. A run that finds a resume state without being told to resume continues automatically, because that state existing means a previous attempt was interrupted. Every *dominator* of the step it continues at must have a completion record, as with `--from-step`. If one has none, the run stops with a config error that names the step to give to `--from-step`.

`--from-step STEP` resumes at a named step, and only after proving that every *dominator* of that step—a step every path to it must pass through—has a completion record. Jumping to a step whose inputs were never produced would run it with no evidence that the work it depends on happened.

The visit that reruns the named step is not held to that step's round cap, so the rerun runs even when earlier visits reached it. A rerun that is interrupted or stops with an error before the ledger records its visit, or that ends on a `*_BLOCKED` signal, keeps that exemption: a plain `--resume` runs the step again, or records its completion when the harness had finished, and the run goes on. A visit the ledger records ends the exemption, also when a done signal routes it to a `blocked` end. Every later visit counts against the cap again. `resume.json` names the exempt visit as `rerun_visit`.

If a crash journal for the named step is replayed, its commit is recorded and the run continues at the step it routes to, so the named step does not run again.

A finished run refuses to rerun; use `--fresh`. A **blocked** run is different: it is resumable, so the start goes on to the resume path, and its `run.json` stays until the run writes its own outcome.

## The Three States a Step Can End In

**Completed.** The signal matched and the run routed onward.

**Blocked.** Any `*_BLOCKED: <reason>` signal ends the run from any step. The step's output and visits are saved, nothing is consumed, and the operator can fix the blocker and continue. Blocked is the *resumable* non-success: the resume state is kept. The signal is read from the run log; a `*_BLOCKED` word on the console capture, or in echoed tool output, does not end the run. An edge, a skip, an `end` or an `on_exhausted` that names `blocked` ends the run blocked in the same way, and its step runs again on resume. A resume that finds a run left blocked by an earlier checkout names the step that `--from-step` runs.

**Exhausted.** A loop reached its `max_rounds` and ended at its `on_exhausted` state. A cap with no `on_exhausted` is a config error rather than a silent continue. The error names the two ways on: `--mark-done STEP SIGNAL --force` accepts the work the step did, and `--from-step STEP` runs the step again.

## When a Step Does Not Signal

A step runs until it signals. There is no timeout, because only the operator stops a step. But silence is ambiguous—“still working” and “finished and never wrote the signal” look the same from outside—so:

- After a quiet interval the engine writes the **exact** command to write the signal to the run's `reminders.log`, not a description of it. The quiet interval means no progress in the step's run log. The line waits while the current screen shows work that is still happening, so busy work is not called idle. That wait has an age: after one quiet interval of continuous busy, the line is written anyway, and the wait is recorded as a `busy-screen-timeout` gate. The line sits in the run directory rather than on the terminal, because a coding agent owns that terminal and a plain line painted over its screen cannot be read or selected. A person who has to reconstruct the quoting will get it wrong, and a wrong signal line is worse than none.
- That line **leads with a liveness check, not with the command.** A silent screen is not evidence of a finished agent: a TUI can sit through a long thinking block emitting nothing at all, with no progress indicator. Compare the console capture size twice, 30 s apart, and treat a growing capture as an agent still working. The engine makes a different check of its own: it looks for a busy marker on the current screen, and it counts that marker only when the console grew within the last 300 s. The screen is the text after the last clear-screen or cursor-home escape, cut to one screen of that frame, and the row count comes from the terminal's own window size. A console that never repainted falls back to its last three lines. A busy marker counts only while the screen keeps changing, so a frozen screen that shows one is a stall, and the stall is still reported.
- On the pty path it also types a short reminder into the harness's own input. The reminder can never complete a step: its text carries no nonce and no token ending in `BLOCKED`, it is only ever sent to a CLI whose permissions are already auto-approved, it is skipped when the console tail looks like a confirmation prompt, it waits for up to one quiet interval while the current screen shows turn markers on a console that is still growing, and a recent operator keystroke holds it off for `OPERATOR_GRACE_S`. If the TUI accepts the text and drops the Enter, the engine presses Enter again—see the caveat below.

### The Reminder Is Best-Effort, and the Audit Says Why

`reminders.log` in the run directory records deliveries and suppressions: each time a different gate starts to stop the reminder, not on every check. The quiet-interval recovery line goes there too, beside the gate decisions. A line naming a gate means the message was suppressed, and by what:

| Gate | Meaning |
| --- | --- |
| `no-input` | the harness has not started, so there is no input channel |
| `disabled` | this CLI can prompt the operator, so it is never typed into |
| `operator-hold` | someone typed recently; the grace window has not passed |
| `busy-tail` | the current screen shows turn markers on a console that is still growing, so the agent is mid-thought |
| `busy-screen` | the quiet-interval recovery line waited, because the current screen showed work that is still happening |
| `busy-screen-timeout` | the screen kept showing a busy marker for one quiet interval, so the recovery line was written anyway and the engine could not confirm progress |
| `prompt-shaped-tail` | the console tail looks like a dialog |
| `quiet-period-cap` | the allowance for this quiet period is spent |
| `invocation-cap` | the allowance for this whole invocation is spent |
| `too-early` | not enough quiet time yet |
| `delivery-failed` | the write to the pty failed |

An empty `reminders.log` means no gate fired and nothing was sent either.

**Every engine line about a running step goes to the run's `reminders.log`, not to the terminal.** A coding agent's program owns the terminal, and a plain line painted over its screen cannot be read or selected. A gate line records something the engine did *not* do, and there is nothing to act on: no action, and no answer that changes what the engine does next. It is kept there so that a later question—“why did no reminder arrive?”—has a file to answer it. Stderr keeps the harness's own console, the step banner, the resume notice, the attach-mode announcement, and the pty-unavailable notice. The four the engine writes itself are printed before the agent's program starts, and the fifth is the agent's own text, so none of them can paint over its screen.

The rule, rather than a list, because lines are added over time. A delivered reminder and the quiet-interval recovery line ask for a decision, so they live in `<run_dir>/reminders.log` rather than on the terminal, because a coding agent owns that terminal.

**A keystroke only counts if it looks like typing.** A recent printable keystroke holds the reminder off for `OPERATOR_GRACE_S`, because a person at the keyboard owns the agent's input box. A scripted Ctrl-C and a terminal's escape sequence do not, so on an unattended host they cannot delay the reminder to a finished agent.

**Caveat worth knowing before relying on it.** Some CLIs accept a prompt typed into their TUI while the agent is idle and never submit it—opencode issue 20529, closed as “not planned”. The re-sent Enter exists because of that, and it is the only recovery available from outside the process, but it is not a guarantee. To find out what your CLI does, type a short line and Enter into a real idle TUI and watch whether the turn starts. `glide nudgecheck` cannot tell you that: it runs the reminder checks against a fake TUI, with no spend.

If the work really is done and the signal was simply never written, recover it explicitly:

```sh
glide run --pipeline pipeline.yaml --input ... --mark-done draft DRAFT_DONE
```

This appends the signal to the step's run log, records the completion through the same journal the router uses, and advances the resume state. No harness is invoked and rotation is untouched, because no new invocation happened. It refuses a signal that matches no edge and a step with a dominator that has no completion record. It also refuses a signal that would route a step at its round cap back to an already-visited step, unless you add `--force`.

Verify the work before you use it. `--mark-done` is a statement that the work is finished, and the engine takes it at your word. While the live run is still attached, glide refuses `--mark-done`: the live run holds the lock on its run directory, and `--mark-done` needs that lock.

### The Reminder Schedule

The values live in `src/glide/reminder.py` as module constants. No configuration key and no environment variable changes them; a caller that embeds the engine passes its own plan, which is how the test suite compresses the schedule to run in a second.

| setting | default | meaning |
| --- | --- | --- |
| `IDLE_REMIND_S` | 300 s | Quiet time before the first reminder. It measures no progress in the step's run log, and the reminder waits while the current screen shows a busy marker, for one quiet interval of continuous busy. The marker is looked for on one screen of the current frame, and it counts only while the screen keeps changing. |
| `IDLE_REMIND_BACKOFF` | 2.0 | Each later reminder waits this much longer than the one before it. |
| `IDLE_REMIND_MAX` | 3 | Reminders allowed per uninterrupted quiet period. |
| `IDLE_REMIND_TOTAL_MAX` | 12 | Reminders allowed per invocation, however many quiet periods it has. |
| `OPERATOR_GRACE_S` | 60 s | How long a keystroke that looks like typing holds the reminder off. |
| `IDLE_REMIND_RESUBMIT_S` | 2 s | How long to wait before pressing Enter again. |
| `IDLE_REMIND_SUBMIT_TRIES` | 3 | How many times a reminder may press Enter in all: once with the text, then again while the run log does not grow. |

The two caps are why a long step cannot be typed at indefinitely. The per-quiet-period allowance refills when the run log grows again, not when the console repaints; the per-invocation allowance does not.

### Why the Reminder Is Shaped This Way

The alternatives, and what each one does not fix, so the next change is chosen against something rather than by taste:

| Option | Fixes | Leaves broken |
| --- | --- | --- |
| Bound the operator hold (chosen) | a keypress no longer silences a whole run | a dropped Enter; a silent mid-thought agent |
| Skip only when the input box holds text | never overwrites a human's draft | needs TUI-specific parsing no generic engine can do |
| Re-send Enter while the agent logs no progress (chosen) | a TUI that drops the Enter | a CLI that ignores typed input entirely |
| Refill the allowance on run-log progress (chosen) | a long step no longer spends its budget early | nothing on its own |
| Read the current screen instead of the console tail (chosen) | a full-screen agent's status line is seen, so a busy turn is not called idle | the text after the last cursor-home, which can hold a stale marker; the fallback to the last three lines applies only to a console that never repainted; the search covers one screen of the frame, taken from the terminal's own row count |
| Type the text but never press Enter | cannot submit a human's fragment | the message is never delivered at all |
| Deliver out of band, through the CLI's own API | immune to TUI submission state | needs a per-CLI sender; `nudge.deliver` is the seam |

The chosen set is the one needing no TUI-specific knowledge. That is also its limit: everything here is best-effort, which is why the recovery line in `<run_dir>/reminders.log` and `--mark-done` remain the real tools.

## Host Behaviour

Anything specific to your project—claiming work, syncing, notifying, publishing— belongs in hooks, not in the engine. See `hooks.md`.

The engine decides the harness plan *before* the `pre_run` hook, so a plan this run cannot honour stops it having claimed anything.

## Checks

```sh
glide doctor --pipeline pipeline.yaml    # which CLIs are installed
glide selftest --pipeline pipeline.yaml --input NAME=VALUE   # static checks, no inference spend; repeat --input for each required input
glide selftest --pipeline pipeline.yaml --input NAME=VALUE --live   # adds probes that spend
glide check-workers --pipeline pipeline.yaml     # the worker contract
glide fuzz --trials 50                   # randomized router property trials
glide autoexit                           # scripted auto-exit checks, no spend
glide nudgecheck                         # scripted idle-reminder checks over a pty
```

A check that cannot be answered in the current environment is reported as **skipped**, never as a failure. A model catalog that is not configured is an environment gap, and reporting it as a failure would train you to ignore red output—which is how a real failure gets missed. A harness CLI that is not installed is different: `selftest` reports it as a failure.

`--dry-run`, `check-workers`, and the test suite create nothing outside a temp directory. `glide fuzz` generates random pipelines in temp directories and asserts the router's invariants on each.

## From a Source Tree

The supported path is an editable install:

```sh
uv sync
uv run glide run --pipeline pipeline.yaml --input ...
```

If a caller genuinely cannot install the package, it may invoke the module form with an explicit `PYTHONPATH`. That is a caller decision, not a reason for the engine to mutate its own import path.
