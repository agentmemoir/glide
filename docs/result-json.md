# The Payload on stdout

Every run writes JSON to stdout and puts operator prose on stderr. This page is the reference for what is on stdout.

Prose means everything else the engine says: the harness plan, the step banner, the harness's own console, and every refusal sentence. The engine's own step lines, such as the idle reminder, are in the run's `reminders.log` and not on the terminal. The one stdout exception is `--help`, which prints usage text where command-line convention expects it.

```sh
glide run --pipeline pipeline.yaml --input task=README.md | jq .state
```

## Two shapes, one rule

The payload answers one question: **what happened.** Its `state` says which shape it is, and the keys beside `state` belong to that shape.

| `state` | when | keys beside `state` |
|---|---|---|
| a terminal state name | the run reached an end | `run_id`, `transcript`, `events`, `hooks` |
| `advanced` | `--mark-done` moved the run on | `run_id`, `advanced_to`, `transcript`, `events`, `hooks` |
| `blocked` | a `*_BLOCKED` signal, an edge, skip, `end` or `on_exhausted` that names `blocked`, or `--mark-done` at a blocked target | `run_id`, `transcript`, `events`, `hooks` |
| `repair_pending` | a resume repaired a missing completion record and launched nothing | `run_id`, `transcript`, `events`, `hooks` |
| `dry_run` | `--dry-run` validated and rendered | `steps` |
| `config_error` | the run could not start | `error`, and `hook_point`/`hook_exit` on a hook failure |
| `aborted` | the harness plan was declined | `reason` |
| `interrupted` | Ctrl-C or a signal | `resume`, `hooks` |

A terminal state name is whatever the pipeline's `ends` list declares. Two names carry engine meaning on top of that. `completed` is the one the engine reads as success, and it is what makes the exit code `0`. `blocked` is the resumable non-success, so its resume state is kept. Any other end name, such as `rejected`, is terminal without being a success, which is exit code `1`. A run that ended at `on_exhausted` carries that state's name too.

`repair_pending` is a no-launch tick: no step finished now, so the resume state is kept and the exit code is `0`. The next tick re-proves the repair and advances.

## The stable run outcome: `result.json`

Watching a run by its stdout payload or its `run.json` marker ties a caller to the engine's own resume rules. Beside them, glide writes `<run_dir>/result.json`, atomically, with one small, stable shape:

```json
{
  "state": "repair_pending",
  "step": "developer",
  "next": "developer",
  "reason": "repaired from evidence; advances on the next tick",
  "via": "auto-repair",
  "repaired_at": "2026-10-19T11:30:00Z"
}
```

| field | meaning |
|---|---|
| `state` | `done`, `failed`, `blocked`, or `repair_pending` |
| `step` | the step the outcome concerns, when one is known |
| `next` | the end state for a terminal outcome, the step to resume for a resumable one |
| `reason` | the completing signal, the blocked line, or the repair error |
| `via` / `repaired_at` | the completion provenance, when a ledger entry has it |

`done` is the engine's `completed` success. Any other terminal end, such as `rejected`, is `failed`. `blocked` and `repair_pending` are the resumable outcomes. A `--mark-done` that moves the run on writes `repair_pending`, with `next` set to the step the run moved to. This file is the contract a watcher reads; `run.json` and the stdout payload keep their own shapes.

### Which starts write it

A record is written when:

- the run reaches an end state or `blocked`, also by `--mark-done`;
- a repair tick ends as `repair_pending`, or a `--mark-done` moves the run on;
- a config error stops a start that runs steps after its `pre_run` hook point passed. The record is `failed`, with the error text and no step;
- a `--mark-done`, `--repin-head`, `--audit-ledger` or `--migrate-ledger` command stops with a config error after glide loaded the pipeline and the inputs. The record is `failed` too, unless `result.json` already says `blocked` or `repair_pending`, `run.json` shows that the run finished, or another process holds the run directory.

No record is written when:

- a config error is in the command line, the pipeline, an input, a hook declaration or a harness overlay;
- a config error stops a start that runs steps before its `pre_run` hook point passed, such as an unknown `--from-step`, a missing harness map or a failed `pre_run` hook;
- the run already finished, or another process holds the run directory;
- the harness plan is declined (`aborted`);
- Ctrl-C or a signal interrupts the run;
- it is a dry run;
- `--audit-ledger`, `--migrate-ledger` or `--repin-head` gives its report, or `--reset-rotation` runs;
- the process is killed, or ends with a traceback.

A start that writes no record leaves the `result.json` of an earlier start as it was, so the file can describe an older outcome. `--fresh` moves the old record away with the rest of the run directory before the `pre_run` hook, so a `--fresh` start that stops after that move and writes no record leaves none.

## The run result

A finished run, a blocked run, a repair tick and a `--mark-done` recovery all carry the same result body on stdout. A run that reaches an end state or `blocked`, also by `--mark-done`, writes that object to `<run_dir>/run.json` too. A repair tick and a `--mark-done` that moves the run on write no `run.json`.

```json
{
  "run_id": "…",
  "state": "completed",
  "transcript": [ … ],
  "events": [ … ],
  "hooks": [ … ]
}
```

`hooks` travels inside the result so a run stays reconstructible even when a host-local override changed which hooks ran.

### A `transcript` row

One row per completion, in order.

| key | meaning |
|---|---|
| `step` | The step id that completed. |
| `harness` | The harness id that did the work. |
| `agent` | Its display name. |
| `signal` | The signal line that was accepted. |

### An `events` entry

One entry per completion, holding the operator-facing audit record.

| key | meaning |
|---|---|
| `step` | The step id. |
| `harness` | The harness id. |
| `agent` | Its display name. |
| `task_file` | The task file that was invoked. |
| `prompt_sha256` | The hash of the exact prompt, not the prompt itself. |
| `duration_s` | How long the invocation took. |
| `visits` | The attempt number. |
| `signal` | The signal line that was accepted. |
| `via` | Optional. How the step routed: `edge`, `end`, `skip`, `exhausted`, `blocked`, `mark-done`, or `auto-repair`. |
| `routed_to` | Optional. The step id or terminal state the run went to. |
| `skipped` | Optional. The harnesses passed over for a missing binary, as `{"harness", "missing_binary"}`. |
| `resume_file` | Optional. The resume prompt, when one was written. |
| `signal_via` | Optional. `"mirror"` when the signal came from the console capture. |
| `usage_file` | Optional. The usage record for this invocation, when the CLI keeps one. |
| `recovered_at` | Optional. The UTC timestamp, on a `--mark-done` recovery. |

The prompt is hashed rather than embedded because the task file is already on disk and hashed in the ledger. `docs/ledger.md` covers the ledger.

### A `hooks` entry

One entry per hook invocation, in the order the points were reached.

| key | meaning |
|---|---|
| `point` | The lifecycle point, such as `pre_run`. |
| `command` | The program of the hook, as a one-item list. Its arguments are left out. |
| `command_sha256` | The hash of the whole command, arguments included. |
| `source` | Where the command was declared. |
| `exit_code` | Its exit status. |
| `duration_ms` | How long it took. |
| `skipped` | Whether it was skipped rather than run. |

## The dry-run payload

`--dry-run` writes no run state, so its payload is the plan instead of a transcript. The human report is on stderr.

It names no run and no file, because there is nothing on disk to name: a preview creates no run directory and renders no task file. The task path appears in the stderr report, for the person about to run the pipeline for real.

```json
{
  "state": "dry_run",
  "steps": [
    {
      "step": "draft",
      "planned": "opencode:go/deepseek-v4.1-flash@high",
      "display": "OpenCode (Go, Deepseek V4.1 Flash, high)",
      "options": ["opencode:go/deepseek-v4.1-flash@high"],
      "skipped": [],
      "prompt_bytes": 4211
    }
  ]
}
```

`skipped` holds an object per skipped harness, each with `harness` and `missing_binary`. `prompt_bytes` reports how large the rendered prompt is.

`--show-prompts` prints the full rendered prompt on stderr. It does not change the payload: it is a display flag, and a flag that exists for the person at the terminal must not change the shape a script parses.

A step that resolves to no installed CLI stops the run as a `config_error` before the payload is built, so a successful dry run always has a `planned` harness.

## The failure payloads

```json
{"state": "config_error", "error": "step draft: no harness is available …"}
{"state": "config_error", "error": "…", "hook_point": "pre_run", "hook_exit": 3}
{"state": "aborted", "reason": "…"}
{"state": "interrupted", "resume": "runs/example-000001/resume.json", "hooks": [ … ]}
```

A config error that comes before the `pre_run` hook stops the run before it can claim anything. A declined harness plan reports `aborted` instead, because nothing ran and nothing was claimed. A hook failure adds the point and the hook's own exit status, because "a hook failed" without either is not actionable.

`interrupted` is the one payload that names a file: the resume state, which is how the operator gets back in.

## The ledger reports

`--audit-ledger`, `--migrate-ledger`, and `--repin-head` emit their own reports instead of a run result. `docs/ledger.md` describes them.

## See Also

- `running.md`: invocations and exit codes in context.
- `cli.md`: every command and flag.
- `ledger.md`: the completion record and the recovery flags.
