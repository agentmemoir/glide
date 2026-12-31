# Installing glide

glide is a Python package. It needs Python 3.11 or newer and has one runtime dependency, PyYAML.

## From a release

Releases are published on GitHub. The distribution is named `glide-code`; the import package and the console script are both `glide`. Install a release by its tag:

With [uv](https://docs.astral.sh/uv/):

```sh
uv tool install git+https://github.com/agentmemoir/glide@v0.1.2       # the CLI on your PATH
uv add git+https://github.com/agentmemoir/glide@v0.1.2                # or as a dependency of a project
```

With pip, inside a virtual environment:

```sh
pip install git+https://github.com/agentmemoir/glide@v0.1.2
```

## From a checkout

This is the path for work on glide, and the one the test suite exercises:

```sh
git clone https://github.com/agentmemoir/glide.git
cd glide
uv tool install --force .        # the same command `make install` runs
```

`uv tool install` puts the `glide` console script on your PATH and keeps it in an environment of its own, so nothing else you install can disturb it.

To work inside the project instead, `uv sync` installs the runtime plus the `dev` dependency group from `uv.lock`, and every command runs through `uv run`:

```sh
uv sync
uv run glide doctor --pipeline examples/pipeline.yaml
```

There is no virtualenv to activate. `uv.lock` is the lockfile, and it is never edited by hand.

## The Python versions

Python 3.11 through 3.15 are tested in CI on Ubuntu, and the package declares `requires-python = ">=3.11"`. See [the README](../README.md#platform-support) for the supported operating systems and the pty requirement of the attached-session path.

## Install a harness CLI

glide drives other coding-agent CLIs; it does not ship them. A run needs at least one of the CLIs its stages name to be installed, so install at least one and check the setup before the first run:

```sh
glide doctor --pipeline examples/pipeline.yaml
```

`doctor` names every harness id the pipeline needs, the executable each one needs, and whether it is installed. A check that cannot be answered in this environment is reported as **skipped**, never as a failure.

Next: [running.md](running.md) for the invocations, or [troubleshooting.md](troubleshooting.md) when the first run stops.
