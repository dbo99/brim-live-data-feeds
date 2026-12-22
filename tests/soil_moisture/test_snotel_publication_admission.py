"""Provider-denied publication and accounting checks. No Git transactions."""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import snotel_first_run as gate


class PublicationBudget(unittest.TestCase):
    def test_live_timeout_and_absolute_margins(self):
        text = (Path(__file__).resolve().parents[2] / gate.WORKFLOW).read_text()
        job = text.split('\n  publish-to-main:\n')[1]
        self.assertEqual([line.strip() for line in job.splitlines() if 'timeout-minutes:' in line],
                         [f'timeout-minutes: {gate.PUBLISH_JOB_SECONDS // 60}'])
        self.assertEqual((gate.PUBLISH_JOB_SECONDS, gate.PUBLISH_RESERVE), (1200, 600))
        now = gate.utc('2026-01-02T13:00:00Z')
        for elapsed, remaining, ok in [(413, 1500, True), (422, 1500, True), (424, 1500, True),
                                       (600, 1500, True), (601, 2000, False), (0, 1499, False),
                                       (-1, 1600, False)]:
            with self.subTest(elapsed=elapsed, remaining=remaining):
                args = ('publish', now, now + gate.timedelta(seconds=remaining), now.timestamp()-elapsed)
                if ok:
                    gate.require_headroom(*args)
                else:
                    with self.assertRaises(ValueError):
                        gate.require_headroom(*args)

    def test_start_from_current_job_and_safe_site(self):
        env = dict(GITHUB_RUN_ID='13', GITHUB_SHA='d'*40, SNOTEL_JOB_STARTED='1767225602')
        job = dict(id=14, run_id=13, name='publish-to-main', status='in_progress', head_sha='d'*40,
                   head_branch='main', run_attempt=1, started_at='2026-01-01T00:00:00Z')
        get = lambda _: dict(total_count=1, jobs=[job])
        self.assertEqual(gate.publisher_start(env, get), 1767225600)
        for bad in [dict(head_sha='e'*40), dict(run_attempt=2), dict(run_id=18), dict(status='completed'),
                    dict(started_at='2026-01-01T00:00:04Z'), dict(name='other')]:
            with patch.dict(job, bad), self.assertRaises(ValueError):
                gate.publisher_start(env, get)
        with self.assertRaises(ValueError):
            gate.publisher_start(env, lambda _: dict(total_count=2, jobs=[job]))
        try:
            gate.publisher_start(env, lambda _: (_ for _ in ()).throw(ValueError('PRIVATE_CANARY')))
        except ValueError as exc:
            detail = gate.scheduled_refusal(exc)
            self.assertIn('publisher_start:', detail['gate_site'])
            self.assertNotIn('PRIVATE_CANARY', str(detail))


class UnpublishedHistory(unittest.TestCase):
    def setUp(self):
        self.run = dict(id=41, head_sha='d'*40, created_at='2026-01-02T13:37:42Z')
        self.prep = dict(id=51, completed_at='2026-01-02T13:41:00Z')
        self.start = gate.utc('2026-01-03T13:37:00Z')
        self.policy = dict(predecessor_commit='b'*40, predecessor_generation='c'*64,
                           python_version='3.12.3', roster_sha256='f'*64, catalog_sha256='e'*64)
        self.record = dict(run=41, attempt=1, source='d'*40, policy='a'*64, cutoff='2026-01-01',
                           rows=[[200, 4, True, 'valid', None] for _ in range(32)],
                           outcome='ready', bytes=128, observed=128)
        self.proof = dict(python_version='3.12.3', generation='2'*64, source_cutoff='2026-01-01',
                          prior_generation='c'*64)
        self.artifact = dict(id=61, name='snotel-current-wy-41-1', digest='sha256:'+'3'*64,
                             workflow_run=dict(id=41, head_sha='d'*40, head_branch='main'))
        self.artifacts = [self.artifact]
        self.reader = Mock()
        catalog = patch('soil_network_workflow.snotel_catalog')
        self.catalog = catalog.start()
        self.addCleanup(catalog.stop)

    def log(self):
        entries = [gate.TERMINAL + json.dumps(self.record), json.dumps(self.proof),
                   'SHA256 digest of uploaded artifact is '+'3'*64,
                   'Artifact snotel-current-wy-41-1 successfully finalized. Artifact ID 61']
        return ''.join('2026-01-02T13:40:00Z '+line+'\n' for line in entries).encode()

    def verify(self):
        def get(path):
            if path == 'actions/jobs/51/logs':
                return self.log()
            self.assertEqual(path, 'actions/runs/41/artifacts?per_page=100')
            return dict(artifacts=self.artifacts, total_count=len(self.artifacts))
        return gate.unpublished_receipt(self.reader, self.policy, self.run, self.prep, self.start,
                                        get, 'a'*64, 'b'*40)

    def test_charge_and_retention_are_independent(self):
        self.assertEqual(str(self.verify()), '2026-01-02')
        self.catalog.assert_called_once_with(self.reader, 'd'*40, 'e'*64, 'f'*64, synthetic=False)
        self.reader.git.assert_any_call(['diff','--quiet','b'*40,'d'*40,'--',*gate.operating_paths()])
        self.start -= gate.timedelta(days=1)
        with self.assertRaisesRegex(ValueError, 'spent'):
            self.verify()
        self.artifacts = []
        self.start += gate.timedelta(days=1)
        with self.assertRaisesRegex(ValueError, 'Missing recent'):
            self.verify()
        self.start += gate.timedelta(days=2)
        self.assertEqual(str(self.verify()), '2026-01-02')
        with patch.object(self, 'log', return_value=b''), self.assertRaises(ValueError):
            self.verify()

    def test_unknown_or_mismatched_evidence(self):
        for change in [dict(source='0'*40), dict(run=42), dict(attempt=2), dict(outcome='held'),
                       dict(bytes=None), dict(observed=64), dict(policy='f'*64),
                       dict(rows=self.record['rows'][:-1], observed=124, bytes=124)]:
            with self.subTest(change=change), patch.dict(self.record, change), self.assertRaises(ValueError):
                self.verify()
        for tail in [[200,None,False,'unknown_directive',None], [503,4,True,'http_failure',None],
                     [429,4,True,'retry_after',1], [200,4,False,'incomplete',None]]:
            with patch.dict(self.record, rows=self.record['rows'][:-1]+[tail]), self.assertRaises(ValueError):
                self.verify()
        for target, change in [(self.proof, dict(prior_generation='1'*64)),
                               (self.proof, dict(source_cutoff='2025-12-31')),
                               (self.artifact, dict(digest='sha256:'+'0'*64)),
                               (self.artifact['workflow_run'], dict(id=99))]:
            with patch.dict(target, change), self.assertRaises(ValueError):
                self.verify()
        for raw in [b'', self.log()*2, self.log().split(b'SHA256')[0]]:
            with patch.object(self, 'log', return_value=raw), self.assertRaises(ValueError):
                self.verify()
        self.reader.git.side_effect = ValueError('Untrusted source')
        with self.assertRaises(ValueError):
            self.verify()
