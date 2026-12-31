"""README claims about installing and CI, checked against the files they cite."""

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def test_readme_python_versions_match_ci_matrix() -> None:
    """The README platform line lists exactly the Python versions of the CI verify matrix, in order."""
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    matrix = workflow["jobs"]["verify"]["strategy"]["matrix"]["python-version"]
    lines = README.read_text(encoding="utf-8").splitlines()
    platform = [line for line in lines if "CI runs the gate" in line]
    assert len(platform) == 1, "README no longer has one CI platform sentence"
    assert re.findall(r"3\.\d+", platform[0]) == matrix


def test_readme_opens_with_the_current_release_install() -> None:
    """The first section is Install, with the uv and pip commands for the current version."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    source = (
        f"git+https://github.com/agentmemoir/glide@v{project['project']['version']}"
    )
    text = README.read_text(encoding="utf-8")
    first = re.split(r"^## ", text, flags=re.MULTILINE)[1]
    assert first.startswith("Install\n")
    assert f"uv tool install {source}\n" in first
    assert f"pip install {source}\n" in first
