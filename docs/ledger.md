# The Ledger

`ledger.json` is the run's authoritative record of what completed. The router writes it; resume re-proves it; nothing else may claim a step is done.

Beside it the engine keeps a crash journal (`.pending-commit.json`), a resume snapshot (`resume.json`), the committed harness plan (`harnesses.json`), and the terminal marker (`run.json`). This page is about the first two, and the tools that inspect and repair them. The full run-directory listing is in `pipeline-format.md`.

## What a Completion Records

Each entry names the attempt that finished, proves it, and pins what it produced:

| field | proves |
|---|---|
| `signal` | the signal that completed the step |
| `harness` / `agent` | the id, and the display name shown in operator output |
| `output_sha256` | the step's output text, hashed |
| `artifacts` | `{path: {bytes, sha256}}` for the required file and the snapshot backup |
| `task_file` / `task_sha256` | the exact prompt the agent saw, and its hash |
| `stage_sha256` | the stage file's hash, when the caller passes one. No caller does, so no entry has it today. |
| `git_head` | the commit checked out when the step completed (advisory) |
| `superseded_task_files` | earlier attempts, kept for forensics |
| `via` / `routed_to` | how the step was reached, and where it routed |
| `repaired_at` | when an automatic repair wrote the entry, when one did |

Older attempts are **superseded**, never deleted: they are the forensic record of a step that was retried.

## Attempt Authority

A retried step leaves several task files on disk, and only one of them is the attempt that succeeded. Each names the model that ran it, so a later step reading “the developer did X” from the wrong file is told a stale fact as if it were current—and a *model name* is exactly the kind of difference that reads as a finding.

`ledger.json` is the single authority on which file that is. Downstream context reads the ledger's named snapshot, verbatim, with its hash verified, and carries an **attempt authority** notice telling the reader to ignore every other attempt.

Every read is **fail-closed**: a missing, malformed, tampered, or out-of-tree entry stops the run rather than falling back to the stage template. A fallback would re-render history with today's model and today's stage text—inventing exactly the confusion the ledger exists to prevent.

## Re-Proving on Resume

On resume every entry is re-proven against the current state. Outputs, task snapshots, and artifact hashes must still match. A `require_file` that several steps declare is checked against the latest completion among them. The recorded commit is advisory evidence: a commit that moved never stops a resume. A ledger that is only read cannot detect a doctored run directory.

Three exemptions are deliberate, each for a stated reason:

- A file a later step *intentionally* rewrites—a snapshot's `from`, which the reviser edits in place—is exempt from the artifact pin, because its history is versioned by the snapshot's `to` backup instead.
- The step being resumed is exempt from the output pin, because its saved output is the interrupted attempt and it is about to re-run.
- The step `resume.json` names is exempt from the pin on its `require_file` when it is also the step to run again or mark done, and it started a visit the ledger does not record, such as one that was interrupted or signalled `*_BLOCKED`, because that visit may have rewritten or removed it. The visit counts in `resume.json` show this. The step to run is the one `--from-step` names, else the one `resume.json` names. The snapshot's `to` backup and every other artifact stay pinned. While that file differs from its record, `--from-step` for another step, also with `--fresh`, is refused before the `pre_run` hook and leaves the run directory as it was, and `--mark-done` for another step is refused too.

## Automatic Repair

A resume can find no completion record for the current step while the step's own evidence says it finished: a signal line in its run log, nonce-matched to its newest task snapshot, and its required artifact present. The repair takes two ticks.

1. The first tick writes `repair.json` with `status: pending`, then writes the step's log text as its output and records the completion through the same crash journal as any other signal. The ledger entry carries `via: auto-repair` and `repaired_at`. The repair routes as the routing loop does: a step at its round cap ends at its `on_exhausted` state, and a capped step with no `on_exhausted` stops the resume with a config error. The tick launches nothing and returns `state: repair_pending`; the resume state still names the repaired step, and the stable `result.json` carries the state plus the repair reason.
2. The next tick re-proves the entry, routes from it, and starts the next step. The run is not closed, so the next tick continues.

Before the first tick records the completion, the step's `post_step` hook runs with the step's signal, as the router runs it for a live completion. A declared hook that refuses stops the run with the hook's reason. The marker is removed, the step is not recorded, and the next resume runs the hook again without launching the harness. A step with no `post_step` hook is recorded as before.

A failed repair keeps `repair.json` with `status: failed` and the reason. The tick still returns `repair_pending`, so the run does not stop; the next tick reads the marker and retries the same step. A crash between the writes leaves `status: pending`, which also retries. The retries are bounded: `attempts` in `repair.json` counts the attempts for one task file, a crashed attempt included. A failure on the third attempt stops the resume with a config error and exit code `2`. The error names the step, the attempt and the cause. The resume state and the marker are kept, so after you fix the cause, a resume repairs the step. A resume before that tries once and stops again. A failure whose attempt count cannot be saved in `repair.json` stops the resume at once. So does a cause that no retry can change: a task file that is not UTF-8, a run log or rotation lock that is a symbolic link, and a task file that is a link out of the run directory. The error names the file, and the marker is removed. Other errors, such as a full disk or a file without write permission, are retried, because they can clear between two ticks. When the cause cannot be fixed, `--from-step` with the same step runs it again. A marker for a step whose completion the ledger already holds, left after the run moved on, is removed, and the run continues where it is. `--from-step` wins over a marker for another step: the named step runs, the marker is removed, and one note on stderr says that the repair was not recorded. The other step's task file and run log are kept. Without evidence, the step re-runs as before. A corrupt marker is read as no marker. With evidence, the repair runs and replaces the file; without evidence, the step re-runs as before and the file stays in place.

## The Crash Journal

Accepting a signal touches three durable files: the ledger, the rotation counter, and the resume state. A crash between them leaves a run that is *partly* recorded, and the next resume cannot tell whether the harness succeeded.

So the order is fixed. Write `.pending-commit.json` first, carrying the full accepted output; then apply the three files idempotently; then clear the pending record. A crash at any boundary leaves the record on disk, and the next resume checks it and replays it instead of invoking the harness again.

The record carries the **full output**, not a reference, because it must survive the crash that cleared memory—a reference would be useless exactly when it is needed. Applying is idempotent, so replaying twice is the same as replaying once.

## Recovery Order

A resume tries three paths, most trustworthy first:

1. **A pending commit that the step's own evidence proves.** The harness already did the work, and re-invoking would double-spend and race on the run directory. The journal is a claim, so glide checks it first: it must be for the step the run is at and name that step's newest task file, its signal must be in the run log or the console capture with that file's nonce, its output must be the run log text, and it must go where the signal routes. The `post_step` hook then runs again. A hook that refuses stops the run, records nothing, and keeps the journal for the next resume. A journal that fails this check is still applied when the ledger already holds the same commit and the resume state is still at its step: the entry's task hash, output hash, signal, round and route must all match. This is what a crash after the ledger write leaves, also when the run log changed later, or when the task file was edited during the visit or before `--mark-done`. A task file that changed after the ledger write stops the resume and keeps the journal, so the run goes on once the file is restored. The hook runs before this replay too. When `--from-step` names another step, the commit is recorded first and then the named step runs. That start is refused, and the journal is kept, when the journal is for a later visit that rewrote or removed the step's `require_file`; a plain resume records the commit. When it names the journal's own step, the commit is recorded and the run continues at the step it routes to, so the named step does not run again. Any other journal that is not proven is dropped with one note on stderr, and the resume goes on with the next path. A `--mark-done` that crashed before its ledger write leaves such a journal, because the signal you gave holds no nonce: give the command again before you resume, or the step runs again.
2. **A completed ledger entry whose output hash matches.** The completion is durable and the advancement is not, so routing is re-derived from the ledger rather than by running the harness again.
3. **The resume snapshot alone**, after its ledger has been re-proven against the current state. A snapshot that names an end state is trusted only when a ledger entry routes to that end state and was recorded at the snapshot's visit count of its step. Otherwise the run stops with a config error that names the next action: `--from-step STEP` for the step that routes to the end state, or `--fresh`.

On every path, a step starts or is recorded only when each step that all paths to it pass has a completion record. This covers the step the resume state names, the step a repair marker names, the step a journal records and routes to, and the step a ledger entry routes to. Otherwise the run stops with a config error and exit code `2`. No harness starts, and the ledger and the resume state stay as they were. The message names the steps without a record and the first one to go on from with `--from-step`. A pipeline file that gained an earlier step stops a resume in the same way, until the new step has run.

A commit that ends the run also names the finished step's task file and hash in the resume state, so a crash before `run.json` is written does not run the step again: the next start takes path 2 and writes the records. A run that ends as `blocked` is resumable, so its step runs again. `result.json` is written before `run.json`, because a `run.json` that says the run finished refuses every later start.

A stale pending commit with no resume state is checked and replayed in the same way: a previous fresh start crashed mid-commit, and starting over would run the harness twice.

## Inspecting and Repairing the Ledger

```sh
glide run --pipeline pipeline.yaml --input ... --audit-ledger
glide run --pipeline pipeline.yaml --input ... --migrate-ledger
glide run --pipeline pipeline.yaml --input ... --repin-head --repin-reason "merged baseline"
```

**`--audit-ledger`** reports authority gaps without changing anything: which entries are already authoritative, which could be backfilled deterministically, and which are ambiguous. It exits `0` when clean, and `1` when anything is ambiguous or errored.

**`--migrate-ledger`** backfills entries that predate attempt authority, and writes `migration-report.json` beside the ledger when it changes an entry or finds one it cannot fill. It fills in only what history determines—the recorded visit count names a task file that exists, or exactly one candidate exists. Anything else is left as it is, because guessing which attempt completed is the one error the ledger exists to prevent: a wrong guess is worse than no answer, because it looks authoritative. An entry with several candidate task files is reported as ambiguous with its recovery command, and one with no task file is reported as an error.

**`--repin-head`** re-points every entry's `git_head` at the current commit, and records the move in a `head_repin` key together with the required reason. A moved commit never stops a resume; re-pinning keeps the audit trail accurate. It asserts exactly one thing—the recorded commit moved—and never touches an output or artifact hash.

## See Also

- `pipeline-format.md`: the run directory, with the ledger file among it.
- `running.md`: resuming, `--mark-done`, and the three states a step can end in.
- `cli.md`: the ledger flags in the full command line.
