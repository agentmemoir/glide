"""README claims about installing and CI, checked against the files they cite."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
INDEX_INSTALL = re.compile(r"\buv (tool install|add) glide-code\b")


def test_index_install_is_marked_as_release_only() -> None:
    """An index install command in the README names the first release in its own line or the three above."""
    lines = README.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if not INDEX_INSTALL.search(line):
            continue
        context = " ".join(lines[max(0, i - 3) : i + 1]).lower()
        assert "release" in context, (
            f"README.md:{i + 1} offers the index install as a working step before a release"
        )
    assert "uv tool install --force ." in README.read_text(encoding="utf-8")


def test_readme_python_versions_match_ci_matrix() -> None:
    """The README platform line lists exactly the Python versions of the CI verify matrix, in order."""
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    matrix = workflow["jobs"]["verify"]["strategy"]["matrix"]["python-version"]
    lines = README.read_text(encoding="utf-8").splitlines()
    platform = [line for line in lines if "CI runs the gate" in line]
    assert len(platform) == 1, "README no longer has one CI platform sentence"
    assert re.findall(r"3\.\d+", platform[0]) == matrix
