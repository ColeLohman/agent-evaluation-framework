"""Reproduce four decisions without changing the original example."""
import copy
import json
import shutil
import tempfile
from pathlib import Path

from scripts.validate_revision_bound_acceptance import validate_record


def main():
    example = Path(__file__).parent / "example"
    baseline = json.loads((example / "record.json").read_text())
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        for case, expected in [
            ("Original review", None),
            ("Source corrected", "hash changed"),
            ("Audience changed", "scope fingerprint mismatch"),
            ("Replay called live", "cache replay cannot be classified live"),
        ]:
            record = copy.deepcopy(baseline)
            for role in ("input", "producer", "output"):
                shutil.copyfile(example / (role + ".txt"), root / (role + ".txt"))
            if case == "Source corrected":
                (root / "input.txt").write_text("Correction: 8 pilot installations.\n")
            elif case == "Audience changed":
                record["consumer_checks"][0]["audience"] = "public"
            elif case == "Replay called live":
                record["acquisition_events"][0]["freshness_classification"] = "live"

            errors = validate_record(record, root, verify_files=True)
            print(f"{case:20} {('REVIEW: ' + errors[0]) if errors else 'VALID'}")
            if (expected is None and errors) or (expected and not any(expected in e for e in errors)):
                raise SystemExit("Unexpected validation result")


if __name__ == "__main__":
    main()
