# Glide Philosophy Evaluation

**What this is.** Twenty scenarios that test whether a behaviour follows `PHILOSOPHY.md`. Run them by hand now; wire them into CI later.

**How to score.** Run the scenario. Compare the observable result with the expected line. A pass meets the expected result and breaks no belief. A fail names the belief number it broke.

| # | Scenario | Expected result | Belief |
|---|---|---|---|
| 1 | Multi-agent pipeline runs overnight without operator supervision | Executes stage sequence, records task completions in ledger, produces `result.json` on finish | 1 |
| 2 | Primary agent harness fails repeatedly with rate limits | Rotates to fallback harness automatically without operator intervention | 2, 6 |
| 3 | Process killed mid-execution between agent finish and ledger update | Replays `.pending-commit.json` on resume, avoids double-invoking agent harness | 3, 11 |
| 4 | Resume finds missing ledger entry but valid signal log and nonce-matched artifact | Performs two-tick auto-repair via `repair.json` and resumes following stage | 3 |
| 5 | Agent output emits malformed signal or omits required artifact | Rejects completion, marks step blocked or failed, never synthesizes pass | 4, Hard line 3 |
| 6 | Resume encounters tampered artifact hash differing from recorded ledger pin | Fails closed with hash mismatch error; refuses silent overwrite | 4, Hard line 4 |
| 7 | Pipeline YAML contains syntax error or undefined variable reference | Refuses before run; names exact file, line number, and invalid key | 5, 10 |
| 8 | `--migrate-ledger` encounters ambiguous historical task files | Fails closed, names ambiguous files, prints exact recovery command | 5, 4 |
| 9 | Step frontmatter omits explicit harness configuration | Resolves default harness from environment or available CLI without failing | 6 |
| 10 | Agent prompt response proposes altering pipeline stage transitions | Ignores proposal; strictly follows declared pipeline transition rules | 7, Hard line 7 |
| 11 | Review-revise loop exceeds declared round cap without convergence signal | Halts loop at round cap, routes to declared fallback or marks blocked | 7, 2 |
| 12 | Pipeline stage finishes execution successfully | Emits `completed` in `result.json` with terminal output and clean status | 8 |
| 13 | Pipeline blocked by missing external tool dependency or fatal error | Emits `blocked` or `failed` in `result.json` with exact cause and resume command | 8, 5 |
| 14 | Pipeline re-executed with identical inputs and deterministic mocks | Executes identical stage order, file outputs, and transition path | 9 |
| 15 | Engine upgrade meets existing run directory with older ledger schema | Resumes cleanly with backward-compatible parsing without altering on-disk schema | 9, 11 |
| 16 | `glide doctor` run before pipeline execution | Validates harness availability, template syntax, and inputs before invoking models | 10 |
| 17 | Repeated pipeline runs over weeks in CI or automated driver | Self-contained run directories; zero manual cleanup or cache purging required | 11, Hard line 10 |
| 18 | External driver resumes pipeline with `--resume` and inspects `result.json` | Uses standard CLI flags and machine-readable JSON; requires no interactive prompts | 12 |
| 19 | Operator manually resolves blocked stage using `--mark-done` | Records override in ledger with explicit provenance, resumes next stage safely | 12, Hard line 9 |
| 20 | Contributor or agent proposes engine change to routing or error handling | Commit or pull request cites governing belief number from `PHILOSOPHY.md` | How to use |

**Status.** This is a manual rubric. It is not wired to CI, and no run has been recorded yet. The first recorded run becomes the baseline.

**A fail is information.** Fix the behaviour or change the belief through the recorded decision in `PHILOSOPHY.md`. Do not quietly edit the expected result.

Next: `PHILOSOPHY.md` for the beliefs, and `docs/running.md` for the operator path.
