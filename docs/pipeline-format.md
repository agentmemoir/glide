# The Pipeline Format

A pipeline file is the whole workflow: where the run's state lives, what the run needs to know, where it starts, how it can end, and what each step does.

A pipeline may have a local sibling harness overlay: `pipeline.yaml` or `pipeline.yml` uses `.pipeline.json`, then `.pipeline.jsonc`; `--harness-overlay PATH` selects another file. See [Per-Machine Harness Overlay](harnesses.md#per-machine-harness-overlay).

```yaml
version: 1
run_dir: "runs/example-{run_number:06d}"
state_dir: "runs"
inputs:
  run_number: {type: int, required: true}
  task: {type: path, required: true}
  max_revisions: {type: int, default: 3}
start: draft
ends: [completed, rejected, blocked]
steps:
  draft:
    stage: stages/draft.md
    record_as: Drafter
    bindings: {TASK: "{task}", LOG_PATH: "{run_dir}/{agent}-task-r{round}.log"}
    when: {DRAFT_DONE: review}
```

## The One Rule That Makes the Engine Layout-Agnostic

**A step's `stage` path resolves relative to the pipeline file's own directory.**

```python
(pipe_dir / step["stage"]).resolve()
```

That single rule is why glide requires no directory layout. There is no `pipelines/`, no `stages/`, no `workers/`, and no other name the engine looks for. A pipeline and its stages may live anywhere relative to each other, and no engine code, check, or test may hardcode a directory name. A check takes the path it needs as input and derives the rest from the pipeline.

## Top-Level Keys

| key | required | meaning |
|---|---|---|
| `version` | yes | Format version. This engine handles `1`. |
| `run_dir` | yes | Format template for the run directory, over the inputs. |
| `state_dir` | no | Where cross-run engine state lives. Defaults to the parent of `run_dir`. |
| `run_id` | no | Format template for the run's identifier. Defaults to the run directory's name. |
| `description` | no | One line, for a human reading the file. |
| `default_rounds` | no | Round cap for steps that declare no `max_rounds`. Defaults to `1`. |
| `inputs` | yes | What the run needs to know. See below. |
| `hooks` | no | Declared lifecycle hooks. See `hooks.md`. |
| `start` | yes | The step the run begins at. Must resolve to a step. |
| `ends` | yes | Terminal state names. Must not collide with a step id. |
| `steps` | yes | Step id to step definition. |

`state_dir` and `run_dir` both resolve against the repository root—the working directory the run executes against. A bare relative path in either is not relative to the process's current directory, because that would make two runs from different places silently share one rotation file.

`run_dir` must lie inside the repository. An input used in it must not be an absolute path or hold a `..` segment, so an input names a directory only in the place the template gives it. Neither `run_dir` nor `state_dir` may be a `.git` directory or lie inside one. The run directory may already exist and hold files a driver prepared; glide keeps them. glide writes no file through a symbolic link in either directory.

The `--run-root DIR` flag names another folder for both. `run_dir` and `state_dir` then resolve against `DIR` instead of the repository root, and both must lie inside `DIR`. A `path` input still resolves against the repository root. `cli.md` has the rules for `DIR`.

## Inputs

A bare value is shorthand for a string input with that default. A mapping may add `type`, `required`, and `description`:

```yaml
inputs:
  task: {type: path, required: true}
  max_revisions: {type: int, default: 3}
  label: run-name          # same as {type: str, default: run-name}
```

`type` is `str`, `int`, or `path`. It is enforced: an `int` input handed `--input n=seven` stops with a config error rather than formatting the word `seven` into every prompt. That is the whole point of declaring the type.

A `path` input names a file. A relative path is taken from the repository root. A path that names no file stops the run with a config error before any step starts, and the error names the file.

Override from the command line with `--input name=value`, repeatable. A required input with no value and no default stops the run.

## Steps

Every step names a `stage` file, a `record_as` label, its `bindings`, and exactly one of `when` (routing) or `end` (termination).

| key | meaning |
|---|---|
| `stage` | Path to the stage file, relative to this file's directory. |
| `record_as` | Required label for this step. It must be a non-empty string. The `--customize-harness` prompt shows it. |
| `bindings` | Placeholder name to source. See below. |
| `when` | Signal to routing target. Exactly one of `when` or `end`. |
| `end` | A terminal state name from `ends`. |
| `require_file` | A run-relative path the step must produce. Verified after its signal. |
| `skip_when_empty` | Where to route when `require_file` carries nothing actionable. |
| `snapshot` | Exactly `from` and `to`: copy `from` to `to` before the step, once. A visit that finds no `from` takes no copy, so the first later visit that finds it takes the one copy. A reset after a task change keeps `to` when either file existed as the visit first started, and a `require_file` that is `from` when `from` did, and otherwise removes them unless a completed round pins them. A resume state from 0.1.1 or earlier has no record of that: the reset keeps `to`, and such a `require_file` when `to` exists. |
| `max_rounds` | Positive int. Caps a loop before it exhausts. |
| `on_exhausted` | Where to end when `max_rounds` is reached. |

### The Artifact Gate

`require_file` is verified after the step's signal and before any routing decision, *including for an end step*. A declared artifact that is missing fails the step: the step claimed it would produce a file and did not.

A findings-style report counts as empty only when both `findings` and `addressed_issues` are empty. Any other artifact uses the plain non-empty rule. With `skip_when_empty`, an empty artifact routes to the skip target instead— “nothing to do” is a real answer, and refusing it would turn a clean review into a failed step.

### Loops

`max_rounds` caps the step's own visits. Routing into an already-visited step counts the *current* step's visits, not the target's, because counting the target's would let a loop alternating between two steps run forever—neither ever accumulates visits on its own. A cap reached with no `on_exhausted` is a config error: routing onward anyway would silently ignore the cap.

## Binding Sources

A binding's value is one of five things:

| source | resolves to |
|---|---|
| `"{var}"` | A format string over the inputs and the run builtins. |
| `{output: step}` | That step's last output text, or `""` if it has none. |
| `{task: step}` | That step's **authoritative task snapshot**. |
| `{join: [...]}` | Sources joined with `sep`, default a blank line. |
| `{prev_output: true}` | The output of whatever step routed here. |

Format strings are evaluated against every declared input plus these builtins: `run_id`, `run_dir`, `agent`, `round`, `rounds`.

`{task: step}` is the interesting one. A completed step is read from the snapshot the ledger names—the exact prompt the successful agent saw—and never by re-rendering the current stage template. Re-rendering would inject a stage file edited since, and a model name from the current rotation slot rather than the one that did the work. Every such read is fail-closed: a missing, malformed, tampered, or out-of-tree ledger entry stops the run rather than falling back to a guess.

`{{harness}}` is the exception to the rule about placeholders. It is engine-provided, resolved per invocation from the stage's own harness list, and may be neither declared in `placeholders` nor bound in `bindings`. A stage that pins it would pin a model the engine is about to rotate away from.

## Validation

Validation is strict, because the alternative is a mistake that reaches a coding agent as literal text and costs a whole step before anyone notices:

- an unknown top-level or per-step key
- a `version` this engine does not implement
- a `start`, edge target, `skip_when_empty`, or `on_exhausted` that resolves nowhere
- a missing stage file
- a step with neither or both of `when` and `end`
- an `end` outside `ends`, or an end state colliding with a step id
- `max_rounds` that is not a positive int
- a snapshot that is not exactly `from` and `to`
- a placeholder the stage declares and nobody binds, or a binding the stage never declared
- a `{{TOKEN}}` in a stage body that nobody declared
- a harness id that is malformed or names an unknown CLI
- a harness with no display name beside the harness list

A message about a step names the step. A message about the whole pipeline names the key, value or file it concerns, so the fix is clear from the error alone.

## The Run Directory

`run_dir` holds everything one execution produced:

| file | what it is |
|---|---|
| `<step>-task-r<N>.md` | The rendered prompt for attempt N. |
| `<step>-task-r<N>.log` | The run log the agent writes its signal to. |
| `<step>-resume-r<N>.md` | The prompt for a re-attempt, with a resume preamble. |
| `harnesses.json` | The plan this run committed to. |
| `resume.json` | Where to continue. Deleted on a clean finish. |
| `ledger.json` | The authoritative completion record. |
| `run.json` | The terminal marker, including the hooks that ran. |
| `result.json` | The stable outcome record a caller watches. Ctrl-C or a signal, a declined harness plan, a dry run, a wrong input, and a refused start, such as a failed `pre_run` hook or a busy run directory, write none. |
| `repair.json` | The two-tick repair marker, while a repair is pending or failed. |
| `.pending-commit.json` | The crash journal. Present only mid-commit. |

`resume.json` is written before every invocation and after every routing decision. It is deleted on a clean finish and kept after Ctrl-C, a step failure, or a blocked ending, because those are the cases where the operator needs to come back.

`resume.json` holds a `rerun_visit` key that names the step and visit number a `--from-step` rerun exempts from the round cap. A resume restores that exemption for that visit only, and only while the ledger does not hold the visit, or holds it with a `*_BLOCKED` signal. Every later visit counts against the cap again.

A JSON state file that nests more than 200 levels deep is refused with a config error when it is read or written. The crash journal, `.pending-commit.json`, allows 201 levels, because it holds a whole resume snapshot one level down.

The run log is the record. The console capture beside it—`<step>-task-r<N>.tui.log` —is a second signal channel and is excluded from every search for “the” run log. It carries a done signal only when the invocation nonce sits beside it; a blocked completion is read from the run log alone, because the capture also holds the agent’s tool output and the echoed task text.
