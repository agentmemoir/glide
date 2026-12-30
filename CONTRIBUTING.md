# Contributing

Thanks for taking a look at glide. It is a small, generic engine, and the contribution path is deliberately short.

## Toolchain

`uv` is the toolchain. Do not introduce pip, poetry, or conda instructions:

```sh
uv sync          # runtime plus the dev dependency group, from uv.lock
uv run pytest    # the test suite
```

Everything runs through `uv run`; there is no virtualenv to activate. Never hand-edit `uv.lock`.

## The Local Gate

Run the full gate before opening a pull request:

```sh
make check       # lint, format-check, types, strict types, line limit, prose, tests with no harness CLI installed
make verify      # check, plus the leak and noexec scans
```

`make help` lists every target. The pieces, if you want them individually:

| command | what it checks |
|---|---|
| `uv run ruff check .` | lint |
| `uv run ruff format --check .` | formatting (88 columns) |
| `uv run mypy src` | types (strict) |
| `uv run pyright --project pyright.json` | boundary types (strict) |
| `make lines` | the 350-line per-file limit |
| `make prose` | one paragraph per line in prose files |
| `uv run pytest` | the tests |

## What CI Runs

[`ci.yml`](.github/workflows/ci.yml) runs on every pull request and every push to `main`. The `verify` job runs once for each of Python 3.11 to 3.15: the tests, `make lint fmt-check typecheck typecheck-strict lines prose leakscan noexecscan`, `make workers fuzz autoexit`, `make nudgecheck` and `make build`. The `coverage` job runs the tests with a coverage report. The `noexec temp root` job runs them on temporary storage that cannot execute files, where exactly a listed set of tests must fail. `pr-ok` passes only when all these jobs succeed.

## Rules That Matter Here

- **One formatter: `ruff format`, 88 columns.** Never hand-format.
- **No Python file may exceed 350 lines**, comments and blank lines included. When a file reaches the ceiling, split it before adding more: a module that outgrows it is doing two jobs. Check the count in the same change that adds the lines.
- **The engine must not require a directory layout.** No code, check, or test may hardcode a directory name such as `stages/` or `workers/`. A check takes the path it needs as input and derives the rest from the pipeline.
- **Apply the rules to new and refactored code.** Do not bury a refactor in a formatter diff, and do not mass-reformat in the same change as a behavior fix.

## Tests

The suite is `tests/`, hermetic by default: `--dry-run`, `--check-workers`, and the tests create nothing outside a temporary directory. Add a test with any behavior change.

## Changelog

`CHANGELOG.md` follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html). Add a line under `[Unreleased]` in the same pull request as the change, ending with the pull request link. Leave out empty categories, and leave out a refactor, a test, or a rename that changes nothing a user sees.

## Commits and Leaks

This is a public repository. Before you push, confirm your change carries nothing private—no host paths, no host-specific identifiers, no secrets. Pushing is a separate, explicit step.

## Release Tags

The `v*` tag rules block moving or deleting a tag, and a repository administrator can bypass them to remove a tag pushed by mistake.

## Licence and Security

- Contributions are accepted under [Apache-2.0](LICENSE), the licence this project already uses.
- Do not open a public issue for a security problem. [SECURITY.md](SECURITY.md) says how to report one, and what happens next.

## Adding a Harness

To teach glide a new coding-agent CLI, see [docs/adding-a-harness.md](docs/adding-a-harness.md).
