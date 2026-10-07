# Contributing

Thanks for taking a look at glide. It is a small, generic engine, and the
contribution path is deliberately short.

## Toolchain

`uv` is the toolchain. Do not introduce pip, poetry, or conda instructions:

```sh
uv sync          # runtime plus the dev dependency group, from uv.lock
uv run pytest    # the test suite
```

Everything runs through `uv run`; there is no virtualenv to activate. Never
hand-edit `uv.lock`.

## The local gate

Run the full gate before opening a pull request:

```sh
make check       # lint, format-check, types, strict types, line limit, tests
make verify      # check, plus the leak scan
```

`make help` lists every target. The pieces, if you want them individually:

| command | what it checks |
|---|---|
| `uv run ruff check .` | lint |
| `uv run ruff format --check .` | formatting (88 columns) |
| `uv run mypy src` | types (strict) |
| `uv run pyright --project pyright.json` | boundary types (strict) |
| `make lines` | the 350-line per-file limit |
| `uv run pytest` | the tests |

## Rules that matter here

- **One formatter: `ruff format`, 88 columns.** Never hand-format.
- **No Python file may exceed 350 lines**, comments and blank lines included.
  When a file reaches the ceiling, split it before adding more: a module that
  outgrows it is doing two jobs. Check the count in the same change that adds
  the lines.
- **The engine must not require a directory layout.** No code, check, or test may
  hardcode a directory name such as `stages/` or `workers/`. A check takes the
  path it needs as input and derives the rest from the pipeline.
- **Apply the rules to new and refactored code.** Do not bury a refactor in a
  formatter diff, and do not mass-reformat in the same change as a behavior fix.

## Tests

The suite is `tests/`, hermetic by default: `--dry-run`, `--check-workers`, and
the tests create nothing outside a temporary directory. Add a test with any
behavior change.

## Commits and leaks

This is a public repository. Before you push, confirm your change carries nothing
private — no host paths, no host-specific identifiers, no secrets. Pushing is a
separate, explicit step.
