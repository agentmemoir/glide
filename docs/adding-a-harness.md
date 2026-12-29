# Adding a Harness Adapter

A harness adapter teaches glide to drive one coding-agent CLI. The engine asks a *provider* for what it needs, so a new CLI is one new module plus one line in the registry — nothing else in the engine changes.

## The Contract

`glide.harness.provider.HarnessProvider` is the contract. Two class attributes and one abstract method are mandatory:

| member | meaning |
|---|---|
| `cli` | The CLI word before the `:` in a harness id. |
| `binary` | The executable `which` must find for the CLI to be available. |
| `launch(ref, request)` | Build the interactive command for one invocation. |

Every other capability has a no-op default, so an adapter overrides exactly what its CLI supports and never has to fake the rest:

| capability | default | override when |
|---|---|---|
| `auto_approves_permissions` | `False` | the CLI cannot be waiting at an approval dialog, so the idle reminder is safe to type into it |
| `reads_usage` / `read_usage` | `False` / empty | the CLI keeps a spend record the engine can read |
| `lists_models` / `model_check` | `False` / unanswerable | the CLI lists its models, so a declared one validates for free. Set `lists_models` only when the CLI's `--help` or docs show a `models` subcommand |
| `model_problem` | `None` | the CLI itself rejects a bad `(model, effort)` pair |
| `resolve_provider` / `resolve_model` | identity | the CLI has its own alias table |
| `usage_file` | `None` | the CLI writes its own usage report to a path |
| `session_name` | `None` | the CLI labels a session the engine can look up by name |
| `probe_command` | `None` | the CLI has a non-interactive form worth probing |

`None` from `probe_command` means "no non-interactive form worth probing", so a live probe is skipped rather than launched into a TUI that would hang.

## Launch Interactively

`launch` must return a command that keeps the session open. That is not a style choice. The engine ends a step by watching for the agent's final-line signal, and a headless mode exits as soon as the turn goes idle — which silently drops the signal whenever an agent pauses, for example while a background task finishes. The session must stay open until the stage signals, so the engine can then close it on purpose.

`Launch` carries three fields:

- `cmd` — the argument list. Put the prompt **last** when the CLI takes it as a positional value or as the value of its prompt flag, because a flag placed after it can be read as prompt text. `hermes` takes a file instead and passes `task_path` as `--query-file`.
- `env` — the child's whole environment, or `None` to inherit.
- `autosubmit` — press Enter repeatedly until the stage starts, for a TUI that pre-fills its input box but does not send it.

The provider receives a `LaunchRequest`, not the prompt: `pointer` is a short pointer to the task file, which the harness reads first. `task_path`, `usage_path`, and `session_name` are there for CLIs that need them.

## Register It

Add one module per CLI under `src/glide/harness/providers/`, then one line in `PROVIDERS` in `src/glide/harness/providers/__init__.py`. `KNOWN_CLIS` is derived from that tuple, so a stage naming the new CLI validates as soon as it is listed and an unlisted one is a config error at validation time rather than a launch failure mid-run.

`src/glide/harness/providers/cursor.py` is the shortest complete example: a CLI word that differs from its binary, one flag omitted for one model, and a probe command.

## Document It

Add the adapter's command shape to `docs/harnesses.md` under *Per-CLI Shapes Worth Knowing*. A test reads `KNOWN_CLIS` and fails if a shipped CLI is missing from that page, so this step is checked rather than remembered.

## Check It

```sh
uv run pytest tests/test_launch.py tests/test_harness.py
glide selftest --pipeline examples/pipeline.yaml --input run_number=1 --input task=README.md   # static, no inference spend
```

`selftest` checks the launch shape of each shipped adapter and, where the CLI can list its models, each declared model, without spending. The launch checks are written per adapter in `src/glide/staticcheck.py`, so add one there for a new CLI. It exits `2` when a check fails, which includes a harness CLI that is not on `PATH`. Add `--live` for one-word probes, which do spend.
