<p align="center"><img src="docs/assets/banner.jpg" alt="Glide" width="100%"></p>

# Glide — Let Claude, Codex, and Cursor Work Together While You Sleep

[![CI](https://github.com/agentmemoir/glide/actions/workflows/ci.yml/badge.svg)](https://github.com/agentmemoir/glide/actions/workflows/ci.yml) [![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml) ![Status: beta](https://img.shields.io/badge/status-beta-orange.svg)

Start it in the evening and read the results in the morning.

## Install

With [uv](https://docs.astral.sh/uv/):

```sh
uv tool install git+https://github.com/agentmemoir/glide@v0.1.2
```

With pip, inside a virtual environment:

```sh
pip install git+https://github.com/agentmemoir/glide@v0.1.2
```

Releases are published on [GitHub](https://github.com/agentmemoir/glide/releases).

Glide needs Python 3.11 or newer and Git. More options are in [docs/install.md](docs/install.md).

<p><img src="docs/assets/demo.gif" alt="Terminal: a glide dry run plans draft and finalize for Claude Code, review for Codex and revise for Cursor, then reports that the pipeline validates." width="816"></p>

- **Resumes, not restarts.** An interrupted or blocked run picks up where it stopped.
- **No runaway loops.** A revise cycle stops at its round cap.
- **Fits your scripts.** cron or CI reads the result as JSON.

# Quickstart

```bash
# Install glide first (see Install). The example pipeline is in the repository.
git clone https://github.com/agentmemoir/glide.git
cd glide

# Report which harness CLIs the pipeline needs, and whether they are installed.
# Run this first: a run needs at least one of them on PATH.
glide doctor --pipeline examples/pipeline.yaml

# Validate the pipeline and print each prompt's size and task file path; add
# --show-prompts for the full text. Invokes nothing and saves nothing, but it
# still resolves the harness plan, so it needs a listed CLI on PATH — which is
# why `doctor` comes first.
glide run --pipeline examples/pipeline.yaml \
  --input run_number=1 --input task=README.md --dry-run

# Run it. `task` is the file every stage works from; point it at your own.
glide run --pipeline examples/pipeline.yaml \
  --input run_number=1 --input task=README.md
```

The installed `glide` command and `python -m glide` share one entry point.

# Platform Support

glide is tested on macOS and Linux, and CI runs the gate on Ubuntu with Python 3.11, 3.12, 3.13, 3.14, and 3.15.

The attached-session path needs a pty, which POSIX systems provide. Where the `pty` modules are absent, a step still runs, but there is no console capture and no idle reminder, and the step announces that on stderr rather than pretending the mechanism is in place.

# Supported Harnesses

A harness id names one coding-agent CLI, one model, and optionally a reasoning effort: `<cli>:<provider>/<model>[@<effort>]`.

Eight adapters ship: `opencode`, `agy`, `cursor`, `hermes`, `cmd`, `claude`, `cline`, and `codex`. [docs/harnesses.md](docs/harnesses.md) carries the single table of CLIs and binaries, the per-CLI launch shapes, the aliases, and rotation.

# Documentation

| Document | What It Covers |
|---|---|
| [docs/README.md](docs/README.md) | The documentation index. |
| [docs/install.md](docs/install.md) | Installing glide, from a checkout or a release. |
| [docs/running.md](docs/running.md) | Invocations, exit codes, JSON on stdout, resuming, and checks. |
| [docs/troubleshooting.md](docs/troubleshooting.md) | What to do when the first run fails. |
| [docs/result-json.md](docs/result-json.md) | Every key of the payload on stdout. |
| [docs/cli.md](docs/cli.md) | Commands and flags. |
| [docs/pipeline-format.md](docs/pipeline-format.md) | The pipeline YAML format: state, inputs, start, ends, and steps. |
| [docs/stage-format.md](docs/stage-format.md) | Stage files: frontmatter and prompt body. |
| [docs/harnesses.md](docs/harnesses.md) | Harness ids, binaries, aliases, and rotation. |
| [docs/adding-a-harness.md](docs/adding-a-harness.md) | Adding a harness adapter. |
| [docs/hooks.md](docs/hooks.md) | Lifecycle hooks: the engine's only host seam, where claiming work, syncing, notifying, and publishing live. |
| [docs/ledger.md](docs/ledger.md) | The completion record, attempt authority, and recovery. |
| [docs/worker-contract.md](docs/worker-contract.md) | The worker file contract. |
| [examples/README.md](examples/README.md) | The worked draft → review → revise → finalize example. |
| [CONTRIBUTING.md](CONTRIBUTING.md) | The toolchain and the local gate. |
| [SECURITY.md](SECURITY.md) | How to report a vulnerability. |
| [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) | The community standard. |
| [CHANGELOG.md](CHANGELOG.md) | Notable changes to this project. |
| [LICENSE](LICENSE) | Apache-2.0. |
