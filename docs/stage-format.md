# The Stage Format

A stage file is one markdown document with YAML frontmatter. The frontmatter declares everything the engine needs to know about a step; the body is the prompt.

```markdown
---
name: glide_example_draft
description: Turn a task description into a first implementation.
role: author
harness:
  - 'claude:sonnet@high'
  - 'opencode:go/deepseek-v4.1-flash@high'
  - 'opencode:together/glm-5.3-flash@high'
harness_names:
  'claude:sonnet@high': "Claude Code"
  'opencode:go/deepseek-v4.1-flash@high': "OpenCode (Go, Deepseek V4.1 Flash, high)"
  'opencode:together/glm-5.3-flash@high': "OpenCode (Together, GLM-5.3 Flash, high)"
workers:
  - ../workers/reviewer.md
placeholders:
  TASK: Path to the task description this run implements.
  REPORT_DIR: Absolute run directory for this run's artifacts.
  LOG_PATH: Absolute path of this invocation's run log.
---

You are the Drafter, running as **{{harness}}**.

Implement the task at `{{TASK}}`. Artifacts go in `{{REPORT_DIR}}`.
```

## Frontmatter Keys

| key | required | meaning |
|---|---|---|
| `name` | yes | The agent name, for CLIs that name the stage. |
| `harness` | yes | One harness id, or a list of them in rotation order. |
| `harness_names` | yes | Display name for every harness id in `harness`. |
| `placeholders` | yes | Placeholder name to a one-line description. |
| `description` | no | One line, for a human reading the file. |
| `role` | no | A label the engine reads into the stage. No output shows it today. |
| `workers` | no | Worker paths this stage may spawn, relative to this file. |

An unknown key is refused rather than ignored. A typo means a setting the author believed was in force was not, which is the worst kind of mistake in a file that decides what a coding agent is told.

## The Stage Owns Its Models

`harness` and `harness_names` live in the same file, so adding or changing a model is a one-file change and cannot drift from the name the prompt renders. Every harness id needs a display name beside the list: a missing one is refused rather than defaulted, because the name is what every rendered prompt and every completion record shows. Falling back to the raw id would put a model slug in front of a human.

An id this stage does not declare falls back to the raw id at *display* time rather than failing. A ledger written by an older pipeline may name a harness no current stage lists, and that record still has to be readable for forensics.

## Rotation Is Across Runs, Not Within One

A list of harness ids means round-robin **across executions**. Within a single run the choice is fixed: every round of a loop step, every retry, and every rendered prompt names the same model. Repeating an id in the list gives it proportional weight.

The rotation counter lives in the pipeline's `state_dir` and is keyed by pipeline *path*, so two pipelines that happen to share a stem rotate independently. With `--run-root DIR`, a pipeline file inside the repository is keyed by the same relative path under `DIR`, so the copy in each linked worktree shares one counter. Two repositories that share one `DIR` and the same relative pipeline path share a rotation counter.

## Placeholders

Every `{{TOKEN}}` in the body must be declared in `placeholders`, and every declared placeholder must be bound by the pipeline. A typo in a token name is caught at validation rather than shipped to an agent as literal braces.

`{{harness}}` is the one exception. It is engine-provided, resolved per invocation from this stage's own `harness` list, and may be neither declared nor bound.

## Workers

`workers` lists the worker files this stage may spawn, each path resolving **relative to the stage file's own directory**—the same rule the engine uses for stage paths. A declared worker that does not exist fails the worker-contract check, not the run, so the mistake surfaces before a step is spent.

See `worker-contract.md`.

## What the Body Should Contain

The body is a prompt, so what belongs in it is the stage's business. Four things are worth stating in every stage, because each has caused a run to hang or waste a step:

- **Where the signal goes.** The final line of the run log, on its own line, nothing after it.
- **The nonce.** Every invocation appends a fresh random token to the task file, and a signal line without it is ignored. Without this the agent cannot produce a usable signal.
- **A command-timeout rule.** An unbounded command can hang for hours and stall the run. State the rule; enforce it with `timeout <seconds>` or `gtimeout` on macOS.
- **What to do when blocked.** A `*_BLOCKED: <reason>` signal ends the run as blocked and is resumable. An agent that does not know this will improvise.

Blocked signals need no nonce: ending as blocked is always operator-visible, so requiring a token would let a confused agent keep a genuinely blocked run from stopping. The blocked rule applies to the run log: the console capture holds the agent’s tool output and the echoed task text, so it never ends a step as blocked.

### The Nonce Footer

Every invocation appends a fresh random token to the task file, as a section the task file itself names. This is the exact text, with `{nonce}` standing in for the live token:

```markdown

## Signal nonce for this invocation: `{nonce}`

Append this nonce as a separate token after your signal word, e.g.
`STAGE_DONE <nonce>` (use your own step's signal word; for signals with arguments
put the nonce last, e.g. `REVIEW_DONE findings=<path> <nonce>`). A signal line
without this exact nonce is ignored. Nonces quoted from earlier prompts are stale:
use only this one. `*_BLOCKED` lines need no nonce.
```

That is why the shipped stages tell the agent to read the nonce "from the Signal nonce section of your task file": the section heading is the marker the engine writes and the one a stored snapshot is stripped back to, so a snapshot shows the prompt the agent read rather than the token it was given.

## Signals

The engine ends a step by reading the run log's last non-empty lines for a signal. A signal is the bare token, the token plus arguments after a space, or the token plus a colon and a reason. The match anchors at the start of the line, so a signal word mentioned mid-sentence is prose.

The parser is more tolerant than the rule it enforces, because each tolerance below has actually hidden a signal:

- one leading ISO-8601 timestamp is stripped
- leading pipe-journal segments (`| r1 |`) are stripped, repeatedly
- a trailing summary line does not hide a signal
- a `{"signal": ..., "nonce": ...}` object counts the same as its bare form

Tolerance is one-directional: decoration is stripped from the *front* of a line, never the back. A signal mentioned mid-line never matches, so a table row reporting a signal is not promoted to a completion.

A non-`*_BLOCKED*` signal must carry this invocation's nonce as its own token. A mid-run echo of the bare signal word then can neither close the session nor route the pipeline, and a nonce quoted from an earlier prompt is stale.
