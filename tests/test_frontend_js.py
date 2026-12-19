"""Runs the frontend's JavaScript unit tests (tests/js/*.test.mjs) with Node's built-in test runner.

The voice conversation loop, the voice-interruption detector and the speech-language helpers are
plain JavaScript modules with no browser code in their logic, so they are tested in Node with fakes.
No npm packages are needed. Skipped when Node.js 18+ is not installed.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

JS_TEST_DIR = Path(__file__).parent / "js"
NODE = shutil.which("node")


def _node_major() -> int:
    if not NODE:
        return 0
    result = subprocess.run([NODE, "--version"], capture_output=True, text=True, timeout=30)
    try:
        return int(result.stdout.strip().lstrip("v").split(".")[0])
    except ValueError:
        return 0


@pytest.mark.skipif(_node_major() < 18, reason="Node.js 18+ is needed for the JavaScript unit tests")
@pytest.mark.parametrize("test_file", sorted(p.name for p in JS_TEST_DIR.glob("*.test.mjs")))
def test_javascript_unit_tests(test_file):
    result = subprocess.run(
        [NODE, "--test", str(JS_TEST_DIR / test_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert result.returncode == 0, f"{test_file} failed:\n{result.stdout[-4000:]}\n{result.stderr[-2000:]}"
