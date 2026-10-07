# glide documentation

glide is a deterministic pipeline engine for coding-agent CLIs. The engine is
generic: it knows nothing about any host project's phases, roadmaps, or issue
trackers. These documents are the whole of it.

Start with the [project README](../README.md) for what glide is and how to
install it, then the pages below.

## Formats and behaviour

| doc | what it covers |
|---|---|
| [running.md](running.md) | Invocations, exit codes, resuming, and checks. |
| [pipeline-format.md](pipeline-format.md) | The pipeline YAML format, and its strict validation. |
| [stage-format.md](stage-format.md) | Stage files: frontmatter, signals, and the prompt body. |
| [harnesses.md](harnesses.md) | Harness ids, aliases, and cross-run rotation. |
| [hooks.md](hooks.md) | Lifecycle hooks — the engine's only host seam. |
| [ledger.md](ledger.md) | The completion record, attempt authority, and recovery. |
| [worker-contract.md](worker-contract.md) | The worker file contract. |

## Reference

| doc | what it covers |
|---|---|
| [cli.md](cli.md) | Commands, flags, and exit codes. |

## Worked example

[`examples/`](../examples/) holds one pipeline — draft → review → revise →
finalize — with its stages and a worker, and
[`examples/README.md`](../examples/README.md) walks through it.

## Contributing

See [CONTRIBUTING.md](../CONTRIBUTING.md) for the toolchain and the local gate.
