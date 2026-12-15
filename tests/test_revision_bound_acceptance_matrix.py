"""Offline acceptance matrix; no live provider, browser or saved-review writes."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.validate_revision_bound_acceptance import validate_record


def measured_record(root):
    """Reusable valid input -> producer -> output record with exact consumer scope."""
    revisions = []
    for role in ('input', 'producer', 'output'):
        path = root / (role + '.bin')
        path.write_bytes(role.encode())
        revisions.append(dict(ref=role, role=role, path=path.name,
                              sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                              hash_state='measured', revision_label='synthetic'))
    scope = dict(route='/fixture', audience='internal', filter='all',
                 artifact_type='browser_rendered_row', row_identity='row-1',
                 selector='#row-1', evidence_type='browser_render')
    check = dict(scope, id='consumer', availability='available', artifact_ref='output',
                 observed_sha256=revisions[-1]['sha256'], status='verified',
                 verified_by='fixture', evidence_ref='synthetic-only', notes='offline fixture')
    check['scope_sha256'] = hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return dict(schema_version='revision_bound_acceptance.v1', record_id='matrix',
                created_at='2026-12-07T18:00:00Z', purpose='isolated regression', revisions=revisions,
                acquisition_events=[dict(id='acquisition-1', owner_scope='synthetic', input_refs=['input'],
                    processing_at='2026-12-07T18:00:01Z', provider_acquired_at='2026-12-07T18:00:00Z',
                    replay_status='fresh_acquisition', freshness_classification='live', live_read_proven=True,
                    notes='synthetic acquisition')], consumer_checks=[check], sanitization_checks=[],
                claims=[dict(id='claim', statement='synthetic consumer verified', status='verified',
                    evidence_refs=['input', 'producer', 'output'], consumer_check_refs=['consumer'], limitations=[])])


class AcceptanceMatrixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.record = measured_record(self.root)

    def validate(self, record):
        return validate_record(record, self.root, verify_files=True)

    def test_file_boundaries(self):
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other) / 'external.bin'
            outside.write_bytes(b'input')
            (self.root / 'link').symlink_to(outside)
            for name in (str(outside), '../external.bin', 'link'):
                with self.subTest(path=name):
                    self.record['revisions'][0]['path'] = name
                    self.assertTrue(any('outside fixture root' in e for e in self.validate(self.record)))

    def test_positive_chain(self):
        self.assertEqual([], self.validate(self.record))

    def test_changed_or_missing_revision_matrix(self):
        for role in ('input', 'producer', 'output'):
            for mutation in ('changed', 'missing'):
                with self.subTest(role=role, mutation=mutation):
                    record = measured_record(self.root)
                    path = self.root / (role + '.bin')
                    if mutation == 'changed':
                        path.write_bytes(b'changed')
                    else:
                        path.unlink()
                    self.assertTrue(self.validate(record))

    def test_changed_scope_matrix(self):
        for field in ('route', 'audience', 'filter', 'artifact_type', 'row_identity', 'selector', 'evidence_type'):
            with self.subTest(field=field):
                record = copy.deepcopy(self.record)
                record['consumer_checks'][0][field] = 'changed'
                self.assertTrue(self.validate(record))

    def test_missing_render_and_output_hash_matrix(self):
        for update in ({'availability': 'unavailable'}, {'availability': 'not_checked'},
                       {'status': 'not_applicable', 'availability': 'not_applicable'},
                       {'observed_sha256': 'f' * 64}):
            with self.subTest(update=update):
                record = copy.deepcopy(self.record)
                record['consumer_checks'][0].update(update)
                self.assertTrue(self.validate(record))

    def test_live_proof_requires_dated_fresh_acquisition(self):
        for update in ({'provider_acquired_at': None}, {'provider_acquired_at': '2026-12-07'},
                       {'provider_acquired_at': '2026-12-07T18:00:00'},
                       {'provider_acquired_at': '2026-12-07T18:00:02Z'},
                       {'input_refs': []}, {'replay_status': 'unknown'},
                       {'replay_status': 'cache_replay'}, {'freshness_classification': 'unknown'}):
            with self.subTest(update=update):
                record = copy.deepcopy(self.record)
                record['acquisition_events'][0].update(update)
                self.assertTrue(self.validate(record))

    def test_cache_replay_preserves_acquisition_time(self):
        record = copy.deepcopy(self.record)
        record['acquisition_events'][0].update(replay_status='cache_replay',
            freshness_classification='cache_only', live_read_proven=False, processing_at='2026-12-08T18:00:00Z')
        self.assertEqual([], self.validate(record))
        self.assertEqual('2026-12-07T18:00:00Z', record['acquisition_events'][0]['provider_acquired_at'])
