"""An assistant with the output guard on can search this checkout.

The guard denies a search that would print a protected answer, and it
finds protection records by the directory name the CLI writes. A fixture
committed under that name protects the files beside it wherever the
repository is cloned, so every recursive search of the checkout is denied
and an assistant cannot work on the code.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from enmaas_cli.containment import check_tool
from enmaas_cli.outputs import MARKER_DIR

REPO = Path(__file__).resolve().parents[1]


def _tracked() -> list[str]:
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        pytest.skip("needs git and a checkout: the test reads the list of committed files")
    return [name for name in listed.stdout.decode("utf-8").split("\0") if name]


def test_no_committed_file_is_a_protection_record() -> None:
    records = [name for name in _tracked() if MARKER_DIR in Path(name).parts]
    assert records == [], (
        f"committed under {MARKER_DIR}, which protects the files beside it in every clone. "
        "Commit a fixture's records under another name and rename the copy a test works on."
    )


@pytest.mark.parametrize("command", ["grep -rn enmaas tests", "grep -rn enmaas ."])
def test_the_guard_allows_a_search_of_the_committed_tests(command: str) -> None:
    """The search an assistant runs first. Only meaningful in a clean checkout."""
    leftovers = [path for path in (REPO / "tests").rglob(MARKER_DIR) if path.is_dir()]
    if leftovers:
        pytest.skip(f"an untracked {MARKER_DIR} directory is present: {leftovers[0]}")
    if command.endswith(" ."):
        stray = [
            path
            for path in REPO.rglob(MARKER_DIR)
            if path.is_dir() and ".venv" not in path.parts and ".git" not in path.parts
        ]
        if stray:
            pytest.skip(f"an untracked {MARKER_DIR} directory is present: {stray[0]}")
    event: dict[str, object] = {
        "tool_name": "Bash",
        "cwd": str(REPO),
        "tool_input": {"command": command},
    }
    assert check_tool(event) is None
