# The worker contract

A stage file is an orchestrator. The execution detail for a spawned worker lives
in a worker file that **the engine never loads**. Nothing validates that contract
at run time, which is why a static check exists.

## Declared, not discovered

A stage declares its workers in its frontmatter:

```yaml
workers:
  - ../workers/reviewer.md
```

Each path resolves **relative to the stage file's own directory** — the same rule
the engine uses for stage paths. Nothing in the engine or the check knows or
assumes a directory name, and no worker is found by grepping a tree for a filename
pattern. A pattern-based search would silently stop finding workers the moment
someone renamed a directory, and the failure would be a missing worker that nobody
notices until a stage tries to spawn it.

## The two required headings

Every worker file must declare both, in this order:

### `## You own`

The slots the parent fills per spawn: the exact paths or diff hunks, the task
context, the previous findings. A worker without this heading has no declared
interface, so the parent has nothing to fill and the worker invents its own scope.

### `## Report back`

What the worker returns, in the exact shape the parent merges. A worker without
this heading has no declared output, so the parent has to guess how to read the
result.

Order matters mechanically: the parent fills the ownership slots from the front of
the file, so a worker that reports back before saying what it owns is malformed.

Both headings were added because a missing one had already cost a run.

## What a worker must not do

- **Never signal.** Only the stage writes a completion signal. A worker that
  signals ends the whole run.
- **Never write the stage's artifact.** The parent owns the findings file and
  merges the reports into it.
- **Never spawn another worker.** The depth cap is main stage to worker. Going
  deeper turns a bounded fan-out into an unbounded one.
- **Never run a command without a finite timeout.**

These are real rules, and they are not mechanically checkable. A substring search
for them fires on the very sentence that forbids them — the check cannot tell a
prohibition from an instruction, so it would fail every correctly written worker.
A negative textual assertion is only sound when the forbidden wording and the
prohibiting wording cannot collide, and here they are the same words. So the check
verifies the headings and their order, and leaves the rest to review.

## Running the check

```sh
glide check-workers --pipeline examples/pipeline.yaml
```

The exit code is the verdict; the JSON names each worker and what it is missing.
Run it after any stage or worker edit. It is hermetic: no harness, no network, no
inference.
