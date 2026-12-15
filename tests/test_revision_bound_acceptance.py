import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.validate_revision_bound_acceptance import validate_record


def bind_scope(check):
    fields = ("route", "audience", "filter", "artifact_type", "row_identity", "selector", "evidence_type")
    payload = {field: check[field] for field in fields}
    check["scope_sha256"] = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


class RevisionBoundAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.record = {
            "schema_version": "revision_bound_acceptance.v1",
            "record_id": "fixture-1",
            "created_at": "2026-11-23T18:00:00Z",
            "purpose": "offline acceptance fixture",
            "revisions": [
                {"ref": "input", "role": "input", "path": "input.bin", "sha256": None, "hash_state": "not_recorded", "revision_label": "fixture"},
                {"ref": "output", "role": "output", "path": "out.bin", "sha256": "a" * 64, "hash_state": "historical", "revision_label": "fixture output"},
            ],
            "acquisition_events": [{
                "id": "replay", "owner_scope": "fixture owner", "input_refs": ["input"],
                "processing_at": "2026-11-23T18:01:00Z", "replay_status": "cache_replay",
                "freshness_classification": "cache_only", "live_read_proven": False,
                "output_refs": ["output"], "evidence_refs": [], "notes": "same input replayed",
            }],
            "consumer_checks": [{
                "id": "payload", "route": "/data.js", "audience": "internal", "filter": "fixture", "artifact_type": "javascript_payload",
                "row_identity": "fixture-row", "selector": "fixture row", "evidence_type": "parsed_http", "availability": "available", "scope_sha256": "",
                "artifact_ref": "output", "observed_sha256": "a" * 64, "status": "verified",
                "verified_by": "test", "verified_at": "2026-11-23T18:02:00Z", "evidence_ref": "fixture", "notes": "matches",
            }],
            "sanitization_checks": [],
            "claims": [{"id": "claim", "statement": "fixture claim", "status": "verified", "evidence_refs": ["input"], "consumer_check_refs": ["payload"], "limitations": []}],
        }
        bind_scope(self.record["consumer_checks"][0])

    def test_cache_replay_is_cache_only(self):
        self.assertEqual([], validate_record(self.record, Path.cwd()))

    def test_cache_replay_cannot_claim_live(self):
        bad = copy.deepcopy(self.record)
        bad["acquisition_events"][0]["freshness_classification"] = "live"
        bad["acquisition_events"][0]["live_read_proven"] = True
        self.assertTrue(any("cache replay cannot be classified live" in e for e in validate_record(bad, Path.cwd())))

    def test_verified_consumer_is_bound_to_artifact_hash(self):
        bad = copy.deepcopy(self.record)
        bad["consumer_checks"][0]["observed_sha256"] = "b" * 64
        self.assertTrue(any("must match the bound artifact revision" in e for e in validate_record(bad, Path.cwd())))

    def test_revision_change_invalidates_measured_file_acceptance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "out.bin"
            artifact.write_bytes(b"new revision")
            bad = copy.deepcopy(self.record)
            bad["revisions"][1].update({"path": "out.bin", "sha256": hashlib.sha256(b"old revision").hexdigest(), "hash_state": "measured"})
            self.assertTrue(any("hash changed; invalidate downstream acceptance" in e for e in validate_record(bad, root, verify_files=True)))

    def test_not_applicable_consumer_requires_reason(self):
        bad = copy.deepcopy(self.record)
        bad["consumer_checks"][0].update({"status": "not_applicable", "notes": ""})
        self.assertTrue(any("not_applicable requires explicit availability and reason" in e for e in validate_record(bad, Path.cwd())))

    def test_consumer_scope_fields_are_required(self):
        bad = copy.deepcopy(self.record)
        for field in ("route", "audience", "filter", "artifact_type"):
            del bad["consumer_checks"][0][field]
        errors = validate_record(bad, Path.cwd())
        self.assertTrue(any("missing required field" in e for e in errors))
        self.assertTrue(any("must be a nonempty string" in e for e in errors))

    def test_verified_claim_requires_evidence_dependency(self):
        bad = copy.deepcopy(self.record)
        bad["claims"][0]["evidence_refs"] = []
        bad["claims"][0]["consumer_check_refs"] = []
        self.assertTrue(any("verified claim requires evidence" in e for e in validate_record(bad, Path.cwd())))

    def test_malformed_collection_members_fail_without_traceback(self):
        bad = copy.deepcopy(self.record)
        bad["consumer_checks"] = ["not an object"]
        errors = validate_record(bad, Path.cwd())
        self.assertTrue(any("must be an object" in e for e in errors))

    def test_changed_consumer_scope_invalidates_acceptance(self):
        for field, value in (("filter", "different"), ("audience", "public"), ("artifact_type", "browser_rendered_row"), ("row_identity", "different-row"), ("selector", "different selector")):
            with self.subTest(field=field):
                bad = copy.deepcopy(self.record)
                bad["consumer_checks"][0][field] = value
                self.assertTrue(any("scope fingerprint mismatch" in e for e in validate_record(bad, Path.cwd())))

    def test_browser_unavailable_cannot_satisfy_verified_claim(self):
        bad = copy.deepcopy(self.record)
        check = bad["consumer_checks"][0]
        check.update({"status": "unverified", "availability": "unavailable", "notes": "browser unavailable"})
        self.assertTrue(any("depends on non-verified consumer check" in e for e in validate_record(bad, Path.cwd())))

    def test_not_applicable_cannot_satisfy_verified_claim(self):
        bad = copy.deepcopy(self.record)
        check = bad["consumer_checks"][0]
        check.update({"status": "not_applicable", "availability": "not_applicable", "notes": "No freshness field in export"})
        self.assertTrue(any("depends on non-verified consumer check" in e for e in validate_record(bad, Path.cwd())))

    def test_malformed_availability_type_fails_without_traceback(self):
        bad = copy.deepcopy(self.record)
        bad["consumer_checks"][0]["availability"] = []
        self.assertTrue(any("unsupported availability" in e for e in validate_record(bad, Path.cwd())))

    def test_sanitization_only_record_with_no_consumers_validates(self):
        record = copy.deepcopy(self.record)
        record["consumer_checks"] = []
        record["claims"] = []
        record["sanitization_checks"] = [{
            "id": "metadata-scan", "artifact_refs": ["output"], "metadata_scope": "saved metadata",
            "forbidden_patterns": ["PRIVATE_FIXTURE_MARKER"], "matches": [], "status": "verified",
            "evidence_ref": "fixture", "limitation": "bounded fixture only",
        }]
        self.assertEqual([], validate_record(record, Path.cwd()))


if __name__ == "__main__":
    unittest.main()
