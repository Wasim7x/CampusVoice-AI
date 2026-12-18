"""scripts/validate_data.py: exit code 0 for the shipped files, 1 for an invalid file."""

import json
import subprocess
import sys

from app.core.config import DATA_DIR, PROJECT_ROOT

SCRIPT = PROJECT_ROOT / "scripts" / "validate_data.py"


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)


def test_shipped_files_are_valid():
    result = run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[OK] placement_records.json: 8 records (0 verified" in result.stdout
    assert "[OK] faqs.json: 10 FAQs" in result.stdout


def test_invalid_file_fails_with_reason(tmp_path):
    data = json.loads((DATA_DIR / "placement_records.json").read_text(encoding="utf-8"))
    data["records"][0]["verified"] = True  # a DEMO record may never be marked verified
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(data), encoding="utf-8")
    result = run(bad)
    assert result.returncode == 1
    assert "[INVALID]" in result.stdout
    assert "cannot be marked verified" in result.stdout
