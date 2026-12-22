# The Example Pipeline

This directory is **one** example of the pipeline format, not the format itself. The engine requires no directory names: each step's `stage` path resolves relative to the pipeline file's directory, so a pipeline and its stages can live anywhere relative to each other.

```
examples/
  pipeline.yaml          # the workflow
  stages/draft.md        # one prompt per step
  stages/review.md
  stages/revise.md
  stages/finalize.md
  workers/reviewer.md    # a worker a stage may spawn
```

## The Shape

`pipeline.yaml` is a bounded `draft → review → revise → finalize` loop:

- **draft**: turns the task into a first implementation, routed by `DRAFT_DONE`.
- **review**: must leave a `findings.json` artifact. An empty one routes straight to finalize instead of failing, because “nothing to find” is a real answer.
- **revise**: edits `findings.json` in place, keeping a `snapshot` of it first so the next reviewer can see what changed. Capped at `max_rounds: 3`.
- **finalize**: ends the run as `completed`.

Each part of the format is exercised on purpose: a typed, required input, routing by signal, an artifact gate (`require_file` with `skip_when_empty`), a bounded loop (`max_rounds` with `on_exhausted`), a run-local snapshot, and declared hooks.

## Running It

```sh
# Validate and render every prompt. Invokes nothing, saves nothing.
glide run --pipeline examples/pipeline.yaml \
  --input run_number=1 --input task=README.md --dry-run

# The same, with the full rendered text.
glide run --pipeline examples/pipeline.yaml \
  --input run_number=1 --input task=README.md --dry-run --show-prompts
```

`task` is the path to the task description every stage works from; point it at your own file to try the pipeline for real. `glide doctor --pipeline examples/pipeline.yaml` reports which harness CLIs the example needs.

Each stage lists Claude Code, Codex, or Cursor first, then OpenCode or Command Code. The list is a rotation, so a later run starts at the next entry. Cursor can ask for approval, so the `revise` step can wait for you.

## Copying It

Copy `pipeline.yaml`, change the step ids and the `stage` paths, and nothing here is required. The example declares all six hook points with no command, so it runs anywhere; the `hooks` block is where anything host-specific belongs—claiming work, syncing, notifying, publishing. See `docs/hooks.md`.
