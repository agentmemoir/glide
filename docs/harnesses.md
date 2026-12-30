# Harness CLIs

A harness id names one coding-agent CLI, one model, and optionally a reasoning effort:

```
<cli>:<provider>/<model>[@<effort>]
```

Provider and effort are both optional. The id is the **only** place a model is named in a pipeline, which is what lets one stage rotate across several models without the engine or the pipeline knowing anything about them.

```
opencode:go/deepseek-v4.1-flash@high
opencode:together/glm-5.3-flash@high
agy:gemini-3.8-flash-high
cmd:deepseek/deepseek-v4-flash@max
```

| CLI | binary | notes |
|---|---|---|
| `opencode` | `opencode` | Full TUI; model and effort injected as config. |
| `agy` | `agy` | Interactive; `-i` carries the prompt. |
| `cursor` | `agent` | Interactive; the CLI word is `cursor`, the binary is `agent`. |
| `hermes` | `hermes` | Takes `--usage-file`; hermes writes the report itself. |
| `cmd` | `cmd` | Command Code; native catalog only. |
| `claude` | `claude` | Interactive by default; `-p/--print` is headless and never used. |
| `cline` | `cline` | Interactive TUI via `-i`; headless act-mode is never used. |
| `codex` | `codex` | Interactive TUI; model and effort injected as config; `exec` never runs a step. |

A present but unknown `@effort` is a config error. Known efforts are `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `ultra`. An unrecognised effort would otherwise reach the CLI as a typo and fail much later, mid-step.

## Every Adapter Launches Interactively

That is not a style choice. The engine ends a step by watching for the agent's final-line signal, and a CLI's headless mode exits as soon as the turn goes idle— which silently drops the signal whenever an agent pauses, for example while a background task finishes. The session must stay open until the stage signals, so the engine can then close it on purpose.

A nonzero harness exit therefore does **not** fail a step when the run log carries a valid signal: a TUI closed on purpose exits nonzero by design. A missing or empty log always fails, because there is no evidence the step ran.

## The Harness Receives a Pointer, Not the Prompt

Every adapter except `hermes` passes a short pointer to the task file, which the harness reads first. `hermes` gets the task file itself as its `--query-file`. That keeps the invocation argument list small, keeps the prompt in one reviewable file, and means a resumed or re-rendered task does not change how the CLI was called.

The pointer restates the run-log contract, because an agent that summarised in chat may believe it is finished. Chat text alone never counts.

## Per-CLI Shapes Worth Knowing

### `opencode`

The root TUI has no `--model` or `--agent` flag, so the model and the stage's effort are injected as config through `OPENCODE_CONFIG_CONTENT`: the root `model` carries provider/model, and an effort adds a default primary agent whose model selector is `provider/model#variant`.

`--standalone` gives the TUI its own server so it reads that injected config. Without it the TUI attaches to a shared background service and ignores it, which silently runs the stage on the wrong model. `--auto` auto-approves permissions.

`--prompt` pre-fills the input box but does not send it, so the engine presses Enter until the stage starts.

### `agy`

`-i` takes the prompt as its *value*, so it must come last. Placed earlier it swallows the following token as prompt text, which silently sends `--model` to the agent instead of the CLI. `--dangerously-skip-permissions` approves every permission.

### `cursor`

`agent [--model <model>] <pointer>`. The model flag is omitted entirely for `auto`.

### `hermes`

`--usage-file` is a top-level flag and goes **before** the `chat` subcommand, or hermes rejects the invocation. hermes is the one CLI that writes its own usage report, so its usage file is the one the CLI produced rather than one the engine assembled.

### Token Usage

The engine records what each step cost for `opencode` and `cmd`, the two CLIs that keep their own usage records. `agy`, `cursor`, `hermes`, `claude`, `cline`, and `codex` are recorded as unsupported rather than as zero, so a missing number is never mistaken for a free call. A hermes step keeps the CLI-produced usage-file path in its event; an unsupported usage record never clears it.

Usage is read after a step finishes, including a failed attempt, and appended to `<step-id>-usage-r<attempt>.jsonl` in the run directory, one JSON object per attempt holding the per-call list and its total. An attempt stopped by Ctrl-C or a signal is not read. A failed step still writes its usage file even though it has no event. Nothing about a step's verdict depends on it: an unreadable record, a CLI with no reader, and a moved storage layout all leave the step's own result untouched.

`opencode` has no name flag for a new session, so its record is found by working directory plus the moment the step began. The listing scopes by repository rather than by directory, so the directory filter is the engine's own: only entries whose `directory` names this step's directory are considered. `cmd` sessions are launched with a unique `-n glide-<step>-r<attempt>-<suffix>` display name, where the suffix comes from the attempt's nonce, and looked up by that name first; the transcript header's `cwd` and `timestamp` plus the step's start moment are the fallback. In both paths only the newest matching candidate is read, the whole read shares a wall-clock deadline, and an empty newest match stays empty rather than becoming a neighbour's numbers.

### `cmd` (Command Code)

A step never uses `-p`: a headless run would exit before writing its signal. `--trust` skips the project trust prompt, `--yolo` auto-approves permissions, and the pointer is the positional initial message so it comes last.

`cmd` entries name **native catalog models only**, spelled as `cmd --list-models` lists them and matched case-insensitively. opencode's provider and model aliases never apply here, and a custom provider id must not appear in a stage file.

A model the CLI refuses—an unknown model, or an effort that model does not support—is rejected by a local-only probe that resolves the pair exactly as a real invocation would and is then refused at the transport. Nothing is sent, no session starts, and no inference is spent. The same probe runs before every `cmd` invocation, so a bad pair fails as a config error with the CLI's own reason instead of hanging on a session that never writes a run log.

**The probe fails open on purpose.** If the output is unrecognisable—a reworded refusal, a timeout—the step proceeds, because the CLI's own pre-inference rejection is still the backstop. A validation layer that can out-veto the thing it validates is not a validation layer.

A catalog id containing a colon cannot be written as a harness id at all, so the catalog parser drops those rather than offering an option that could never be used.

### `claude`

Starts interactive by default; headless is `-p/--print` and is deliberately never used, because it would exit before the stage writes its signal. `--dangerously-skip-permissions` auto-approves every permission, `--model` names the session's model and `--effort` its reasoning effort, and it passes no `-n` label, because the engine gives `claude` no session name. The pointer is the positional prompt, so it comes last.

### `cline`

The default is a one-shot act-mode run that exits when the turn goes idle, so `-i/--tui` is required to keep the session open until the stage signals. `--auto-approve true` auto-approves every tool; `-P` selects the provider, `-m` the model, and `--thinking` the reasoning effort. The pointer is the positional prompt, so it comes last.

### `codex`

Running `codex` with no subcommand launches the interactive TUI; its headless form is `codex exec` and is deliberately never used to run a step, because it would exit as soon as the turn goes idle and drop the stage's signal. `selftest --live` uses it for its one-word probe. `--dangerously-bypass-approvals-and-sandbox` (alias `--yolo`) auto-approves every permission and disables the sandbox.

The TUI has no reasoning-effort flag and no separate provider flag, so the provider and the effort ride as `-c` config overrides: `provider/model` becomes `-c model_provider=<provider> -m <model>`, and an effort adds `-c model_reasoning_effort=<effort>`. A `-c` value that does not parse as TOML is taken as a bare string, so neither override needs quoting. The pointer is the positional prompt, so it comes last.

## Aliases

An alias lets a stage write a short, readable id while the CLI receives the exact slug its own registry expects. Two rules make the tables safe:

**Aliases are scoped to one CLI.** They are an opencode feature. Applying opencode's tables to another CLI would rewrite an id that CLI already understands, so a foreign provider word stays untouched.

**Model aliases are keyed by the *resolved* provider.** Every registry names the same model its own way, so one global table would send the wrong slug to at least one provider.

| alias | resolves to | scope |
|---|---|---|
| `go` | `opencode-go` | opencode |
| `together` | `togetherai` | opencode |
| `glm-5.3-flash` on `togetherai` | `zai-org/GLM-5.3-Flash` | opencode |
| `deepseek-v4.1-flash` on `togetherai` | `deepseek-ai/DeepSeek-V4.1-Flash` | opencode |
| `deepseek-v4.1-flash` on `openrouter` | `deepseek/deepseek-v4.1-flash` | opencode |

A missing entry is identity, not an error: the model part is already the full slug. Full, unaliased identifiers work identically, so both styles can be mixed.

## Availability

Availability is **binary presence only**: the CLI word maps to an executable, and `which` finds it or does not.

It deliberately ignores the model and the effort. The CLI reports a bad pair itself, before any inference, and that must stay a hard config error rather than becoming a silent skip—a step that quietly used a different model is worse than one that stopped.

A harness id maps to a binary through one table, and `cursor` is the case worth remembering: its CLI word is `cursor` and its binary is `agent`.

## Choosing a Harness

A stage declaring several ids rotates across them, but **within one invocation the choice is fixed**. Every retry, every round of a loop step, and every rendered prompt names the same model. A run is a conversation between steps, and step two reading a context written by one model while being run by another invites exactly the “the model changed mid-review” finding that rotation exists to prevent.

So the map is decided before each invocation starts and written to `<run_dir>/harnesses.json`. Two producers, one outcome: the engine decides from the rotation order, or you pick each stage's slot with `--customize-harness`. Downstream nothing can tell the difference.

You can also edit `harnesses.json` by hand at any time — before a run, while it runs, and between rounds. The saved `harness` string is the authority: an edit of that one field is enough, and it takes effect at the next step boundary — the next invocation, the next round, or the next resume. The engine never writes over your edit: it saves the map only for a new run, an explicit `--customize-harness` or `--replan`, or a `--fresh` decision, and every save also writes `harnesses.driver.json`, a snapshot of the engine's own last write beside the map.

The saved plan is fail-closed. Bad JSON, a wrong shape, or a map missing on a resume stops the run with one line naming the exact fix: `fix <run_dir>/harnesses.json: <error>`. `--replan` is the documented way to re-decide the map. A missing CLI for the saved choice stops with `install <binary>`. An unknown harness id, or an unknown effort, warns once and holds the last good harness — the entry the engine last read, else its own last write — and never re-decides from the rotation order. With no last good harness to hold — no earlier entry in this process and no sidecar snapshot — the run stops with one line naming the file, the step, and the id: `fix <run_dir>/harnesses.json: unknown harness id <id> for step <step>`. An entry left without a usable harness string warns once and is re-decided from the rotation order. A known harness id that neither the stage file nor the harness overlay lists for the step stops the run before the step starts, because the map picks from the declared harnesses and never adds one. To use such a harness, add its id to the `harness` list in the step's stage file, or to `stages.<step>` in the [harness overlay](#per-machine-harness-overlay), and resume.

When an entry's CLI is missing during a fresh rotation decision, the walk passes over it and records the skip with the missing binary, so the banner, the run event, and the saved plan all name the same reason. The accepted invocation advances the counter past the skips, so a later run does not retry a head already known to be missing. When *every* entry for a stage is missing, the run halts before the job starts as a config error that names the step and every missing binary; nothing is invoked and no state is written.

A rotation slot is consumed only by an **accepted** completion. A missing signal, a blocked result, a missing required artifact, or an interrupted attempt advances nothing, so a flaky step retries the same model.

### Per-Machine Harness Overlay

A local overlay can replace a step's harness list on one machine. For `pipeline.yaml` or `pipeline.yml`, glide first looks beside the pipeline for `.pipeline.json`, then `.pipeline.jsonc`. The first file found wins. Use `--harness-overlay PATH` to select a file instead. Keep each machine's file out of version control; a committed `.example` file can show the shared shape.

Both extensions accept JSONC: `//` comments, `/* */` comments, and trailing commas. The file is an object with two optional blocks:

```jsonc
{
  "stages": {
    "draft": ["codex:example-model@high"], // Pipeline step id
  },
  "names": {
    "codex:example-model@high": "Local draft model",
  },
}
```

Each `stages` key is a pipeline step id. Its list replaces that step's whole stage-file list, in rotation order. Steps left out keep their stage-file lists. `names` maps harness ids to display strings. A name in the stage file wins; otherwise glide uses the overlay name, or the raw id when neither file names it.

For a new run, glide applies the overlay before it plans the harness map. `--customize-harness` lets you choose from each step's effective list. On resume, the saved `harnesses.json` keeps the run's choices even if the overlay changes, as long as the stage file or the overlay still lists each chosen id; a choice that neither lists any more stops the run. A harness-only edit is honored at the next boundary under the same rule. An unused saved option that fails validation, or that is no longer listed, warns once and is dropped. An unreadable saved plan stops the run. Rotation, missing-CLI skips, and the halt when every CLI is missing use the effective list.

With no sibling and no flag, the stage files supply the lists as before. A missing explicit file is an error. A selected file that cannot be read or parsed stops the run and names the file. Glide also rejects an unknown top-level key, a non-object `stages` or `names` block, an unknown step id, an empty or non-list replacement, a non-string or invalid harness id (including an unknown effort), or a non-string display name. The overlay must be valid even when a saved plan exists.

## Checking Your Setup

```sh
glide doctor --pipeline examples/pipeline.yaml
```

Reports every harness id the pipeline needs, the executable it needs, and whether it is installed. `glide selftest` goes further: it checks the launch shape of every adapter and each declared model, without spending inference. The model check reads the CLI's own catalog: `agy models`, `opencode models`, or `cmd --list-models`. For every other CLI it reports `skipped`. `claude` and `cline` have no `models` subcommand. Add `--live` for one-word probes, which do spend.

## Adding a Harness

To teach glide a new coding-agent CLI, see [adding-a-harness.md](adding-a-harness.md): the provider contract, the capabilities an adapter may declare, and the one line that registers it.
