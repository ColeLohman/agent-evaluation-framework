#!/usr/bin/env python3
"""Read-only validator for revision-bound acceptance records."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

HASH_RE = re.compile(r"^[0-9a-f]{64}$")
SCHEMA_VERSION = "revision_bound_acceptance.v1"
REVISION_ROLES = {"input", "producer", "output", "served_replica", "export", "receipt"}
HASH_STATES = {"measured", "reported", "historical", "not_recorded", "not_applicable"}
CHECK_STATUSES = {"verified", "reported", "unverified", "not_applicable", "invalidated"}
CLAIM_STATUSES = CHECK_STATUSES
REPLAY_STATUSES = {"fresh_acquisition", "cache_replay", "unknown"}
FRESHNESS_STATES = {"live", "cache_only", "unknown"}


def _is_time(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _required(obj: dict[str, Any], names: tuple[str, ...], where: str, errors: list[str]) -> None:
    for name in names:
        if name not in obj:
            errors.append(f"{where} missing required field: {name}")


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _instant(value: Any) -> dt.datetime | None:
    """Acquisition proof needs an unambiguous instant, not a date/local time."""
    if not isinstance(value, str):
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.utcoffset() is not None else None
    except ValueError:
        return None


def validate_record(record: Any, root: Path, verify_files: bool = False) -> list[str]:
    """Return all structural/provenance errors; never silently accept malformed rows."""
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["record must be a JSON object"]
    _required(record, ("schema_version", "record_id", "created_at", "purpose", "revisions", "acquisition_events", "consumer_checks", "sanitization_checks", "claims"), "record", errors)
    if errors:
        return errors
    if record.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"unsupported schema_version: {record.get('schema_version')!r}")
    for field in ("record_id", "purpose"):
        if not _nonempty(record.get(field)):
            errors.append(f"{field} must be a nonempty string")
    if not _is_time(record.get("created_at")):
        errors.append("created_at must be an ISO-8601 date-time")

    arrays = ("revisions", "acquisition_events", "consumer_checks", "sanitization_checks", "claims")
    for field in arrays:
        if not isinstance(record.get(field), list):
            errors.append(f"{field} must be an array")
    if errors:
        return errors

    revisions: dict[str, dict[str, Any]] = {}
    for i, revision in enumerate(record["revisions"]):
        where = f"revision[{i}]"
        if not isinstance(revision, dict):
            errors.append(f"{where} must be an object")
            continue
        _required(revision, ("ref", "role", "path", "sha256", "hash_state", "revision_label"), where, errors)
        ref = revision.get("ref")
        if not _nonempty(ref):
            errors.append(f"{where}.ref must be a nonempty string")
            continue
        if ref in revisions:
            errors.append(f"{where} has duplicate ref: {ref}")
            continue
        revisions[ref] = revision
        if not isinstance(revision.get("role"), str) or revision["role"] not in REVISION_ROLES:
            errors.append(f"revision {ref}: unsupported role")
        if not _nonempty(revision.get("path")):
            errors.append(f"revision {ref}: path must be a nonempty string")
        if not isinstance(revision.get("hash_state"), str) or revision["hash_state"] not in HASH_STATES:
            errors.append(f"revision {ref}: unsupported hash_state")
        if not _nonempty(revision.get("revision_label")):
            errors.append(f"revision {ref}: revision_label must be a nonempty string")
        observed_at = revision.get("observed_at")
        if observed_at is not None and not _is_time(observed_at):
            errors.append(f"revision {ref}: observed_at must be ISO-8601 or null")
        value, state = revision.get("sha256"), revision.get("hash_state")
        if value is not None and (not isinstance(value, str) or not HASH_RE.fullmatch(value)):
            errors.append(f"revision {ref}: invalid sha256")
        if value is None and state in {"measured", "reported", "historical"}:
            errors.append(f"revision {ref}: {state} hash_state requires sha256")
        if verify_files and state == "measured" and isinstance(value, str) and HASH_RE.fullmatch(value) and _nonempty(revision.get("path")):
            relative = Path(revision["path"])
            if relative.anchor or ".." in relative.parts:
                errors.append(f"revision {ref}: path outside fixture root")
                continue
            try:
                base = root.resolve(strict=True)
                file_path = (base / relative).resolve(strict=True)
                if not file_path.is_relative_to(base):
                    errors.append(f"revision {ref}: path outside fixture root")
                    continue
                if not file_path.is_file():
                    errors.append(f"revision {ref}: expected a regular file")
                    continue
                digest = hashlib.sha256()
                with file_path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
            except (OSError, RuntimeError, ValueError):
                errors.append(f"revision {ref}: measured file is missing or unreadable")
                continue
            if digest.hexdigest() != value:
                errors.append(f"revision {ref}: hash changed; invalidate downstream acceptance")

    def refs_exist(refs: Any, where: str) -> bool:
        if not isinstance(refs, list):
            errors.append(f"{where}: references must be an array")
            return False
        valid = True
        for ref in refs:
            if not isinstance(ref, str) or ref not in revisions:
                errors.append(f"{where}: unknown revision ref {ref!r}")
                valid = False
        return valid

    acquisition_ids: set[str] = set()
    for i, event in enumerate(record["acquisition_events"]):
        where = f"acquisition_events[{i}]"
        if not isinstance(event, dict):
            errors.append(f"{where} must be an object")
            continue
        _required(event, ("id", "owner_scope", "input_refs", "processing_at", "replay_status", "freshness_classification", "live_read_proven", "notes"), where, errors)
        event_id = event.get("id")
        if not _nonempty(event_id):
            errors.append(f"{where}.id must be a nonempty string")
            continue
        if event_id in acquisition_ids:
            errors.append(f"duplicate acquisition event id: {event_id}")
        acquisition_ids.add(event_id)
        if not _nonempty(event.get("owner_scope")):
            errors.append(f"acquisition {event_id}: owner_scope must be nonempty")
        refs_exist(event.get("input_refs"), f"acquisition {event_id} input_refs")
        for field in ("output_refs", "evidence_refs"):
            if field in event:
                refs_exist(event[field], f"acquisition {event_id} {field}")
        if event.get("processing_at") is not None and not _is_time(event["processing_at"]):
            errors.append(f"acquisition {event_id}: processing_at must be ISO-8601 or null")
        for field in ("provider_request_started_at", "provider_request_last_at", "provider_acquired_at"):
            value = event.get(field)
            if value is not None and not _is_time(value):
                errors.append(f"acquisition {event_id}: {field} must be ISO-8601 or null")
        replay, freshness, proof = event.get("replay_status"), event.get("freshness_classification"), event.get("live_read_proven")
        if not isinstance(replay, str) or replay not in REPLAY_STATUSES:
            errors.append(f"acquisition {event_id}: unsupported replay_status")
        if not isinstance(freshness, str) or freshness not in FRESHNESS_STATES:
            errors.append(f"acquisition {event_id}: unsupported freshness_classification")
        if proof is not None and not isinstance(proof, bool):
            errors.append(f"acquisition {event_id}: live_read_proven must be boolean or null")
        if replay == "cache_replay":
            if freshness != "cache_only":
                errors.append(f"acquisition {event_id}: cache replay cannot be classified live")
            if proof is True:
                errors.append(f"acquisition {event_id}: replay cannot claim a new live read")
        if freshness == "live" and proof is not True:
            errors.append(f"acquisition {event_id}: live classification lacks live-read proof")
        if proof is True:
            if replay != "fresh_acquisition" or freshness != "live":
                errors.append(f"acquisition {event_id}: live-read proof requires fresh_acquisition and live classification")
            acquired = _instant(event.get("provider_acquired_at"))
            processed = _instant(event.get("processing_at"))
            if acquired is None or processed is None:
                errors.append(f"acquisition {event_id}: live-read proof requires timezone-aware acquisition and processing timestamps")
            elif acquired > processed:
                errors.append(f"acquisition {event_id}: acquisition cannot occur after processing")
            if not event.get("input_refs"):
                errors.append(f"acquisition {event_id}: live-read proof requires input evidence")
        if not _nonempty(event.get("notes")):
            errors.append(f"acquisition {event_id}: notes must be nonempty")

    check_ids: set[str] = set()
    checks_by_id: dict[str, dict[str, Any]] = {}
    for i, check in enumerate(record["consumer_checks"]):
        where = f"consumer_checks[{i}]"
        if not isinstance(check, dict):
            errors.append(f"{where} must be an object")
            continue
        _required(check, ("id", "route", "audience", "filter", "artifact_type", "row_identity", "selector", "evidence_type", "scope_sha256", "availability", "artifact_ref", "observed_sha256", "status", "verified_by", "evidence_ref", "notes"), where, errors)
        check_id = check.get("id")
        if not _nonempty(check_id):
            errors.append(f"{where}.id must be a nonempty string")
            continue
        if check_id in check_ids:
            errors.append(f"duplicate consumer check id: {check_id}")
        check_ids.add(check_id)
        checks_by_id[check_id] = check
        for field in ("route", "audience", "filter", "artifact_type", "row_identity", "selector", "evidence_type", "verified_by", "evidence_ref", "notes"):
            if not _nonempty(check.get(field)):
                errors.append(f"consumer check {check_id}: {field} must be a nonempty string")
        status = check.get("status")
        if not isinstance(status, str) or status not in CHECK_STATUSES:
            errors.append(f"consumer check {check_id}: unsupported status")
        verified_at = check.get("verified_at")
        if verified_at is not None and not _is_time(verified_at):
            errors.append(f"consumer check {check_id}: verified_at must be ISO-8601 or null")
        ref = check.get("artifact_ref")
        if not isinstance(ref, str) or ref not in revisions:
            errors.append(f"consumer check {check_id}: unknown artifact_ref {ref!r}")
            continue
        artifact_hash = revisions[ref].get("sha256")
        observed = check.get("observed_sha256")
        if observed is not None and (not isinstance(observed, str) or not HASH_RE.fullmatch(observed)):
            errors.append(f"consumer check {check_id}: invalid observed_sha256")
        if status == "verified" and (not isinstance(artifact_hash, str) or observed != artifact_hash):
            errors.append(f"consumer check {check_id}: verified consumer hash must match the bound artifact revision")
        availability = check.get("availability")
        if not isinstance(availability, str) or availability not in {"available", "unavailable", "not_checked", "not_applicable"}:
            errors.append(f"consumer check {check_id}: unsupported availability")
        if status == "verified" and availability != "available":
            errors.append(f"consumer check {check_id}: verified requires available evidence")
        if status == "not_applicable" and (availability != "not_applicable" or not _nonempty(check.get("notes"))):
            errors.append(f"consumer check {check_id}: not_applicable requires explicit availability and reason")
        scope_fields = ("route", "audience", "filter", "artifact_type", "row_identity", "selector", "evidence_type")
        scope = {field: check.get(field) for field in scope_fields}
        expected_scope = hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        if check.get("scope_sha256") != expected_scope:
            errors.append(f"consumer check {check_id}: scope fingerprint mismatch; rebind acceptance")

    for i, check in enumerate(record["sanitization_checks"]):
        where = f"sanitization_checks[{i}]"
        if not isinstance(check, dict):
            errors.append(f"{where} must be an object")
            continue
        _required(check, ("id", "artifact_refs", "metadata_scope", "forbidden_patterns", "matches", "status", "evidence_ref", "limitation"), where, errors)
        for field in ("id", "metadata_scope", "evidence_ref", "limitation"):
            if not _nonempty(check.get(field)):
                errors.append(f"{where}.{field} must be a nonempty string")
        refs_exist(check.get("artifact_refs"), f"{where} artifact_refs")
        for field in ("forbidden_patterns", "matches"):
            value = check.get(field)
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                errors.append(f"{where}.{field} must be an array of strings")
        if not isinstance(check.get("status"), str) or check.get("status") not in {"verified", "reported", "unverified"}:
            errors.append(f"{where}: unsupported status")
        if check.get("status") == "verified" and check.get("matches"):
            errors.append(f"{where}: verified sanitization check cannot contain forbidden matches")
    claim_ids: set[str] = set()
    for i, claim in enumerate(record["claims"]):
        where = f"claims[{i}]"
        if not isinstance(claim, dict):
            errors.append(f"{where} must be an object")
            continue
        _required(claim, ("id", "statement", "status", "evidence_refs", "consumer_check_refs", "limitations"), where, errors)
        claim_id = claim.get("id")
        if not _nonempty(claim_id):
            errors.append(f"{where}.id must be a nonempty string")
            continue
        if claim_id in claim_ids:
            errors.append(f"duplicate claim id: {claim_id}")
        claim_ids.add(claim_id)
        if not _nonempty(claim.get("statement")):
            errors.append(f"claim {claim_id}: statement must be nonempty")
        status = claim.get("status")
        if not isinstance(status, str) or status not in CLAIM_STATUSES:
            errors.append(f"claim {claim_id}: unsupported status")
        evidence_refs = claim.get("evidence_refs")
        consumer_refs = claim.get("consumer_check_refs")
        refs_exist(evidence_refs, f"claim {claim_id} evidence_refs")
        if not isinstance(consumer_refs, list):
            errors.append(f"claim {claim_id}: consumer_check_refs must be an array")
            consumer_refs = []
        limitations = claim.get("limitations")
        if not isinstance(limitations, list) or any(not isinstance(item, str) for item in limitations):
            errors.append(f"claim {claim_id}: limitations must be an array of strings")
        if status == "verified" and not (isinstance(evidence_refs, list) and evidence_refs or consumer_refs):
            errors.append(f"claim {claim_id}: verified claim requires evidence or a consumer check")
        for check_ref in consumer_refs:
            if not isinstance(check_ref, str) or check_ref not in checks_by_id:
                errors.append(f"claim {claim_id}: unknown consumer check ref {check_ref!r}")
            elif status == "verified" and (checks_by_id[check_ref].get("status") != "verified" or checks_by_id[check_ref].get("availability") != "available"):
                errors.append(f"claim {claim_id}: verified claim depends on non-verified consumer check {check_ref}")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--verify-files", action="store_true", help="Re-hash revisions marked measured; read-only")
    args = parser.parse_args()
    try:
        record = json.loads(args.record.read_text())
    except (OSError, ValueError):
        print(json.dumps({"status": "invalid", "errors": ["cannot read JSON"]}, indent=2))
        return 2
    errors = validate_record(record, args.root.resolve(), args.verify_files)
    print(json.dumps({"status": "invalid" if errors else "valid", "record_id": record.get("record_id") if isinstance(record, dict) else None, "file_hash_verification": args.verify_files, "errors": errors}, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
