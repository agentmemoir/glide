# Glide Documentation

glide is a deterministic pipeline engine for coding-agent CLIs. The engine is generic: it knows nothing about any host project's phases, roadmaps, or issue trackers. These documents are the whole of it.

Start with the [project README](../README.md) for what glide is, then [install.md](install.md) to get it running.

## First Steps

| doc | what it covers |
|---|---|
| [install.md](install.md) | Installing glide, and checking the harness CLIs it needs. |
| [running.md](running.md) | Invocations, exit codes, resuming, and checks. |
| [troubleshooting.md](troubleshooting.md) | What to do when the first run stops. |

## Formats and Behaviour

| doc | what it covers |
|---|---|
| [pipeline-format.md](pipeline-format.md) | The pipeline YAML format, and its strict validation. |
| [stage-format.md](stage-format.md) | Stage files: frontmatter, signals, and the prompt body. |
| [harnesses.md](harnesses.md) | Harness ids, binaries, aliases, and cross-run rotation. |
| [hooks.md](hooks.md) | Lifecycle hooks: the engine's only host seam. |
| [ledger.md](ledger.md) | The completion record, attempt authority, and recovery. |
| [worker-contract.md](worker-contract.md) | The worker file contract. |

## Reference

| doc | what it covers |
|---|---|
| [cli.md](cli.md) | Commands, flags, and the output contract. |
| [result-json.md](result-json.md) | Every key of the payload on stdout. |
| [adding-a-harness.md](adding-a-harness.md) | Adding a harness adapter. |
| [auditing-glide-defensive.md](auditing-glide-defensive.md) | The checklist for a read-only security audit, and what it cannot show. |

## Worked Example

[`examples/`](../examples/) holds one pipeline—draft → review → revise → finalize—with its stages and a worker, and [`examples/README.md`](../examples/README.md) walks through it.

## Contributing and Policy

- [CONTRIBUTING.md](../CONTRIBUTING.md) — the toolchain and the local gate.
- [SECURITY.md](../SECURITY.md) — how to report a vulnerability.
- [CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md) — the community standard.
- [CHANGELOG.md](../CHANGELOG.md) — notable changes.
