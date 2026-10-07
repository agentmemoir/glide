# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem. Report it privately to
**dev@agentmemoir.com** with:

- what you found, and where it is,
- how to reproduce it, and
- the impact you believe it has.

You will get an acknowledgement, and a decision about a fix and disclosure, as
soon as the maintainers can give one.

## Scope

glide launches other CLIs and reads their output. Two areas are worth a careful
report:

- **The engine's own handling of a run directory** — a path that escapes it, a
  ledger that can be doctored without detection, or a hook that runs something
  the pipeline never declared.
- **Secret handling** — anything that would place a credential into a run
  artifact, a log, or a rendered prompt. Hooks deliberately receive only a named
  set of `GLIDE_*` values, not the run's inputs, so an input leaking into a
  hook's environment is a bug worth reporting.

Model behavior, a CLI's own bugs, and prompt injection that only affects the model
are out of scope for this repository; report those to the relevant CLI or model
provider.
