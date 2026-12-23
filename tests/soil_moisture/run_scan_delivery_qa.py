"""Provider-free review of publisher setup, accounting and standing fit."""
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

root = Path.cwd().resolve()
sys.path[:0] = [str(root), str(root / 'scripts'), str(root / 'tests/soil_moisture')]
if platform.system() == 'Linux':
    release = platform.freedesktop_os_release()
    assert (release['ID'], release['VERSION_ID']) == ('ubuntu', '24.04')
    assert sys.version_info[:3] == (3, 12, 3)
    assert [name for _, name in socket.if_nameindex()] == ['lo']
    assert not Path('/proc/net/route').read_text().splitlines()[1:]
    assert not any(k in os.environ for k in ('GH_TOKEN', 'GITHUB_TOKEN', 'SCAN_DAILY_PILOT_JSON'))
    print('Ubuntu 24.04 Python 3.12.3 network namespace, empty routes and clean environment verified')

for path, digest in {
    ".github/actions/setup-r-hardened/action.yml": "8b795e95f6b173129bf2aa892fa6290b9c3f03c345d6df18328489d99c26288c",
    ".github/workflows/build-scan-soil-moisture-latest.yml": "868acdfdc11c2a2d6f6b1b6f38a57081f2c83708e1318c32b13b0f74270841df",
    "data/input/scan_depth_style.csv": "c884032a3fcc598a389007c5c7425d78b048a78f956e1113375fc3118f5ca0a0",
    "data/input/scan_sms_waterday_percentiles.csv": "ef376bb7e5f5d9289c050c791b7bef3d3aafe6e640eefbd318e60c1c307b6695",
    "data/input/scan_station_index.csv": "25aff0d1468f20c80b4a7b89b5ff3c733a1e57c61d6086385d296a04fc0e1e5d",
    "docs/PUBLISHING_AND_OPERATIONS.md": "359d33f8bb41932c884a9a894ea40b4c4fba81bbb9c0135a8838421691c8e2fd",
    "scripts/build_scan_soil_moisture_latest.R": "bca029687bde4a4249f817a0f040218e8e3a8ffa9a0619159554f8c2de4be7bd",
    "scripts/configure_apt_mirror_order.sh": "375ba4cb4f155d03d3d9b3d030f882b5878fcb3b2ff3b123b6b0419631a98ee3",
    "scripts/main_publisher.py": "4b0b941bc77cb3d5ca8aca4f1bf33e3e4e967729a771b0e531cb99176968bbba",
    "scripts/pages_release_record.py": "49d215b34e836eeb923034b0128b10c859a507665db9945a2669b95f049dd0ef",
    "scripts/run_scan_operational.R": "233d14dff0a0763911ecb0cce3be1fc3b53239ba1e26b580e19420e90e5ad4fd",
    "scripts/run_scan_operational.py": "73f73cdbabfb68af50c1b7858425da7210034c655ee5593346630941e52e24af",
    "scripts/scan_operational_guard.py": "0eabe1f47200d4297991ea8ad5b5196a06ed439854098888a1c761e3a7a62992",
    "scripts/scan_soil_moisture_publisher.py": "7bdffe55981f146330f82294a07f73921f76505fa27406d8f78e1451a954e4cd",
    "scripts/soil_moisture/scan_metered_http.R": "6112876baa986bc64395ff131d5eaf4cd9c96c3538c2a38d5eb35ed0b37300c4",
    "scripts/soil_moisture/scan_nwcc_compat.R": "35ae633be15df16364a4bdaa2fbc5346d6e93f7876106be11f2a008073459452",
    "tests/soil_moisture/hosted_runtime_lock.json": "300848b1a90e92446650a99692f5242423b9f4f0e4c3244287667b70729f1166",
    "tests/soil_moisture/run_scan_operational_qualification.py": "dfe77255e88b430937cf657ad3b44e5fa0f84980923ea13e264ed23c936e2140",
    "tests/soil_moisture/run_scan_operational_qualification.sh": "3ad3b45525bf832c82f2b7407410a36a78557590e564a8b1d3812a248ac89cdd",
    "tests/soil_moisture/run_sms_hosted_qualification.py": "63500d3a592dfe00e6d123898ee8dde062a2b0bed793d69de3804fc49d2cb59d",
    "tests/soil_moisture/scan_http_fixture_server.py": "8427cc8e7152d0586667e4542b64160560d0f9c931457ba1474ad636c9a75746",
    "tests/soil_moisture/test_scan_failure_recording.py": "8496ac2351e42f8df2f029c885e3470c2290db37a540496c39f64ecac2b702b6",
    "tests/soil_moisture/test_scan_metered_http.R": "74c9f9c4a9bf183b1e66c86466c2476de77f09747e8184382aa58306c6252d80",
    "tests/soil_moisture/test_scan_native_timeout.R": "ddc9f0cd35b9ee9bcd2e56707163312c333f75ab9dc260998c37f234da86be95",
    "tests/soil_moisture/test_scan_nwcc_compat.R": "059f1b730ccd932bf261ee2487cb6964958429c340aef9906b18867666cf8240",
    "tests/soil_moisture/test_scan_operational.py": "45d8fad7d129cb774c572f5e081741cb9f8551d8e4d9980d75dae523dbba3f48"
}.items():
    assert hashlib.sha256((root / path).read_bytes()).hexdigest() == digest, path

from scripts.scan_operational_guard import require_publication_fit
from scripts import scan_operational_guard as guard
import test_scan_operational as tests
from test_scan_failure_recording import failed_records
g = tests.g


class Delivery(unittest.TestCase):
    def test_native_clock(self):
        # Actual QA fields, with only job name and branch projected to the publisher.
        row = json.loads(Path(sys.argv[1]).read_text())
        assert row['name'] == 'offline' and row['run_attempt'] == 1 and row['status'] == 'in_progress'
        assert row['head_branch'] == 'codex/l20-scan-delivery-qa-20261222'
        row.update(name='publish-to-main', head_branch='main')
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return guard.stamp(row['started_at']) + dt.timedelta(minutes=10)
        end = Clock.now() + dt.timedelta(minutes=30, seconds=1)
        env = dict(GITHUB_RUN_ID=str(row['run_id']), GITHUB_SHA=row['head_sha'],
                   GITHUB_RUN_ATTEMPT='1', SCAN_RELEASE_NOT_AFTER=end.strftime('%Y-%m-%dT%H:%M:%SZ'))
        with patch.dict(os.environ, env), patch.object(dt, 'datetime', Clock), patch.object(
                guard, 'github', return_value=dict(total_count=1, jobs=[row])) as get:
            require_publication_fit()
            get.assert_called_once_with(f"actions/runs/{row['run_id']}/jobs?filter=all&per_page=100")
            with patch.dict(row, run_attempt=2), self.assertRaises(guard.Refused):
                require_publication_fit()

    def test_sealed_refusal(self):
        # Use the real validated-but-unpublished test to produce a verified debit.
        fixture = tests.StandingTests('test_validated_upload_is_spent_only_before_any_possible_write')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        spent = set()
        verify = g.verify_failed_capture

        def observe(*args, **kwargs):
            day = verify(*args, **kwargs)
            spent.add(day)
            return day
        with patch.object(g, 'verify_failed_capture', observe):
            fixture.test_validated_upload_is_spent_only_before_any_possible_write()
        self.assertEqual(spent, {dt.date(2026, 12, 4)})
        failed = fixture.history[1]
        write = fixture.jobs[failed['id']][2]['steps']
        for step, value in zip(write[1:4], ('success', 'success', 'failure')):
            step['conclusion'] = value
        with self.assertRaisesRegex(g.Refused, 'PRIOR_SPEND_OR_UNKNOWN'):
            fixture.admit()
        write[1]['conclusion'] = 'failure'
        write[2]['conclusion'] = write[3]['conclusion'] = 'skipped'
        with patch.object(fixture, 'control', None), self.assertRaisesRegex(g.Refused, 'MISSING_PRESPEND_CONTROL'):
            fixture.admit()
        src = fixture.base
        refused = fixture.run_row(3, '2026-12-04', 'schedule', src)
        refused['conclusion'] = 'failure'
        for item in (failed, refused):
            item.update(actor=dict(id=1, login='fixture'), triggering_actor=dict(id=1, login='fixture'))
        jobs = fixture.make_jobs(refused)
        jobs[0]['conclusion'] = 'failure'
        jobs[2].update(steps=[], conclusion='skipped')
        outcomes = ['success']*2 + ['failure'] + ['skipped']*9 + ['failure', 'skipped'] + ['success']*3
        for s, v in zip(jobs[0]['steps'], outcomes):
            s['conclusion'] = v
        fixture.jobs[refused['id']] = jobs
        term = dict(reviewed_source=src, policy_sha256=fixture.digest, through=3, station_503_retry=g.STATION_503)
        term['event_sha256'] = g.execution_seal(src, term, [failed, refused])
        policy = dict(reviewed_source=src, prior_standing=dict(generation=src, reviewed_source=src,
                      policy_sha256=fixture.digest, station_503_retry=g.STATION_503), prior_executions_v1=[term])
        transition = g.execution_terms(fixture.root, policy, src, fixture.anchor, [failed, refused])[3]
        with patch.dict(refused, run_attempt=2), self.assertRaises(g.Refused):
            g.execution_terms(fixture.root, policy, src, fixture.anchor, [failed, refused])
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, 'w') as archive:
            archive.writestr('approval-initial.json', json.dumps(dict(status='PRIOR_SPEND_OR_UNKNOWN',
                provider_invoked_by_guard=False, run_id=str(refused['id']), run_attempt='1', source_sha=src)))
            archive.writestr('failure-summary.json', json.dumps(dict(schema='scan-safe-failure-1', outcome='NOT_RUN',
                phase='UNVERIFIED', runtime_status='UNVERIFIED', exception_class='UNVERIFIED', account_refusal='UNVERIFIED',
                acquisition_supervision='MISSING', build_step='skipped', validation_step='skipped',
                metadata_step='skipped', raw_logs_public=False)))
        def replay(days):
            return g.verify_standing_history(fixture.root, refused, src, fixture.source, transition, bound_days=days)
        with patch.object(g, 'control_archive', return_value=raw.getvalue()):
            self.assertIsNone(replay(spent))
            with self.assertRaisesRegex(g.Refused, 'MISSING_PRIOR_DEBIT'):
                replay(set())
            with patch.dict(jobs[0], head_sha='e'*40), self.assertRaises(g.Refused):
                replay(spent)

    def test_initial_and_reservation(self):
        release = g.stamp('2026-12-06T14:30:00Z')
        source = subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip()
        policy = dict(schema=g.STANDING, kind='standing')
        raw = json.dumps(policy)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        records = failed_records(source, source, 42, digest, '2026-12-04', True)
        approval = records['approval-initial']
        self.assertEqual(g.stamp(approval['release_not_after_utc']), release)
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.current
        def read(path):
            return dict(total_count=1,workflow_runs=[dict(id=42,run_number=2)]) if path==g.RECENT else dict(id=42)
        def memory(p, *args, **kw):
            if str(p)=='/proc/meminfo':
                return 'MemAvailable: 8000000 kB'
            return original(p,*args,**kw)
        original = Path.read_text
        for phase, left, delay, result in [
                ('initial', 7800, 0, 'INSUFFICIENT_COMPLETE_RUN_FIT'), ('initial', 7801, 0, ''),
                ('pre-acquisition', 4200, 0, 'INSUFFICIENT_REMAINING_WINDOW'),
                ('pre-acquisition', 4201, 0, ''), ('pre-acquisition', 4201, 1, 'INSUFFICIENT_REMAINING_WINDOW')]:
            with self.subTest(phase=phase, seconds=left, delay=delay), tempfile.TemporaryDirectory() as folder:
                Clock.current = release - dt.timedelta(seconds=left)
                def recheck(*args):
                    Clock.current += dt.timedelta(seconds=delay)
                c = Path(folder)/'scan-control'
                c.mkdir()
                if phase == 'pre-acquisition':
                    for key in ('approval-initial','runtime-lock','hosted-qualification'):
                        (c/(key+'.json')).write_text(json.dumps(records[key]))
                env = dict(GITHUB_EVENT_NAME='schedule', SCAN_NRCS_CLEARANCE='schedule/standing/'+digest,
                           SCAN_DAILY_PILOT_JSON=raw, GITHUB_SHA=source, GITHUB_RUN_ID='42', GITHUB_RUN_ATTEMPT='1',
                           RUNNER_TEMP=folder, GITHUB_ENV=folder+'/env', GITHUB_OUTPUT=folder+'/out')
                # Test phase fit independently of real provider or resource availability.
                with patch.dict(os.environ,env), patch.object(dt,'datetime',Clock), patch.object(g,'github',read), \
                     patch.object(sys,'argv',['guard',phase]), patch.object(g,'admit',return_value=approval), \
                     patch.object(g,'active_authority',recheck), patch.object(Path,'read_text',memory), \
                     patch.object(g.shutil,'disk_usage',return_value=type('Disk',(),dict(free=20*1024**3))):
                    if result:
                        with self.assertRaisesRegex(SystemExit,result):
                            g.main()
                    else:
                        g.main()
                    self.assertEqual((c/'campaign-reservation.json').exists(), phase=='pre-acquisition' and not result)


suite = unittest.defaultTestLoader.loadTestsFromTestCase(Delivery)
suite.addTest(tests.StandingTests('test_overnight_publication_checks_original_cutoff_and_actual_reserve'))
suite.addTest(tests.StandingTests('test_two_rebinds_without_delivery_then_rolling_anchor'))
suite.addTest(tests.StandingTests('test_rolling_published_bytes_duplicate_and_next_day'))
result = unittest.TextTestRunner(verbosity=2).run(suite)
assert result.testsRun == 6 and result.wasSuccessful() and not result.skipped
print('SCAN delivery offline checks passed (6/6), simulated admission only', flush=True)
