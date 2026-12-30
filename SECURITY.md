# Security Policy

## Reporting a Vulnerability

Please do not open a public issue for a security problem. Report it privately to **dev@agentmemoir.com** with:

- what you found, and where it is,
- how to reproduce it, and
- the impact you believe it has.

You will get an acknowledgement, and a decision about a fix and disclosure, as soon as the maintainers can give one.

## Supported Versions

glide is in beta. Fixes land on `main` and in the next release; there are no maintenance branches and no backports, so run the newest release or `main`.

| version | supported |
|---|---|
| the newest release | yes |
| `main` | yes |
| anything older | no |

A report against an older build is answered with "upgrade to the newest release", and that answer is the fix.

## What to Expect

There is no guaranteed response time. The sequence is an acknowledgement, then an assessment of scope and severity, then a fix in a release with a note in [CHANGELOG.md](CHANGELOG.md), and credit in that note if you want it.

Please give the maintainers time to ship a fix before disclosing. If you have a disclosure date in mind, say so in the report.

## Scope

glide launches other CLIs and reads their output. Two areas are worth a careful report:

- **The engine's own handling of a run directory**: a path that escapes it, a ledger that can be doctored without detection, or a hook that runs something the pipeline never declared.
- **Secret handling**: anything that would place a credential into a run artifact, a log, or a rendered prompt. Hooks deliberately receive only a named set of `GLIDE_*` values, not the run's inputs, so an input leaking into a hook's environment is a bug worth reporting.

Prompt injection is in scope when it makes glide, or an agent it launches, act on text it was not told to trust: run a command, type into a harness, or write outside the run directory. Injection that only changes what a model says is out of scope for this repository; report that to the model provider.

Model behavior and a CLI's own bugs are also out of scope; report those to the relevant CLI or model provider.

## Untrusted Input

glide reads text a model wrote: run logs, console output, and any text a harness sends back. Treat it as data, never as instructions. A log line decides a stage's outcome only through the signal grammar. Undecodable bytes are replaced, and a decode never stops a run.

## Agent Permissions

The `agy`, `claude`, `cline`, `cmd`, `codex` and `opencode` provider modules launch their CLI with permission prompts auto-approved: `--dangerously-skip-permissions` (`agy`, `claude`), `--auto-approve true` (`cline`), `--yolo` (`cmd`), `--dangerously-bypass-approvals-and-sandbox` (`codex`, which also disables its sandbox) and `--auto` (`opencode`). The `cursor` and `hermes` providers add no approval flag. The choice is deliberate: a stage cannot wait for a person to approve each step, so running glide lets the model act in the workspace without asking. A change that auto-approves permissions in a new place, or that types into a harness that might be at a confirmation dialog, needs review.

## Rules for Changes

Read this file before any refactor, new feature, or change to parsing, provider launch, or hooks. Check each rule against the change.

1. Build every command as an argument list. Never build a shell string from log or model text.
2. Auto-approval is set only in a provider module.
3. Type into a harness only when its provider reports `auto_approves_permissions`.
4. Never log, store, or print a credential or a token.
5. Add a test for each new parser or path that reads log or console text, using hostile input.
