# Glide — the workflow engine for coding agents

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
![Status: alpha](https://img.shields.io/badge/status-alpha-orange.svg)

![Glide workflow runner](docs/images/glide.png)

Glide renders a stage prompt, launches a coding-agent CLI attached to it, reads
the agent's final-line signal, and routes to the next stage — with no operator in
the loop. It is generic: it knows nothing about any host project's phases,
roadmaps, or issue trackers.

```bash
pip install glide-code      # or: uv add glide-code
```

## Why Glide

- **Deterministic.** A step ends when the agent writes a signal to its run log,
  not when chat text is scraped. A pipeline file is the whole workflow: where the
  run's state lives, what it needs to know, where it starts, how it can end, and
  what each step does.
- **Layout-agnostic.** No `pipelines/`, `stages/`, or `workers/` directory is
  required. A step's `stage` path resolves relative to the pipeline file, so a
  pipeline and its stage files can live anywhere relative to each other.
- **Machine-readable.** stdout is always JSON; operator-facing prose goes to
  stderr, so a host script parses a result without scraping human text.
- **Resumable.** An interrupted run keeps its resume state; a blocked run is
  resumable by design.
- **Model rotation.** A stage lists several harness ids and the engine rotates
  across them from run to run, while keeping the choice fixed within a single run.
- **Extensible through hooks.** Anything host-specific — claiming work, syncing,
  notifying, publishing — is an external command at a named lifecycle point.
  The engine itself stays generic.

## Quickstart

```bash
# Validate the pipeline and print every prompt. Invokes nothing, saves nothing.
glide run --pipeline examples/pipeline.yaml \
  --input run_number=1 --input task=TASK.md --dry-run

# Run it.
glide run --pipeline examples/pipeline.yaml \
  --input run_number=1 --input task=TASK.md

# Report which harness CLIs the pipeline needs, and whether they are installed.
glide doctor --pipeline examples/pipeline.yaml
```

The installed `glide` console script and `python -m glide` are the same entry
point — there is no second code path.

## Supported harnesses

A harness id names one coding-agent CLI, one model, and optionally a reasoning
effort: `<cli>:<provider>/<model>[@<effort>]`.

| CLI | binary | notes |
|---|---|---|
| `opencode` | `opencode` | Full TUI; model and effort injected as config. |
| `agy` | `agy` | Interactive; `-i` carries the prompt. |
| `cursor` | `agent` | Interactive; CLI word `cursor`, binary `agent`. |
| `hermes` | `hermes` | Takes `--usage-file`. |
| `cmd` | `cmd` | Command Code; native catalog only. |
| `claude` | `claude` | Interactive by default. |
| `cline` | `cline` | Interactive TUI via `-i`. |
| `codex` | `codex` | Interactive TUI; model and effort injected as config. |

## Documentation

| doc | what it covers |
|---|---|
| [`docs/running.md`](docs/running.md) | Invocations, exit codes, resuming, and checks. |
| [`docs/cli.md`](docs/cli.md) | Commands, flags, and exit codes. |
| [`docs/pipeline-format.md`](docs/pipeline-format.md) | The pipeline YAML format. |
| [`docs/stage-format.md`](docs/stage-format.md) | Stage files: frontmatter and prompt body. |
| [`docs/harnesses.md`](docs/harnesses.md) | Harness ids, aliases, and rotation. |
| [`docs/hooks.md`](docs/hooks.md) | Lifecycle hooks — the engine's only host seam. |
| [`docs/ledger.md`](docs/ledger.md) | The completion record, attempt authority, and recovery. |
| [`docs/worker-contract.md`](docs/worker-contract.md) | The worker file contract. |

## License

Apache-2.0. See [`LICENSE`](LICENSE).
