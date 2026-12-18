"""Check the knowledge files before (or after) editing them.

Usage, from the project root:
    .venv\\Scripts\\python scripts\\validate_data.py
    .venv\\Scripts\\python scripts\\validate_data.py path\\to\\placement_records.json path\\to\\faqs.json

It runs the same validation the server runs at load time and prints a short summary. The exit
code is 0 when every file is valid and 1 otherwise, so it can also be used in CI.
"""

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.config import DATA_DIR  # noqa: E402
from app.schemas.knowledge import FaqDataset, PlacementDataset  # noqa: E402
from app.services.data_source import JsonDataSource, KnowledgeUnavailableError  # noqa: E402


def check_placements(path: Path) -> bool:
    source = JsonDataSource(path, PlacementDataset, "placement records")
    try:
        records = source.get().records
    except KnowledgeUnavailableError:
        print(f"[INVALID] {path}\n          {source.last_error}")
        return False
    today = date.today()
    verified = sum(r.verified for r in records)
    closed = sum(1 for r in records if r.deadline and r.deadline < today)
    no_deadline = sum(1 for r in records if r.deadline is None)
    print(f"[OK] {path.name}: {len(records)} records "
          f"({verified} verified, {len(records) - verified} demo/unverified; "
          f"{closed} past deadline, {no_deadline} without deadline)")
    return True


def check_faqs(path: Path) -> bool:
    source = JsonDataSource(path, FaqDataset, "placement FAQs")
    try:
        faqs = source.get().faqs
    except KnowledgeUnavailableError:
        print(f"[INVALID] {path}\n          {source.last_error}")
        return False
    verified = sum(f.verified for f in faqs)
    print(f"[OK] {path.name}: {len(faqs)} FAQs ({verified} verified, {len(faqs) - verified} general guidance)")
    return True


def main() -> int:
    logging.disable(logging.ERROR)  # this script prints its own messages; skip the server's log lines
    parser = argparse.ArgumentParser(description="Validate CampusConnect knowledge files.")
    parser.add_argument("placements", nargs="?", type=Path, default=DATA_DIR / "placement_records.json")
    parser.add_argument("faqs", nargs="?", type=Path, default=DATA_DIR / "faqs.json")
    args = parser.parse_args()
    ok = check_placements(args.placements)
    ok = check_faqs(args.faqs) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
