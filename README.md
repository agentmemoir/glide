# Glide — Let Claude, Codex, and Cursor Work While You Sleep

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
![Status: beta](https://img.shields.io/badge/status-beta-orange.svg)

![Glide workflow runner](docs/images/banner.png)

Start it in the evening and read the results in the morning.

- **Resumes, not restarts.** An interrupted or blocked run picks up where it stopped.
- **No runaway loops.** A revise cycle stops at its round cap.
- **Fits your scripts.** cron or CI reads the result as JSON.

# Quickstart

```bash
# Install the CLI. uv is the toolchain.
uv tool install glide-code
uv add glide-code             # or depend on it from a project

# Validate the pipeline and print every prompt. Invokes nothing, saves nothing.
glide run --pipeline examples/pipeline.yaml \
  --input run_number=1 --input task=TASK.md --dry-run

# Run it.
glide run --pipeline examples/pipeline.yaml \
  --input run_number=1 --input task=TASK.md

# Report which harness CLIs the pipeline needs, and whether they are installed.
glide doctor --pipeline examples/pipeline.yaml
```

The installed `glide` command and `python -m glide` share one entry point.

# Supported Harnesses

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

# Documentation

| Document | What It Covers |
|---|---|
| [docs/running.md](docs/running.md) | Invocations, exit codes, JSON on stdout, resuming, and checks. |
| [docs/cli.md](docs/cli.md) | Commands, flags, and exit codes. |
| [docs/pipeline-format.md](docs/pipeline-format.md) | The pipeline YAML format: state, inputs, start, ends, and steps. |
| [docs/stage-format.md](docs/stage-format.md) | Stage files: frontmatter and prompt body. |
| [docs/harnesses.md](docs/harnesses.md) | Harness ids, aliases, and rotation. |
| [docs/hooks.md](docs/hooks.md) | Lifecycle hooks: the engine's only host seam, where claiming work, syncing, notifying, and publishing live. |
| [docs/ledger.md](docs/ledger.md) | The completion record, attempt authority, and recovery. |
| [docs/worker-contract.md](docs/worker-contract.md) | The worker file contract. |
| [examples/README.md](examples/README.md) | The worked draft → review → revise → finalize example. |
| [CONTRIBUTING.md](CONTRIBUTING.md) | The toolchain and the local gate. |
| [LICENSE](LICENSE) | Apache-2.0.
